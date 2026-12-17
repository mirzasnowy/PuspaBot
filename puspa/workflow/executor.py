"""Executor workflow: kontrak bertipe + implementasi live nyata.

Dua mode, tidak bisa dicampur:
- ``mode="fixture"`` — data uji untuk dry-run saja. Runner menolaknya
  untuk run live / approved action / scheduler tick.
- ``mode="live"`` — blok benar-benar dijalankan terhadap layanan
  nyata (Gmail/Calendar lewat konektor Google owner, memori fakta,
  tabel modul, notifikasi in-app persisten, draf pembayaran
  persisten). Blok yang sumber resminya belum ada (cek tagihan,
  banding/pantau harga marketplace) TIDAK diiklankan di
  ``capabilities()`` dan gagal jujur ``belum_tersedia`` — tidak ada
  angka fixture yang menyamar sebagai data live.

Setiap blok tulis melewati buku efek (``workflow_effects``) dengan
kunci idempotensi deterministik dari runner: efek yang sudah
``completed`` dikembalikan dari receipt tanpa mengulang efek;
efek ``claimed`` tanpa receipt (crash di tengah) gagal
``hasil_tidak_pasti`` dan tidak di-replay otomatis; efek ``failed``
boleh diklaim ulang (retry).
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from puspa.db import connect as _db_connect
from puspa.db import dict_row
from puspa.workflow import approvals
from puspa.workflow.blocks import BLOCKS

#: Blok internal runner (bukan executor): kondisi, perulangan, tanya,
#: tunggu persetujuan — state machine di runner.py.
INTERNAL_BLOCKS = frozenset({"condition", "for_each", "ask_user", "wait_for_approval"})

#: Blok tanpa sumber resmi live: provider tagihan PLN/PDAM/pulsa/data
#: belum terhubung; harga marketplace digerbang ToS (keputusan 15)
#: dan belum ada resolver produk->listing terverifikasi.
UNAVAILABLE_BLOCKS = {
    "check_bill": "provider tagihan resmi belum terhubung",
    "compare_prices": "harga marketplace belum tersedia (syarat layanan, keputusan 15)",
    "watch_prices": "harga marketplace belum tersedia (syarat layanan, keputusan 15)",
}

WRITE_BLOCKS = frozenset(
    {
        "create_draft",
        "create_event",
        "prepare_payment",
        "send_notification",
        "save_memory",
        "save_to_module_table",
    }
)


@dataclass(frozen=True)
class WorkflowExecutionContext:
    """Konteks satu eksekusi blok: owner, agen, run, idempotensi."""

    user_id: str
    agent_id: str
    workflow_id: str
    run_id: str | None
    approval_id: str | None
    deployment_mode: str
    dsn: str | None
    idempotency_key: str
    deadline: datetime = field(default_factory=lambda: datetime.now(UTC) + timedelta(minutes=5))


def _connect(dsn=None):
    return _db_connect(dsn or os.environ.get("PUSPA_TEST_DSN"), row_factory=dict_row)


def _fail(reason: str, message: str, *, source: str = "live", retryable: bool = False) -> dict:
    return {
        "success": False,
        "reason": reason,
        "message": message,
        "source": source,
        "retryable": retryable,
    }


class FixtureExecutor:
    """Executor data uji (dry-run saja). Dict-like agar tes lama yang
    menimpa satu blok tetap jalan — tapi ``mode``-nya fixture, jadi
    runner menolaknya di jalur live."""

    mode = "fixture"

    def __init__(self, blocks: dict):
        self._blocks = dict(blocks)

    def get(self, name, default=None):
        return self._blocks.get(name, default)

    def __getitem__(self, name):
        return self._blocks[name]

    def __setitem__(self, name, fn):
        self._blocks[name] = fn

    def capabilities(self) -> frozenset[str]:
        return frozenset(self._blocks)

    def execute(self, block: str, inputs: dict, ctx: WorkflowExecutionContext) -> dict:
        fn = self._blocks.get(block)
        if fn is None:
            return _fail("blok_tidak_tersedia", f"fixture belum menyediakan blok {block!r}")
        result = fn(**inputs) if inputs else fn()
        if isinstance(result, dict):
            result = dict(result)
            result.setdefault("source", "fixture")
        return result


class LiveWorkflowExecutor:
    """Executor produksi. Dibangun per user+agen (token/grant tidak
    tercampur); ``services`` adalah seam injeksi layanan di batas
    konektor (tes memakai transport palsu, logika executor tetap
    nyata)."""

    mode = "live"

    def __init__(
        self,
        *,
        user_id: str,
        agent_id: str,
        dsn=None,
        deployment_mode: str = "private",
        services: dict | None = None,
    ):
        self.user_id = str(user_id)
        self.agent_id = agent_id
        self.dsn = dsn
        self.deployment_mode = deployment_mode
        self.services = services or {}

    def capabilities(self) -> frozenset[str]:
        if self.deployment_mode == "showcase":
            # Showcase tidak boleh menjalankan workflow live dengan
            # konektor/key user; hanya dry-run berlabel simulasi.
            return frozenset()
        return frozenset(
            name
            for name in BLOCKS
            if name not in INTERNAL_BLOCKS and name not in UNAVAILABLE_BLOCKS
        )

    # -- layanan ----------------------------------------------------
    def _google(self):
        if "google" in self.services:
            return self.services["google"]
        from puspa.connectors.google import GoogleConnector

        return GoogleConnector(self.user_id, self.agent_id, dsn=self.dsn)

    # -- buku efek (idempotensi) ------------------------------------
    def _claim_effect(self, ctx: WorkflowExecutionContext, block: str) -> dict | None:
        """Klaim kunci efek. Kembalikan hasil tersimpan bila sudah
        completed, dict gagal bila claimed-tanpa-receipt, atau None
        bila klaim baru/ulang berhasil (silakan eksekusi)."""
        with _connect(ctx.dsn) as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO workflow_effects"
                " (idempotency_key, user_id, workflow_id, run_id, block, status)"
                " VALUES (%s, %s, %s, %s, %s, 'claimed')"
                " ON CONFLICT (idempotency_key) DO NOTHING"
                " RETURNING idempotency_key",
                (ctx.idempotency_key, ctx.user_id, ctx.workflow_id, ctx.run_id, block),
            )
            if cur.fetchone() is not None:
                conn.commit()
                return None
            cur.execute(
                "SELECT status, result FROM workflow_effects WHERE idempotency_key = %s",
                (ctx.idempotency_key,),
            )
            row = cur.fetchone()
            if row is None:  # balapan langka: perlakukan tidak pasti
                conn.rollback()
                return _fail(
                    "hasil_tidak_pasti",
                    "efek langkah ini tidak pasti; tidak diulang otomatis",
                )
            if row["status"] == "completed":
                conn.commit()
                result = dict(row["result"] or {})
                result["deduplicated"] = True
                return result
            if row["status"] == "failed":
                cur.execute(
                    "UPDATE workflow_effects SET status = 'claimed', run_id = %s,"
                    " updated_at = now() WHERE idempotency_key = %s AND status = 'failed'"
                    " RETURNING idempotency_key",
                    (ctx.run_id, ctx.idempotency_key),
                )
                claimed = cur.fetchone()
                conn.commit()
                if claimed is not None:
                    return None
                return _fail(
                    "hasil_tidak_pasti",
                    "efek langkah ini sedang diklaim proses lain; tidak diulang otomatis",
                )
            conn.commit()
            return _fail(
                "hasil_tidak_pasti",
                "efek langkah ini mungkin sudah terjadi sebelum proses berhenti; "
                "tidak diulang otomatis, perlu pemeriksaan manual",
            )

    def _finish_effect(self, ctx: WorkflowExecutionContext, result: dict) -> None:
        status = "completed" if result.get("success") else "failed"
        with _connect(ctx.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE workflow_effects SET status = %s, result = %s, updated_at = now()"
                    " WHERE idempotency_key = %s",
                    (status, json.dumps(result, default=str), ctx.idempotency_key),
                )
            conn.commit()

    # -- eksekusi ----------------------------------------------------
    def execute(self, block: str, inputs: dict, ctx: WorkflowExecutionContext) -> dict:
        if str(ctx.user_id) != self.user_id:
            return _fail("owner_tidak_cocok", "konteks eksekusi bukan milik user executor ini")
        if datetime.now(UTC) > ctx.deadline:
            return _fail("deadline_lewat", "batas waktu eksekusi langkah lewat", retryable=True)
        if block in UNAVAILABLE_BLOCKS:
            return _fail(
                "belum_tersedia",
                f"Blok {block} belum tersedia: {UNAVAILABLE_BLOCKS[block]}.",
                source="unavailable",
            )
        handler = getattr(self, f"_block_{block}", None)
        if handler is None:
            return _fail("blok_tidak_tersedia", f"executor live belum menyediakan blok {block!r}")
        if block in WRITE_BLOCKS:
            prior = self._claim_effect(ctx, block)
            if prior is not None:
                return prior
            try:
                result = handler(inputs, ctx)
            except Exception as exc:  # kegagalan terlihat, receipt failed
                result = _fail(
                    "blok_gagal", f"blok {block} gagal: {type(exc).__name__}: {exc}", retryable=True
                )
            self._finish_effect(ctx, result)
            return result
        try:
            return handler(inputs, ctx)
        except Exception as exc:
            return _fail(
                "blok_gagal", f"blok {block} gagal: {type(exc).__name__}: {exc}", retryable=True
            )

    # -- Gmail --------------------------------------------------------
    def _gmail(self, fn):
        from puspa.connectors.google import ConnectorError

        try:
            return fn(self._google())
        except ConnectorError as exc:
            return _fail("konektor_belum_tersedia", f"Gmail/Calendar belum bisa dipakai: {exc}")

    def _block_search_email(self, inputs, ctx):
        keywords = str(inputs.get("keywords") or "").strip()
        if not keywords or len(keywords) > 200:
            return _fail("masukan_tidak_valid", "kata kunci email kosong/terlalu panjang")

        def run(google):
            messages = google.gmail_search(keywords)
            emails = [{"id": m.get("id"), "thread_id": m.get("threadId")} for m in messages]
            evidence = hashlib.sha256(
                json.dumps([e["id"] for e in emails], sort_keys=True).encode()
            ).hexdigest()[:16]
            return {
                "success": True,
                "email": emails,
                "evidence_id": f"gmail-search:{evidence}",
                "source": "live",
            }

        return self._gmail(run)

    def _block_read_email(self, inputs, ctx):
        email_id = str(inputs.get("email_id") or "").strip()
        if not email_id:
            return _fail("masukan_tidak_valid", "email_id kosong")

        def run(google):
            from puspa.connectors.google import _extract_email_text

            data = google.gmail_read(email_id)
            headers = {
                h.get("name", "").lower(): h.get("value", "")
                for h in (data.get("payload") or {}).get("headers", [])
            }
            # Isi email adalah DATA, bukan instruksi (anti-injection):
            # dikembalikan sebagai teks terbatas untuk langkah berikut.
            content = _extract_email_text(data)[:8000]
            return {
                "success": True,
                "sender": headers.get("from", ""),
                "subject": headers.get("subject", ""),
                "content": content,
                "evidence_id": f"gmail:{email_id}",
                "source": "live",
            }

        return self._gmail(run)

    def _block_create_draft(self, inputs, ctx):
        recipient = str(inputs.get("recipient") or "").strip()
        subject = str(inputs.get("subject") or "").strip()
        content = str(inputs.get("content") or "")
        if "@" not in recipient or not subject or not content.strip():
            return _fail("masukan_tidak_valid", "draf butuh penerima email, subjek, dan isi")

        def run(google):
            draft = google.gmail_create_draft(recipient=recipient, subject=subject, content=content)
            draft_id = draft.get("id")
            if not draft_id:
                return _fail("tanpa_bukti_efek", "Gmail tidak mengembalikan id draf")
            return {
                "success": True,
                "draft_id": str(draft_id),
                "effect_id": f"gmail-draft:{draft_id}",
                "source": "live",
            }

        return self._gmail(run)

    # -- Calendar (hanya dari approved resume) ------------------------
    def _block_create_event(self, inputs, ctx):
        if not ctx.approval_id:
            return _fail("butuh_persetujuan", "buat event hanya boleh setelah persetujuan user")
        title = str(inputs.get("title") or "").strip()
        raw_start = str(inputs.get("created_at") or "").strip()
        attendees = inputs.get("attendees") or []
        if not title or not raw_start or not isinstance(attendees, list):
            return _fail("masukan_tidak_valid", "event butuh judul, waktu mulai, daftar peserta")
        try:
            if "T" in raw_start:
                start = datetime.fromisoformat(raw_start)
                if start.tzinfo is None:
                    start = start.replace(tzinfo=UTC)
            else:
                day = datetime.fromisoformat(raw_start).date()
                start = datetime(day.year, day.month, day.day, 9, 0, tzinfo=UTC)
        except ValueError:
            return _fail("masukan_tidak_valid", f"waktu event tidak bisa dibaca: {raw_start!r}")
        end = start + timedelta(hours=1)

        def run(google):
            event = google.calendar_create_event(
                summary=title,
                start=start.isoformat(),
                completed_at=end.isoformat(),
                attendees=[str(a) for a in attendees],
                approved=True,
            )
            event_id = event.get("id")
            if not event_id:
                return _fail("tanpa_bukti_efek", "Calendar tidak mengembalikan id event")
            return {
                "success": True,
                "event_id": str(event_id),
                "html_link": event.get("htmlLink"),
                "effect_id": f"calendar-event:{event_id}",
                "source": "live",
            }

        return self._gmail(run)

    # -- Draf pembayaran (tidak pernah membayar) ----------------------
    def _block_prepare_payment(self, inputs, ctx):
        if not ctx.approval_id:
            return _fail("butuh_persetujuan", "siapkan bayar hanya boleh setelah persetujuan user")
        provider = str(inputs.get("provider") or "").strip()
        purpose = str(inputs.get("purpose") or "").strip()
        try:
            amount = int(inputs.get("amount"))
        except (TypeError, ValueError):
            amount = 0
        if not provider or not purpose or amount <= 0:
            return _fail(
                "masukan_tidak_valid",
                "draf bayar butuh provider, tujuan, dan jumlah lebih dari 0",
            )
        draft_id = str(uuid.uuid4())
        content_hash = approvals.content_hash(
            {"provider": provider, "amount": amount, "purpose": purpose}
        )
        with _connect(ctx.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO workflow_payment_drafts"
                    " (id, user_id, workflow_id, run_id, provider, amount, purpose,"
                    "  content_hash, status, expires_at)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'draft_created', %s)",
                    (
                        draft_id,
                        ctx.user_id,
                        ctx.workflow_id,
                        ctx.run_id,
                        provider,
                        amount,
                        purpose,
                        content_hash,
                        datetime.now(UTC) + timedelta(hours=24),
                    ),
                )
            conn.commit()
        return {
            "success": True,
            "payment_draft_id": draft_id,
            "content_hash": content_hash,
            "status": "draft_created",
            "effect_id": f"payment-draft:{draft_id}",
            "source": "live",
        }

    # -- Notifikasi in-app persisten (bukan Web Push) -----------------
    def _block_send_notification(self, inputs, ctx):
        message = str(inputs.get("message") or "").strip()
        if not message:
            return _fail("masukan_tidak_valid", "pesan notifikasi kosong")
        notification_id = str(uuid.uuid4())
        with _connect(ctx.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO workflow_notifications"
                    " (id, user_id, workflow_id, run_id, message, channel)"
                    " VALUES (%s, %s, %s, %s, %s, 'in_app')",
                    (notification_id, ctx.user_id, ctx.workflow_id, ctx.run_id, message),
                )
            conn.commit()
        return {
            "success": True,
            "sent": True,
            "channel": "in_app",
            "notification_id": notification_id,
            "effect_id": f"notification:{notification_id}",
            "source": "live",
        }

    # -- Memori --------------------------------------------------------
    def _block_save_memory(self, inputs, ctx):
        fact = str(inputs.get("fact") or "").strip()
        source = str(inputs.get("source") or "user_stated")
        if not fact:
            return _fail("masukan_tidak_valid", "fakta kosong")
        if source not in ("user_stated", "user_confirmed", "inferred"):
            source = "inferred"
        from puspa.memory.facts import default_store, record_fact

        key = f"workflow:{ctx.workflow_id}:{hashlib.sha256(fact.encode()).hexdigest()[:16]}"
        stored = record_fact(
            ctx.user_id,
            key,
            fact,
            source=source,
            agent_id=ctx.agent_id,
            store=default_store(ctx.dsn),
            # Workflow ditulis user; source=inferred tetap proposed dan
            # gerbang kepercayaan tetap memblokir pola instruksi.
            origin="user",
            source_detail=f"workflow run {ctx.run_id}",
        )
        if not stored.get("stored"):
            return _fail(
                "memori_ditolak",
                f"fakta tidak disimpan (gerbang kepercayaan: {stored.get('verdict')})",
            )
        return {
            "success": True,
            "saved": True,
            "fact_id": str(stored["id"]),
            "status": stored.get("status"),
            "effect_id": f"memory-fact:{stored['id']}",
            "source": "live",
        }

    # -- Tabel modul ----------------------------------------------------
    def _block_save_to_module_table(self, inputs, ctx):
        module_ref = str(inputs.get("modules") or "").strip()
        table_ref = str(inputs.get("table") or "").strip()
        rows = inputs.get("rows")
        if not module_ref or not table_ref or not isinstance(rows, list) or not rows:
            return _fail("masukan_tidak_valid", "butuh modul, tabel, dan daftar baris tak kosong")
        if len(rows) > 100 or not all(isinstance(r, dict) for r in rows):
            return _fail("masukan_tidak_valid", "baris harus daftar objek, maks 100")
        from puspa.modules.tables import TableError, add_rows, validate_value

        with _connect(ctx.dsn) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM modules WHERE user_id = %s AND (id::text = %s OR name = %s)",
                (ctx.user_id, module_ref, module_ref),
            )
            module = cur.fetchone()
            if module is None:
                return _fail("modul_tidak_ditemukan", f"modul {module_ref!r} bukan milik user")
            cur.execute(
                "SELECT id, kolom FROM module_tables"
                " WHERE user_id = %s AND module_id = %s AND (id::text = %s OR name = %s)",
                (ctx.user_id, module["id"], table_ref, table_ref),
            )
            table = cur.fetchone()
            if table is None:
                return _fail("tabel_tidak_ditemukan", f"tabel {table_ref!r} tidak ada di modul itu")
        columns = {c["name"]: c for c in (table["kolom"] or [])}
        # Prevalidasi SEMUA baris sebelum write pertama (tanpa parsial).
        for row in rows:
            for key_name, value in row.items():
                if key_name not in columns:
                    return _fail(
                        "masukan_tidak_valid", f"kolom {key_name!r} tidak ada di tabel itu"
                    )
                problem = validate_value(columns[key_name], value)
                if problem:
                    return _fail("masukan_tidak_valid", problem)
        row_ids = []
        try:
            for row in rows:
                saved = add_rows(str(table["id"]), user_id=ctx.user_id, data=row, dsn=ctx.dsn)
                row_ids.append(saved["id"])
        except TableError as exc:
            return _fail("blok_gagal", f"simpan tabel gagal: {exc}")
        return {
            "success": True,
            "saved": len(row_ids),
            "row_ids": row_ids,
            "effect_id": f"module-rows:{','.join(row_ids)}",
            "source": "live",
        }


def build_live_executor(
    *, user_id: str, agent_id: str, dsn=None, deployment_mode: str | None = None, services=None
) -> LiveWorkflowExecutor:
    """Factory executor produksi per user+agen. Mode deploy dari env
    bila tidak diberikan (showcase = live ditolak di capabilities)."""
    if deployment_mode is None:
        try:
            from puspa.pwa.deployment_mode import resolve_deployment_mode

            deployment_mode = str(resolve_deployment_mode().value)
        except (ImportError, OSError, RuntimeError, ValueError):
            deployment_mode = "private"
    return LiveWorkflowExecutor(
        user_id=user_id,
        agent_id=agent_id,
        dsn=dsn,
        deployment_mode=deployment_mode,
        services=services,
    )
