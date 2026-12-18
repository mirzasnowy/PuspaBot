"""Hybrid memory retrieval: SQL + lexical FTS + vector + graph + rerank.

One read path for "what do we remember that matters for this query",
fusing five signals with reciprocal rank fusion (RRF, k=60, the same
constant ``puspa.memory.recall`` uses), then reranking the shortlist:

1. SQL (structured): active profile facts whose key matches the
   query, newest first, plus the live durable working-memory slots
   ranked by retention — what the brain is holding right now is
   always a candidate.
2. Lexical FTS: on Postgres, ``tsvector``/``ts_rank`` over fact key
   and value; on SQLite (and as the Postgres fallback), the FTS5
   BM25 sidecar from ``puspa.memory.recall`` over every candidate.
3. Vector: episodic similarity through ``search_episodes`` —
   pgvector ``<=>`` on Postgres when the extension is there,
   brute-force cosine on SQLite — plus embedding cosine over fact
   and working-memory text with the local embedder.
4. Graph: entity/concept co-occurrence. A candidate sharing an
   entity or concept with the query is one hop away; a candidate
   sharing one with a one-hop candidate (but not the query) is two
   hops, so a multi-hop memory can surface without sharing words
   with the query.
5. Rerank: ``DeterministicReranker`` (lexical + vector + graph
   closeness) re-orders the fused shortlist; the final score blends
   the normalized fused score with the rerank score, so an exact
   SQL key match is not thrown away by the reranker.

Safe fallback is the rule, not the exception: every loader and
every signal runs isolated. A missing table, no pgvector, a broken
FTS index, or a reranker that raises degrades that one signal to
empty, names itself in ``fallbacks``, and the remaining signals
still answer. Retrieval never raises for a storage problem; it
raises only for a caller bug (empty query, limit below 1).

Callers that already loaded rows (tests, the PWA fact list) may pass
``facts`` / ``episodes`` / ``working_items`` directly and skip the
database for that source. Fact dicts use the shared shape from
``puspa.memory.facts`` (``id``, ``key``, ``content``, ``status``);
episodes the shape from ``puspa.memory.episodic``; working items
the shape from ``WorkingMemory.live_items``.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from puspa.db import connect as _db_connect
from puspa.db import dict_row, is_sqlite_dsn

from .embeddings import HashEmbedding, cosine_similarity
from .episodic import extract_concepts, extract_entities
from .recall import FtsIndex
from .schema import resolve_dsn

__all__ = ["RRF_K", "fuse_rankings", "hybrid_retrieve"]

#: Reciprocal rank fusion constant (same as puspa.memory.recall).
RRF_K = 60

#: Candidates each signal may contribute, as a multiple of limit.
_SIGNAL_MULTIPLE = 4

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokens(text: Any) -> set[str]:
    return set(_TOKEN_RE.findall(str(text or "").lower()))


def _stamp(value: Any) -> float:
    """A timestamp as epoch seconds; missing/unparseable is oldest."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return 0.0
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.timestamp()
    return 0.0


def fuse_rankings(rankings: dict[str, list[str]]) -> dict[str, float]:
    """RRF scores from ``{signal: [candidate_id, ...]}`` rank lists."""
    scores: dict[str, float] = {}
    for ids in rankings.values():
        for rank, candidate_id in enumerate(ids, start=1):
            scores[candidate_id] = scores.get(candidate_id, 0.0) + 1.0 / (RRF_K + rank)
    return scores


# ----------------------------------------------------------------------
# Candidate loading (each source isolated; failure means empty + note)
# ----------------------------------------------------------------------


def _load_facts(user_id: str, dsn: str) -> list[dict]:
    from .facts import PostgresFactStore

    return PostgresFactStore(dsn=dsn).list_user(user_id, statuses=["active"])


def _load_episodes(user_id: str, dsn: str, limit: int) -> list[dict]:
    from .episodic import list_episodes

    return list_episodes(user_id, limit=limit, dsn=dsn)


def _load_working(user_id: str, dsn: str, agent_id: str) -> list[dict]:
    from .persistent_working import PersistentWorkingMemory

    return PersistentWorkingMemory(user_id, dsn=dsn, agent_id=agent_id).snapshot_for_turn()


def _candidates(facts, episodes, working_items) -> dict[str, dict]:
    """Unified candidates by id: fact, episode and working slot."""
    out: dict[str, dict] = {}
    for fact in facts or []:
        if fact.get("status") not in (None, "active"):
            continue
        cid = f"fact:{fact['id']}"
        out[cid] = {
            "id": cid,
            "evidence_id": str(fact["id"]),
            "kind": "fact",
            "key": str(fact.get("key") or ""),
            "text": str(fact.get("content") or fact.get("value") or ""),
            "created_at": fact.get("valid_from") or fact.get("created_at"),
            "retention": None,
        }
    for episode in episodes or []:
        cid = f"episode:{episode['id']}"
        out[cid] = {
            "id": cid,
            "evidence_id": str(episode["id"]),
            "kind": "episode",
            "key": str(episode.get("type") or ""),
            "text": str(episode.get("content") or ""),
            "created_at": episode.get("created_at"),
            "retention": None,
        }
    for item in working_items or []:
        cid = f"working:{item['key']}"
        out[cid] = {
            "id": cid,
            "evidence_id": str(item["key"]),
            "kind": "working",
            "key": str(item["key"]),
            "text": str(item.get("content") or ""),
            "created_at": item.get("last_touched_at"),
            "retention": item.get("retention"),
        }
    return {cid: c for cid, c in out.items() if c["text"].strip()}


# ----------------------------------------------------------------------
# Signals (each returns a rank list of candidate ids, best first)
# ----------------------------------------------------------------------


def _sql_ranking(candidates: dict[str, dict], query: str) -> list[str]:
    """Structured signal: fact key match + live working slots."""
    query_tokens = _tokens(query)
    scored = []
    for candidate in candidates.values():
        if candidate["kind"] == "working":
            retention = candidate["retention"]
            scored.append((-(retention if retention is not None else 0.5), 0.0, candidate["id"]))
        elif candidate["kind"] == "fact":
            overlap = len(query_tokens & _tokens(candidate["key"]))
            if overlap:
                scored.append((-overlap, -_stamp(candidate["created_at"]), candidate["id"]))
    scored.sort()
    return [cid for _a, _b, cid in scored]


def _lexical_ranking_pg(user_id: str, query: str, dsn: str, limit: int) -> list[str]:
    """Postgres tsvector rank over active facts; raises on any problem."""
    with _db_connect(dsn, row_factory=dict_row) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, ts_rank(to_tsvector('simple', key || ' ' || value), "
            "plainto_tsquery('simple', %s)) AS rank FROM profile_facts "
            "WHERE user_id = %s AND status = 'active' "
            "AND to_tsvector('simple', key || ' ' || value) "
            "@@ plainto_tsquery('simple', %s) "
            "ORDER BY rank DESC LIMIT %s",
            (query, user_id, query, limit),
        )
        return [f"fact:{row['id']}" for row in cur.fetchall()]


def _lexical_ranking_fts(candidates: dict[str, dict], query: str, limit: int) -> list[str]:
    """FTS5 BM25 over every candidate (the SQLite lexical signal)."""
    index = FtsIndex()
    try:
        index.rebuild(
            [{"id": c["id"], "key": c["key"], "content": c["text"]} for c in candidates.values()]
        )
        return [cid for cid, _score in index.search_bm25(query, limit=limit)]
    finally:
        index.close()


def _vector_ranking(
    candidates: dict[str, dict],
    query: str,
    *,
    user_id: str,
    dsn: str,
    agent_id: str,
    embedder: Any,
    limit: int,
    episodes_from_db: bool,
    fallbacks: list[str],
) -> list[str]:
    """Vector signal: episodic pgvector/cosine + fact-text cosine."""
    scored: dict[str, float] = {}
    if episodes_from_db:
        try:
            from .episodic import search_episodes

            for hit in search_episodes(
                user_id, query, limit=limit, agent_id=agent_id, embedder=embedder, dsn=dsn
            ):
                cid = f"episode:{hit['id']}"
                if cid in candidates:
                    scored[cid] = max(scored.get(cid, 0.0), float(hit.get("similarity") or 0.0))
        except Exception as exc:  # no pgvector, no table, bad user id...
            fallbacks.append(f"vector: episodic search unavailable ({exc}); text cosine only")
    query_vector = embedder.embed(query)
    for candidate in candidates.values():
        if candidate["kind"] == "episode" and episodes_from_db:
            continue  # episodes already scored by the store search
        similarity = cosine_similarity(query_vector, embedder.embed(candidate["text"]))
        if similarity > 0:
            scored[candidate["id"]] = max(scored.get(candidate["id"], 0.0), similarity)
    ranked = sorted(scored.items(), key=lambda pair: (-pair[1], pair[0]))
    return [cid for cid, _score in ranked[:limit]]


def _graph_ranking(candidates: dict[str, dict], query: str) -> tuple[list[str], dict[str, int]]:
    """Graph signal: one-hop entity/concept neighbours, then two-hop."""
    query_terms = set(extract_entities(query)) | set(extract_concepts(query))
    if not query_terms:
        return [], {}
    terms = {
        cid: set(extract_entities(c["text"])) | set(extract_concepts(c["text"]))
        for cid, c in candidates.items()
    }
    hops: dict[str, int] = {}
    shared: dict[str, int] = {}
    for cid, candidate_terms in terms.items():
        overlap = len(query_terms & candidate_terms)
        if overlap:
            hops[cid] = 1
            shared[cid] = overlap
    one_hop_terms: set[str] = set()
    for cid in hops:
        one_hop_terms |= terms[cid]
    for cid, candidate_terms in terms.items():
        if cid in hops:
            continue
        overlap = len(one_hop_terms & candidate_terms)
        if overlap:
            hops[cid] = 2
            shared[cid] = overlap
    ranked = sorted(hops, key=lambda cid: (hops[cid], -shared[cid], cid))
    return ranked, hops


# ----------------------------------------------------------------------
# The one call
# ----------------------------------------------------------------------


def hybrid_retrieve(
    user_id: str,
    query: str,
    *,
    dsn: str | None = None,
    agent_id: str = "puspa",
    limit: int = 8,
    embedder: Any = None,
    reranker: Any = None,
    facts: list[dict] | None = None,
    episodes: list[dict] | None = None,
    working_items: list[dict] | None = None,
) -> dict:
    """Retrieve remembered items for ``query``, best first.

    Returns ``{"query", "results", "signals_used", "fallbacks"}``.
    Each result carries ``id``, ``evidence_id``, ``kind``
    (fact/episode/working), ``key``, ``text``, ``score`` (final
    blend), ``fused_score``, ``rerank_score`` and per-signal
    ``signals`` ranks (``None`` where a signal did not rank it).
    Storage problems degrade one signal and land in ``fallbacks``
    in plain words; they never raise and never invent a result.
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    if limit < 1:
        raise ValueError("limit must be at least 1")
    query = query.strip()
    resolved_dsn = resolve_dsn(dsn)
    fallbacks: list[str] = []
    signal_limit = limit * _SIGNAL_MULTIPLE

    episodes_from_db = episodes is None
    if facts is None:
        try:
            facts = _load_facts(user_id, resolved_dsn)
        except Exception as exc:
            facts = []
            fallbacks.append(f"sql: facts unavailable ({exc})")
    if episodes is None:
        try:
            episodes = _load_episodes(user_id, resolved_dsn, signal_limit)
        except Exception as exc:
            episodes = []
            episodes_from_db = False
            fallbacks.append(f"vector: episodes unavailable ({exc})")
    if working_items is None:
        try:
            working_items = _load_working(user_id, resolved_dsn, agent_id)
        except Exception as exc:
            working_items = []
            fallbacks.append(f"sql: working memory unavailable ({exc})")

    candidates = _candidates(facts, episodes, working_items)
    if not candidates:
        return {"query": query, "results": [], "signals_used": [], "fallbacks": fallbacks}

    embedder = embedder or HashEmbedding()
    rankings: dict[str, list[str]] = {}

    rankings["sql"] = _sql_ranking(candidates, query)[:signal_limit]

    lexical: list[str] = []
    if not is_sqlite_dsn(resolved_dsn):
        try:
            lexical = _lexical_ranking_pg(user_id, query, resolved_dsn, signal_limit)
            lexical = [cid for cid in lexical if cid in candidates]
        except Exception as exc:
            fallbacks.append(f"lexical: Postgres FTS unavailable ({exc}); FTS5 fallback")
    if not lexical:
        try:
            lexical = _lexical_ranking_fts(candidates, query, signal_limit)
        except Exception as exc:
            fallbacks.append(f"lexical: FTS unavailable ({exc})")
            lexical = []
    rankings["lexical"] = lexical

    try:
        rankings["vector"] = _vector_ranking(
            candidates,
            query,
            user_id=user_id,
            dsn=resolved_dsn,
            agent_id=agent_id,
            embedder=embedder,
            limit=signal_limit,
            episodes_from_db=episodes_from_db,
            fallbacks=fallbacks,
        )
    except Exception as exc:
        rankings["vector"] = []
        fallbacks.append(f"vector: unavailable ({exc})")

    graph_ranking, hops = _graph_ranking(candidates, query)
    rankings["graph"] = graph_ranking[:signal_limit]

    signals_used = [name for name, ids in rankings.items() if ids]
    fused = fuse_rankings({name: ids for name, ids in rankings.items() if ids})
    if not fused:
        return {"query": query, "results": [], "signals_used": signals_used, "fallbacks": fallbacks}

    shortlist_ids = sorted(fused, key=lambda cid: (-fused[cid], cid))[: max(limit * 3, limit)]
    rank_of = {
        name: {cid: rank + 1 for rank, cid in enumerate(ids)} for name, ids in rankings.items()
    }
    max_fused = max(fused[cid] for cid in shortlist_ids) or 1.0

    rerank_scores: dict[str, float] = {}
    try:
        if reranker is None:
            from puspa.retrieval.reranker import DeterministicReranker

            reranker = DeterministicReranker(embedder=embedder)
        reranked = reranker.rerank(
            query,
            [candidates[cid] for cid in shortlist_ids],
            top_n=len(shortlist_ids),
            graph_distances=hops,
        )
        rerank_scores = {str(r["id"]): float(r["rerank_score"]) for r in reranked}
    except Exception as exc:
        fallbacks.append(f"rerank: unavailable ({exc}); fused order kept")
        rerank_scores = {}

    results = []
    for cid in shortlist_ids:
        candidate = candidates[cid]
        fused_norm = fused[cid] / max_fused
        rerank_score = rerank_scores.get(cid)
        score = fused_norm if rerank_score is None else 0.5 * fused_norm + 0.5 * rerank_score
        results.append(
            {
                "id": cid,
                "evidence_id": candidate["evidence_id"],
                "kind": candidate["kind"],
                "key": candidate["key"],
                "text": candidate["text"],
                "score": score,
                "fused_score": fused[cid],
                "rerank_score": rerank_score,
                "signals": {name: rank_of[name].get(cid) for name in rankings},
            }
        )
    results.sort(key=lambda r: (-r["score"], r["id"]))
    return {
        "query": query,
        "results": results[:limit],
        "signals_used": signals_used + (["rerank"] if rerank_scores else []),
        "fallbacks": fallbacks,
    }
