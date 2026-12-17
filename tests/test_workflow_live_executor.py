"""E2E executor workflow live nyata: plan-act-observe-verify,
approval resume sisa langkah, replay/hash, idempotency/retry,
tick scheduler, restart persistence. Layanan Google diganti di
batas konektor (transport), logika executor+runner+DB nyata."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from puspa.db import connect as _db_connect
from puspa.workflow import approvals
from puspa.workflow.executor import build_live_executor
from puspa.workflow.runner import (
    WorkflowError,
    activate_workflow,
    answer_run,
    create_workflow,
    dry_run,
    execute_approved_action,
    executor_fixture,
    recover_stale_runs,
    run_workflow,
    tick_workflow,
)


class FakeGoogle:
    def __init__(self):
        self.drafts = []
        self.events = []
        self.fail_draft_once = False
        self.fail_event = False

    def gmail_search(self, query, max_results=10):
        return [{"id": "m1", "threadId": "t1"}]

    def gmail_read(self, message_id):
        return {
            "payload": {
                "headers": [
                    {"name": "From", "value": "a@contoh.id"},
                    {"name": "Subject", "value": "Halo"},
                ],
                "body": {"data": "isi email"},
            }
        }

    def gmail_create_draft(self, *, recipient, subject, content):
        if self.fail_draft_once:
            self.fail_draft_once = False
            from puspa.connectors.google import ConnectorError

            raise ConnectorError("Gmail API gagal: 503")
        self.drafts.append((recipient, subject, content))
        return {"id": f"draft-{len(self.drafts)}"}

    def calendar_create_event(self, *, summary, start, completed_at, attendees, approved=False):
        assert approved is True
        if self.fail_event:
            from puspa.connectors.google import ConnectorError

            raise ConnectorError("Google API gagal: 403")
        self.events.append((summary, start, completed_at, attendees))
        return {"id": "event-1", "htmlLink": "https://calendar.example/event-1"}


def _active(make_user, test_dsn, permission_user_penuh, steps, name="Alur live", trigger=None):
    u = make_user()
    user_id, agent_id = u["user_id"], u["agent_id"]
    workflow = create_workflow(
        user_id=user_id,
        agent_id=agent_id,
        name=name,
        trigger=trigger or {"type": "manual"},
        step=steps,
        dsn=test_dsn,
    )
    answers = {
        step.get("title") or "ask_user": "ya" for step in steps if step.get("block") == "ask_user"
    }
    dry = run_workflow(workflow["id"], user_id=user_id, mode="dry", answers=answers, dsn=test_dsn)
    assert dry["success"] is True, dry["reason"]
    activate_workflow(
        workflow["id"],
        user_id=user_id,
        permission_user=permission_user_penuh,
        dry_run_result=dry,
        dsn=test_dsn,
    )
    return user_id, agent_id, workflow


def _count(test_dsn, sql, params=()):
    with _db_connect(test_dsn) as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()[0]


def test_plan_act_observe_verify_and_idempotent_rerun(make_user, test_dsn, permission_user_penuh):
    google = FakeGoogle()
    steps = [
        {"block": "search_email", "inputs": {"keywords": "tagihan"}},
        {
            "block": "condition",
            "inputs": {"expression": "search_email.success == True"},
            "then": [
                {
                    "block": "create_draft",
                    "inputs": {
                        "recipient": "a@contoh.id",
                        "subject": "Re: tagihan",
                        "content": "Terima kasih.",
                    },
                }
            ],
            "else": [],
        },
        {
            "block": "save_memory",
            "inputs": {"fact": "Email tagihan sudah dibalas via draf.", "source": "user_stated"},
        },
        {"block": "send_notification", "inputs": {"message": "Draf siap."}},
    ]
    user_id, agent_id, workflow = _active(make_user, test_dsn, permission_user_penuh, steps)
    executor = build_live_executor(
        user_id=user_id, agent_id=agent_id, dsn=test_dsn, services={"google": google}
    )
    result = run_workflow(
        workflow["id"],
        user_id=user_id,
        context=executor,
        idempotency_key="kunci-1",
        dsn=test_dsn,
    )
    assert result["status"] == "completed", result
    # Verify: efek nyata + trace per langkah.
    assert len(google.drafts) == 1
    assert (
        _count(
            test_dsn, "SELECT COUNT(*) FROM workflow_notifications WHERE user_id = %s", (user_id,)
        )
        == 1
    )
    assert _count(test_dsn, "SELECT COUNT(*) FROM workflow_effects WHERE status = 'completed'") >= 3
    for step in result["step_results"]:
        if step["block"] == "condition":
            continue
        assert step["result"].get("effect_id") or step["result"].get("evidence_id"), step
        assert step["result"]["source"] == "live"
    # Idempotency: kunci sama -> hasil sama, efek tidak diulang.
    again = run_workflow(
        workflow["id"],
        user_id=user_id,
        context=executor,
        idempotency_key="kunci-1",
        dsn=test_dsn,
    )
    assert again["deduplicated"] is True
    assert again["run_id"] == result["run_id"]
    assert len(google.drafts) == 1
    assert (
        _count(
            test_dsn, "SELECT COUNT(*) FROM workflow_notifications WHERE user_id = %s", (user_id,)
        )
        == 1
    )


def test_fixture_and_dict_rejected_live_approved_tick(make_user, test_dsn, permission_user_penuh):
    steps = [{"block": "send_notification", "inputs": {"message": "hai"}}]
    user_id, _agent_id, workflow = _active(make_user, test_dsn, permission_user_penuh, steps)
    with pytest.raises(WorkflowError, match="fixture"):
        run_workflow(workflow["id"], user_id=user_id, context=executor_fixture(), dsn=test_dsn)
    with pytest.raises(WorkflowError, match="fixture"):
        run_workflow(
            workflow["id"],
            user_id=user_id,
            context={"send_notification": lambda message: {"success": True}},
            dsn=test_dsn,
        )
    with pytest.raises(WorkflowError, match="fixture"):
        tick_workflow(context=executor_fixture(), dsn=test_dsn)
    with pytest.raises(WorkflowError, match="fixture"):
        execute_approved_action(
            "00000000-0000-0000-0000-000000000000",
            user_id=user_id,
            context=executor_fixture(),
            dsn=test_dsn,
        )
    # Dry-run tetap fixture dan tidak menulis notifikasi nyata.
    dry = dry_run(workflow["id"], user_id=user_id, dsn=test_dsn)
    assert dry["success"] is True
    assert _count(test_dsn, "SELECT COUNT(*) FROM workflow_notifications") == 0


def test_approval_resume_remaining_steps_and_second_outbound(
    make_user, test_dsn, permission_user_penuh
):
    steps = [
        {"block": "send_notification", "inputs": {"message": "sebelum"}},
        {
            "block": "prepare_payment",
            "inputs": {"provider": "PLN", "amount": 132500, "purpose": "PLN"},
        },
        {"block": "send_notification", "inputs": {"message": "sesudah bayar"}},
        {
            "block": "create_event",
            "inputs": {"title": "Bayar PLN", "created_at": "2026-12-20", "attendees": []},
        },
        {"block": "send_notification", "inputs": {"message": "selesai semua"}},
    ]
    user_id, agent_id, workflow = _active(make_user, test_dsn, permission_user_penuh, steps)
    google = FakeGoogle()
    executor = build_live_executor(
        user_id=user_id, agent_id=agent_id, dsn=test_dsn, services={"google": google}
    )
    result = run_workflow(workflow["id"], user_id=user_id, context=executor, dsn=test_dsn)
    assert result["status"] == "pending_approval"
    assert _count(test_dsn, "SELECT COUNT(*) FROM workflow_notifications") == 1
    approvals.decide(
        approval_id=result["approval_id"], user_id=user_id, approved=True, dsn=test_dsn
    )
    # Restart: executor instance baru, state dari DB.
    executor2 = build_live_executor(
        user_id=user_id, agent_id=agent_id, dsn=test_dsn, services={"google": google}
    )
    resumed = execute_approved_action(
        result["approval_id"], user_id=user_id, context=executor2, dsn=test_dsn
    )
    # Sisa langkah jalan: notifikasi kedua terkirim, berhenti di
    # outbound kedua (event) — BUKAN completed palsu.
    assert resumed["status"] == "pending_approval", resumed
    assert resumed["result"]["status"] == "draft_created"
    assert _count(test_dsn, "SELECT COUNT(*) FROM workflow_notifications") == 2
    assert (
        _count(
            test_dsn,
            "SELECT COUNT(*) FROM workflow_payment_drafts WHERE status = 'draft_created'",
        )
        == 1
    )
    approvals.decide(
        approval_id=resumed["approval_id"], user_id=user_id, approved=True, dsn=test_dsn
    )
    done = execute_approved_action(
        resumed["approval_id"], user_id=user_id, context=executor2, dsn=test_dsn
    )
    assert done["status"] == "completed", done
    assert len(google.events) == 1 and google.events[0][0] == "Bayar PLN"
    assert _count(test_dsn, "SELECT COUNT(*) FROM workflow_notifications") == 3
    # Replay approval yang sudah dikonsumsi ditolak.
    with pytest.raises(WorkflowError, match="tidak dieksekusi"):
        execute_approved_action(
            resumed["approval_id"], user_id=user_id, context=executor2, dsn=test_dsn
        )


def test_approved_failure_is_failed_not_completed_and_hash_tamper_rejected(
    make_user, test_dsn, permission_user_penuh
):
    steps = [
        {
            "block": "create_event",
            "inputs": {
                "title": "Rapat",
                "created_at": "2026-12-20T09:00:00+07:00",
                "attendees": [],
            },
        },
        {"block": "send_notification", "inputs": {"message": "tidak boleh terkirim"}},
    ]
    user_id, agent_id, workflow = _active(make_user, test_dsn, permission_user_penuh, steps)
    google = FakeGoogle()
    google.fail_event = True
    executor = build_live_executor(
        user_id=user_id, agent_id=agent_id, dsn=test_dsn, services={"google": google}
    )
    result = run_workflow(workflow["id"], user_id=user_id, context=executor, dsn=test_dsn)
    approvals.decide(
        approval_id=result["approval_id"], user_id=user_id, approved=True, dsn=test_dsn
    )
    outcome = execute_approved_action(
        result["approval_id"], user_id=user_id, context=executor, dsn=test_dsn
    )
    assert outcome["success"] is False
    assert outcome["status"] == "failed"
    assert _count(test_dsn, "SELECT COUNT(*) FROM workflow_notifications") == 0
    assert (
        _count(test_dsn, "SELECT COUNT(*) FROM workflow_runs WHERE status = 'completed'") == 1
    )  # hanya dry-run

    # Hash tamper: isi aksi diubah di DB setelah disetujui.
    result2 = run_workflow(workflow["id"], user_id=user_id, context=executor, dsn=test_dsn)
    approvals.decide(
        approval_id=result2["approval_id"], user_id=user_id, approved=True, dsn=test_dsn
    )
    with _db_connect(test_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE workflow_approvals SET action = %s WHERE id = %s",
                (
                    json.dumps(
                        {
                            "block": "create_event",
                            "inputs": {
                                "title": "Lain",
                                "created_at": "2026-12-21",
                                "attendees": [],
                            },
                        }
                    ),
                    result2["approval_id"],
                ),
            )
        conn.commit()
    with pytest.raises(WorkflowError, match="berubah"):
        execute_approved_action(
            result2["approval_id"], user_id=user_id, context=executor, dsn=test_dsn
        )


def test_ask_user_resume_and_retry_after_failure(make_user, test_dsn, permission_user_penuh):
    google = FakeGoogle()
    google.fail_draft_once = True
    steps = [
        {"block": "ask_user", "inputs": {"question": "Lanjut?"}, "title": "Tanya"},
        {
            "block": "create_draft",
            "inputs": {"recipient": "a@contoh.id", "subject": "S", "content": "isi"},
        },
        {"block": "send_notification", "inputs": {"message": "beres"}},
    ]
    user_id, agent_id, workflow = _active(make_user, test_dsn, permission_user_penuh, steps)
    executor = build_live_executor(
        user_id=user_id, agent_id=agent_id, dsn=test_dsn, services={"google": google}
    )
    result = run_workflow(
        workflow["id"],
        user_id=user_id,
        context=executor,
        idempotency_key="retry-1",
        dsn=test_dsn,
    )
    assert result["status"] == "pending_answer"
    answered = answer_run(
        result["run_id"], user_id=user_id, answer="ya", context=executor, dsn=test_dsn
    )
    # Draf gagal sekali -> run failed jujur, notifikasi belum terkirim.
    assert answered["status"] == "failed", answered
    assert len(google.drafts) == 0
    with pytest.raises(WorkflowError):
        answer_run(result["run_id"], user_id=user_id, answer="ya", context=executor, dsn=test_dsn)
    # Retry kunci sama: langkah ask_user dijawab lagi, efek draf
    # akhirnya sekali, notifikasi sekali.
    retry = run_workflow(
        workflow["id"],
        user_id=user_id,
        context=executor,
        answers={"Tanya": "ya"},
        idempotency_key="retry-1",
        dsn=test_dsn,
    )
    assert retry["status"] == "completed", retry
    assert len(google.drafts) == 1
    assert _count(test_dsn, "SELECT COUNT(*) FROM workflow_notifications") == 1


def test_scheduled_tick_via_scheduler_and_idempotent(make_user, test_dsn, permission_user_penuh):
    from puspa.scheduler.scheduler import tick
    from puspa.workflow.triggers import save_to_scheduler

    steps = [{"block": "send_notification", "inputs": {"message": "jadwal jalan"}}]
    user_id, _agent_id, workflow = _active(
        make_user,
        test_dsn,
        permission_user_penuh,
        steps,
        trigger={"type": "schedule", "mode": "date", "date": 25, "start_time": "07:00"},
    )
    save_to_scheduler(
        user_id=user_id,
        workflow_id=str(workflow["id"]),
        trigger={"type": "schedule", "mode": "date", "date": 25, "start_time": "07:00"},
        now=datetime(2026, 11, 17, 12, 0, tzinfo=UTC),
        dsn=test_dsn,
    )
    now = datetime(2026, 11, 25, 7, 5, tzinfo=UTC)
    outcomes = tick(dsn=test_dsn, now=now)
    workflow_outcomes = [o for o in outcomes if o.get("workflow_id") == str(workflow["id"])]
    assert len(workflow_outcomes) == 1, outcomes
    assert workflow_outcomes[0]["run"]["status"] == "completed"
    assert _count(test_dsn, "SELECT COUNT(*) FROM workflow_notifications") == 1
    # Tick kedua di waktu sama: tidak jalan lagi.
    outcomes2 = tick(dsn=test_dsn, now=now)
    assert [o for o in outcomes2 if o.get("workflow_id") == str(workflow["id"])] == []
    assert _count(test_dsn, "SELECT COUNT(*) FROM workflow_notifications") == 1


def test_unavailable_blocks_honest_and_restart_recovery(make_user, test_dsn, permission_user_penuh):
    steps = [
        {"block": "check_bill", "inputs": {"provider": "PLN", "customer_number": "123"}},
        {"block": "send_notification", "inputs": {"message": "tidak terkirim"}},
    ]
    user_id, _agent_id, workflow = _active(make_user, test_dsn, permission_user_penuh, steps)
    result = run_workflow(workflow["id"], user_id=user_id, dsn=test_dsn)
    assert result["status"] == "failed"
    assert "belum tersedia" in result["reason"]
    assert _count(test_dsn, "SELECT COUNT(*) FROM workflow_notifications") == 0

    # Restart recovery: run running basi -> failed, tidak di-replay.
    with _db_connect(test_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE workflow_runs SET status = 'running', started_at = %s WHERE id = %s",
                (datetime.now(UTC) - timedelta(hours=2), result["run_id"]),
            )
        conn.commit()
    assert recover_stale_runs(dsn=test_dsn) == 1
    assert (
        _count(
            test_dsn,
            "SELECT COUNT(*) FROM workflow_runs WHERE id = %s AND status = 'failed'",
            (result["run_id"],),
        )
        == 1
    )


def test_module_table_and_memory_effects_real(make_user, test_dsn, permission_user_penuh):
    from puspa.modules.manifest import create_module
    from puspa.modules.tables import list_tables, read_table

    u = make_user()
    user_id, agent_id = u["user_id"], u["agent_id"]
    manifest = {
        "name": "Catatan",
        "views": [{"type": "table", "title": "T", "table": "t", "columns": ["a"]}],
        "table": [{"name": "t", "columns": [{"name": "a", "type": "text"}]}],
    }
    module = create_module(user_id=user_id, manifest=dict(manifest), dsn=test_dsn)
    steps = [
        {
            "block": "save_to_module_table",
            "inputs": {"modules": "Catatan", "table": "t", "rows": [{"a": "satu"}, {"a": "dua"}]},
        },
        {
            "block": "save_memory",
            "inputs": {"fact": "Catatan modul terisi dua baris.", "source": "inferred"},
        },
    ]
    workflow = create_workflow(
        user_id=user_id,
        agent_id=agent_id,
        name="Isi tabel",
        trigger={"type": "manual"},
        step=steps,
        dsn=test_dsn,
    )
    dry = dry_run(workflow["id"], user_id=user_id, dsn=test_dsn)
    activate_workflow(
        workflow["id"],
        user_id=user_id,
        permission_user=permission_user_penuh,
        dry_run_result=dry,
        dsn=test_dsn,
    )
    result = run_workflow(workflow["id"], user_id=user_id, dsn=test_dsn)
    assert result["status"] == "completed", result
    table = list_tables(module["id"], user_id=user_id, dsn=test_dsn)[0]
    assert read_table(table["id"], user_id=user_id, dsn=test_dsn) == [{"a": "satu"}, {"a": "dua"}]
    memory_step = next(s for s in result["step_results"] if s["block"] == "save_memory")
    assert memory_step["result"]["status"] == "proposed"  # inferred, bukan active


def test_calendar_payload_summary_contract():
    import httpx

    from puspa.connectors.google import GoogleConnector

    captured = {}

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "ev1"})

    connector = GoogleConnector(
        "u1",
        "a1",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        token_loader=lambda: "token-uji",
    )
    connector.calendar_create_event(
        summary="Rapat",
        start="2026-12-20T09:00:00+07:00",
        completed_at="2026-12-20T10:00:00+07:00",
        attendees=["a@contoh.id"],
        approved=True,
    )
    assert captured["body"]["summary"] == "Rapat"
    assert "summaries" not in captured["body"]


def test_showcase_executor_has_no_live_capabilities():
    executor = build_live_executor(user_id="u", agent_id="a", deployment_mode="showcase")
    assert executor.capabilities() == frozenset()
