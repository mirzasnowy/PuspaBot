"""Default workflow executor: labelled fixture data, no live HTTP.

Split out of ``puspa.workflow.runner`` (size ratchet); re-exported
there as ``executor_fixture``.
"""

from __future__ import annotations

from puspa.workflow import approvals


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

    return {
        "check_bill": check_bill,
        "compare_prices": compare_price,
        "watch_prices": watch_price,
        "search_email": lambda kata_key: {"success": True, "email": [], "source": "fixture"},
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
