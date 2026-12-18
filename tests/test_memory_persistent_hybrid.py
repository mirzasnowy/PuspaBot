"""Durable working memory, mandatory commit wiring, hybrid recall.

ChatGPT memory Part 1-2: working-memory slots survive a restart
(migration 0051), a database-backed turn cannot complete without
committing (conservative extraction plus outcome, retry/dead queue
already covered in test_memory_commit_turn), and recall fuses SQL,
lexical FTS, vector, graph and rerank with per-signal fallback.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from puspa.memory.commit_turn import CommitTurnError, MemoryRetryQueue, make_turn_committer
from puspa.memory.durable import MemoryDurableStore
from puspa.memory.facts import MemoryFactStore, record_fact
from puspa.memory.hybrid import fuse_rankings, hybrid_retrieve
from puspa.memory.persistent_working import PersistentWorkingMemory, note_turn_items
from puspa.memory.turn_extraction import extract_turn_items
from puspa.turns.config import TurnConfig
from puspa.turns.loop import TurnLoop
from puspa.turns.messages import InternalMessage
from puspa.turns.turn_api import ModelReply

NOW = datetime(2026, 12, 18, 6, 0, tzinfo=UTC)


def _user_id():
    return str(uuid.uuid4())


# ----------------------------------------------------------------------
# Durable working memory
# ----------------------------------------------------------------------


def test_working_memory_survives_restart(test_dsn):
    user_id = _user_id()
    first = PersistentWorkingMemory(user_id, dsn=test_dsn, fact_store=MemoryFactStore())
    first.add("preference:kopi", "Saya lebih suka kopi tanpa gula", attention=0.8, now=NOW)
    first.add("fact:home", "Saya tinggal di Tangerang", attention=0.7, now=NOW)

    # A new instance is a restart: same slots, same order, decay clock kept.
    second = PersistentWorkingMemory(user_id, dsn=test_dsn, fact_store=MemoryFactStore())
    live = second.live_items(now=NOW + timedelta(seconds=30))
    assert [item["key"] for item in live] == ["preference:kopi", "fact:home"]
    assert live[0]["content"] == "Saya lebih suka kopi tanpa gula"

    # Another user sees none of it.
    other = PersistentWorkingMemory(_user_id(), dsn=test_dsn, fact_store=MemoryFactStore())
    assert other.live_items(now=NOW) == []


def test_working_memory_decay_and_drop_are_durable(test_dsn):
    user_id = _user_id()
    memory = PersistentWorkingMemory(user_id, dsn=test_dsn, fact_store=MemoryFactStore())
    memory.add("weak", "hal kecil yang cepat lupa", attention=0.1, now=NOW)
    memory.add("strong", "hal penting yang dipegang", attention=0.9, now=NOW)

    later = NOW + timedelta(minutes=20)
    assert [item["key"] for item in memory.live_items(now=later)] == ["strong"]
    # The sweep landed in the table, not just in RAM.
    reopened = PersistentWorkingMemory(user_id, dsn=test_dsn, fact_store=MemoryFactStore())
    assert [item["key"] for item in reopened.live_items(now=later)] == ["strong"]
    assert reopened.drop("strong") is True
    assert (
        PersistentWorkingMemory(user_id, dsn=test_dsn, fact_store=MemoryFactStore()).live_items(
            now=later
        )
        == []
    )


def test_working_memory_rehearsal_promotes_and_frees_slot_durably(test_dsn):
    user_id = _user_id()
    facts = MemoryFactStore()
    memory = PersistentWorkingMemory(user_id, dsn=test_dsn, fact_store=facts)
    memory.add("preference:kopi", "Saya lebih suka kopi tanpa gula", attention=0.8, now=NOW)
    result = {}
    for step in range(3):
        result = memory.rehearse("preference:kopi", now=NOW + timedelta(seconds=step))
    assert result["promoted"] is True
    # Promotion is a proposal, never silently active.
    stored = facts.list_user(user_id)
    assert stored and stored[0]["status"] == "proposed"
    reopened = PersistentWorkingMemory(user_id, dsn=test_dsn, fact_store=facts)
    assert reopened.live_items(now=NOW) == []


def test_working_memory_promotion_failure_keeps_slot(test_dsn):
    user_id = _user_id()

    def broken_promoter(_user_id, _item, _now):
        raise RuntimeError("fact store down")

    memory = PersistentWorkingMemory(user_id, dsn=test_dsn, promoter=broken_promoter)
    memory.add("fact:home", "Saya tinggal di Tangerang", attention=0.9, now=NOW)
    result = {}
    for step in range(3):
        result = memory.rehearse("fact:home", now=NOW + timedelta(seconds=step))
    assert result["promoted"] is False
    assert result["promotion_refused"]["verdict"] == "error"
    assert memory.get("fact:home", now=NOW) is not None


def test_note_turn_items_refreshes_instead_of_duplicating(test_dsn):
    user_id = _user_id()
    items = [
        {"entry_class": "preference", "key": "preference:kopi", "text": "Suka kopi pahit"},
        {"entry_class": "outcome", "key": "outcome:ok", "text": "Sudah dicatat."},
    ]
    note_turn_items(user_id, items, dsn=test_dsn, now=NOW)
    snapshot = note_turn_items(user_id, items, dsn=test_dsn, now=NOW)
    assert sorted(item["key"] for item in snapshot) == ["outcome:ok", "preference:kopi"]
    assert snapshot[0]["key"] == "preference:kopi"  # higher attention held stronger


# ----------------------------------------------------------------------
# Conservative extraction
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["Hello", "Apa kabar?", "Tolong buatkan ringkasan artikel ini", "oke sip"],
)
def test_extraction_invents_nothing_from_plain_chat(text):
    assert extract_turn_items([InternalMessage.user(text)]) == []


def test_extraction_reads_only_explicit_markers_in_last_user_message():
    history = [
        InternalMessage.user("Nama saya Bukan Nero"),
        InternalMessage.assistant("Halo."),
        InternalMessage.user(
            "Nama saya Nero. Saya lebih suka kopi tanpa gula. "
            "Bukan teh, tapi kopi. Tolong ingatkan saya besok."
        ),
    ]
    items = extract_turn_items(history)
    assert [item["entry_class"] for item in items] == ["fact", "preference", "correction"]
    assert items[0]["key"] == "fact:name"
    assert all(item["source"] == "user_stated" for item in items)


# ----------------------------------------------------------------------
# Mandatory committer wiring
# ----------------------------------------------------------------------


def _fake_model(entry, wire_messages, tools):
    return ModelReply(text="Siap, sudah saya catat.", input_tokens=10, output_tokens=5)


def test_turn_loop_wires_committer_automatically_with_dsn(test_dsn):
    assert TurnLoop(model_call=_fake_model, dsn=test_dsn).turn_committer is not None
    # Explicit opt-out and no-store loops stay uncommitted, on purpose.
    assert (
        TurnLoop(model_call=_fake_model, dsn=test_dsn, turn_committer=False).turn_committer is None
    )
    assert TurnLoop(model_call=_fake_model).turn_committer is None


def test_database_turn_commits_extraction_outcome_and_working_memory(test_dsn):
    user_id = _user_id()
    loop = TurnLoop(model_call=_fake_model, config=TurnConfig(), dsn=test_dsn)
    result = loop.run_turn(
        [InternalMessage.user("Saya lebih suka kopi tanpa gula")],
        user_id=user_id,
        task_id="task-mandatory-1",
    )
    assert result.status == "completed"
    working = PersistentWorkingMemory(user_id, dsn=test_dsn)
    keys = [item["key"] for item in working.live_items()]
    assert any(key.startswith("preference:") for key in keys)
    assert any(key.startswith("outcome:") for key in keys)


def test_turn_without_user_skips_commit_visibly(test_dsn):
    loop = TurnLoop(model_call=_fake_model, config=TurnConfig(), dsn=test_dsn)
    result = loop.run_turn([InternalMessage.user("Hello")], task_id="task-no-user")
    assert result.status == "completed"
    assert any(event["type"] == "turn_commit_skipped" for event in loop.event_memory())


def test_committer_working_memory_failure_fails_the_turn():
    user_id = _user_id()

    def broken_note(_user_id, _items, _agent_id):
        raise RuntimeError("working table down")

    committer = make_turn_committer(
        ledger=_FakeLedger(),
        durable_store=MemoryDurableStore(),
        fact_store=MemoryFactStore(),
        retry_queue=MemoryRetryQueue(),
        working_memory=broken_note,
    )
    with pytest.raises(CommitTurnError, match="working memory failed"):
        committer(
            user_id=user_id,
            task_id="task-wm-fail",
            agent_id="puspa",
            reply_text="Siap.",
            history=[InternalMessage.user("Saya suka kopi")],
        )


class _FakeLedger:
    def __init__(self):
        self.events = []

    def append_event(self, *, task_id, agent_id, event_type, content, **kwargs):
        event = {"id": str(uuid.uuid4()), "task_id": task_id, "content": dict(content)}
        self.events.append(event)
        return event


# ----------------------------------------------------------------------
# Hybrid retrieval
# ----------------------------------------------------------------------


def _fact(fid, key, content, status="active"):
    return {
        "id": fid,
        "key": key,
        "content": content,
        "status": status,
        "valid_from": NOW,
        "created_at": NOW,
    }


def test_hybrid_fuses_signals_and_reranks():
    facts = [
        _fact("1", "preference:kopi", "Saya lebih suka kopi tanpa gula"),
        _fact("2", "fact:home", "Saya tinggal di Tangerang"),
        _fact("3", "preference:teh", "Teh manis untuk tamu", status="superseded"),
    ]
    episodes = [
        {"id": "e1", "type": "chat", "content": "Membeli biji kopi di pasar", "created_at": NOW}
    ]
    working = [
        {
            "key": "commitment:besok",
            "content": "Ingatkan soal kopi besok pagi",
            "retention": 0.8,
            "last_touched_at": NOW,
        }
    ]
    outcome = hybrid_retrieve(
        _user_id(),
        "kopi tanpa gula",
        facts=facts,
        episodes=episodes,
        working_items=working,
        limit=5,
    )
    assert outcome["results"], outcome
    top = outcome["results"][0]
    assert top["evidence_id"] == "1"
    assert top["signals"]["lexical"] is not None
    assert top["rerank_score"] is not None
    assert "rerank" in outcome["signals_used"]
    # Superseded facts never surface.
    assert all(result["evidence_id"] != "3" for result in outcome["results"])


def test_hybrid_graph_reaches_two_hop_memory():
    facts = [
        _fact("1", "fact:kerja", "Nero bekerja dengan Budi di Jakarta"),
        _fact("2", "fact:budi", "Budi suka memancing di danau"),
    ]
    outcome = hybrid_retrieve(
        _user_id(), "Nero Jakarta", facts=facts, episodes=[], working_items=[], limit=5
    )
    by_id = {result["evidence_id"]: result for result in outcome["results"]}
    assert "2" in by_id  # reached through Budi, shares no query word
    assert by_id["2"]["signals"]["graph"] is not None


def test_hybrid_reranker_failure_falls_back_to_fused_order():
    class BrokenReranker:
        def rerank(self, *args, **kwargs):
            raise RuntimeError("reranker down")

    outcome = hybrid_retrieve(
        _user_id(),
        "kopi",
        facts=[_fact("1", "preference:kopi", "Suka kopi pahit")],
        episodes=[],
        working_items=[],
        reranker=BrokenReranker(),
    )
    assert outcome["results"][0]["evidence_id"] == "1"
    assert outcome["results"][0]["rerank_score"] is None
    assert any("rerank" in note for note in outcome["fallbacks"])


def test_hybrid_empty_and_bad_query():
    outcome = hybrid_retrieve(_user_id(), "kopi", facts=[], episodes=[], working_items=[])
    assert outcome["results"] == []
    with pytest.raises(ValueError):
        hybrid_retrieve(_user_id(), "  ", facts=[], episodes=[], working_items=[])
    assert fuse_rankings({"a": ["x", "y"], "b": ["y"]})["y"] > fuse_rankings({"a": ["x"]})["x"]


def test_hybrid_reads_database_facts_and_working_slots(test_dsn):
    user_id = _user_id()
    from puspa.memory.facts import PostgresFactStore

    record_fact(
        user_id,
        "preference:kopi",
        "Saya lebih suka kopi tanpa gula",
        store=PostgresFactStore(dsn=test_dsn),
    )
    note_turn_items(
        user_id,
        [{"entry_class": "commitment", "key": "commitment:besok", "text": "Beli kopi besok"}],
        dsn=test_dsn,
    )
    outcome = hybrid_retrieve(user_id, "kopi tanpa gula", dsn=test_dsn, limit=5)
    kinds = {result["kind"] for result in outcome["results"]}
    assert "fact" in kinds
    assert outcome["results"][0]["key"] == "preference:kopi"


# ----------------------------------------------------------------------
# PWA wiring helper
# ----------------------------------------------------------------------


def test_pwa_commit_chat_turn_guards_and_commits(test_dsn):
    from puspa.pwa.memory_wiring import commit_chat_turn, hybrid_memory_facts

    assert commit_chat_turn(test_dsn, "bukan-uuid", "halo", "Siap.")["committed"] is False
    assert commit_chat_turn(test_dsn, _user_id(), "halo", "  ")["committed"] is False

    user_id = _user_id()
    result = commit_chat_turn(test_dsn, user_id, "Saya tinggal di Tangerang", "Siap, dicatat.")
    assert result["completed"] is True
    assert result["extracted"] == 1
    rows = hybrid_memory_facts(test_dsn, user_id, "tinggal di Tangerang")
    assert rows and "Tangerang" in rows[0]["text"]
