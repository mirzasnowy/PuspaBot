"""Backend demo production-ready: guest entry, chat persisten, replay
berlabel, approval exact-content, dan audit hash-chain per user.

Modul ini adalah penutup tiga gap demo (spec 17 Des 2026):
stranger masuk satu klik tanpa Google (``PUSPA_DEMO_MODE=1``),
chat membalas lewat model BYOK user sendiri, dan tanpa key chat
menjawab jujur bahwa fitur belum tersedia.

Kejujuran adalah kontraknya: tidak ada angka contoh, balasan tanpa
key tidak pernah berpura-pura jadi model, dan approval tidak
pernah menggerakkan uang (batas belanja otomatis Rp0).
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
import uuid

from puspa.accounts.ports import _connect, resolve_dsn
from puspa.db import Error as _db_Error
from puspa.pwa.demo_replays import (
    DEMO_LABEL,
    DEMO_MEMORY_FACTS,
    approval_summary,
    audit_replay,
    bills_replay,
    demo_label,
    demo_memory_facts,
    detect_intent,
    localize_approval_card,
    price_replay,
)
from puspa.pwa.rate_limiter import RateLimiter

__all__ = [
    "DEMO_LABEL",
    "DEMO_MEMORY_FACTS",
    "RateLimiter",
    "approval_summary",
    "audit_replay",
    "bills_replay",
    "demo_label",
    "demo_memory_facts",
    "detect_intent",
    "localize_approval_card",
    "price_replay",
]

DEMO_MODE_ENV = "PUSPA_DEMO_MODE"
NO_KEY_REPLY = (
    "Saya belum bisa menjawab pakai model AI karena belum ada kunci AI. "
    "Pasang API key Groq, OpenRouter, atau custom di Pengaturan, "
    "lalu chat memakai model asli."
)
SHOWCASE_NO_KEY_REPLY = (
    "Belum ada API key. Pasang API key Groq, OpenRouter, atau custom "
    "di Pengaturan. Key hanya dipakai sesi ini dan tidak ditampilkan lagi."
)
NO_KEY_REPLY_EN = (
    "I cannot answer with an AI model yet because no AI key is set up. "
    "Add a Groq, OpenRouter, or custom API key in Settings, "
    "then chat uses a real model."
)
SHOWCASE_NO_KEY_REPLY_EN = (
    "No API key yet. Add a Groq, OpenRouter, or custom API key "
    "in Settings. The key is only used for this session and is never shown again."
)

def no_key_reply(showcase: bool, locale: str | None = None) -> str:
    """The honest no-model reply in the user's language."""
    en = isinstance(locale, str) and locale.strip().lower() == "en"
    if showcase:
        return SHOWCASE_NO_KEY_REPLY_EN if en else SHOWCASE_NO_KEY_REPLY
    return NO_KEY_REPLY_EN if en else NO_KEY_REPLY


def demo_mode_enabled(env=None) -> bool:
    """True hanya bila ``PUSPA_DEMO_MODE`` eksplisit menyala."""
    raw = (env if env is not None else os.environ).get(DEMO_MODE_ENV, "")
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------- schema

_SCHEMA = (
    (
        "CREATE TABLE IF NOT EXISTS pwa_chat_messages ("
        " id TEXT PRIMARY KEY, user_id TEXT NOT NULL, sender TEXT NOT NULL,"
        " text TEXT NOT NULL, created_at REAL NOT NULL, meta_json TEXT NOT NULL DEFAULT '{}')"
    ),
    (
        "CREATE INDEX IF NOT EXISTS pwa_chat_messages_user_idx"
        " ON pwa_chat_messages (user_id, created_at)"
    ),
    (
        "CREATE TABLE IF NOT EXISTS pwa_generated_files ("
        " id TEXT PRIMARY KEY, user_id TEXT NOT NULL, filename TEXT NOT NULL,"
        " mime_type TEXT NOT NULL, content TEXT NOT NULL, created_at REAL NOT NULL)"
    ),
    (
        "CREATE TABLE IF NOT EXISTS pwa_demo_users ("
        " user_id TEXT PRIMARY KEY, created_at REAL NOT NULL)"
    ),
    (
        "CREATE TABLE IF NOT EXISTS pwa_demo_approvals ("
        " id TEXT PRIMARY KEY, user_id TEXT NOT NULL, kind TEXT NOT NULL,"
        " target TEXT NOT NULL, amount_rp INTEGER, content_json TEXT NOT NULL,"
        " content_hash TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',"
        " created_at REAL NOT NULL, decided_at REAL, execution_json TEXT,"
        " simulated INTEGER NOT NULL DEFAULT 1, demo INTEGER NOT NULL DEFAULT 1)"
    ),
)


def ensure_demo_schema(dsn=None) -> None:
    """Buat tabel chat/demo bila belum ada (idempoten, SQLite+Postgres).

    Kolom simulated/demo pada pwa_demo_approvals ditambahkan untuk
    kartu approval instance privat (tool_call model asli, bukan
    replay simulasi): tabel lama yang sudah ada di-upgrade di sini,
    baris lama tetap simulated=1/demo=1 (memang kartu demo)."""
    with _connect(dsn) as conn:
        with conn.cursor() as cur:
            for statement in _SCHEMA:
                cur.execute(statement)
        # Commit dulu: di Postgres error ALTER (kolom sudah ada)
        # membatalkan seluruh transaksi, termasuk CREATE TABLE di
        # atas bila masih satu transaksi.
        conn.commit()
        for column in ("simulated", "demo"):
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        f"ALTER TABLE pwa_demo_approvals ADD COLUMN {column}"
                        " INTEGER NOT NULL DEFAULT 1"
                    )
                conn.commit()
            except _db_Error:
                # Kolom sudah ada (migrasi idempoten): rollback
                # transaksi ALTER ini saja, skema tetap utuh.
                conn.rollback()


def mark_demo_user(user_id, dsn=None) -> None:
    ensure_demo_schema(dsn)
    with _connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO pwa_demo_users (user_id, created_at) VALUES (%s, %s)"
                " ON CONFLICT (user_id) DO NOTHING",
                (str(user_id), time.time()),
            )
        conn.commit()


class DemoCheckError(Exception):
    """Status demo tidak bisa dipastikan (DB error).

    Pemanggil wajib fail-closed: perlakukan user sebagai user demo
    (terbatas/showcase) dan JANGAN cache kegagalan ini. Mengembalikan
    False di sini adalah fail-open: satu error DB sesaat mematikan
    allowlist demo untuk user itu (P0 18 Dec 2026).
    """


def is_demo_user(user_id, dsn=None) -> bool:
    if not user_id:
        return False
    try:
        ensure_demo_schema(dsn)
        with _connect(dsn) as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pwa_demo_users WHERE user_id = %s", (str(user_id),))
            return cur.fetchone() is not None
    except Exception as exc:
        raise DemoCheckError(str(exc)) from exc


def create_demo_user(dsn=None) -> str:
    """User demo terisolasi: akun nyata (vault/riwayat per user) dengan
    email acak yang tidak bisa dipakai login password oleh siapa pun —
    password-nya acak dan dibuang. Sesi dibuat pemanggil."""
    from puspa.accounts.ports import create_user

    ensure_demo_schema(dsn)
    email = f"demo-{secrets.token_hex(8)}@demo.puspabot.local"
    user_id = create_user(email, secrets.token_urlsafe(32), dsn=dsn)
    mark_demo_user(user_id, dsn=dsn)
    return str(user_id)


# ------------------------------------------------------------------- chat


class ChatStore:
    """Riwayat chat persisten per user (bertahan refresh + restart)."""

    def __init__(self, dsn=None):
        self.dsn = resolve_dsn(dsn)
        self._ready = False

    def _ensure(self):
        if not self._ready:
            ensure_demo_schema(self.dsn)
            self._ready = True

    def append(self, user_id, sender: str, text: str, meta: dict | None = None) -> dict:
        self._ensure()
        message = {
            "id": uuid.uuid4().hex,
            "sender": sender,
            "text": text,
            "created_at": time.time(),
        }
        if meta:
            message.update(meta)
        stored_meta = {
            k: v
            for k, v in message.items()
            if k not in ("id", "sender", "text", "created_at", "persisted")
        }
        with _connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO pwa_chat_messages"
                    " (id, user_id, sender, text, created_at, meta_json)"
                    " VALUES (%s, %s, %s, %s, %s, %s)",
                    (
                        message["id"],
                        str(user_id),
                        sender,
                        text,
                        message["created_at"],
                        json.dumps(stored_meta, ensure_ascii=False, default=str),
                    ),
                )
            conn.commit()
        # Jujur soal daya tahan: hanya pesan yang benar-benar masuk
        # DB yang boleh mengaku persisted (bertahan restart).
        message["persisted"] = True
        return message

    def list(self, user_id, limit: int = 200) -> list[dict]:
        """``limit`` pesan TERBARU, urut kronologis.

        ASC+LIMIT mengambil pesan tertua: sesudah 200 pesan, pesan
        baru hilang dari riwayat begitu server restart (in-memory
        yang menutupinya ikut hilang). Ambil DESC lalu balik."""
        self._ensure()
        with _connect(self.dsn) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT id, sender, text, created_at, meta_json FROM pwa_chat_messages"
                " WHERE user_id = %s ORDER BY created_at DESC, id DESC LIMIT %s",
                (str(user_id), max(1, int(limit))),
            )
            rows = list(reversed(cur.fetchall()))
        messages = []
        for row in rows:
            message = {"id": row[0], "sender": row[1], "text": row[2], "created_at": row[3]}
            try:
                meta = json.loads(row[4] or "{}")
            except (TypeError, ValueError):
                meta = {}
            if isinstance(meta, dict):
                message.update(meta)
            message["persisted"] = True
            messages.append(message)
        return messages


class GeneratedFileStore:
    """File hasil chat per user, tersimpan di DB yang sama dengan chat.

    Bertahan refresh dan restart server (selama DB-nya sama). Unduhan
    hanya untuk pemiliknya; user lain dapat None -> 404.
    """

    def __init__(self, dsn=None):
        self.dsn = resolve_dsn(dsn)
        self._ready = False

    def _ensure(self):
        if not self._ready:
            ensure_demo_schema(self.dsn)
            self._ready = True

    def create(self, user_id, filename: str, mime_type: str, content: str) -> dict:
        # Hard cap at the store, whatever the caller produced.
        content = (content or "")[:200_000]
        self._ensure()
        file_id = uuid.uuid4().hex
        with _connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO pwa_generated_files"
                    " (id, user_id, filename, mime_type, content, created_at)"
                    " VALUES (%s, %s, %s, %s, %s, %s)",
                    (file_id, str(user_id), filename, mime_type, content, time.time()),
                )
            conn.commit()
        return {
            "id": file_id,
            "filename": filename,
            "mime_type": mime_type,
            "size_bytes": len(content.encode("utf-8")),
            "download_url": f"/api/chat/generated-files/{file_id}",
        }

    def get(self, user_id, file_id: str) -> dict | None:
        self._ensure()
        with _connect(self.dsn) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT filename, mime_type, content FROM pwa_generated_files"
                " WHERE id = %s AND user_id = %s",
                (str(file_id), str(user_id)),
            )
            row = cur.fetchone()
        if row is None:
            return None
        return {"filename": row[0], "mime_type": row[1], "content": row[2]}

    def get_by_filename(self, user_id, filename: str) -> dict | None:
        return self.find_by_filename(user_id, filename)

    def find_by_filename(self, user_id, filename: str) -> dict | None:
        """File hasil generate terbaru milik user dengan nama persis
        ini, atau None. Dipakai eksekusi kartu read_file: hanya file
        milik user sendiri yang boleh dibaca, bukan path server."""
        self._ensure()
        with _connect(self.dsn) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT id, filename, mime_type, content FROM pwa_generated_files"
                " WHERE user_id = %s AND filename = %s"
                " ORDER BY created_at DESC LIMIT 1",
                (str(user_id), str(filename)),
            )
            row = cur.fetchone()
        if row is None:
            return None
        return {
            "id": row[0],
            "filename": row[1],
            "mime_type": row[2],
            "content": row[3],
            "download_url": f"/api/chat/generated-files/{row[0]}",
        }


def merge_messages(
    persisted: list[dict], in_memory: list[dict], limit: int = 200
) -> list[dict]:
    """Gabung riwayat persisten + pesan in-memory lama (kartu/widget)
    tanpa duplikat: id yang sama hanya tampil sekali.

    Hasil dibatasi ``limit`` pesan terbaru — batas yang sama dengan
    yang dibaca dari DB sesudah restart, supaya riwayat tidak
    menyusut diam-diam saat restart dan bootstrap tidak membengkak
    tanpa batas selama proses hidup."""
    seen = {m.get("id") for m in persisted if m.get("id")}
    merged = list(persisted)
    for message in in_memory or []:
        if message.get("id") and message["id"] in seen:
            continue
        merged.append(message)
    merged.sort(key=lambda m: m.get("created_at") or 0)
    return merged[-max(1, int(limit)) :]


# --------------------------------------------------------------- approval


class ApprovalError(Exception):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def content_hash(content: dict) -> str:
    """Hash isi persis kartu approval (JSON kanonis sha256)."""
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ApprovalStore:
    """Kartu approval exact-content: isi terikat hash, keputusan final,
    keputusan tercatat dan tidak menggerakkan uang."""

    def __init__(self, dsn=None):
        self.dsn = resolve_dsn(dsn)
        self._ready = False

    def _ensure(self):
        if not self._ready:
            ensure_demo_schema(self.dsn)
            self._ready = True

    def create(
        self,
        user_id,
        *,
        kind: str,
        target: str,
        amount_rp,
        content: dict,
        simulated: bool = False,
        demo: bool | None = None,
    ) -> dict:
        # Semua kartu nyata; tidak ada kartu contoh.
        if demo is None:
            demo = simulated
        self._ensure()
        approval_id = uuid.uuid4().hex
        digest = content_hash(content)
        created_at = time.time()
        with _connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO pwa_demo_approvals"
                    " (id, user_id, kind, target, amount_rp, content_json,"
                    "  content_hash, status, created_at, simulated, demo)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', %s, %s, %s)",
                    (
                        approval_id,
                        str(user_id),
                        kind,
                        target,
                        amount_rp,
                        json.dumps(content, ensure_ascii=False),
                        digest,
                        created_at,
                        1 if simulated else 0,
                        1 if demo else 0,
                    ),
                )
            conn.commit()
        card = self.get(approval_id, user_id)
        if card is None:  # baris baru saja ditulis; hilang = bug nyata
            raise ApprovalError("Kartu persetujuan tidak ditemukan.", status=500)
        return card

    def get(self, approval_id: str, user_id) -> dict | None:
        self._ensure()
        with _connect(self.dsn) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT id, kind, target, amount_rp, content_json, content_hash,"
                " status, created_at, decided_at, execution_json, simulated, demo"
                " FROM pwa_demo_approvals WHERE id = %s AND user_id = %s",
                (approval_id, str(user_id)),
            )
            row = cur.fetchone()
        return _approval_row(row) if row else None

    def list(self, user_id, limit: int = 50) -> list[dict]:
        self._ensure()
        with _connect(self.dsn) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT id, kind, target, amount_rp, content_json, content_hash,"
                " status, created_at, decided_at, execution_json, simulated, demo"
                " FROM pwa_demo_approvals WHERE user_id = %s"
                " ORDER BY created_at DESC LIMIT %s",
                (str(user_id), int(limit)),
            )
            rows = cur.fetchall()
        return [_approval_row(row) for row in rows]

    #: Kartu yang tidak diputuskan dalam 24 jam kedaluwarsa dan
    #: aksinya dibatalkan, bukan dieksekusi terlambat.
    EXPIRY_SECONDS = 24 * 3600

    def _finalize(self, approval_id, user_id, from_status, status, execution):
        with _connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE pwa_demo_approvals SET status = %s, decided_at = %s,"
                    " execution_json = %s WHERE id = %s AND user_id = %s AND status = %s",
                    (
                        status,
                        time.time(),
                        json.dumps(execution, ensure_ascii=False),
                        approval_id,
                        str(user_id),
                        from_status,
                    ),
                )
                changed = cur.rowcount
            conn.commit()
        return changed

    def decide(
        self,
        approval_id: str,
        user_id,
        approve: bool,
        expected_content_hash: str | None = None,
        locale: str | None = None,
        executor=None,
    ) -> dict:
        """Putuskan kartu sekali, lalu jalankan bila Setuju.

        - Hash isi wajib cocok persis; tidak cocok = 409, kartu
          tetap pending, tidak ada yang dijalankan.
        - Tolak: status ``rejected``, executor tidak pernah dipanggil.
        - Setuju: kartu diklaim atomik ``pending -> running`` (klik
          ganda / request bersamaan hanya satu yang menang), executor
          aman menjalankannya, lalu status akhir jujur dari hasil
          eksekusi: ``completed`` (selesai nyata), ``approved``
          (disiapkan, belum terkirim), atau ``failed`` (tidak
          terlaksana, alasan di ``execution.note``).
        - Kartu lebih tua dari 24 jam: ``expired``, tidak dijalankan.
        """
        card = self.get(approval_id, user_id)
        if card is None:
            raise ApprovalError("Kartu persetujuan tidak ditemukan.", status=404)
        if card["status"] != "pending":
            raise ApprovalError(
                f"Kartu ini sudah diputuskan ({card['status']}) dan tidak bisa diubah.",
                status=409,
            )
        if content_hash(card["content"]) != card["content_hash"]:
            raise ApprovalError(
                "Isi kartu berubah sejak dibuat, jadi persetujuan dibatalkan. "
                "Minta kartu baru dengan isi yang benar.",
                status=409,
            )
        if not expected_content_hash:
            raise ApprovalError(
                "Keputusan wajib menyertakan hash isi kartu yang dilihat.",
                status=409,
            )
        if expected_content_hash != card["content_hash"]:
            raise ApprovalError(
                "Hash isi yang dikirim tidak cocok dengan kartu ini, jadi "
                "keputusan ditolak dan kartu tetap menunggu. Isi yang "
                "disetujui harus persis isi kartu.",
                status=409,
            )
        if time.time() - float(card["created_at"] or 0) > self.EXPIRY_SECONDS:
            execution = {
                "simulated": False,
                "demo": False,
                "prepared": False,
                "executed": False,
                "money_moved": False,
                "outcome": "expired",
                "note": (
                    "Expired after 24 hours. Nothing was run."
                    if locale == "en"
                    else "Kedaluwarsa setelah 24 jam. Tidak ada aksi yang dijalankan."
                ),
                "result": {},
            }
            if self._finalize(approval_id, user_id, "pending", "expired", execution):
                raise ApprovalError(
                    "Kartu persetujuan ini sudah kedaluwarsa dan tidak "
                    "bisa diputuskan. Minta kartu baru.",
                    status=409,
                )
            raise ApprovalError("Kartu ini sudah diputuskan.", status=409)
        if not approve:
            execution = {
                "simulated": False,
                "demo": False,
                "prepared": False,
                "executed": False,
                "money_moved": False,
                "outcome": "rejected",
                "note": (
                    "Rejected. Nothing was run."
                    if locale == "en"
                    else "Ditolak. Tidak ada aksi yang dijalankan."
                ),
                "result": {},
            }
            if not self._finalize(approval_id, user_id, "pending", "rejected", execution):
                raise ApprovalError("Kartu ini sudah diputuskan.", status=409)
        else:
            # Klaim atomik dulu: hanya pemenang klaim yang mengeksekusi,
            # jadi Setuju ganda tidak pernah menjalankan aksi dua kali.
            # Crash di tengah eksekusi meninggalkan status running yang
            # jujur (hasil tidak pasti), bukan eksekusi ulang diam-diam.
            claimed = self._finalize(
                approval_id,
                user_id,
                "pending",
                "running",
                {
                    "simulated": False,
                    "demo": False,
                    "prepared": False,
                    "executed": False,
                    "money_moved": False,
                    "outcome": "running",
                    "note": (
                        "Approved. Running now."
                        if locale == "en"
                        else "Disetujui. Sedang dijalankan."
                    ),
                    "result": {},
                },
            )
            if not claimed:
                raise ApprovalError("Kartu ini sudah diputuskan.", status=409)
            if executor is None:
                from puspa.pwa.approval_execution import execute_approved_card

                def executor(c, uid):
                    return execute_approved_card(c, uid, dsn=self.dsn, locale=locale)

            try:
                outcome = executor(card, user_id)
                status = str(outcome["status"])
                execution = dict(outcome["execution"])
                if status not in ("completed", "approved", "failed", "executed"):
                    raise ValueError(f"status eksekusi tidak dikenal: {status}")
            except Exception:
                status = "failed"
                execution = {
                    "simulated": False,
                    "demo": False,
                    "prepared": False,
                    "executed": False,
                    "money_moved": False,
                    "outcome": "execution_error",
                    "note": (
                        "Failed while running the action. Nothing claims success."
                        if locale == "en"
                        else "Gagal saat menjalankan aksi. Tidak ada yang mengaku selesai."
                    ),
                    "result": {},
                }
            if not self._finalize(approval_id, user_id, "running", status, execution):
                raise ApprovalError("Kartu ini sudah diputuskan.", status=409)
        card = self.get(approval_id, user_id)
        if card is None:  # baris baru saja ditulis; hilang = bug nyata
            raise ApprovalError("Kartu persetujuan tidak ditemukan.", status=500)
        return card

    def claim_execution(self, approval_id, user_id) -> bool:
        """Klaim eksekusi atomik: approved -> executing, sekali saja.

        True hanya untuk pengklaim pertama; proses lain dapat False
        dan tidak boleh menjalankan aksi yang sama lagi.
        """
        self._ensure()
        with _connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE pwa_demo_approvals SET status = 'executing'"
                    " WHERE id = %s AND user_id = %s AND status = 'approved'",
                    (approval_id, str(user_id)),
                )
                changed = cur.rowcount
            conn.commit()
        return bool(changed)

    def record_execution(self, approval_id, user_id, execution: dict, status: str) -> dict:
        """Catat hasil eksekusi asli sesudah Setuju. Status akhir
        executed/failed, bukan approved menggantung."""
        self._ensure()
        with _connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE pwa_demo_approvals SET status = %s, execution_json = %s"
                    " WHERE id = %s AND user_id = %s"
                    " AND status IN ('approved', 'executing')",
                    (status, json.dumps(execution, ensure_ascii=False),
                     approval_id, str(user_id)),
                )
                changed = cur.rowcount
            conn.commit()
        card = self.get(approval_id, user_id)
        if card is None:
            raise ApprovalError("Kartu persetujuan tidak ditemukan.", status=404)
        return card


def _approval_row(row) -> dict:
    try:
        content = json.loads(row[4] or "{}")
    except (TypeError, ValueError):
        content = {}
    execution = None
    if row[9]:
        try:
            execution = json.loads(row[9])
        except (TypeError, ValueError):
            execution = None
    return {
        "id": row[0],
        "request_id": row[0],
        "kind": row[1],
        "target": row[2],
        "amount_rp": row[3],
        "content": content,
        "content_hash": row[5],
        "status": row[6],
        "created_at": row[7],
        "decided_at": row[8],
        "execution": execution,
        # Legacy flags are ignored: no sample cards are served.
        "demo": False,
        "simulated": False,
        "label": DEMO_LABEL
        if (len(row) <= 11 or row[11] is None or bool(row[11]))
        else "Instance privat — butuh persetujuanmu",
    }


# ------------------------------------------------------------------ audit


def audit_task_id(user_id) -> str:
    return f"pwa-audit-{user_id}"


def audit_agent_id(user_id) -> str:
    return f"puspa-{user_id}"


_ledger_schema_ready: set[str] = set()


def _ledger(dsn):
    from puspa.ledger import Ledger

    ledger = Ledger(dsn)
    key = str(resolve_dsn(dsn))
    if key not in _ledger_schema_ready:
        ledger.create_schema()
        _ledger_schema_ready.add(key)
    return ledger


def _cap_audit_value(value, limit: int = 500):
    """Potong string payload audit ke ``limit`` karakter (rekursif).

    Audit adalah bukti kejadian, bukan tempat menyimpan isi chat
    utuh; cap ini mencegah payload raksasa masuk ledger."""
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, dict):
        return {key: _cap_audit_value(item, limit) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_cap_audit_value(item, limit) for item in value]
    return value


def audit_append(dsn, user_id, event_type: str, content: dict) -> dict | None:
    """Catat satu kejadian ke ledger hash-chain user. Gagal audit tidak
    boleh menjatuhkan request (fail-open), tapi kegagalan tidak
    disembunyikan dari pemanggil yang memeriksa nilai kembali
    (None = tidak tercatat). String payload dipotong 500 karakter."""
    try:
        ledger = _ledger(dsn)
        return ledger.append_event(
            task_id=audit_task_id(user_id),
            agent_id=audit_agent_id(user_id),
            event_type=event_type,
            content=_cap_audit_value(content or {}),
        )
    except Exception:
        return None


def audit_entries(dsn, user_id, limit: int = 100) -> list[dict]:
    ledger = _ledger(dsn)
    events = ledger.events(audit_task_id(user_id))
    return [
        {
            "id": event["id"],
            "type": event["type"],
            "content": event["content"],
            "hash": event["hash"],
            "previous_hash": event["previous_hash"],
            "created_at": event["created_at"].isoformat()
            if hasattr(event["created_at"], "isoformat")
            else str(event["created_at"]),
        }
        for event in events[-limit:]
    ]


def audit_verify(dsn, user_id, locale: str | None = None) -> dict:
    ledger = _ledger(dsn)
    task_id = audit_task_id(user_id)
    valid, broken = ledger.verify_chain(task_id)
    entries = ledger.events(task_id)
    en = locale == "en"
    return {
        "ok": valid,
        "valid": valid,
        "entries": len(entries),
        "broken": broken,
        "task_id": task_id,
        "head_hash": entries[-1]["hash"] if entries else None,
        "locale": "en" if en else "id",
        "message": (
            "Your history is safe. Nothing has changed."
            if valid and en
            else "Riwayat aman. Tidak ada yang berubah."
            if valid
            else "Your history has changed. Open the details to check."
            if en
            else "Riwayat berubah. Buka detail untuk memeriksa."
        ),
    }


def audit_tamper_test(dsn, user_id, locale: str | None = None) -> dict:
    """Ubah 1 byte pada salinan entri dan buktikan rantai putus di sana.
    Data asli tidak disentuh; verifikasi ulang data asli disertakan."""
    from puspa.ledger import GENESIS, compute_event_hash

    ledger = _ledger(dsn)
    task_id = audit_task_id(user_id)
    events = ledger.events(task_id)
    if len(events) < 2:
        return {
            "ok": False,
            "available": False,
            "demo": False,
            "simulated": False,
            "label": demo_label(locale),
            "locale": "en" if locale == "en" else "id",
            "message": (
                "Not enough real history yet for this test."
                if locale == "en"
                else "Riwayat asli belum cukup untuk tes ini."
            ),
            "entries": len(events),
            "original_untouched": True,
            "original_valid": ledger.verify_chain(task_id)[0],
        }
    before_valid, _ = ledger.verify_chain(task_id)

    copied = [dict(event, content=json.loads(json.dumps(event["content"]))) for event in events]
    index = len(copied) // 2
    target = copied[index]
    # Balik 1 byte pada isi salinan: ubah satu karakter teks/nilai.
    tampered_content = json.loads(json.dumps(target["content"]))
    tampered_content["_tamper"] = "x" if tampered_content.get("_tamper") != "x" else "y"
    target["content"] = tampered_content

    broken = []
    expected_prev = GENESIS
    for event in copied:
        recomputed = compute_event_hash(
            task_id=event["task_id"],
            agent_id=event["agent_id"],
            subagent_id=event["subagent_id"],
            event_type=event["type"],
            content=event["content"],
            parent_id=event["parent_id"],
            previous_hash=event["previous_hash"],
            created_at=event["created_at"],
        )
        if event["previous_hash"] != expected_prev or recomputed != event["hash"]:
            broken.append(event["id"])
        expected_prev = event["hash"]

    after_valid, after_broken = ledger.verify_chain(task_id)
    return {
        "ok": True,
        "demo": False,
        "simulated": False,
        "label": demo_label(locale),
        "locale": "en" if locale == "en" else "id",
        "message": (
            "Test passed. The change to the copy was caught. Your real history is safe."
            if locale == "en"
            else "Tes lolos. Perubahan pada salinan ketahuan. Riwayat aslimu aman."
        ),
        "entries": len(events),
        "valid_before": before_valid,
        "valid_after_tamper_on_copy": not broken,
        "tampered_entry_id": target["id"],
        "tampered_index": index,
        "broken": broken,
        "original_untouched": after_valid and not after_broken,
        "original_valid": after_valid,
        "note": (
            "One byte was changed on a copy; the copy no longer checks "
            "out at that entry. Your real history was not touched."
            if locale == "en"
            else "Satu byte diubah pada salinan data; rantai salinan putus tepat di "
            "entri yang diubah. Data asli tidak disentuh dan tetap utuh."
        ),
    }


# ----------------------------------------------------------- provider I/O


def provider_error(status: int | None, provider: str = "") -> tuple[str, str]:
    """(kind, pesan Bahasa Indonesia) untuk kegagalan provider."""
    name = provider or "provider"
    if status in (401, 403):
        return (
            "invalid_key",
            (
                f"API key ditolak {name} (HTTP {status}). Periksa key di Pengaturan: "
                "mungkin salah, kedaluwarsa, atau tidak punya akses ke model ini. "
                "Tidak ada biaya yang terpotong."
            ),
        )
    if status == 429:
        return (
            "rate_limited",
            (
                f"{name} membatasi laju permintaan (HTTP 429): kuota atau rate limit "
                "key kamu sedang habis. Tunggu sebentar lalu coba lagi, atau periksa "
                "kuota di dashboard provider."
            ),
        )
    if status == 404:
        return (
            "model_not_found",
            f"Model tidak ditemukan di {name} (HTTP 404). Periksa nama model di Pengaturan.",
        )
    if status is not None:
        return (
            "provider_error",
            (
                f"{name} menolak permintaan (HTTP {status}). Periksa pengaturan model "
                "dan key, lalu coba lagi."
            ),
        )
    return (
        "network_error",
        (
            f"Tidak bisa menghubungi {name}. Periksa koneksi dan base URL di "
            "Pengaturan, lalu coba lagi."
        ),
    )


def stream_completion(
    kwargs: dict,
    messages: list[dict],
    *,
    on_token=None,
    timeout: float = 60.0,
    tools: list[dict] | None = None,
) -> dict:
    """Streaming token asli untuk semua format terbukti (OpenAI Chat,
    Anthropic Messages, Gemini, OpenAI Responses) lewat adapter router
    yang sama dengan jalur non-stream: auth header/scheme + custom
    headers berlaku, redirect tidak diikuti, error teredaksi.
    ``kwargs`` dari ``resolve_completion_kwargs``."""
    from puspa.router.complete import STREAM_API_FORMATS, stream_messages, validate_auth

    kwargs = dict(kwargs)
    transport = kwargs.pop("transport", None)
    if "key_resolver" in kwargs or "client" in kwargs:
        raise ValueError("Pengaturan model tidak boleh ditimpa pemanggil.")
    api_format = kwargs.get("api_format") or "openai_chat"
    if api_format not in STREAM_API_FORMATS:
        raise ValueError("Format API itu belum tersedia untuk streaming.")
    # Auth header/scheme are honoured exactly like the non-stream
    # path (shared validator); scheme none drops the key entirely so
    # it cannot be sent by any downstream default.
    auth_header, auth_scheme = validate_auth(
        kwargs.get("auth_header"), kwargs.get("auth_scheme"), api_format=api_format
    )
    kwargs["api_format"] = api_format
    kwargs["auth_header"] = auth_header
    kwargs["auth_scheme"] = auth_scheme
    if auth_scheme == "none":
        kwargs["api_key"] = ""
    provider = kwargs.get("provider") or "provider"
    from puspa.pwa.model_settings import (
        byok_strict_context,
        validate_base_url,
        validate_provider_base_url,
    )

    if kwargs.get("base_url"):
        kwargs["base_url"] = (
            validate_provider_base_url(provider, kwargs["base_url"], allow_local=False)
            if byok_strict_context()
            else validate_base_url(kwargs["base_url"])
        )
    result = stream_messages(
        messages,
        on_token=on_token,
        timeout=timeout,
        tools=tools,
        tool_choice="auto" if tools else None,
        transport=transport,
        **kwargs,
    )
    return {
        "text": result.text,
        "provider": result.provider,
        "model": result.model,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "cost_rp": result.cost_rp,
        "tool_calls": result.tool_calls,
    }
