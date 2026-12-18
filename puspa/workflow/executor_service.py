"""Eksekusi aksi yang sudah disetujui user (granted -> executed/failed).

Satu jalur untuk semua kartu persetujuan chat/workflow:

- Hanya status ``granted``/``approved`` yang boleh jalan. Status lain
  gagal jujur, handler tidak disentuh.
- Isi kartu diverifikasi ulang terhadap ``content_hash`` tersimpan
  sebelum handler jalan. Isi berubah = persetujuan batal, gagal.
- Idempoten: satu approval id + hash hanya dieksekusi sekali. Panggilan
  ulang mengembalikan hasil tersimpan (``deduplicated=True``), handler
  tidak jalan lagi. Pemanggil dengan store persisten bisa menyerahkan
  ``claim`` atomik (mis. UPDATE ... WHERE status='approved') supaya
  jaminan yang sama berlaku antar proses.
- Hanya ``kind`` yang terdaftar yang jalan. Kind tak dikenal, jalur
  yang belum tersambung (SMTP kosong, provider bayar belum ada), atau
  handler yang melempar error = ``failed`` jujur, bukan sukses palsu.
  Uang tidak pernah bergerak dari modul ini.

Handler adalah callable ``(card, locale) -> dict`` dengan kunci
``executed`` (bool), ``note`` (str), dan opsional ``result``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections.abc import Callable, Mapping
from pathlib import Path

__all__ = [
    "ApprovalExecutorService",
    "content_hash",
    "make_chat_handlers",
    "make_email_handler",
    "make_pay_bill_handler",
    "make_read_file_handler",
]

#: Status yang berarti user sudah menyetujui isi persis kartu ini.
GRANTED_STATUSES = frozenset({"granted", "approved"})

_SECRET_MARKERS = (
    ".env",
    "secret",
    "credential",
    ".pem",
    ".key",
    "id_rsa",
    "/.ssh",
    "password",
)

#: File server yang boleh dibaca di mode showcase (publik, bukan rahasia).
_PUBLIC_FILES = frozenset({"/etc/hostname", "/etc/os-release"})


def content_hash(content: Mapping) -> str:
    """Hash isi persis kartu (JSON kanonis sha256, sama dengan kartu chat)."""
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _result(
    *,
    executed: bool,
    note: str,
    card: Mapping,
    result: str | None = None,
    deduplicated: bool = False,
) -> dict:
    out = {
        "status": "executed" if executed else "failed",
        "executed": executed,
        "failed": not executed,
        "note": note,
        "simulated": False,
        "demo": False,
        "money_moved": False,
        "content_hash": card.get("content_hash"),
        "idempotency_key": f"approval:{card.get('id')}:{card.get('content_hash')}",
        "deduplicated": deduplicated,
    }
    if result is not None:
        out["result"] = result
    return out


class ApprovalExecutorService:
    """Jalankan kartu yang sudah granted, sekali saja, atau gagal jujur.

    ``handlers``: peta kind -> handler. Hanya kind di peta ini yang
    bisa jalan; sisanya failed.
    ``claim``: callable opsional ``(approval_id, user_id) -> bool``
    yang mengklaim eksekusi secara atomik di store persisten.
    Mengembalikan False berarti sudah diklaim proses lain: handler
    tidak jalan dan hasilnya failed-deduplicated.
    ``hash_fn``: fungsi hash isi kartu pemilik store (kartu workflow
    dan kartu chat memakai kanonisasi yang sama-sama sha256 tapi
    pemisah JSON berbeda; serahkan fungsi milik store itu).
    """

    def __init__(
        self,
        handlers: Mapping[str, Callable] | None = None,
        *,
        claim: Callable | None = None,
        hash_fn: Callable[[Mapping], str] = content_hash,
    ):
        self._handlers: dict[str, Callable] = dict(handlers or {})
        self._claim = claim
        self._hash_fn = hash_fn
        self._lock = threading.Lock()
        self._done: dict[str, dict] = {}

    def register(self, kind: str, handler: Callable) -> None:
        self._handlers[str(kind)] = handler

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset(self._handlers)

    def execute(self, card: Mapping, *, user_id=None, locale: str | None = None) -> dict:
        """Eksekusi satu kartu granted. Selalu kembalikan dict hasil
        berstatus ``executed``/``failed``; tidak pernah melempar."""
        en = locale == "en"
        card = dict(card or {})
        status = str(card.get("status") or "")
        if status not in GRANTED_STATUSES:
            return _result(
                executed=False,
                card=card,
                note=(
                    f"Approval is {status or 'unknown'}, not granted. Nothing was run."
                    if en
                    else f"Persetujuan berstatus {status or 'tidak dikenal'}, "
                    "belum disetujui. Tidak ada aksi yang dijalankan."
                ),
            )
        content = card.get("content") or {}
        if not isinstance(content, Mapping) or self._hash_fn(content) != card.get("content_hash"):
            return _result(
                executed=False,
                card=card,
                note=(
                    "Card content changed after approval, so the approval is void. "
                    "Nothing was run; ask for a new card."
                    if en
                    else "Isi kartu berubah setelah disetujui, jadi persetujuan batal. "
                    "Tidak ada aksi yang dijalankan; minta kartu baru."
                ),
            )
        key = f"{card.get('id')}:{card.get('content_hash')}"
        with self._lock:
            prior = self._done.get(key)
        if prior is not None:
            return {**prior, "deduplicated": True}
        if self._claim is not None and not self._claim(card.get("id"), user_id):
            return _result(
                executed=False,
                card=card,
                deduplicated=True,
                note=(
                    "This approval was already claimed for execution. It is not run again."
                    if en
                    else "Persetujuan ini sudah diklaim untuk dijalankan. "
                    "Tidak dijalankan ulang."
                ),
            )
        handler = self._handlers.get(str(card.get("kind") or ""))
        if handler is None:
            outcome = _result(
                executed=False,
                card=card,
                note=(
                    "This action has no executor yet, so nothing was run."
                    if en
                    else "Aksi ini belum punya eksekutor, jadi belum dijalankan."
                ),
            )
        else:
            try:
                raw = handler(card, locale) or {}
            except Exception as exc:  # kegagalan terlihat, bukan sukses palsu
                raw = {
                    "executed": False,
                    "note": (
                        f"Failed to run: {type(exc).__name__}."
                        if en
                        else f"Gagal dijalankan: {type(exc).__name__}."
                    ),
                }
            outcome = _result(
                executed=bool(raw.get("executed")),
                card=card,
                note=str(raw.get("note") or ""),
                result=raw.get("result"),
            )
        with self._lock:
            # Balapan dua thread: yang selesai duluan yang tercatat.
            prior = self._done.setdefault(key, outcome)
        if prior is not outcome:
            return {**prior, "deduplicated": True}
        return outcome


# ---------------------------------------------------------------- handler


def make_read_file_handler(*, file_lookup: Callable, showcase: bool = False) -> Callable:
    """Baca file buatan user di Puspa, atau file server yang aman.

    ``file_lookup(filename) -> dict|None`` mencari file milik user
    (punya ``content``). File rahasia tidak pernah dibuka; di mode
    showcase file server selain daftar publik tidak dibuka.
    """

    def handler(card: Mapping, locale: str | None = None) -> dict:
        en = locale == "en"
        target = str(card.get("target") or "")
        name = Path(target).name
        generated = file_lookup(name) if name else None
        if generated is not None:
            return {
                "executed": True,
                "result": str(generated.get("content") or "")[:4000],
                "note": f"Read file {name}." if en else f"File {name} dibaca.",
            }
        if any(marker in target.lower() for marker in _SECRET_MARKERS):
            return {
                "executed": False,
                "note": "Secret files are not opened." if en else "File rahasia tidak dibuka.",
            }
        if showcase and target not in _PUBLIC_FILES:
            return {
                "executed": False,
                "note": (
                    "Server files are not opened in the public demo. "
                    "Your Puspa files can be read."
                    if en
                    else "Di demo publik file server tidak dibuka. "
                    "File buatanmu di Puspa bisa dibaca."
                ),
            }
        path = Path(target)
        if not target or not path.is_file():
            return {
                "executed": False,
                "note": f"File {target} not found." if en else f"File {target} tidak ditemukan.",
            }
        return {
            "executed": True,
            "result": path.read_text(encoding="utf-8", errors="replace")[:4000],
            "note": f"Read file {target}." if en else f"File {target} dibaca.",
        }

    return handler


def make_email_handler(*, env: Mapping | None = None, smtp_factory: Callable | None = None) -> Callable:
    """Kirim email lewat SMTP server bila terpasang; selain itu gagal jujur.

    Butuh ``PUSPA_SMTP_HOST`` dan pengirim (``PUSPA_SMTP_FROM`` atau
    ``PUSPA_SMTP_USER``). Tanpa itu tidak ada email yang diklaim terkirim.
    """

    def handler(card: Mapping, locale: str | None = None) -> dict:
        en = locale == "en"
        cfg = os.environ if env is None else env
        host = str(cfg.get("PUSPA_SMTP_HOST") or "")
        user = str(cfg.get("PUSPA_SMTP_USER") or "")
        password = str(cfg.get("PUSPA_SMTP_PASSWORD") or "")
        sender = str(cfg.get("PUSPA_SMTP_FROM") or user)
        target = str(card.get("target") or "")
        if not (host and sender) or "@" not in target:
            return {
                "executed": False,
                "note": (
                    "Email is not connected on this server yet, so nothing was sent."
                    if en
                    else "Email belum tersambung di server ini, jadi belum terkirim. "
                    "Pasang SMTP di Pengaturan server dulu."
                ),
            }
        request_text = str((card.get("content") or {}).get("request") or "")
        body_match = re.search(r"\bisi(?:nya)?\b\s*[: ]\s*(.+)", request_text, re.I | re.S)
        body = body_match.group(1).strip() if body_match else request_text
        from email.message import EmailMessage

        msg = EmailMessage()
        msg["From"] = sender
        msg["To"] = target
        msg["Subject"] = "Message from Puspa" if en else "Pesan dari Puspa"
        msg.set_content(body[:8000])
        if smtp_factory is None:
            import smtplib

            factory = smtplib.SMTP
        else:
            factory = smtp_factory
        port = int(cfg.get("PUSPA_SMTP_PORT") or 587)
        with factory(host, port, timeout=20) as smtp:
            smtp.starttls()
            if user and password:
                smtp.login(user, password)
            smtp.send_message(msg)
        return {
            "executed": True,
            "note": f"Email sent to {target}." if en else f"Email terkirim ke {target}.",
        }

    return handler


def make_pay_bill_handler() -> Callable:
    """Bayar tagihan: provider bayar belum tersambung, selalu gagal jujur."""

    def handler(card: Mapping, locale: str | None = None) -> dict:
        en = locale == "en"
        return {
            "executed": False,
            "note": (
                "Payment is not connected yet, so no money moved."
                if en
                else "Pembayaran belum tersambung ke provider bayar, jadi uang "
                "tidak bergerak. Cek tagihan bisa, bayar belum."
            ),
        }

    return handler


def make_chat_handlers(
    *,
    file_lookup: Callable,
    showcase: bool = False,
    memory_recall: Callable | None = None,
    env: Mapping | None = None,
    smtp_factory: Callable | None = None,
) -> dict[str, Callable]:
    """Handler kartu chat yang benar-benar ada jalurnya.

    ``model_tool_call`` hanya menjalankan ``memory_recall`` (baca
    memori user sendiri) bila callable-nya diserahkan; tool lain
    gagal jujur. Kind di luar peta ini tidak terdaftar sama sekali.
    """
    handlers: dict[str, Callable] = {
        "read_file": make_read_file_handler(file_lookup=file_lookup, showcase=showcase),
        "send_email": make_email_handler(env=env, smtp_factory=smtp_factory),
        "pay_bill": make_pay_bill_handler(),
    }

    def model_tool_call(card: Mapping, locale: str | None = None) -> dict:
        en = locale == "en"
        content = card.get("content") or {}
        tool = str(content.get("tool") or card.get("target") or "")
        if tool == "memory_recall" and memory_recall is not None:
            result = memory_recall(content.get("arguments") or {})
            if result.get("ok"):
                facts = "; ".join(f["text"] for f in result.get("facts", [])) or "-"
                return {
                    "executed": True,
                    "result": facts,
                    "note": "Memory read." if en else "Memori dibaca.",
                }
            return {"executed": False, "note": str(result.get("error") or "Memori gagal dibaca.")}
        return {
            "executed": False,
            "note": (
                f"Tool {tool} has no chat executor yet, so nothing was run."
                if en
                else f"Tool {tool} belum punya eksekutor di chat, jadi belum dijalankan."
            ),
        }

    handlers["model_tool_call"] = model_tool_call
    return handlers
