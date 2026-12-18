"""Chat persistence: owner scoping, ordering, pagination, search."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from puspa.chat.persistence import ChatError, ChatNotFoundError, ChatStore


class _Clock:
    def __init__(self):
        self.moment = datetime(2026, 12, 18, tzinfo=UTC)

    def __call__(self):
        self.moment += timedelta(seconds=1)
        return self.moment


@pytest.fixture
def store(tmp_path):
    with ChatStore(tmp_path / "chat.db", clock=_Clock()) as opened:
        yield opened


def test_create_append_and_read_in_order(store):
    conv = store.create_conversation("user-1", "Harga HP")
    first = store.append_message("user-1", conv.conversation_id, role="user", content="halo")
    second = store.append_message(
        "user-1",
        conv.conversation_id,
        role="assistant",
        content="hai",
        metadata={"model": "x"},
    )
    assert (first.seq, second.seq) == (1, 2)
    messages = store.get_messages("user-1", conv.conversation_id)
    assert [m.content for m in messages] == ["halo", "hai"]
    assert messages[1].metadata == {"model": "x"}
    assert store.get_conversation("user-1", conv.conversation_id).message_count == 2


def test_persists_across_reopen(tmp_path):
    with ChatStore(tmp_path / "chat.db") as first:
        conv = first.create_conversation("user-1", "tetap")
        first.append_message("user-1", conv.conversation_id, role="user", content="simpan")
    with ChatStore(tmp_path / "chat.db") as second:
        messages = second.get_messages("user-1", conv.conversation_id)
        assert [m.content for m in messages] == ["simpan"]


def test_other_user_sees_not_found_everywhere(store):
    conv = store.create_conversation("user-1", "rahasia")
    store.append_message("user-1", conv.conversation_id, role="user", content="isi")
    for call in (
        lambda: store.get_conversation("user-2", conv.conversation_id),
        lambda: store.get_messages("user-2", conv.conversation_id),
        lambda: store.append_message("user-2", conv.conversation_id, role="user", content="nyusup"),
        lambda: store.rename_conversation("user-2", conv.conversation_id, "x"),
        lambda: store.delete_conversation("user-2", conv.conversation_id),
    ):
        with pytest.raises(ChatNotFoundError):
            call()
    assert store.list_conversations("user-2") == []
    assert store.search_messages("user-2", "isi") == []


def test_pagination_cursors(store):
    conv = store.create_conversation("user-1")
    for number in range(1, 8):
        store.append_message("user-1", conv.conversation_id, role="user", content=f"pesan {number}")
    newest = store.get_messages("user-1", conv.conversation_id, limit=3)
    assert [m.seq for m in newest] == [5, 6, 7]
    older = store.get_messages("user-1", conv.conversation_id, limit=3, before_seq=newest[0].seq)
    assert [m.seq for m in older] == [2, 3, 4]
    forward = store.get_messages("user-1", conv.conversation_id, limit=2, after_seq=4)
    assert [m.seq for m in forward] == [5, 6]


def test_list_order_rename_delete_and_search(store):
    first = store.create_conversation("user-1", "pertama")
    second = store.create_conversation("user-1", "kedua")
    store.append_message("user-1", first.conversation_id, role="user", content="cari harga")
    listed = store.list_conversations("user-1")
    assert listed[0].conversation_id == first.conversation_id  # recently active first
    renamed = store.rename_conversation("user-1", second.conversation_id, "baru")
    assert renamed.title == "baru"
    assert [m.content for m in store.search_messages("user-1", "harga")] == ["cari harga"]
    assert store.search_messages("user-1", "%") == []  # LIKE wildcards are literal
    assert store.delete_conversation("user-1", first.conversation_id) is True
    with pytest.raises(ChatNotFoundError):
        store.get_messages("user-1", first.conversation_id)


def test_validation(store):
    conv = store.create_conversation("user-1")
    with pytest.raises(ChatError):
        store.append_message("user-1", conv.conversation_id, role="hacker", content="x")
    with pytest.raises(ChatError):
        store.append_message("user-1", conv.conversation_id, role="user", content="  ")
    with pytest.raises(ChatError):
        store.append_message(
            "user-1",
            conv.conversation_id,
            role="user",
            content="x",
            metadata={"blob": "y" * 20_000},
        )
