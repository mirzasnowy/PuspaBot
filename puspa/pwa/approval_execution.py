"""Eksekusi nyata sesudah kartu persetujuan disetujui (Setuju).

Aturan jujurnya sederhana:

- Tolak tidak pernah sampai ke modul ini; pemanggil hanya
  memanggil executor sesudah Setuju terverifikasi hash-nya.
- ``completed`` hanya untuk aksi yang benar-benar selesai di sini.
- Aksi yang belum punya jalur aman (bayar tagihan, tool model yang
  tidak dikenal, baca path filesystem server) berakhir ``failed``
  dengan alasan polos — tidak pernah mengaku terlaksana.
- Kirim email tanpa konektor pengiriman hanya menyiapkan draf
  persisten milik user dan berakhir ``approved`` (disetujui, draf
  siap, belum terkirim). Bila ``draft_sender`` terpasang, draf yang
  sama benar-benar dikirim lewat jalur approval draf yang ada dan
  hasilnya ``completed``.
- Uang tidak pernah bergerak dari modul ini (``money_moved`` selalu
  False): pembayaran butuh konektor pembayaran + batas belanja
  yang dinaikkan user, dua-duanya belum ada di jalur chat.

Executor yang aman dan nyata hari ini:

- ``memory_recall`` (tool model): baca fakta memori aktif milik
  user sendiri yang cocok dengan query.
- ``read_file``: hanya file hasil generate milik user itu sendiri
  (dicari dari nama file), pratinjau terbatas. Path filesystem
  server tidak pernah dibaca.
- ``send_email``: draf persisten (+ kirim nyata bila sender ada).
"""

from __future__ import annotations

import os
import re

__all__ = ["execute_approved_card"]

_EMAIL_RE = re.compile(r"^[\w.+-]+@[\w-]+(?:\.[\w-]+)+$")
_MAX_PREVIEW = 2000


def _result(status, *, executed, outcome, note, result=None, prepared=False):
    return {
        "status": status,
        "execution": {
            "simulated": False,
            "demo": False,
            "prepared": prepared,
            "executed": executed,
            "money_moved": False,
            "outcome": outcome,
            "note": note,
            "result": result or {},
        },
    }


def _note(locale, id_text, en_text):
    return en_text if locale == "en" else id_text


def _memory_recall(user_id, arguments, *, dsn, memory_recall, locale):
    if not isinstance(arguments, dict) or set(arguments) != {"query"}:
        return _result(
            "failed",
            executed=False,
            outcome="invalid_arguments",
            note=_note(
                locale,
                "Gagal: argumen memory_recall tidak valid, tidak ada yang dijalankan.",
                "Failed: invalid memory_recall arguments; nothing was run.",
            ),
        )
    query = arguments["query"]
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 500:
        return _result(
            "failed",
            executed=False,
            outcome="invalid_arguments",
            note=_note(
                locale,
                "Gagal: query memory_recall harus 1-500 karakter.",
                "Failed: memory_recall query must be 1-500 characters.",
            ),
        )
    if memory_recall is not None:
        facts_result = memory_recall(user_id, arguments)
        if not facts_result.get("ok"):
            return _result(
                "failed",
                executed=False,
                outcome="memory_recall_failed",
                note=_note(
                    locale,
                    "Gagal membaca memori. Tidak ada aksi lain yang dijalankan.",
                    "Failed to read memory. Nothing else was run.",
                ),
            )
        facts = facts_result.get("facts") or []
    else:
        from puspa.pwa.memory_api import MemoryReadService

        rows = MemoryReadService(dsn=dsn).list_facts(user_id, status="active", limit=50)["facts"]
        words = {w for w in query.lower().split() if len(w) > 3}
        facts = []
        for row in rows:
            text = str(row.get("text") or row.get("content") or "")
            if not text:
                continue
            if words and not any(w in text.lower() for w in words):
                continue
            facts.append(
                {
                    "category": str(row.get("category") or row.get("key") or "")[:120],
                    "text": text[:2000],
                }
            )
            if len(facts) >= 5:
                break
    return _result(
        "completed",
        executed=True,
        outcome="memory_recalled",
        note=_note(
            locale,
            f"Selesai: {len(facts)} fakta memori milikmu dibaca.",
            f"Done: {len(facts)} of your memory facts were read.",
        ),
        result={"facts": facts[:5]},
    )


def _read_generated_file(user_id, target, *, dsn, locale):
    filename = os.path.basename(str(target or "").strip())
    if not filename:
        return _result(
            "failed",
            executed=False,
            outcome="invalid_target",
            note=_note(
                locale,
                "Gagal: nama file kosong, tidak ada yang dibaca.",
                "Failed: empty file name; nothing was read.",
            ),
        )
    from puspa.pwa.demo_backend import GeneratedFileStore

    stored = GeneratedFileStore(dsn).find_by_filename(user_id, filename)
    if stored is None:
        # Path server (/tmp/..., /etc/...) tidak pernah dibaca dari
        # chat, walau user menyetujui kartu: kartu bisa lahir dari
        # tool-call model, dan filesystem server bukan milik user.
        return _result(
            "failed",
            executed=False,
            outcome="file_not_available",
            note=_note(
                locale,
                "Gagal: file itu bukan file hasil Puspa milikmu, jadi tidak "
                "dibaca. Path di server tidak pernah dibuka dari chat.",
                "Failed: that is not one of your Puspa-generated files, so it "
                "was not read. Server paths are never opened from chat.",
            ),
        )
    content = str(stored.get("content") or "")
    return _result(
        "completed",
        executed=True,
        outcome="file_read",
        note=_note(
            locale,
            f"Selesai: file {stored['filename']} milikmu dibaca.",
            f"Done: your file {stored['filename']} was read.",
        ),
        result={
            "filename": stored["filename"],
            "mime_type": stored.get("mime_type"),
            "preview": content[:_MAX_PREVIEW],
            "truncated": len(content) > _MAX_PREVIEW,
            "download_url": stored.get("download_url"),
        },
    )


def _send_email(user_id, card, *, dsn, draft_sender, locale):
    content = card.get("content") or {}
    target = str(card.get("target") or "").strip()
    request = str(content.get("request") or content.get("summary") or "").strip()
    if not _EMAIL_RE.match(target):
        return _result(
            "failed",
            executed=False,
            outcome="invalid_recipient",
            note=_note(
                locale,
                "Gagal: alamat email tujuan tidak valid, tidak ada yang dikirim.",
                "Failed: invalid recipient email; nothing was sent.",
            ),
        )
    if not request:
        return _result(
            "failed",
            executed=False,
            outcome="empty_request",
            note=_note(
                locale,
                "Gagal: isi email kosong, tidak ada yang dikirim.",
                "Failed: empty email request; nothing was sent.",
            ),
        )
    smtp_host = os.environ.get("PUSPA_SMTP_HOST", "")
    smtp_from = os.environ.get("PUSPA_SMTP_FROM", os.environ.get("PUSPA_SMTP_USER", ""))
    if smtp_host and smtp_from:
        import smtplib
        from email.message import EmailMessage
        body_match = re.search(r"\bisi(?:nya)?\b\s*[:]?\s*(.+)", request, re.IGNORECASE | re.DOTALL)
        msg = EmailMessage()
        msg["From"] = smtp_from
        msg["To"] = target
        msg["Subject"] = "Pesan dari Puspa" if locale != "en" else "Message from Puspa"
        msg.set_content((body_match.group(1).strip() if body_match else request)[:8000])
        with smtplib.SMTP(smtp_host, int(os.environ.get("PUSPA_SMTP_PORT", "587")), timeout=20) as smtp:
            smtp.starttls()
            smtp_user = os.environ.get("PUSPA_SMTP_USER", "")
            smtp_pass = os.environ.get("PUSPA_SMTP_PASSWORD", "")
            if smtp_user and smtp_pass:
                smtp.login(smtp_user, smtp_pass)
            smtp.send_message(msg)
        return _result("completed", executed=True, outcome="email_sent",
                       note=_note(locale, f"Selesai: email ke {target} terkirim.",
                                  f"Done: email to {target} was sent."),
                       result={"recipient": target})
    from puspa.drafting import DraftingService, PostgresDraftStore
    from puspa.memory.facts import PostgresFactStore

    service = DraftingService(
        dsn, draft_store=PostgresDraftStore(dsn), fact_store=PostgresFactStore(dsn)
    )
    draft = service.draft(
        str(user_id), kind="email", brief=request[:10000], recipient=target, channel="email"
    )
    if draft_sender is None:
        return _result(
            "approved",
            executed=False,
            prepared=True,
            outcome="draft_prepared_not_sent",
            note=_note(
                locale,
                "Draf email dibuat dan tersimpan, tapi belum terkirim: "
                "konektor pengiriman email belum terpasang di instance ini.",
                "Email draft created and saved, but not sent yet: no email "
                "delivery connector is wired into this instance.",
            ),
            result={"draft_id": draft.id, "recipient": target},
        )
    approval = service.approve_draft(draft.id, user_id=str(user_id))
    sent = service.send_draft(
        draft.id, user_id=str(user_id), approval_id=approval.id, sender=draft_sender
    )
    return _result(
        "completed",
        executed=True,
        prepared=True,
        outcome="email_sent",
        note=_note(
            locale,
            f"Selesai: email ke {target} terkirim.",
            f"Done: email to {target} was sent.",
        ),
        result={"draft_id": draft.id, "recipient": target, "delivery": sent.get("delivery")},
    )


def execute_approved_card(
    card: dict,
    user_id,
    *,
    dsn=None,
    locale: str | None = None,
    memory_recall=None,
    draft_sender=None,
) -> dict:
    """Jalankan satu kartu yang sudah disetujui. Kembalikan
    ``{"status", "execution"}``; status akhir kartu adalah status
    ini (completed / approved / failed), bukan sekadar "approved".

    Pengecualian dari executor ditangkap pemanggil dan dicatat
    sebagai failed; fungsi ini sendiri mengembalikan failed jujur
    untuk aksi yang tidak punya jalur aman."""
    kind = str(card.get("kind") or "")
    content = card.get("content") or {}
    action = str(content.get("action") or kind)
    try:
        if kind == "model_tool_call":
            tool = str(content.get("tool") or card.get("target") or "")
            arguments = content.get("arguments")
            if tool == "memory_recall":
                return _memory_recall(
                    user_id, arguments, dsn=dsn, memory_recall=memory_recall, locale=locale
                )
            if tool == "read_file":
                target = ""
                if isinstance(arguments, dict):
                    target = str(arguments.get("path") or arguments.get("filename") or "")
                return _read_generated_file(
                    user_id, target or card.get("target"), dsn=dsn, locale=locale
                )
            return _result(
                "failed",
                executed=False,
                outcome="tool_not_available",
                note=_note(
                    locale,
                    f"Gagal: tool {tool or 'itu'} belum punya jalur eksekusi aman "
                    "di chat, jadi tidak dijalankan.",
                    f"Failed: tool {tool or 'that'} has no safe execution path "
                    "in chat yet, so it was not run.",
                ),
            )
        if action == "read_file" or kind == "read_file":
            return _read_generated_file(user_id, card.get("target"), dsn=dsn, locale=locale)
        if action == "send_email" or kind == "send_email":
            return _send_email(
                user_id, card, dsn=dsn, draft_sender=draft_sender, locale=locale
            )
        if action == "pay_bill" or kind == "pay_bill":
            return _result(
                "failed",
                executed=False,
                outcome="payment_not_available",
                note=_note(
                    locale,
                    "Gagal: pembayaran belum bisa dijalankan dari chat dan "
                    "batas belanja otomatis Rp0. Tidak ada uang bergerak.",
                    "Failed: payment cannot run from chat yet and the automatic "
                    "spending limit is Rp0. No money moved.",
                ),
            )
        return _result(
            "failed",
            executed=False,
            outcome="action_not_available",
            note=_note(
                locale,
                "Gagal: aksi pada kartu ini belum punya jalur eksekusi aman, "
                "jadi tidak dijalankan.",
                "Failed: this card's action has no safe execution path yet, "
                "so it was not run.",
            ),
        )
    except Exception:
        # Detail pengecualian tidak bocor ke kartu (bisa berisi path /
        # pesan provider); status failed + alasan polos saja. Audit
        # pemanggil mencatat outcome-nya.
        return _result(
            "failed",
            executed=False,
            outcome="execution_error",
            note=_note(
                locale,
                "Gagal saat menjalankan aksi. Tidak ada yang mengaku selesai; "
                "coba lagi lewat permintaan baru.",
                "Failed while running the action. Nothing claims success; "
                "try again with a new request.",
            ),
        )
