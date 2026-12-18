"""Executor approval (granted -> executed/failed) + router Lainnya."""

from puspa.routing.other_router import (
    Capability,
    CapabilityRegistry,
    default_registry,
    route_other,
)
from puspa.workflow.executor_service import (
    ApprovalExecutorService,
    content_hash,
    make_chat_handlers,
)


def _card(kind="read_file", target="catatan.txt", status="approved", content=None):
    content = content or {"action": kind, "request": f"baca file {target}"}
    return {
        "id": "appr-1",
        "kind": kind,
        "target": target,
        "status": status,
        "content": content,
        "content_hash": content_hash(content),
    }


def _service(**kwargs):
    handlers = make_chat_handlers(
        file_lookup=lambda name: {"content": "isi catatan"} if name == "catatan.txt" else None,
        env={},
        **kwargs,
    )
    return ApprovalExecutorService(handlers)


def test_granted_read_file_executes_real_content():
    result = _service().execute(_card(), user_id="u1")
    assert result["status"] == "executed"
    assert result["executed"] is True
    assert result["result"] == "isi catatan"
    assert result["money_moved"] is False


def test_execute_is_idempotent_handler_runs_once():
    calls = []

    def handler(card, locale=None):
        calls.append(card["id"])
        return {"executed": True, "note": "ok"}

    service = ApprovalExecutorService({"read_file": handler})
    first = service.execute(_card(), user_id="u1")
    second = service.execute(_card(), user_id="u1")
    assert len(calls) == 1
    assert first["deduplicated"] is False
    assert second["deduplicated"] is True
    assert second["status"] == "executed"


def test_claim_false_never_runs_handler():
    calls = []
    service = ApprovalExecutorService(
        {"read_file": lambda card, locale=None: calls.append(1) or {"executed": True, "note": "x"}},
        claim=lambda approval_id, user_id: False,
    )
    result = service.execute(_card(), user_id="u1")
    assert calls == []
    assert result["status"] == "failed"
    assert result["deduplicated"] is True


def test_not_granted_and_hash_mismatch_fail_without_handler():
    calls = []
    service = ApprovalExecutorService(
        {"read_file": lambda card, locale=None: calls.append(1) or {"executed": True, "note": "x"}}
    )
    pending = service.execute(_card(status="pending"), user_id="u1")
    tampered = _card()
    tampered["content"] = {"action": "read_file", "request": "baca file lain.txt"}
    changed = service.execute(tampered, user_id="u1")
    assert calls == []
    assert pending["status"] == "failed"
    assert changed["status"] == "failed"
    assert "berubah" in changed["note"]


def test_unknown_kind_and_unconnected_email_and_pay_fail_honestly():
    service = _service()
    unknown = service.execute(_card(kind="teleport"), user_id="u1")
    email = service.execute(
        _card(kind="send_email", target="a@b.com",
              content={"action": "send_email", "request": "kirim email ke a@b.com isi halo"}),
        user_id="u1",
    )
    pay = service.execute(
        _card(kind="pay_bill", target="PLN",
              content={"action": "pay_bill", "request": "bayar tagihan PLN"}),
        user_id="u1",
    )
    for result in (unknown, email, pay):
        assert result["status"] == "failed"
        assert result["executed"] is False
        assert result["money_moved"] is False
    assert "belum tersambung" in email["note"]


def test_email_sends_via_smtp_when_connected():
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            sent["host"], sent["port"] = host, port

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self):
            sent["tls"] = True

        def login(self, user, password):
            sent["login"] = user

        def send_message(self, msg):
            sent["to"] = msg["To"]
            sent["body"] = msg.get_content()

    handlers = make_chat_handlers(
        file_lookup=lambda name: None,
        env={
            "PUSPA_SMTP_HOST": "smtp.example.test",
            "PUSPA_SMTP_USER": "puspa@example.test",
            "PUSPA_SMTP_PASSWORD": "x",
        },
        smtp_factory=FakeSMTP,
    )
    service = ApprovalExecutorService(handlers)
    result = service.execute(
        _card(kind="send_email", target="a@b.com",
              content={"action": "send_email", "request": "kirim email ke a@b.com isi halo dunia"}),
        user_id="u1",
    )
    assert result["status"] == "executed"
    assert sent["to"] == "a@b.com"
    assert "halo dunia" in sent["body"]


def test_secret_file_never_opened():
    result = _service().execute(_card(target="/home/user/.env"), user_id="u1")
    assert result["status"] == "failed"
    assert "rahasia" in result["note"]


def test_other_router_safe_single_match_routes():
    result = route_other("cek harga sepatu")
    assert result.status == "routed"
    assert result.capability == "price_check"


def test_other_router_risky_needs_approval_not_execution():
    result = route_other("kirim email ke a@b.com isi halo")
    assert result.status == "approval"
    assert result.capability == "send_email"
    assert result.approval["kind"] == "send_email"
    assert result.approval["target"] == "a@b.com"


def test_other_router_unknown_asks_with_registered_only():
    result = route_other("terbangkan saya ke bulan")
    assert result.status == "ask"
    assert set(result.candidates) == set(default_registry().names())
    assert result.capability is None


def test_other_router_ambiguous_asks_with_candidates():
    registry = CapabilityRegistry(
        [
            Capability(name="alpha", label="Alpha", keywords=("sama",)),
            Capability(name="beta", label="Beta", keywords=("sama",)),
        ]
    )
    result = route_other("sama", registry=registry)
    assert result.status == "ask"
    assert set(result.candidates) == {"alpha", "beta"}


def test_other_router_empty_asks():
    assert route_other("  ").status == "ask"
