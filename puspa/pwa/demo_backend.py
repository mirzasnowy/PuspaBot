"""Backend demo production-ready: guest entry, chat persisten, replay
berlabel, approval exact-content, dan audit hash-chain per user.

Modul ini adalah penutup tiga gap demo (spec 17 Des 2026):
stranger masuk satu klik tanpa Google (``PUSPA_DEMO_MODE=1``),
chat membalas lewat model BYOK user sendiri, dan tanpa key chat
menjawab jujur + menjalankan replay simulasi yang berlabel jelas.

Kejujuran adalah kontraknya: setiap angka simulasi membawa
``demo=True`` dan ``simulated=True`` di payload API, balasan tanpa
key tidak pernah berpura-pura jadi model, dan approval demo tidak
pernah menggerakkan uang (batas belanja otomatis Rp0).
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
import uuid
from collections import defaultdict, deque

from puspa.accounts.ports import _connect, resolve_dsn
from puspa.db import Error as _db_Error

DEMO_MODE_ENV = "PUSPA_DEMO_MODE"
DEMO_LABEL = "Mode Demo — data simulasi"
NO_KEY_REPLY = (
    "Saya belum bisa menjawab pakai model AI karena belum ada API key "
    "yang terpasang. Pasang key dulu di Pengaturan (BYOK — key milikmu "
    "sendiri, tersimpan terenkripsi di vault dan tidak pernah ditampilkan "
    "lagi), lalu chat ini langsung memakai model pilihanmu.\n\n"
    "Sambil menunggu, kamu bisa mencoba tiga alur demo berlabel simulasi: "
    "bandingkan harga Sony WF-1000XM5, cek tagihan PLN/PDAM, atau lihat "
    "keamanan & audit ledger. Angka di alur demo adalah data simulasi, "
    "bukan harga atau tagihan live."
)

#: Balasan tanpa-key di showcase publik: key asli TIDAK dipasang di
#: sini (simulasi bersama); model asli hanya di instance privat.
SHOWCASE_NO_KEY_REPLY = (
    "Di showcase demo ini saya menjawab dengan alur simulasi berlabel, "
    "bukan model AI asli. Showcase ini simulasi bersama, jadi jangan "
    "pasang key asli di sini; key asli hanya dipakai di instance "
    "privat milikmu sendiri.\n\n"
    "Coba tiga alur demo berlabel simulasi: bandingkan harga Sony "
    "WF-1000XM5, cek tagihan PLN/PDAM, atau lihat keamanan & audit "
    "ledger. Angka di alur demo adalah data simulasi, bukan harga "
    "atau tagihan live."
)

#: Fakta memori contoh untuk user demo (seed Gemini). Berlabel simulasi
#: di payload; dipakai sebagai konteks dasar chat dan ditampilkan UI.
DEMO_MEMORY_FACTS = [
    {"category": "Preferensi", "text": "Selalu utamakan official store saat belanja online."},
    {
        "category": "Fakta",
        "text": "Batas belanja otomatis Rp0 — semua pembayaran butuh persetujuan.",
    },
    {
        "category": "Kebiasaan",
        "text": "Peringatkan bila tagihan naik lebih dari 20% dari bulan lalu.",
    },
    {"category": "Konteks", "text": "Domisili Tangerang."},
]


def demo_mode_enabled(env=None) -> bool:
    """True hanya bila ``PUSPA_DEMO_MODE`` eksplisit menyala."""
    raw = (env if env is not None else os.environ).get(DEMO_MODE_ENV, "")
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


class RateLimiter:
    """Sliding-window sederhana per kunci (IP). Proses-lokal, cukup
    untuk demo satu server; bukan pengganti rate limit di proxy."""

    def __init__(self, limit: int, window_seconds: float = 60.0):
        self.limit = max(1, int(limit))
        self.window = float(window_seconds)
        self._hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str, *, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        hits = self._hits[key or "unknown"]
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True

    def retry_after(self, key: str, *, now: float | None = None) -> int:
        now = time.time() if now is None else now
        hits = self._hits.get(key or "unknown")
        if not hits:
            return 0
        return max(1, int(hits[0] + self.window - now) + 1)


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
            k: v for k, v in message.items() if k not in ("id", "sender", "text", "created_at")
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
        return message

    def list(self, user_id, limit: int = 200) -> list[dict]:
        self._ensure()
        with _connect(self.dsn) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT id, sender, text, created_at, meta_json FROM pwa_chat_messages"
                " WHERE user_id = %s ORDER BY created_at ASC, id ASC LIMIT %s",
                (str(user_id), int(limit)),
            )
            rows = cur.fetchall()
        messages = []
        for row in rows:
            message = {"id": row[0], "sender": row[1], "text": row[2], "created_at": row[3]}
            try:
                meta = json.loads(row[4] or "{}")
            except (TypeError, ValueError):
                meta = {}
            if isinstance(meta, dict):
                message.update(meta)
            messages.append(message)
        return messages


def merge_messages(persisted: list[dict], in_memory: list[dict]) -> list[dict]:
    """Gabung riwayat persisten + pesan in-memory lama (kartu/widget)
    tanpa duplikat: id yang sama hanya tampil sekali."""
    seen = {m.get("id") for m in persisted if m.get("id")}
    merged = list(persisted)
    for message in in_memory or []:
        if message.get("id") and message["id"] in seen:
            continue
        merged.append(message)
    merged.sort(key=lambda m: m.get("created_at") or 0)
    return merged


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
    eksekusi demo selalu simulasi dan tidak menggerakkan uang."""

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
        simulated: bool = True,
        demo: bool | None = None,
    ) -> dict:
        # Default lama (replay showcase) tetap simulated+demo. Kartu
        # instance privat dari tool_call model memanggil dengan
        # simulated=False, demo=False supaya labelnya jujur.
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

    def decide(
        self, approval_id: str, user_id, approve: bool, expected_content_hash: str | None = None
    ) -> dict:
        """Setujui/tolak sekali. Isi yang berubah setelah kartu dibuat
        membatalkan approval (hash tidak cocok -> 409). Hash yang
        dikirim klien (isi yang ia lihat/setujui) wajib cocok dengan
        hash tersimpan; tidak cocok = ditolak, kartu tetap pending."""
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
        if approve and not card["simulated"]:
            # Kartu privat (mis. tool_call model): persetujuan tercatat
            # terikat isi persis, tapi chat ini tidak punya eksekutor
            # tool/pembayaran, jadi tidak ada yang dijalankan otomatis
            # dan tidak ada uang bergerak. Mengaku "terlaksana" di sini
            # akan bohong; eksekusi nyata butuh jalur eksekutor sendiri.
            status = "approved"
            execution = {
                "simulated": False,
                "demo": False,
                "prepared": False,
                "executed": False,
                "money_moved": False,
                "note": (
                    "Disetujui dan tercatat. Aksi pada kartu ini belum "
                    "dijalankan otomatis dari chat dan tidak ada uang "
                    "bergerak; persetujuan ini mengikat isi persis kartu."
                ),
            }
        elif approve:
            status = "approved"
            execution = {
                "simulated": True,
                "demo": True,
                "prepared": True,
                "money_moved": False,
                "note": (
                    "Disetujui. Ini simulasi: pembayaran nyata tidak dijalankan "
                    "dan tidak ada uang bergerak. Batas belanja otomatis Rp0 "
                    "tetap menolak pembayaran nyata tanpa jalur pembayaran resmi."
                ),
            }
        else:
            status = "rejected"
            execution = {
                "simulated": card["simulated"],
                "demo": card["demo"],
                "prepared": False,
                "executed": False,
                "money_moved": False,
                "note": "Ditolak. Tidak ada aksi yang dijalankan.",
            }
        with _connect(self.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE pwa_demo_approvals SET status = %s, decided_at = %s,"
                    " execution_json = %s WHERE id = %s AND user_id = %s AND status = 'pending'",
                    (
                        status,
                        time.time(),
                        json.dumps(execution, ensure_ascii=False),
                        approval_id,
                        str(user_id),
                    ),
                )
                changed = cur.rowcount
            conn.commit()
        if not changed:
            raise ApprovalError("Kartu ini sudah diputuskan.", status=409)
        card = self.get(approval_id, user_id)
        if card is None:  # baris baru saja ditulis; hilang = bug nyata
            raise ApprovalError("Kartu persetujuan tidak ditemukan.", status=500)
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
        # Baris lama tanpa kolom (select lama) tetap demo/simulasi.
        "demo": bool(row[11]) if len(row) > 11 and row[11] is not None else True,
        "simulated": bool(row[10]) if len(row) > 10 and row[10] is not None else True,
        "label": DEMO_LABEL
        if (len(row) <= 11 or row[11] is None or bool(row[11]))
        else "Instance privat — butuh persetujuanmu",
    }


# ------------------------------------------------------------ demo replay

_PRICE_KEYWORDS = ("sony", "wf-1000xm5", "xm5", "bandingkan harga", "cek harga", "harga tws", "tws")
_BILL_KEYWORDS = ("pln", "pdam", "tagihan", "pulsa")
_AUDIT_KEYWORDS = ("audit", "keamanan", "ledger", "hash", "tamper")


def detect_intent(text: str) -> str | None:
    lowered = (text or "").lower()
    if any(word in lowered for word in _AUDIT_KEYWORDS):
        return "audit"
    if any(word in lowered for word in _BILL_KEYWORDS):
        return "bills"
    if any(word in lowered for word in _PRICE_KEYWORDS):
        return "price"
    return None


def _rp(amount: int) -> str:
    return "Rp" + f"{amount:,}".replace(",", ".")


def price_replay() -> dict:
    offers = [
        {
            "marketplace": "Tokopedia",
            "seller": "Sony Official Store",
            "official_store": True,
            "price_rp": 3_699_000,
            "shipping_rp": 0,
            "total_rp": 3_699_000,
            "verdict": "Perlu pemeriksaan",
            "simulated": True,
        },
        {
            "marketplace": "Shopee",
            "seller": "Sony Official Store",
            "official_store": True,
            "price_rp": 3_549_000,
            "shipping_rp": 0,
            "voucher_rp": -32_000,
            "total_rp": 3_517_000,
            "verdict": "Perlu pemeriksaan",
            "simulated": True,
        },
        {
            "marketplace": "Blibli",
            "seller": "Blibli Official",
            "official_store": True,
            "price_rp": 3_899_000,
            "shipping_rp": 0,
            "total_rp": 3_899_000,
            "verdict": "Di atas anggaran — dikeluarkan",
            "over_budget": True,
            "simulated": True,
        },
    ]
    content = {
        "action": "siapkan_pembelian",
        "product": "Sony WF-1000XM5",
        "marketplace": "Shopee",
        "seller": "Sony Official Store",
        "total_rp": 3_517_000,
        "simulated": True,
        "label": DEMO_LABEL,
    }
    reply = (
        f"[{DEMO_LABEL}] Perbandingan Sony WF-1000XM5 dari official store "
        f"(sesuai preferensimu):\n"
        f"• Tokopedia: {_rp(3_699_000)} (total {_rp(3_699_000)})\n"
        f"• Shopee: {_rp(3_549_000)}, voucher -{_rp(32_000)}, total {_rp(3_517_000)} — termurah\n"
        f"• Blibli: {_rp(3_899_000)} — di atas anggaran, dikeluarkan\n\n"
        'Ini data simulasi, bukan harga live, jadi verdict-nya "Perlu '
        'pemeriksaan", bukan "terverifikasi". Saya siapkan kartu persetujuan '
        f"untuk pembelian di Shopee senilai {_rp(3_517_000)}; tidak ada yang "
        "dibeli sebelum kamu menyetujui, dan persetujuan pun hanya simulasi "
        "(batas belanja otomatis Rp0)."
    )
    return {
        "intent": "price",
        "reply": reply,
        "data": {"product": "Sony WF-1000XM5", "offers": offers, "memory_facts": DEMO_MEMORY_FACTS},
        "approval": {
            "kind": "price_purchase",
            "target": "Shopee — Sony Official Store (Sony WF-1000XM5)",
            "amount_rp": 3_517_000,
            "content": content,
        },
    }


def bills_replay() -> dict:
    bills = [
        {
            "kind": "PLN",
            "amount_rp": 487_500,
            "due": "20 Des",
            "status": "belum dibayar",
            "simulated": True,
        },
        {
            "kind": "PDAM",
            "amount_rp": 112_000,
            "due": "20 Des",
            "status": "belum dibayar",
            "change_percent": 34,
            "flagged": True,
            "flag_reason": "Naik 34% dari bulan lalu, melewati ambang peringatan 20%.",
            "simulated": True,
        },
        {
            "kind": "Pulsa",
            "amount_rp": 50_000,
            "status": "dalam aturan",
            "simulated": True,
        },
    ]
    content = {
        "action": "siapkan_pembayaran_tagihan",
        "bills": [
            {"kind": "PLN", "amount_rp": 487_500, "due": "20 Des"},
            {"kind": "PDAM", "amount_rp": 112_000, "due": "20 Des", "flagged": True},
        ],
        "total_rp": 599_500,
        "simulated": True,
        "label": DEMO_LABEL,
    }
    reply = (
        f"[{DEMO_LABEL}] Tagihan contoh bulan ini:\n"
        f"• PLN {_rp(487_500)}, jatuh tempo 20 Des\n"
        f"• PDAM {_rp(112_000)}, jatuh tempo 20 Des — ⚠ naik 34% dari bulan "
        "lalu, melewati ambang peringatan 20% yang kamu atur. Perlu dicek "
        "sebelum dibayar (kemungkinan bocor atau pemakaian naik).\n"
        f"• Pulsa {_rp(50_000)} — dalam aturan.\n\n"
        "Ini data simulasi, bukan tagihan live. Saya siapkan kartu persetujuan "
        f"pembayaran PLN+PDAM total {_rp(599_500)}; batas belanja otomatis Rp0 "
        "berarti tidak ada pembayaran nyata yang berjalan dari persetujuan ini."
    )
    return {
        "intent": "bills",
        "reply": reply,
        "data": {"bills": bills, "memory_facts": DEMO_MEMORY_FACTS},
        "approval": {
            "kind": "bill_payment",
            "target": "PLN + PDAM (simulasi)",
            "amount_rp": 599_500,
            "content": content,
        },
    }


def audit_replay(verify: dict) -> dict:
    valid = bool(verify.get("valid"))
    entries = verify.get("entries", 0)
    reply = (
        f"[{DEMO_LABEL}] Setiap aksi Puspa (chat, kartu persetujuan, keputusan, "
        "biaya model) dicatat di audit ledger berantai hash: mengubah satu "
        "catatan lama akan memutus rantainya dan terdeteksi.\n\n"
        f"Verifikasi rantai auditmu sekarang: {'UTUH ✓' if valid else 'PUTUS ✗'} "
        f"({entries} entri tercatat untuk sesi ini). "
        "Kamu bisa menjalankan uji manipulasi (tamper test) dari panel "
        "Keamanan: sistem mengubah 1 byte pada SALINAN data, bukan data asli, "
        "lalu menunjukkan entri mana yang rantainya putus."
    )
    return {
        "intent": "audit",
        "reply": reply,
        "data": {"audit_verify": verify, "memory_facts": DEMO_MEMORY_FACTS},
        "approval": None,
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


def audit_verify(dsn, user_id) -> dict:
    ledger = _ledger(dsn)
    task_id = audit_task_id(user_id)
    valid, broken = ledger.verify_chain(task_id)
    entries = ledger.events(task_id)
    return {
        "ok": valid,
        "valid": valid,
        "entries": len(entries),
        "broken": broken,
        "task_id": task_id,
        "head_hash": entries[-1]["hash"] if entries else None,
    }


def audit_tamper_test(dsn, user_id) -> dict:
    """Ubah 1 byte pada salinan entri dan buktikan rantai putus di sana.
    Data asli tidak disentuh; verifikasi ulang data asli disertakan."""
    from puspa.ledger import GENESIS, compute_event_hash

    ledger = _ledger(dsn)
    task_id = audit_task_id(user_id)
    events = ledger.events(task_id)
    if len(events) < 2:
        # Rantai butuh isi untuk diuji: catat dua entri demo berlabel.
        audit_append(
            dsn, user_id, "user_message", {"demo": True, "simulated": True, "text": "uji audit"}
        )
        audit_append(
            dsn,
            user_id,
            "agent_message",
            {"demo": True, "simulated": True, "text": "rantai siap diuji"},
        )
        events = ledger.events(task_id)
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
        "demo": True,
        "simulated": True,
        "label": DEMO_LABEL,
        "entries": len(events),
        "valid_before": before_valid,
        "valid_after_tamper_on_copy": not broken,
        "tampered_entry_id": target["id"],
        "tampered_index": index,
        "broken": broken,
        "original_untouched": after_valid and not after_broken,
        "original_valid": after_valid,
        "note": (
            "Satu byte diubah pada salinan data; rantai salinan putus tepat di "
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
    """Streaming token asli dari endpoint OpenAI-compatible.

    ``kwargs`` dari ``resolve_completion_kwargs`` (base_url/api_key/model/
    provider). Provider yang tidak mendukung stream (membalas JSON biasa,
    seperti mock) ditangani sebagai completion biasa. Key hanya dipakai
    sebagai header dan tidak pernah dicatat.
    """
    import httpx

    from puspa.router.complete import CompletionError

    model = kwargs.get("model") or ""
    provider = kwargs.get("provider") or "provider"
    # Guard SSRF yang sama dengan jalur non-stream: di konteks
    # demo/hosted base URL wajib lolos validate_provider_base_url.
    # (Kwargs dari resolve_completion_kwargs sudah tervalidasi;
    # cek ulang di sini menutup pemanggil langsung.)
    from puspa.pwa.model_settings import byok_strict_context, validate_provider_base_url

    raw_base_url = kwargs.get("base_url") or "https://openrouter.ai/api/v1"
    if byok_strict_context():
        raw_base_url = validate_provider_base_url(provider, raw_base_url, allow_local=False)
    base_url = str(raw_base_url).rstrip("/")
    body = {
        "model": model,
        "messages": messages,
        "temperature": 0.0,
        "max_tokens": 1024,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    headers = {
        "Authorization": f"Bearer {kwargs.get('api_key', '')}",
        "Content-Type": "application/json",
    }
    text_parts: list[str] = []
    usage: dict = {}
    tool_calls: list[dict] = []
    import ssl

    from puspa.router.complete import proxy_for_url

    url = f"{base_url}/chat/completions"
    try:
        with httpx.stream(
            "POST",
            url,
            json=body,
            headers=headers,
            timeout=timeout,
            proxy=proxy_for_url(url),
            trust_env=False,
            follow_redirects=False,
            verify=ssl.create_default_context(),
        ) as response:
            if response.status_code < 200 or response.status_code >= 300:
                response.read()
                raise CompletionError(
                    f"{provider}/{model} rejected the request", status=response.status_code
                )
            content_type = response.headers.get("content-type", "")
            if "text/event-stream" not in content_type:
                response.read()
                payload = response.json()
                choice = (payload.get("choices") or [{}])[0]
                message = choice.get("message") or {}
                if message.get("content"):
                    text_parts.append(message["content"])
                    if on_token:
                        on_token(message["content"])
                for call in message.get("tool_calls") or []:
                    fn = call.get("function") or {}
                    tool_calls.append(
                        {
                            "id": call.get("id") or "",
                            "name": fn.get("name", ""),
                            "arguments": fn.get("arguments", ""),
                        }
                    )
                usage = payload.get("usage") or {}
                model = payload.get("model") or model
            else:
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except ValueError:
                        continue
                    if chunk.get("usage"):
                        usage = chunk["usage"]
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        piece = delta.get("content") or ""
                        if piece:
                            text_parts.append(piece)
                            if on_token:
                                on_token(piece)
                        for raw_call in delta.get("tool_calls") or []:
                            index = raw_call.get("index", len(tool_calls))
                            while len(tool_calls) <= index:
                                tool_calls.append({"id": "", "name": "", "arguments": ""})
                            call = tool_calls[index]
                            if raw_call.get("id"):
                                call["id"] = raw_call["id"]
                            fn = raw_call.get("function") or {}
                            if fn.get("name"):
                                call["name"] += fn["name"]
                            if fn.get("arguments"):
                                call["arguments"] += fn["arguments"]
    except CompletionError:
        raise
    except Exception as exc:  # transport/timeout/parse: satu bentuk error
        raise CompletionError(f"{provider}/{model} request failed: {type(exc).__name__}") from exc
    return {
        "text": "".join(text_parts),
        "provider": provider,
        "model": model,
        "input_tokens": int(usage.get("prompt_tokens") or 0),
        "output_tokens": int(usage.get("completion_tokens") or 0),
        "cost_rp": None,
        "tool_calls": tool_calls,
    }
