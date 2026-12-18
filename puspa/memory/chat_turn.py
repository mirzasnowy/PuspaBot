"""Memori chat yang benar-benar jalan di jalur chat PWA.

Audit 18 Des 2026: potongan otaknya sudah ada tapi belum tersambung
ke chat asli. ``WorkingMemory`` hanya di RAM proses, ``commit_turn``
opsional dan tidak dipanggil chat PWA, extraction fakta tidak pernah
jalan dari pesan user, dan recall di chat hanya tumpang kata naif.
Modul ini menyambungkan semuanya ke satu jalur yang dipakai chat:

1. Working memory durable: item jangka pendek disimpan di tabel
   ``pwa_working_memory`` (bukan RAM), jadi bertahan restart.
   Kapasitas 7, yang terlemah terbuang, yang diulang makin kuat
   (rehearsal), yang lama tidak disentuh memudar lalu disapu.
2. Turn commit wajib: tiap giliran chat selesai lewat
   :func:`commit_chat_turn` — satu transaksi DB berisi catatan
   giliran (``pwa_turn_commits``, idempoten per ``turn_id``), fakta
   hasil extraction, edge graph, dan working memory. Gagal = raise
   :class:`TurnCommitError`, giliran tidak boleh mengaku sukses.
3. Extraction fakta: pernyataan user (bukan pertanyaan, bukan
   perintah, bukan basa-basi) diekstrak deterministik memakai
   ``puspa.memory.extraction`` yang sudah ada, melewati trust gate
   yang sama, lalu masuk ``profile_facts`` yang sama dengan layar
   Memori. Koreksi user menggantikan fakta lama (supersede, riwayat
   tetap ada), duplikat tidak digandakan, konflik yang bukan koreksi
   langsung masuk sebagai ``proposed`` (butuh konfirmasi), tidak
   menimpa diam-diam.
4. Hybrid RAG + graph recall: :func:`recall_chat_memory`
   menggabungkan empat jalur — working memory, ``hybrid_recall``
   (BM25 + embedding + nama + recency), skor konsep dual-level, dan
   graph (``hybrid_query`` local+global plus HippoRAG PPR) di atas
   edge yang disimpan saat commit — lalu menggabungkannya dengan
   reciprocal rank fusion. Fakta dua lompatan (Budi -> Tokopedia ->
   Jakarta) bisa kembali walau kata query tidak ada di fakta itu.

Batas jujur: extraction-nya aturan deterministik, bukan LLM. Ia
menangkap pola yang dikenal (profil, preferensi, relasi bernama,
"ingat, ...") dan melewatkan sisanya daripada mengarang fakta.
"""

from __future__ import annotations

import itertools
import json
import re
import uuid
from datetime import UTC, datetime

from puspa.db import connect as _db_connect
from puspa.db import dict_row, resolve_dsn

from . import trust as trust_module
from .episodic import dual_level_search, extract_concepts, extract_entities
from .extraction import detect_polarity, extract_facts, is_memorable, memories_conflict
from .recall import hybrid_recall
from .working import DEFAULT_CAPACITY, DEFAULT_FORGET_THRESHOLD, REHEARSAL_ATTENTION_BOOST

__all__ = [
    "TurnCommitError",
    "commit_chat_turn",
    "ensure_chat_memory_schema",
    "extract_turn_facts",
    "list_turn_commits",
    "list_working_memory",
    "recall_chat_memory",
]

#: Half-life working memory chat: 3 hari pada attention 0.5.
#: (WorkingMemory RAM memakai 300 detik; versi durable harus
#: bertahan antar sesi, jadi skalanya hari, bukan menit.)
WORKING_HALF_LIFE_SECONDS = 3 * 24 * 3600.0

_SCHEMA = (
    (
        "CREATE TABLE IF NOT EXISTS pwa_working_memory ("
        " user_id TEXT NOT NULL, key TEXT NOT NULL, content TEXT NOT NULL,"
        " attention REAL NOT NULL DEFAULT 0.5,"
        " rehearsals INTEGER NOT NULL DEFAULT 0,"
        " created_at TEXT NOT NULL, last_touched_at TEXT NOT NULL,"
        " PRIMARY KEY (user_id, key))"
    ),
    (
        "CREATE TABLE IF NOT EXISTS pwa_turn_commits ("
        " turn_id TEXT PRIMARY KEY, user_id TEXT NOT NULL,"
        " user_text TEXT NOT NULL, reply_text TEXT NOT NULL,"
        " facts_json TEXT NOT NULL DEFAULT '[]',"
        " status TEXT NOT NULL DEFAULT 'committed',"
        " created_at TEXT NOT NULL)"
    ),
    (
        "CREATE INDEX IF NOT EXISTS pwa_turn_commits_user_idx"
        " ON pwa_turn_commits (user_id, created_at)"
    ),
    (
        "CREATE TABLE IF NOT EXISTS pwa_memory_graph_edges ("
        " user_id TEXT NOT NULL, subject TEXT NOT NULL,"
        " relation TEXT NOT NULL, object TEXT NOT NULL,"
        " fact_id TEXT NOT NULL, passage TEXT NOT NULL,"
        " created_at TEXT NOT NULL,"
        " PRIMARY KEY (user_id, subject, relation, object, fact_id))"
    ),
    (
        # Tabel fakta yang sama dengan layar Memori. Dibuat hanya
        # bila migrasi belum jalan; kolomnya subset yang dipakai
        # di sini dan cocok dengan migrasi 0002.
        "CREATE TABLE IF NOT EXISTS profile_facts ("
        " id TEXT PRIMARY KEY, user_id TEXT NOT NULL, agent_id TEXT,"
        " key TEXT NOT NULL, value TEXT NOT NULL, source TEXT NOT NULL,"
        " status TEXT NOT NULL DEFAULT 'active',"
        " valid_from TEXT NOT NULL, valid_until TEXT,"
        " superseded_by TEXT, created_at TEXT NOT NULL,"
        " updated_at TEXT NOT NULL)"
    ),
)

_REMEMBER_RE = re.compile(
    r"^\s*(?:tolong\s+)?(?:ingat|catat(?:\s+bahwa)?|remember|please\s+remember)\b[,:]?\s+",
    re.IGNORECASE,
)
_COMMAND_RE = re.compile(
    r"^\s*(?:tolong\s+)?(?:buatkan|buat|kirim|bayar|cek|carikan|cari|"
    r"hapus|buka|baca|tulis|hitung|bandingkan|ringkas|jelaskan|"
    r"create|make|send|pay|check|find|delete|open|read|write|"
    r"summarize|explain|compare)\b",
    re.IGNORECASE,
)
_FIRST_PERSON_RE = re.compile(r"\b(?:saya|aku|my|i|me)\b", re.IGNORECASE)
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class TurnCommitError(Exception):
    """Commit giliran gagal: giliran tidak boleh mengaku sukses."""


def _now(now=None) -> datetime:
    value = now or datetime.now(UTC)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _parse_time(value) -> datetime:
    if isinstance(value, datetime):
        return _now(value)
    try:
        return _now(datetime.fromisoformat(str(value)))
    except (TypeError, ValueError):
        return _now()


def _slug(text: str, limit: int = 60) -> str:
    return _SLUG_RE.sub("-", str(text or "").lower()).strip("-")[:limit] or "item"


def _normalized(text: str) -> str:
    return " ".join(str(text or "").lower().split()).strip(" .!?,;:")


def ensure_chat_memory_schema(dsn=None) -> None:
    """Buat tabel memori chat bila belum ada (SQLite + Postgres)."""
    with _db_connect(resolve_dsn(dsn)) as conn:
        with conn.cursor() as cur:
            for statement in _SCHEMA:
                cur.execute(statement)
        conn.commit()


def _ensure_on(conn) -> None:
    with conn.cursor() as cur:
        for statement in _SCHEMA:
            cur.execute(statement)


# ---------------------------------------------------------------- extraction

# Pola profil/preferensi: (regex, key, kategori). Key stabil supaya
# koreksi ("tinggal di Jakarta" setelah "tinggal di Tangerang")
# menggantikan fakta lama, bukan menumpuk dua fakta bertentangan.
_PROFILE_PATTERNS = (
    (re.compile(r"\bnama\s+(?:saya|aku)\s+(?:adalah\s+)?(.+)", re.IGNORECASE), "profile:name"),
    (re.compile(r"\bmy\s+name\s+is\s+(.+)", re.IGNORECASE), "profile:name"),
    (re.compile(r"\b(?:saya|aku)\s+tinggal\s+di\s+(.+)", re.IGNORECASE), "profile:home_city"),
    (re.compile(r"\bi\s+live\s+in\s+(.+)", re.IGNORECASE), "profile:home_city"),
    (re.compile(r"\b(?:saya|aku)\s+(?:bekerja|kerja)\s+di\s+(.+)", re.IGNORECASE), "profile:workplace"),
    (re.compile(r"\bi\s+work\s+at\s+(.+)", re.IGNORECASE), "profile:workplace"),
    (re.compile(r"\bpekerjaan\s+(?:saya|aku)\s+(?:adalah\s+)?(.+)", re.IGNORECASE), "profile:job"),
    (re.compile(r"\b(?:saya|aku)\s+alergi\s+(.+)", re.IGNORECASE), "health:allergy"),
    (re.compile(r"\b(?:ulang\s+tahun|lahir)\s+(?:saya|aku)?\s*(?:pada\s+|tanggal\s+)?(.+)", re.IGNORECASE), "profile:birthday"),
)
_PREFERENCE_RE = re.compile(
    r"\b(?:tidak\s+)?(?:suka|gemar|senang|benci|cinta|like|love|hate|dislike|prefer)\s+(.+)",
    re.IGNORECASE,
)
_NAMED_RELATION_RE = re.compile(
    r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\s+"
    r"(bekerja|kerja|tinggal|kantornya|berasal)\b"
)
_RELATION_KEY = {
    "bekerja": "workplace",
    "kerja": "workplace",
    "tinggal": "home_city",
    "kantornya": "office_city",
    "berasal": "origin",
}


def _fact_key(clause: str) -> tuple[str, str]:
    """(key, kategori) stabil untuk satu klausa fakta."""
    for pattern, key in _PROFILE_PATTERNS:
        match = pattern.search(clause)
        if match:
            if key == "health:allergy":
                return f"health:allergy:{_slug(match.group(1))}", "health"
            return key, key.split(":", 1)[0]
    named = _NAMED_RELATION_RE.search(clause)
    if named and not _FIRST_PERSON_RE.search(clause):
        subject = _slug(named.group(1))
        return f"person:{subject}:{_RELATION_KEY[named.group(2).lower()]}", "person"
    preference = _PREFERENCE_RE.search(clause)
    if preference:
        concepts = [
            c for c in extract_concepts(preference.group(1))
            if c not in ("tidak", "suka", "gemar", "senang", "benci")
        ]
        return f"preference:{_slug('-'.join(concepts[:4]))}", "preference"
    concepts = extract_concepts(clause)
    return f"fact:{_slug('-'.join(concepts[:4]))}", "fact"


def extract_turn_facts(user_text: str) -> list[dict]:
    """Fakta yang layak disimpan dari pesan user satu giliran.

    Hanya pernyataan: pertanyaan, perintah, dan basa-basi dilewati.
    "Ingat, ..." eksplisit selalu diambil (attention tertinggi).
    Tiap fakta: {key, category, content, explicit, polarity}.
    """
    if not isinstance(user_text, str) or not user_text.strip():
        return []
    text = " ".join(user_text.split())
    explicit = bool(_REMEMBER_RE.match(text))
    if explicit:
        text = _REMEMBER_RE.sub("", text, count=1).strip()
    elif _COMMAND_RE.match(text):
        return []
    if not is_memorable(text):
        return []
    facts = []
    seen_keys = set()
    for raw_clause in extract_facts(text):
        clause = raw_clause.strip(" .")
        if not clause or _COMMAND_RE.match(clause):
            continue
        # Klausa generik tanpa penanda orang/preferensi/relasi hanya
        # diambil bila user eksplisit minta diingat; selain itu itu
        # obrolan biasa, bukan fakta tentang user.
        key, category = _fact_key(clause)
        has_marker = (
            explicit
            or category != "fact"
            or bool(_FIRST_PERSON_RE.search(clause))
            or bool(extract_entities(clause))
        )
        if not has_marker or key in seen_keys:
            continue
        seen_keys.add(key)
        facts.append(
            {
                "key": key,
                "category": category,
                "content": clause,
                "explicit": explicit,
                "polarity": detect_polarity(clause),
            }
        )
    return facts


# ------------------------------------------------------------------- commit

def _retention(attention: float, last_touched: datetime, now: datetime) -> float:
    half_life = WORKING_HALF_LIFE_SECONDS * (0.5 + attention)
    age = max(0.0, (now - last_touched).total_seconds())
    return attention * (0.5 ** (age / half_life))


def _load_working(cur, user_id: str) -> list[dict]:
    cur.execute(
        "SELECT key, content, attention, rehearsals, created_at, last_touched_at"
        " FROM pwa_working_memory WHERE user_id = %s",
        (str(user_id),),
    )
    return [dict(row) for row in cur.fetchall()]


def _sweep_and_evict(cur, user_id: str, now: datetime) -> list[dict]:
    """Sapu yang memudar, buang terlemah sampai kapasitas; simpan."""
    items = _load_working(cur, user_id)
    live = []
    for item in items:
        item["last_touched_at"] = _parse_time(item["last_touched_at"])
        item["created_at"] = _parse_time(item["created_at"])
        item["attention"] = float(item["attention"])
        item["retention"] = _retention(item["attention"], item["last_touched_at"], now)
        if item["retention"] < DEFAULT_FORGET_THRESHOLD:
            cur.execute(
                "DELETE FROM pwa_working_memory WHERE user_id = %s AND key = %s",
                (str(user_id), item["key"]),
            )
        else:
            live.append(item)
    live.sort(key=lambda i: (i["retention"], i["last_touched_at"], i["key"]))
    while len(live) > DEFAULT_CAPACITY:
        weakest = live.pop(0)
        cur.execute(
            "DELETE FROM pwa_working_memory WHERE user_id = %s AND key = %s",
            (str(user_id), weakest["key"]),
        )
    return live


def _upsert_working(cur, user_id, key, content, attention, now) -> None:
    cur.execute(
        "SELECT attention, rehearsals FROM pwa_working_memory"
        " WHERE user_id = %s AND key = %s",
        (str(user_id), key),
    )
    row = cur.fetchone()
    if row is None:
        cur.execute(
            "INSERT INTO pwa_working_memory"
            " (user_id, key, content, attention, rehearsals, created_at, last_touched_at)"
            " VALUES (%s, %s, %s, %s, 0, %s, %s)",
            (str(user_id), key, content[:500], float(attention), _iso(now), _iso(now)),
        )
    else:
        # Diulang = rehearsal: makin kuat, jam pudar direset.
        new_attention = min(
            1.0, max(float(row["attention"]), float(attention)) + REHEARSAL_ATTENTION_BOOST
        )
        cur.execute(
            "UPDATE pwa_working_memory SET content = %s, attention = %s,"
            " rehearsals = rehearsals + 1, last_touched_at = %s"
            " WHERE user_id = %s AND key = %s",
            (content[:500], new_attention, _iso(now), str(user_id), key),
        )


def _graph_edges_for(fact: dict) -> list[tuple[str, str, str]]:
    """Edge graph dari satu fakta: extractor asli + rantai konsep.

    Extractor deterministik menangkap entitas bernama; rantai konsep
    (kata isi berurutan) membuat fakta bahasa Indonesia huruf kecil
    tetap terhubung di graph.
    """
    from puspa.retrieval.knowledge_graph import DeterministicExtractor

    edges: list[tuple[str, str, str]] = []
    try:
        extraction = DeterministicExtractor().extract(fact["content"], "fact")
        for triple in extraction.triples:
            edges.append((triple.subject, triple.relation, triple.object))
        entities = [e.name for e in extraction.entities]
    except Exception:
        entities = []
    if fact["category"] in ("profile", "preference", "health") and entities:
        relation = fact["key"].replace(":", "_")
        for entity in entities[:3]:
            edges.append(("saya", relation, entity))
    concepts = extract_concepts(fact["content"])[:6]
    for left, right in itertools.pairwise(concepts):
        if left != right:
            edges.append((left, "mentioned_with", right))
    # Dedup, urutan stabil.
    return list(dict.fromkeys(edges))


def commit_chat_turn(dsn, user_id, turn_id, user_text, reply_text, *, now=None) -> dict:
    """Commit satu giliran chat: wajib, satu transaksi, idempoten.

    Menulis catatan giliran + fakta extraction + edge graph +
    working memory bersama-sama. ``turn_id`` yang sama tidak
    menulis dua kali. Gagal di mana pun = rollback + raise
    :class:`TurnCommitError`; pemanggil wajib melaporkan giliran
    sebagai gagal, bukan sukses.
    """
    if not user_id or not turn_id:
        raise TurnCommitError("commit giliran butuh user_id dan turn_id")
    stamp = _now(now)
    user_text = str(user_text or "")
    reply_text = str(reply_text or "")
    try:
        with _db_connect(resolve_dsn(dsn), row_factory=dict_row) as conn:
            _ensure_on(conn)
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT turn_id, facts_json FROM pwa_turn_commits WHERE turn_id = %s",
                    (str(turn_id),),
                )
                existing = cur.fetchone()
                if existing is not None:
                    conn.commit()
                    return {
                        "committed": True,
                        "already_committed": True,
                        "turn_id": str(turn_id),
                        "facts": json.loads(existing["facts_json"] or "[]"),
                    }

                cur.execute(
                    "SELECT id, key, value, status FROM profile_facts"
                    " WHERE user_id = %s AND status = 'active'",
                    (str(user_id),),
                )
                active = [dict(r) for r in cur.fetchall()]

                outcomes = []
                for fact in extract_turn_facts(user_text):
                    verdict = trust_module.check_text(fact["content"], origin="user")
                    if verdict["verdict"] != "allow":
                        outcomes.append({**fact, "action": "refused",
                                         "reasons": verdict["reasons"]})
                        continue
                    content = verdict["redacted_text"]
                    same_key = [f for f in active if f["key"] == fact["key"]]
                    duplicate = next(
                        (f for f in same_key if _normalized(f["value"]) == _normalized(content)),
                        None,
                    )
                    if duplicate is not None:
                        outcomes.append({**fact, "action": "duplicate",
                                         "fact_id": str(duplicate["id"])})
                        _upsert_working(cur, user_id, f"fact:{fact['key']}", content,
                                        0.95 if fact["explicit"] else 0.7, stamp)
                        continue
                    candidate = {
                        "content": content,
                        "concepts": extract_concepts(content),
                        "entities": extract_entities(content),
                    }
                    conflict = None
                    if not same_key:
                        for old in active:
                            old_shape = {
                                "content": old["value"],
                                "concepts": extract_concepts(old["value"]),
                                "entities": extract_entities(old["value"]),
                            }
                            if memories_conflict(candidate, old_shape):
                                conflict = old
                                break
                    # Koreksi polaritas dari user sendiri ("dulu suka,
                    # sekarang tidak") adalah koreksi: yang terbaru
                    # menang. Konflik lain (angka berubah dsb) masuk
                    # proposed, tidak menimpa diam-diam.
                    polarity_correction = (
                        conflict is not None
                        and fact["polarity"] != 0
                        and detect_polarity(conflict["value"]) == -fact["polarity"]
                    )
                    status = "proposed" if conflict is not None and not polarity_correction else "active"
                    fact_id = str(uuid.uuid4())
                    cur.execute(
                        "INSERT INTO profile_facts"
                        " (id, user_id, agent_id, key, value, source, status,"
                        "  valid_from, valid_until, superseded_by, created_at, updated_at)"
                        " VALUES (%s, %s, NULL, %s, %s, 'user_stated', %s,"
                        "  %s, NULL, NULL, %s, %s)",
                        (fact_id, str(user_id), fact["key"], content, status,
                         _iso(stamp), _iso(stamp), _iso(stamp)),
                    )
                    action = "stored"
                    supersede_rows = list(same_key)
                    if polarity_correction:
                        supersede_rows.append(conflict)
                    if supersede_rows and status == "active":
                        for old in supersede_rows:
                            cur.execute(
                                "UPDATE profile_facts SET status = 'superseded',"
                                " valid_until = %s, superseded_by = %s, updated_at = %s"
                                " WHERE id = %s AND user_id = %s",
                                (_iso(stamp), fact_id, _iso(stamp),
                                 str(old["id"]), str(user_id)),
                            )
                            # Edge graph fakta lama ikut pensiun,
                            # supaya recall tidak menghidupkannya lagi.
                            cur.execute(
                                "DELETE FROM pwa_memory_graph_edges"
                                " WHERE user_id = %s AND fact_id = %s",
                                (str(user_id), str(old["id"])),
                            )
                            cur.execute(
                                "DELETE FROM pwa_working_memory"
                                " WHERE user_id = %s AND key = %s",
                                (str(user_id), f"fact:{old['key']}"),
                            )
                            if old in active:
                                active.remove(old)
                        action = "superseded"
                    if conflict is not None and not polarity_correction:
                        action = "conflict_proposed"
                    else:
                        active.append({"id": fact_id, "key": fact["key"],
                                       "value": content, "status": "active"})
                        for subject, relation, obj in _graph_edges_for(
                            {**fact, "content": content}
                        ):
                            cur.execute(
                                "INSERT INTO pwa_memory_graph_edges"
                                " (user_id, subject, relation, object, fact_id,"
                                "  passage, created_at)"
                                " VALUES (%s, %s, %s, %s, %s, %s, %s)"
                                " ON CONFLICT (user_id, subject, relation, object, fact_id)"
                                " DO NOTHING",
                                (str(user_id), subject, relation, obj, fact_id,
                                 content, _iso(stamp)),
                            )
                        _upsert_working(cur, user_id, f"fact:{fact['key']}", content,
                                        0.95 if fact["explicit"] else 0.7, stamp)
                    outcomes.append({**fact, "action": action, "fact_id": fact_id,
                                     "status": status})

                if user_text.strip():
                    _upsert_working(cur, user_id, "turn:last_user",
                                    user_text.strip()[:300], 0.6, stamp)
                if reply_text.strip():
                    _upsert_working(cur, user_id, "turn:last_reply",
                                    reply_text.strip()[:300], 0.5, stamp)
                live = _sweep_and_evict(cur, user_id, stamp)

                cur.execute(
                    "INSERT INTO pwa_turn_commits"
                    " (turn_id, user_id, user_text, reply_text, facts_json, status, created_at)"
                    " VALUES (%s, %s, %s, %s, %s, 'committed', %s)",
                    (str(turn_id), str(user_id), user_text[:4000], reply_text[:4000],
                     json.dumps(outcomes, ensure_ascii=False, default=str), _iso(stamp)),
                )
            conn.commit()
    except TurnCommitError:
        raise
    except Exception as exc:
        raise TurnCommitError(
            f"commit giliran {turn_id} gagal: {type(exc).__name__}: {exc}"
        ) from exc
    return {
        "committed": True,
        "already_committed": False,
        "turn_id": str(turn_id),
        "facts": outcomes,
        "working_items": len(live),
    }


def list_working_memory(dsn, user_id, *, now=None) -> list[dict]:
    """Item working memory yang masih hidup, terkuat dulu.

    Membaca menyapu yang sudah memudar dan menyimpan sapuannya,
    jadi yang kembali selalu yang benar-benar masih dipegang.
    """
    stamp = _now(now)
    with _db_connect(resolve_dsn(dsn), row_factory=dict_row) as conn:
        _ensure_on(conn)
        with conn.cursor() as cur:
            live = _sweep_and_evict(cur, user_id, stamp)
        conn.commit()
    live.sort(key=lambda i: -i["retention"])
    return [
        {
            "key": i["key"],
            "content": i["content"],
            "attention": i["attention"],
            "rehearsals": int(i["rehearsals"]),
            "retention": i["retention"],
            "last_touched_at": _iso(i["last_touched_at"]),
        }
        for i in live
    ]


def list_turn_commits(dsn, user_id, limit: int = 50) -> list[dict]:
    """Catatan commit giliran user ini, terbaru dulu (bukti audit)."""
    with _db_connect(resolve_dsn(dsn), row_factory=dict_row) as conn:
        _ensure_on(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT turn_id, user_text, reply_text, facts_json, status, created_at"
                " FROM pwa_turn_commits WHERE user_id = %s"
                " ORDER BY created_at DESC LIMIT %s",
                (str(user_id), int(limit)),
            )
            rows = [dict(r) for r in cur.fetchall()]
        conn.commit()
    for row in rows:
        row["facts"] = json.loads(row.pop("facts_json") or "[]")
        row["created_at"] = str(row["created_at"])
    return rows


# -------------------------------------------------------------------- recall

def _build_graph(facts: list[dict], edges: list[dict]):
    """KnowledgeGraph dari fakta aktif + edge tersimpan."""
    from puspa.retrieval.knowledge_graph import Entity, KnowledgeGraph, Triple

    graph = KnowledgeGraph()
    for fact in facts:
        passage_id = str(fact["id"])
        graph.passages[passage_id] = fact["content"]
        graph.passage_entities[passage_id] = set(extract_entities(fact["content"]))
        graph.doc_passages[passage_id] = [passage_id]
    active_ids = {str(f["id"]) for f in facts}
    for edge in edges:
        if str(edge["fact_id"]) not in active_ids:
            continue
        for name in (edge["subject"], edge["object"]):
            node = graph.nodes.setdefault(name, Entity(name=name))
            node.source_ids.add(str(edge["fact_id"]))
        key = (edge["subject"], edge["relation"], edge["object"])
        triple = graph.edges.setdefault(
            key, Triple(subject=edge["subject"], relation=edge["relation"],
                        object=edge["object"])
        )
        triple.source_ids.add(str(edge["fact_id"]))
        linked = graph.passage_entities.setdefault(str(edge["fact_id"]), set())
        linked.update((edge["subject"], edge["object"]))
        graph.passages.setdefault(str(edge["fact_id"]), edge["passage"])
    return graph


def recall_chat_memory(dsn, user_id, query: str = "", limit: int = 5, *, now=None) -> list[dict]:
    """Recall hybrid untuk satu giliran: working + fakta + graph.

    Empat jalur digabung reciprocal rank fusion, dedup per teks:
    working memory hidup, hybrid_recall (BM25/embedding/nama/
    recency), skor konsep dual-level, dan graph (hybrid_query +
    HippoRAG). Query kosong = working memory + fakta terbaru.
    Hasil: [{category, text, source, sources, score}] terbaik dulu.
    """
    stamp = _now(now)
    query = str(query or "").strip()
    with _db_connect(resolve_dsn(dsn), row_factory=dict_row) as conn:
        _ensure_on(conn)
        with conn.cursor() as cur:
            live = _sweep_and_evict(cur, user_id, stamp)
            cur.execute(
                "SELECT id, key, value, status, valid_from, created_at"
                " FROM profile_facts WHERE user_id = %s AND status = 'active'"
                " ORDER BY created_at DESC LIMIT 200",
                (str(user_id),),
            )
            fact_rows = [dict(r) for r in cur.fetchall()]
            cur.execute(
                "SELECT subject, relation, object, fact_id, passage"
                " FROM pwa_memory_graph_edges WHERE user_id = %s LIMIT 2000",
                (str(user_id),),
            )
            edges = [dict(r) for r in cur.fetchall()]
        conn.commit()

    facts = [
        {
            "id": str(r["id"]),
            "key": r["key"],
            "content": r["value"],
            "status": "active",
            "valid_from": _parse_time(r["valid_from"]),
            "created_at": _parse_time(r["created_at"]),
        }
        for r in fact_rows
    ]
    fact_by_id = {f["id"]: f for f in facts}

    if not query:
        out = [
            {"category": "working", "text": i["content"], "source": "working",
             "sources": ["working"], "score": i["retention"]}
            for i in sorted(live, key=lambda i: -i["retention"])
            if not i["key"].startswith("turn:")
        ]
        seen = {_normalized(o["text"]) for o in out}
        for fact in facts:
            if _normalized(fact["content"]) not in seen:
                out.append({"category": fact["key"].split(":", 1)[0],
                            "text": fact["content"], "source": "fact",
                            "sources": ["fact"], "score": 0.0})
        return out[:limit]

    # Tiap jalur: daftar (teks, kategori) terbaik dulu.
    legs: dict[str, list[tuple[str, str]]] = {}

    query_tokens = set(extract_concepts(query))
    working_hits = []
    for item in live:
        if item["key"].startswith("turn:"):
            continue
        overlap = len(query_tokens & set(extract_concepts(item["content"])))
        if overlap:
            working_hits.append((overlap * item["retention"], item))
    working_hits.sort(key=lambda pair: -pair[0])
    legs["working"] = [(i["content"], "working") for _, i in working_hits]

    try:
        legs["hybrid"] = [
            (hit["fact"]["content"], hit["fact"]["key"].split(":", 1)[0])
            for hit in hybrid_recall(query, facts, limit=14)
        ]
    except Exception:
        legs["hybrid"] = []

    episodes = [{"id": f["id"], "content": f["content"]} for f in facts]
    legs["concept"] = [
        (hit["content"], fact_by_id[str(hit["id"])]["key"].split(":", 1)[0])
        for hit in dual_level_search(episodes, query, limit=14)
        if hit.get("score", 0) > 0 and str(hit["id"]) in fact_by_id
    ]

    graph_hits: list[tuple[str, str]] = []
    if facts and edges:
        graph = _build_graph(facts, edges)
        try:
            from puspa.retrieval.modes import hybrid_query

            for hit in hybrid_query(graph, query, top_k=10):
                if hit.get("score", 0) > 0:
                    fact = fact_by_id.get(str(hit["passage_id"]))
                    graph_hits.append(
                        (hit["text"], fact["key"].split(":", 1)[0] if fact else "graph")
                    )
        except Exception:
            pass
        try:
            from puspa.retrieval.hipporag import HippoRAGRetriever

            for hit in HippoRAGRetriever(graph).retrieve(query, top_k=10):
                # Tanpa seed node graph tidak membantu; fallback vektor
                # murni bukan bukti graph, jadi tidak dihitung di sini.
                if hit.get("seed_nodes") and hit.get("score", 0) > 0:
                    fact = fact_by_id.get(str(hit["passage_id"]))
                    graph_hits.append(
                        (hit["text"], fact["key"].split(":", 1)[0] if fact else "graph")
                    )
        except Exception:
            pass
    # Dedup jalur graph, urutan pertama menang.
    legs["graph"] = list(dict.fromkeys(graph_hits))

    merged: dict[str, dict] = {}
    for source, ranking in legs.items():
        for rank, (text, category) in enumerate(ranking, start=1):
            key = _normalized(text)
            entry = merged.setdefault(
                key,
                {"category": category, "text": text, "source": source,
                 "sources": [], "score": 0.0},
            )
            entry["score"] += 1.0 / (60 + rank)
            if source not in entry["sources"]:
                entry["sources"].append(source)
            if entry["category"] == "working" and category != "working":
                entry["category"] = category
    ranked = sorted(merged.values(), key=lambda e: (-e["score"], e["text"]))
    for entry in ranked:
        entry["source"] = entry["sources"][0]
    return ranked[:limit]
