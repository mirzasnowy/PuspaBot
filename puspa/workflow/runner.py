"""Menjalankan alur (§2.12 revisi 7).

- Tiap jalan alur adalah tugas biasa di Buku Kerja: tiap langkah
  dicatat, angka dirender dari bukti, Pemeriksa tetap berlaku
  (vonis dari blok baca; angka tanpa bukti_id maksimal Belum pasti).
- Aksi keluar TIDAK dieksekusi langsung: masuk antrean persetujuan
  (approvals.py); jalan berhenti sampai user memutuskan.
- Uji kering: mode baca saja — blok aksi keluar diganti simulasi.
- Alur tidak bisa mengubah dirinya: runner hanya MEMBACA definisi
  alur; tidak ada alat edit alur di dalam eksekutor, dan teks apa pun
  dari data (email, listing, jawaban) diperlakukan sebagai data.
- Gagal terlihat: gagal 2x berturut-turut → dijeda otomatis + alasan
  dikembalikan ke pemanggil (untuk diberi tahu ke user).
- Sukses 3x + lolos Pemeriksa → tercatat sebagai prosedur percobaan
  di Graf Alur Layanan (§2.12, §3.3).
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from puspa.db import connect as _db_connect
from puspa.db import dict_row
from puspa.feature_flags import FLAG_WORKFLOW, require_enabled
from puspa.workflow import approvals
from puspa.workflow.blocks import (
    BLOCKS,
    CEILING_COST_PER_RUN_RP,
    MAX_ACTIVE_WORKFLOWS,
    validate_workflow,
)
from puspa.workflow.manifest import compute_manifest, subset_permission
from puspa.workflow.triggers import validate_trigger

DEFAULT_DSN = None
MAX_EXPRESSION_CHARS = 500


class WorkflowError(Exception):
    """Alur tidak valid, di luar batas MVP, atau tidak bisa jalan."""


def _connect(dsn=None):
    return _db_connect(dsn or os.environ.get("PUSPA_TEST_DSN", DEFAULT_DSN), row_factory=dict_row)


def _record_ledger(task_id, agent_id, event_type, content, dsn=None):
    """Tulis kejadian ke Buku Kerja (bila ledger tersedia). Gagal tulis
    ledger tidak menggagalkan jalan alur — tapi dicatat di alasan."""
    try:
        from puspa.ledger import Ledger

        Ledger(dsn or os.environ.get("PUSPA_TEST_DSN", DEFAULT_DSN)).append_event(
            task_id=task_id, agent_id=agent_id, event_type=event_type, content=content
        )
    except Exception as exc:
        return str(exc)
    return None


# ---------------------------------------------------------------- CRUD


def create_workflow(
    *, user_id: str, agent_id: str, name: str, trigger: dict, step: list, dsn=None
) -> dict:
    """Buat alur baru berstatus 'draf' + simpan versi 1.

    Gated on the ``workflow`` flag (E-21, plan 9.6): when the
    flag is off, no workflow can be created, before any row is
    written.
    """
    require_enabled(FLAG_WORKFLOW)
    problems = validate_trigger(trigger) + validate_workflow(step)
    if problems:
        raise WorkflowError("; ".join(problems))
    with _connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO workflows (user_id, agent_id, name, trigger, step, status)"
                " VALUES (%s, %s, %s, %s, %s, 'draft') RETURNING *",
                (user_id, agent_id, name, json.dumps(trigger), json.dumps(step)),
            )
            row = dict(cur.fetchone())
            cur.execute(
                "INSERT INTO workflow_versions (workflow_id, versi, trigger, step)"
                " VALUES (%s, 1, %s, %s)",
                (row["id"], json.dumps(trigger), json.dumps(step)),
            )
        conn.commit()
    _record_ledger(
        f"alur-{row['id']}",
        agent_id,
        "workflow_proposed",
        {"workflow_id": str(row["id"]), "name": name},
        dsn,
    )
    return _row(row)


def get_workflow(workflow_id: str, *, user_id: str, dsn=None) -> dict | None:
    """Baca satu alur — hanya milik user itu."""
    with _connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM workflows WHERE id = %s AND user_id = %s", (workflow_id, user_id)
        )
        row = cur.fetchone()
    return _row(row) if row else None


def list_workflows(user_id: str, *, status: str | None = None, dsn=None) -> list[dict]:
    with _connect(dsn) as conn, conn.cursor() as cur:
        if status:
            cur.execute(
                "SELECT * FROM workflows WHERE user_id = %s AND status = %s ORDER BY created_at",
                (user_id, status),
            )
        else:
            cur.execute(
                "SELECT * FROM workflows WHERE user_id = %s ORDER BY created_at", (user_id,)
            )
        return [_row(r) for r in cur.fetchall()]


def _row(row: dict) -> dict:
    row = dict(row)
    for k in ("id", "user_id"):
        if k in row and row[k] is not None:
            row[k] = str(row[k])
    return row


def change_workflow(
    workflow_id: str,
    *,
    user_id: str,
    trigger: dict | None = None,
    step: list | None = None,
    dsn=None,
) -> dict:
    """Ubah definisi alur (hanya lewat sesi penyusunan user — runner
    tidak pernah memanggil ini). Tiap perubahan = versi baru."""
    workflow = get_workflow(workflow_id, user_id=user_id, dsn=dsn)
    if workflow is None:
        raise WorkflowError("alur tidak ditemukan")
    if workflow["status"] == "deleted":
        raise WorkflowError("alur sudah dihapus")
    trigger_new = trigger if trigger is not None else workflow["trigger"]
    step_new = step if step is not None else workflow["step"]
    problems = validate_trigger(trigger_new) + validate_workflow(step_new)
    if problems:
        raise WorkflowError("; ".join(problems))
    new_version = int(workflow["active_version"]) + 1
    with _connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE workflows SET trigger = %s, step = %s, active_version = %s,"
                " updated_at = now() WHERE id = %s RETURNING *",
                (json.dumps(trigger_new), json.dumps(step_new), new_version, workflow_id),
            )
            row = dict(cur.fetchone())
            cur.execute(
                "INSERT INTO workflow_versions (workflow_id, versi, trigger, step)"
                " VALUES (%s, %s, %s, %s)",
                (workflow_id, new_version, json.dumps(trigger_new), json.dumps(step_new)),
            )
        conn.commit()
    return _row(row)


def rollback_workflow(workflow_id: str, *, user_id: str, version: int, dsn=None) -> dict:
    """Pulihkan versi lama (menjadi versi baru — riwayat tidak ditimpa)."""
    workflow = get_workflow(workflow_id, user_id=user_id, dsn=dsn)
    if workflow is None:
        raise WorkflowError("alur tidak ditemukan")
    with _connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT trigger, step FROM workflow_versions WHERE workflow_id = %s AND versi = %s",
            (workflow_id, version),
        )
        old = cur.fetchone()
        if old is None:
            raise WorkflowError(f"versi {version} tidak ada")
    return change_workflow(
        workflow_id, user_id=user_id, trigger=old["trigger"], step=old["step"], dsn=dsn
    )


def delete_workflow(workflow_id: str, *, user_id: str, dsn=None) -> dict:
    """Hapus alur (status 'dihapus'). Riwayat jalan di Buku Kerja dan
    tabel jalan_alur TIDAK dihapus (§2.12)."""
    workflow = get_workflow(workflow_id, user_id=user_id, dsn=dsn)
    if workflow is None:
        raise WorkflowError("alur tidak ditemukan")
    with _connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE workflows SET status = 'deleted', updated_at = now()"
                " WHERE id = %s RETURNING *",
                (workflow_id,),
            )
            row = dict(cur.fetchone())
        conn.commit()
    return _row(row)


def activate_workflow(
    workflow_id: str,
    *,
    user_id: str,
    permission_user: dict,
    dry_run_result: dict | None = None,
    dsn=None,
) -> dict:
    """Aktifkan alur. Syarat (semua oleh kode):
    1. maks 5 alur aktif per pengguna;
    2. manifes izin turunan himpunan bagian dari izin user;
    3. uji kering sudah dijalankan dan sukses (hasil_kering wajib).

    Gated on the ``workflow`` flag (E-21, plan 9.6): when the
    flag is off, no workflow can be activated.
    """
    require_enabled(FLAG_WORKFLOW)
    workflow = get_workflow(workflow_id, user_id=user_id, dsn=dsn)
    if workflow is None:
        raise WorkflowError("alur tidak ditemukan")
    if workflow["status"] == "deleted":
        raise WorkflowError("alur sudah dihapus")
    if dry_run_result is None or not dry_run_result.get("success"):
        raise WorkflowError(
            "alur belum lolos uji kering — jalankan uji kering dulu, lihat hasilnya, baru aktifkan"
        )
    active = [
        a
        for a in list_workflows(user_id, status="active", dsn=dsn)
        if str(a["id"]) != str(workflow_id)
    ]
    if len(active) >= MAX_ACTIVE_WORKFLOWS:
        raise WorkflowError(f"sudah ada {MAX_ACTIVE_WORKFLOWS} alur aktif — maks di MVP")
    manifest = compute_manifest(workflow["step"])
    passed, less = subset_permission(manifest, permission_user)
    if not passed:
        raise WorkflowError("manifes izin di luar izin user: " + "; ".join(less))
    with _connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE workflows SET status = 'active', updated_at = now()"
                " WHERE id = %s RETURNING *",
                (workflow_id,),
            )
            row = dict(cur.fetchone())
        conn.commit()
    _record_ledger(
        f"alur-{workflow_id}",
        workflow["agent_id"],
        "workflow_activated",
        {"workflow_id": str(workflow_id), "manifest": manifest},
        dsn,
    )
    return _row(row)


def pause_workflow(workflow_id: str, *, user_id: str, reason: str = "", dsn=None) -> dict:
    workflow = get_workflow(workflow_id, user_id=user_id, dsn=dsn)
    if workflow is None:
        raise WorkflowError("alur tidak ditemukan")
    with _connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE workflows SET status = 'paused', updated_at = now()"
                " WHERE id = %s RETURNING *",
                (workflow_id,),
            )
            row = dict(cur.fetchone())
        conn.commit()
    _record_ledger(
        f"alur-{workflow_id}",
        workflow["agent_id"],
        "workflow_paused",
        {"workflow_id": str(workflow_id), "reason": reason},
        dsn,
    )
    return _row(row)


# ---------------------------------------------------------------- eksekutor


def executor_fixture():
    """Eksekutor default: data uji (fixture), tanpa HTTP live.
    - cek_tagihan: DATA_UJI Fase 3 (PLN Rp132.500 dst.) — berlabel fixture.
    - bandingkan/pantau harga: gerbang ToS Fase 3 (boleh_baca) — live
      ditahan keputusan 15, kembalikan tidak_bisa_dicek TANPA HTTP.
    - email/draf/event/bayar: draf + simulasi (tanpa konektor live).
    """
    from puspa.billing.fixture import DATA_TEST

    def check_bill(provider, customer_number=""):
        data = DATA_TEST.get(str(provider).lower())
        if data is None:
            return {
                "success": False,
                "reason": "provider_di_luar_mvp",
                "message": f"Provider {provider!r} bukan provider MVP.",
            }
        return {
            "success": True,
            "amount": data["amount"],
            "due_date": data["due_date"],
            "status": data["status"],
            "evidence_id": f"fixture:{provider}",
            "verdict": "Uncertain",
            "source": "fixture",
        }

    def compare_price(name_product):
        from puspa.pricing.tos import may_read

        if not may_read("tokopedia"):
            return {
                "success": False,
                "reason": "syarat_service_pending_keputusan_nero",
                "message": "Tidak bisa cek harga live — syarat layanan marketplace "
                "menunggu keputusan Nero (keputusan 15).",
            }
        return {
            "success": False,
            "reason": "not_diimplementasi",
            "message": "Jalur live belum dibuka (keputusan 15).",
        }

    def watch_price(product_id, price_threshold):
        return compare_price(product_id)

    from puspa.workflow.executor import FixtureExecutor

    return FixtureExecutor(
        {
            "check_bill": check_bill,
            "compare_prices": compare_price,
            "watch_prices": watch_price,
            "search_email": lambda keywords: {"success": True, "email": [], "source": "fixture"},
            "read_email": lambda email_id: {
                "success": True,
                "sender": "",
                "subject": "",
                "content": "",
                "source": "fixture",
            },
            "create_draft": lambda recipient, subject, content: {
                "success": True,
                "draft_id": "draf-fixture",
                "source": "fixture",
            },
            "create_event": lambda title, created_at, attendees: {
                "success": True,
                "event_id": "event-fixture",
                "source": "fixture",
            },
            "prepare_payment": lambda provider, amount, purpose: {
                "success": True,
                "payment_draft_id": "bayar-fixture",
                "content_hash": approvals.content_hash(
                    {"provider": provider, "amount": amount, "purpose": purpose}
                ),
                "source": "fixture",
            },
            "send_notification": lambda message: {"success": True, "sent": True},
            "ask_user": lambda question: {
                "success": False,
                "answer": None,
                "reason": "pending_jawaban_user",
            },
            "save_memory": lambda fact, source="user_stated": {"success": True, "saved": True},
            "save_to_module_table": lambda modules, table, rows: {
                "success": True,
                "saved": len(rows or []),
            },
        }
    )


# ---------------------------------------------------------------- evaluasi kondisi


def evaluate_expression(ungkapan: str, context: dict) -> bool:
    """Evaluasi ungkapan kondisi sederhana: `<field> <op> <nilai>`.
    Field diambil dari hasil langkah sebelumnya (konteks). Operator:
    == != > < >= <=. Nilai: angka, atau teks tanpa spasi. Ungkapan
    yang tidak bisa diparse → WorkflowError (gagal terlihat)."""
    if len(str(ungkapan)) > MAX_EXPRESSION_CHARS:
        raise WorkflowError("ungkapan kondisi terlalu panjang")
    match = re.match(r"^\s*([\w.]+)\s*(==|!=|>=|<=|>|<)\s*(.+?)\s*$", str(ungkapan))
    if not match:
        raise WorkflowError(f"ungkapan kondisi tidak bisa diparse: {ungkapan!r}")
    field, op, value_text = match.groups()
    # Nilai konteks dinamis: daun field bisa berupa angka, teks,
    # atau dict; bandingnya angka-bila-bisa-parse, teks bila tidak.
    context_value: Any = context
    for parts in field.split("."):
        if isinstance(context_value, dict) and parts in context_value:
            context_value = context_value[parts]
        else:
            raise WorkflowError(f"ungkapan kondisi: field {field!r} tidak ada")
    try:
        value: Any = float(value_text)
        compared: Any = float(context_value)
    except (TypeError, ValueError):
        value = value_text.strip("'\"")
        compared = str(context_value)
    if op == "==":
        return compared == value
    if op == "!=":
        return compared != value
    if op == ">":
        return compared > value
    if op == "<":
        return compared < value
    if op == ">=":
        return compared >= value
    return compared <= value


# ---------------------------------------------------------------- jalan alur
#
# State machine persisten: cursor (stack frame), konteks hasil,
# hasil langkah, biaya, dan aksi tertunda disimpan di
# workflow_runs.state setiap kali run berhenti (persetujuan /
# jawaban / selesai / gagal). Resume setelah approval/answer
# melanjutkan sisa langkah dari state itu — termasuk setelah
# restart proses. Completed hanya bila semua langkah selesai dan
# tiap langkah non-internal punya bukti efek/evidence.


def _collect_blocks(steps) -> list[str]:
    names: list[str] = []
    for step in steps or []:
        if not isinstance(step, dict):
            continue
        name = step.get("block")
        if name:
            names.append(name)
        names += _collect_blocks(step.get("then", []))
        names += _collect_blocks(step.get("else", []))
        names += _collect_blocks(step.get("nested_steps", []))
    return names


def _static_cost(steps) -> int:
    total = 0
    for step in steps or []:
        if not isinstance(step, dict):
            continue
        total += int(cast(Any, BLOCKS.get(str(step.get("block") or ""), {}).get("cost_rp", 0)) or 0)
        total += max(_static_cost(step.get("then", [])), _static_cost(step.get("else", [])))
        total += _static_cost(step.get("nested_steps", []))
    return total


def _new_state(steps, answers, caller_key) -> dict:
    return {
        "stack": [{"kind": "seq", "steps": steps, "index": 0}],
        "context": {},
        "step_results": [],
        "cost_rp": 0,
        "answers": answers or {},
        "caller_key": caller_key,
        "step_seq": 0,
        "pending": None,
    }


def _insert_run(*, workflow, user_id, trigger_type, state, dsn=None) -> tuple[str, str]:
    task_id = f"jalan-{uuid.uuid4().hex[:12]}"
    with _connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO workflow_runs (workflow_id, user_id, task_id, trigger_jenis,"
                " status, cost_rp, step_results, reason, state, caller_key)"
                " VALUES (%s, %s, %s, %s, 'running', 0, '[]', '', %s, %s) RETURNING id",
                (
                    workflow["id"],
                    user_id,
                    task_id,
                    trigger_type,
                    json.dumps(state),
                    state.get("caller_key"),
                ),
            )
            run_id = str(cur.fetchone()["id"])
        conn.commit()
    return run_id, task_id


def _update_run(run_id, *, status, state, reason="", dsn=None) -> None:
    with _connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE workflow_runs SET status = %s, cost_rp = %s, step_results = %s,"
                " reason = %s, state = %s,"
                " completed_at = CASE WHEN %s IN ('completed', 'failed') THEN now()"
                " ELSE completed_at END"
                " WHERE id = %s",
                (
                    status,
                    int(state.get("cost_rp", 0)),
                    json.dumps(state.get("step_results", [])),
                    reason,
                    json.dumps(state),
                    status,
                    run_id,
                ),
            )
        conn.commit()


def _get_run(run_id, *, user_id, dsn=None) -> dict | None:
    with _connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM workflow_runs WHERE id = %s AND user_id = %s", (run_id, user_id))
        row = cur.fetchone()
    return dict(row) if row else None


def _run_outcome(run_id, status, state, reason="", approval_id=None) -> dict:
    outcome = {
        "success": status == "completed",
        "run_id": run_id,
        "status": status,
        "step_results": state.get("step_results", []),
        "cost_rp": int(state.get("cost_rp", 0)),
        "reason": reason,
    }
    if approval_id:
        outcome["approval_id"] = approval_id
    return outcome


def _finalize(workflow, run_id, task_id, status, state, reason, *, mode, dsn=None) -> dict:
    """Simpan status akhir + hitungan sukses/gagal + ledger."""
    _update_run(run_id, status=status, state=state, reason=reason, dsn=dsn)
    outcome = _run_outcome(run_id, status, state, reason)
    if status == "completed":
        _record_ledger(
            task_id,
            workflow["agent_id"],
            "task_completed",
            {"workflow_id": str(workflow["id"]), "cost_rp": state.get("cost_rp", 0)},
            dsn,
        )
        if mode != "run":
            return outcome
        with _connect(dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE workflows SET successful_runs = successful_runs + 1,"
                    " consecutive_failures = 0 WHERE id = %s RETURNING successful_runs",
                    (workflow["id"],),
                )
                success_to = int(cur.fetchone()["successful_runs"])
            conn.commit()
        try:
            from puspa.moat.library import record_workflow_success

            record_workflow_success(
                user_id=workflow["user_id"],
                name=workflow["name"],
                block=[s.get("block") for s in workflow["step"]],
                dsn=dsn,
            )
        except Exception:
            pass
        if success_to == 3:
            try:
                from puspa.memory.procedural import record_successful_task

                record_successful_task(
                    workflow["user_id"],
                    f"alur:{workflow['name']}",
                    workflow["step"],
                    agent_id=workflow["agent_id"],
                    dsn=dsn,
                )
            except Exception:
                pass
        return outcome
    if status in ("pending_approval", "pending_answer"):
        return outcome
    _record_ledger(
        task_id,
        workflow["agent_id"],
        "task_failed",
        {"workflow_id": str(workflow["id"]), "reason": reason},
        dsn,
    )
    if mode != "run":
        outcome["paused_automatic"] = False
        return outcome
    with _connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE workflows SET consecutive_failures = consecutive_failures + 1"
                " WHERE id = %s RETURNING consecutive_failures",
                (workflow["id"],),
            )
            failed = int(cur.fetchone()["consecutive_failures"])
        conn.commit()
    paused = False
    if failed >= 2 and workflow["status"] == "active":
        pause_workflow(workflow["id"], user_id=workflow["user_id"], reason=reason, dsn=dsn)
        paused = True
    outcome["paused_automatic"] = paused
    return outcome


def _resolve_inputs(inputs: dict, context: dict) -> dict:
    resolved = dict(inputs or {})
    for key_name, value in list(resolved.items()):
        if isinstance(value, str) and value.startswith("{") and value.endswith("}"):
            resolved[key_name] = context.get(value[1:-1], value)
    return resolved


def _record_step_result(state: dict, name: str, result: dict) -> None:
    state["step_results"].append({"block": name, "success": True, "result": result})
    state["context"][name] = result
    for key_name, value in result.items():
        state["context"][f"{name}.{key_name}"] = value


def _execute_state(workflow, run_id, task_id, state, *, executor, mode, user_id, dsn=None) -> dict:
    """Jalankan state machine sampai selesai/gagal/berhenti menunggu."""
    from puspa.workflow.executor import INTERNAL_BLOCKS, WorkflowExecutionContext

    stack = state["stack"]
    while stack:
        frame = stack[-1]
        if frame["kind"] == "for_each":
            if frame["item_index"] >= len(frame["items"]):
                stack.pop()
                state["step_results"].append(
                    {"block": "for_each", "item_count": len(frame["items"]), "success": True}
                )
                continue
            state["context"]["item"] = frame["items"][frame["item_index"]]
            frame["item_index"] += 1
            stack.append({"kind": "seq", "steps": frame["nested_steps"], "index": 0})
            continue
        if frame["index"] >= len(frame["steps"]):
            stack.pop()
            continue
        step = frame["steps"][frame["index"]]
        frame["index"] += 1
        name = step.get("block")
        if name not in BLOCKS:
            return _finalize(
                workflow,
                run_id,
                task_id,
                "failed",
                state,
                f"blok {name!r} tidak ada di pustaka",
                mode=mode,
                dsn=dsn,
            )
        inputs = _resolve_inputs(step.get("inputs", {}), state["context"])
        state["cost_rp"] = int(cast(Any, state.get("cost_rp", 0)) or 0) + int(
            cast(Any, BLOCKS[name].get("cost_rp", 0)) or 0
        )
        if state["cost_rp"] > CEILING_COST_PER_RUN_RP:
            return _finalize(
                workflow,
                run_id,
                task_id,
                "failed",
                state,
                f"cost ceiling per run Rp{CEILING_COST_PER_RUN_RP:,}".replace(",", ".")
                + " exceeded",
                mode=mode,
                dsn=dsn,
            )
        state["step_seq"] = int(state.get("step_seq", 0)) + 1
        step_seq = state["step_seq"]

        if name == "condition":
            try:
                correct = evaluate_expression(inputs.get("expression", ""), state["context"])
            except WorkflowError as exc:
                return _finalize(
                    workflow, run_id, task_id, "failed", state, str(exc), mode=mode, dsn=dsn
                )
            state["step_results"].append({"block": name, "correct": correct, "success": True})
            branch = step.get("then", []) if correct else step.get("else", [])
            stack.append({"kind": "seq", "steps": branch, "index": 0})
            continue
        if name == "for_each":
            items = inputs.get("items", [])
            if not isinstance(items, list):
                items = state["context"].get(str(inputs.get("items", "")), [])
            if not isinstance(items, list):
                return _finalize(
                    workflow,
                    run_id,
                    task_id,
                    "failed",
                    state,
                    "for_each: 'daftar' bukan daftar",
                    mode=mode,
                    dsn=dsn,
                )
            if len(items) > 20:
                return _finalize(
                    workflow,
                    run_id,
                    task_id,
                    "failed",
                    state,
                    "for_each: maks 20 item",
                    mode=mode,
                    dsn=dsn,
                )
            stack.append(
                {
                    "kind": "for_each",
                    "items": items,
                    "item_index": 0,
                    "nested_steps": step.get("nested_steps", []),
                }
            )
            continue
        if name == "ask_user":
            title = step.get("title") or name
            if title in (state.get("answers") or {}):
                _record_step_result(
                    state, name, {"success": True, "answer": state["answers"][title]}
                )
                continue
            state["pending"] = {"kind": "answer", "block": name, "title": title, "inputs": inputs}
            state["step_results"].append({"block": name, "success": None, "pending_answer": True})
            return _finalize(
                workflow,
                run_id,
                task_id,
                "pending_answer",
                state,
                f"menunggu jawaban user: {inputs.get('question', '')}",
                mode=mode,
                dsn=dsn,
            )
        if BLOCKS[name].get("outbound_action") or name == "wait_for_approval":
            action = {"block": name, "inputs": inputs, "step_seq": step_seq}
            if mode == "dry":
                state["step_results"].append(
                    {"block": name, "success": None, "not_executed": True, "action": action}
                )
                state["context"][name] = {"not_executed": True}
                continue
            state["pending"] = {"kind": "approval", "block": name, "action": action}
            state["step_results"].append(
                {"block": name, "success": None, "pending_approval": True, "action": action}
            )
            _update_run(
                run_id,
                status="pending_approval",
                state=state,
                reason=f"menunggu persetujuan: {name}",
                dsn=dsn,
            )
            try:
                created = approvals.request_approval(
                    run_id=run_id,
                    workflow_id=workflow["id"],
                    user_id=user_id,
                    action=action,
                    dsn=dsn,
                )
            except Exception as exc:
                return _finalize(
                    workflow,
                    run_id,
                    task_id,
                    "failed",
                    state,
                    f"persetujuan gagal dibuat: {exc}",
                    mode=mode,
                    dsn=dsn,
                )
            approval_id = str(created["id"])
            state["pending"]["approval_id"] = approval_id
            _update_run(
                run_id,
                status="pending_approval",
                state=state,
                reason=f"menunggu persetujuan: {name}",
                dsn=dsn,
            )
            _record_ledger(
                task_id,
                workflow["agent_id"],
                "approval_requested",
                {"approval_id": approval_id, "action": action},
                dsn,
            )
            return _run_outcome(
                run_id,
                "pending_approval",
                state,
                f"menunggu persetujuan: {name}",
                approval_id,
            )
        if name in INTERNAL_BLOCKS:  # pragma: no cover - tertangani di atas
            return _finalize(
                workflow,
                run_id,
                task_id,
                "failed",
                state,
                f"blok internal {name!r} tidak tertangani",
                mode=mode,
                dsn=dsn,
            )
        run_key = state.get("caller_key") or f"run:{run_id}"
        ctx = WorkflowExecutionContext(
            user_id=str(user_id),
            agent_id=workflow["agent_id"],
            workflow_id=str(workflow["id"]),
            run_id=run_id,
            approval_id=None,
            deployment_mode=getattr(executor, "deployment_mode", "private"),
            dsn=dsn,
            idempotency_key=f"workflow:{workflow['id']}:{run_key}:step:{step_seq}:{name}",
        )
        try:
            result = executor.execute(name, inputs, ctx)
        except Exception as exc:
            return _finalize(
                workflow,
                run_id,
                task_id,
                "failed",
                state,
                f"blok {name} gagal: {exc}",
                mode=mode,
                dsn=dsn,
            )
        if not isinstance(result, dict):
            return _finalize(
                workflow,
                run_id,
                task_id,
                "failed",
                state,
                f"blok {name}: keluaran bukan objek",
                mode=mode,
                dsn=dsn,
            )
        if mode == "run" and result.get("source") in ("fixture", "simulated"):
            state["step_results"].append({"block": name, "success": False, "result": result})
            return _finalize(
                workflow,
                run_id,
                task_id,
                "failed",
                state,
                f"blok {name}: hasil fixture/simulasi ditolak di run live",
                mode=mode,
                dsn=dsn,
            )
        if result.get("success") is False:
            state["step_results"].append({"block": name, "success": False, "result": result})
            return _finalize(
                workflow,
                run_id,
                task_id,
                "failed",
                state,
                result.get("message") or result.get("reason") or name,
                mode=mode,
                dsn=dsn,
            )
        if mode == "run" and not (result.get("effect_id") or result.get("evidence_id")):
            state["step_results"].append({"block": name, "success": False, "result": result})
            return _finalize(
                workflow,
                run_id,
                task_id,
                "failed",
                state,
                f"blok {name}: sukses tanpa bukti efek/evidence ditolak",
                mode=mode,
                dsn=dsn,
            )
        if name in ("check_bill", "compare_prices", "watch_prices") and not result.get(
            "evidence_id"
        ):
            result = dict(result, verdict="Uncertain")
        _record_step_result(state, name, result)
    state["pending"] = None
    return _finalize(workflow, run_id, task_id, "completed", state, "", mode=mode, dsn=dsn)


def dry_run(workflow_id: str, *, user_id: str, context=None, dsn=None) -> dict:
    """Uji kering: mode baca saja, fixture, blok keluar disimulasi.
    Tidak membuat persetujuan nyata, tidak write, tidak menghitung
    jalan sukses."""
    return run_workflow(
        workflow_id, user_id=user_id, trigger_type="manual", context=context, mode="dry", dsn=dsn
    )


def run_workflow(
    workflow_id: str,
    *,
    user_id: str,
    trigger_type: str = "manual",
    context=None,
    mode: str = "run",
    answers: dict | None = None,
    idempotency_key: str | None = None,
    dsn=None,
) -> dict:
    """Jalankan satu alur.

    Live (``mode="run"``): executor harus bertipe live — fixture
    atau dict polos ditolak. Tanpa ``context``, executor live nyata
    dibangun per user+agen. Blok tanpa sumber resmi gagal di
    preflight sebelum efek samping pertama. ``idempotency_key``
    pemanggil: run completed/pending dengan kunci sama dikembalikan
    tanpa eksekusi ulang; run failed boleh dicoba lagi dan efek
    langkah yang sudah completed tidak diulang (buku efek).

    Dry (``mode="dry"``): hanya fixture; executor live ditolak agar
    uji kering tidak pernah write.
    """
    from puspa.workflow.executor import INTERNAL_BLOCKS, UNAVAILABLE_BLOCKS, build_live_executor

    if mode == "run":
        require_enabled(FLAG_WORKFLOW)
    workflow = get_workflow(workflow_id, user_id=user_id, dsn=dsn)
    if workflow is None:
        raise WorkflowError("alur tidak ditemukan")
    if mode == "run" and workflow["status"] != "active":
        raise WorkflowError(f"alur berstatus {workflow['status']!r} — aktifkan dulu")
    if mode == "dry":
        executor = context or executor_fixture()
        if getattr(executor, "mode", None) != "fixture":
            raise WorkflowError("uji kering hanya boleh memakai executor fixture")
    else:
        executor = context or build_live_executor(
            user_id=user_id, agent_id=workflow["agent_id"], dsn=dsn
        )
        if getattr(executor, "mode", None) != "live":
            raise WorkflowError(
                "executor fixture/dict ditolak di run live — pakai executor live nyata"
            )
        if idempotency_key:
            with _connect(dsn) as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM workflow_runs WHERE workflow_id = %s AND user_id = %s"
                    " AND caller_key = %s ORDER BY started_at DESC LIMIT 1",
                    (workflow_id, user_id, idempotency_key),
                )
                prior = cur.fetchone()
            if prior is not None and prior["status"] in (
                "completed",
                "pending_approval",
                "pending_answer",
                "running",
            ):
                prior_state = prior["state"] or {}
                approval_id = (prior_state.get("pending") or {}).get("approval_id")
                outcome = _run_outcome(
                    str(prior["id"]),
                    prior["status"],
                    prior_state,
                    prior.get("reason") or "",
                    approval_id,
                )
                outcome["deduplicated"] = True
                return outcome
    state = _new_state(workflow["step"], answers, idempotency_key)
    run_id, task_id = _insert_run(
        workflow=workflow, user_id=user_id, trigger_type=trigger_type, state=state, dsn=dsn
    )
    _record_ledger(
        task_id,
        workflow["agent_id"],
        "task_created",
        {"workflow_id": str(workflow_id), "triggers": trigger_type, "mode": mode},
        dsn,
    )
    _record_ledger(
        task_id,
        workflow["agent_id"],
        "trigger_fired",
        {"workflow_id": str(workflow_id), "triggers": trigger_type},
        dsn,
    )
    if mode == "run":
        # Preflight sebelum efek samping pertama: plafon biaya lalu
        # capability. Blok belum tersedia = gagal jujur tercatat,
        # bukan sukses sebagian.
        if _static_cost(workflow["step"]) > CEILING_COST_PER_RUN_RP:
            return _finalize(
                workflow,
                run_id,
                task_id,
                "failed",
                state,
                f"cost ceiling per run Rp{CEILING_COST_PER_RUN_RP:,}".replace(",", ".")
                + " exceeded",
                mode=mode,
                dsn=dsn,
            )
        capabilities = executor.capabilities()
        unavailable = sorted(
            {
                name
                for name in _collect_blocks(workflow["step"])
                if name not in INTERNAL_BLOCKS and name not in capabilities
            }
        )
        if unavailable:
            detail = "; ".join(
                f"{name} ({UNAVAILABLE_BLOCKS.get(name, 'belum tersedia')})" for name in unavailable
            )
            return _finalize(
                workflow,
                run_id,
                task_id,
                "failed",
                state,
                f"blok belum tersedia untuk run live: {detail}",
                mode=mode,
                dsn=dsn,
            )
    return _execute_state(
        workflow,
        run_id,
        task_id,
        state,
        executor=executor,
        mode=mode,
        user_id=user_id,
        dsn=dsn,
    )


def answer_run(run_id: str, *, user_id: str, answer: str, context=None, dsn=None) -> dict:
    """Jawab blok ask_user yang tertunda lalu lanjutkan sisa langkah.
    Jawaban satu kali pakai untuk run itu saja."""
    require_enabled(FLAG_WORKFLOW)
    run = _get_run(run_id, user_id=user_id, dsn=dsn)
    if run is None:
        raise WorkflowError("jalan alur tidak ditemukan")
    if run["status"] != "pending_answer":
        raise WorkflowError(f"jalan berstatus {run['status']!r} — tidak menunggu jawaban")
    workflow = get_workflow(str(run["workflow_id"]), user_id=user_id, dsn=dsn)
    if workflow is None:
        raise WorkflowError("alur tidak ditemukan")
    from puspa.workflow.executor import build_live_executor

    executor = context or build_live_executor(
        user_id=user_id, agent_id=workflow["agent_id"], dsn=dsn
    )
    if getattr(executor, "mode", None) != "live":
        raise WorkflowError("executor fixture/dict ditolak di run live")
    state = run["state"] or {}
    pending = state.get("pending") or {}
    if pending.get("kind") != "answer":
        raise WorkflowError("jalan tidak punya pertanyaan tertunda")
    state.setdefault("answers", {})[pending.get("title") or "ask_user"] = answer
    # Ganti penanda pending_answer dengan hasil nyata.
    state["step_results"] = [s for s in state["step_results"] if not s.get("pending_answer")]
    _record_step_result(state, "ask_user", {"success": True, "answer": answer})
    state["pending"] = None
    _update_run(run_id, status="running", state=state, dsn=dsn)
    return _execute_state(
        workflow,
        run_id,
        run["task_id"],
        state,
        executor=executor,
        mode="run",
        user_id=user_id,
        dsn=dsn,
    )


def execute_approved_action(approval_id: str, *, user_id: str, context=None, dsn=None) -> dict:
    """Eksekusi aksi keluar SETELAH user menyetujui, lalu LANJUTKAN
    sisa langkah workflow dari state persisten.

    - Isi aksi dari antrean (hash exact), bukan input baru.
    - Persetujuan dikonsumsi atomik sebelum eksekusi (at-most-once;
      replay ditolak).
    - Hasil ``success=False`` = run failed, bukan completed.
    - Langkah berikutnya bisa berhenti lagi di persetujuan/jawaban
      berikutnya; completed hanya setelah semua langkah selesai.
    """
    require_enabled(FLAG_WORKFLOW)
    if context is not None and getattr(context, "mode", None) != "live":
        raise WorkflowError("executor fixture/dict ditolak untuk aksi disetujui")
    from puspa.workflow.approvals import get_approval
    from puspa.workflow.executor import WorkflowExecutionContext, build_live_executor

    row = get_approval(approval_id, user_id=user_id, dsn=dsn)
    if row is None:
        raise WorkflowError("persetujuan tidak ditemukan")
    if row["status"] != "granted" or row.get("executed_at") is not None:
        raise WorkflowError(f"persetujuan berstatus {row['status']!r} — tidak dieksekusi")
    if row.get("expires_at") is not None:
        expires_at = row["expires_at"]
        if isinstance(expires_at, str):
            expires_at = datetime.fromisoformat(expires_at)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= datetime.now(UTC):
            raise WorkflowError("persetujuan kedaluwarsa — tidak dieksekusi")
    action = row["action"]
    if approvals.content_hash(action) != row.get("content_hash"):
        raise WorkflowError("isi persetujuan berubah — tidak dieksekusi")
    run = _get_run(str(row["run_id"]), user_id=user_id, dsn=dsn)
    if run is None:
        raise WorkflowError("jalan alur persetujuan tidak ditemukan")
    workflow = get_workflow(str(row["workflow_id"]), user_id=user_id, dsn=dsn)
    if workflow is None:
        raise WorkflowError("alur tidak ditemukan")
    executor = context or build_live_executor(
        user_id=user_id, agent_id=workflow["agent_id"], dsn=dsn
    )
    if getattr(executor, "mode", None) != "live":
        raise WorkflowError("executor fixture/dict ditolak untuk aksi disetujui")
    name = action.get("block")
    inputs = action.get("inputs", {}) or {}
    state = run["state"] or _new_state([], None, None)
    # Atomically consume the approval before invoking user code.
    with _connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE workflow_approvals SET executed_at = now()"
                " WHERE id = %s AND user_id = %s AND status = 'granted'"
                " AND executed_at IS NULL RETURNING id",
                (approval_id, user_id),
            )
            claimed = cur.fetchone()
        conn.commit()
    if claimed is None:
        raise WorkflowError("persetujuan sudah dipakai — tidak dieksekusi ulang")
    if name == "wait_for_approval":
        result = {
            "success": True,
            "approved": True,
            "effect_id": f"approval:{approval_id}",
            "source": "live",
        }
    else:
        run_key = state.get("caller_key") or f"run:{run['id']}"
        ctx = WorkflowExecutionContext(
            user_id=str(user_id),
            agent_id=workflow["agent_id"],
            workflow_id=str(workflow["id"]),
            run_id=str(run["id"]),
            approval_id=str(approval_id),
            deployment_mode=getattr(executor, "deployment_mode", "private"),
            dsn=dsn,
            idempotency_key=(f"workflow:{workflow['id']}:{run_key}:approval:{approval_id}:{name}"),
        )
        try:
            result = executor.execute(name, inputs, ctx)
        except Exception as exc:
            result = {
                "success": False,
                "reason": "blok_gagal",
                "message": f"aksi disetujui gagal: {type(exc).__name__}: {exc}",
                "source": "live",
            }
    # Ganti penanda pending_approval langkah ini dengan hasil nyata.
    state["step_results"] = [
        s
        for s in state.get("step_results", [])
        if not (s.get("pending_approval") and s.get("block") == name)
    ]
    if not isinstance(result, dict) or result.get("success") is not True:
        reason = (
            (result or {}).get("message") or (result or {}).get("reason") or "aksi disetujui gagal"
        )
        state["step_results"].append({"block": name, "success": False, "result": result})
        state["pending"] = None
        outcome = _finalize(
            workflow,
            str(run["id"]),
            run["task_id"],
            "failed",
            state,
            reason,
            mode="run",
            dsn=dsn,
        )
        outcome["result"] = result
        return outcome
    if result.get("source") in ("fixture", "simulated") or not (
        result.get("effect_id") or result.get("evidence_id")
    ):
        state["step_results"].append({"block": name, "success": False, "result": result})
        state["pending"] = None
        outcome = _finalize(
            workflow,
            str(run["id"]),
            run["task_id"],
            "failed",
            state,
            f"blok {name}: sukses tanpa bukti efek nyata ditolak",
            mode="run",
            dsn=dsn,
        )
        outcome["result"] = result
        return outcome
    _record_step_result(state, name, result)
    state["pending"] = None
    _update_run(str(run["id"]), status="running", state=state, dsn=dsn)
    outcome = _execute_state(
        workflow,
        str(run["id"]),
        run["task_id"],
        state,
        executor=executor,
        mode="run",
        user_id=user_id,
        dsn=dsn,
    )
    outcome["result"] = result
    return outcome


def recover_stale_runs(
    *, dsn=None, now: datetime | None = None, older_than_minutes: int = 30
) -> int:
    """Restart recovery: run 'running' yang ditinggal proses mati
    ditandai failed (hasil tidak pasti), tidak di-replay otomatis.
    Kembalikan jumlah run yang dipulihkan."""
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(minutes=older_than_minutes)
    with _connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE workflow_runs SET status = 'failed',"
                " reason = 'proses berhenti di tengah jalan; hasil tidak pasti,"
                " tidak diulang otomatis', completed_at = now()"
                " WHERE status = 'running' AND started_at <= %s RETURNING id",
                (cutoff,),
            )
            rows = cur.fetchall()
        conn.commit()
    return len(rows)


# ---------------------------------------------------------------- tick penjadwal


def tick_workflow(
    *,
    dsn=None,
    now: datetime | None = None,
    missed: bool = False,
    context=None,
    context_factory=None,
) -> list[dict]:
    """Satu putaran penjadwal untuk alur terjadwal.

    Executor dibangun PER user+agen workflow (``context_factory``
    bila diberikan, selain itu executor live nyata default) — bukan
    satu context global. ``context`` lama hanya diterima bila
    bertipe live; fixture ditolak. Idempotensi occurrence lewat
    kunci pemicu scheduler; jadwal berikutnya dari definisi pemicu
    alur sendiri.
    """
    require_enabled(FLAG_WORKFLOW)
    if context is not None and getattr(context, "mode", None) != "live":
        raise WorkflowError("executor fixture/dict ditolak di tick scheduler live")
    from puspa.scheduler.scheduler import list_due_triggers, run_missed, run_trigger
    from puspa.workflow.executor import build_live_executor
    from puspa.workflow.triggers import next_trigger_at as compute_next_trigger

    now = now or datetime.now(UTC)
    recover_stale_runs(dsn=dsn, now=now)
    trigger_due: list[tuple[str, dict | None]]
    if missed:
        missed_due = run_missed(dsn=dsn, now=now)
        trigger_due = [(j["trigger_id"], j) for j in missed_due]
    else:
        due = list_due_triggers(dsn=dsn, now=now)
        trigger_due = [(p.id, None) for p in due]

    result: list[dict] = []
    for trigger_id, existing_result in trigger_due:
        trigger_run_result = existing_result
        with _connect(dsn) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT user_id, workflow, schedule, next_trigger_at FROM triggers WHERE id = %s",
                (trigger_id,),
            )
            rows = cur.fetchone()
        if rows is None or not (rows["schedule"] or "").startswith("alur:"):
            continue
        user_id = str(rows["user_id"])
        workflow_id = rows["workflow"]
        workflow = get_workflow(workflow_id, user_id=user_id, dsn=dsn)
        if workflow is None or workflow["status"] != "active":
            continue
        next_time = rows["next_trigger_at"]
        if isinstance(next_time, str):
            next_time = datetime.fromisoformat(next_time)
        if next_time is not None and next_time.tzinfo is None:
            next_time = next_time.replace(tzinfo=UTC)
        is_missed = missed or (next_time is not None and next_time <= now - timedelta(hours=1))
        if trigger_run_result is None:
            from puspa.scheduler.scheduler import Trigger as Phase2Trigger

            trigger_obj = Phase2Trigger(
                id=trigger_id,
                user_id=user_id,
                event_type="schedule",
                schedule=rows["schedule"],
                workflow=workflow_id,
                next_trigger_at=next_time,
            )
            trigger_run_result = run_trigger(trigger_obj, dsn=dsn, now=now, missed=is_missed)
            if trigger_run_result is None:
                continue  # sudah pernah jalan (idempotensi)
        try:
            new_next_time = compute_next_trigger(workflow["trigger"], now)
        except (KeyError, TypeError, ValueError):
            new_next_time = None
        if new_next_time is not None:
            with _connect(dsn) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE triggers SET next_trigger_at = %s WHERE id = %s",
                        (new_next_time, trigger_id),
                    )
                conn.commit()
        if context_factory is not None:
            executor = context_factory(
                user_id=user_id, agent_id=workflow["agent_id"], workflow_id=str(workflow_id)
            )
        elif context is not None:
            executor = context
        else:
            executor = build_live_executor(user_id=user_id, agent_id=workflow["agent_id"], dsn=dsn)
        try:
            run = run_workflow(
                workflow_id,
                user_id=user_id,
                trigger_type="schedule",
                context=executor,
                idempotency_key=f"trigger:{trigger_id}:{next_time.isoformat() if next_time else ''}",
                dsn=dsn,
            )
        except WorkflowError as exc:
            run = {"success": False, "status": "failed", "reason": str(exc)}
        _record_ledger(
            trigger_run_result["task_id"],
            workflow["agent_id"],
            "trigger_missed" if is_missed else "trigger_fired",
            {"workflow_id": str(workflow_id), "trigger_id": trigger_id, "missed": is_missed},
            dsn,
        )
        result.append(
            {
                "trigger_id": trigger_id,
                "workflow_id": str(workflow_id),
                "missed": is_missed,
                "run": run,
            }
        )
    return result
