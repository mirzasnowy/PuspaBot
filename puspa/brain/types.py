"""Tipe data bersama. Dibuat dataclass biasa supaya mudah di-serialisasi dan di-test."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

KINDS = ("episodic", "semantic", "procedural", "preference", "project_fact")
SCOPES = ("user", "chat", "project", "global")
GLOBAL_USER = "*"

# Peringkat kepercayaan sumber untuk penyelesaian konflik.
SOURCE_RANK = {
    "user_correction": 4,
    "user_stated": 3,
    "tool_result": 2,
    "document": 2,
    "assistant_inferred": 1,
    "consolidated": 1,
}
DEFAULT_CONFIDENCE = {
    "user_correction": 0.95,
    "user_stated": 0.85,
    "tool_result": 0.75,
    "document": 0.70,
    "assistant_inferred": 0.50,
    "consolidated": 0.60,
}
DEFAULT_IMPORTANCE = {
    "episodic": 0.40,
    "semantic": 0.60,
    "procedural": 0.70,
    "preference": 0.70,
    "project_fact": 0.70,
}
RISK_ORDER = {"low": 0, "medium": 1, "high": 2}


@dataclass
class Memory:
    id: str
    user_id: str
    kind: str
    scope: str
    scope_id: str
    subject: Optional[str]
    value: Optional[str]
    content: str
    source: str
    source_ref: Optional[str]
    confidence: float
    importance: float
    status: str
    version: int
    supersedes_id: Optional[str]
    conflict_with: Optional[str]
    consolidated_into: Optional[str]
    evidence_count: int
    created_at: float
    updated_at: float
    last_accessed_at: Optional[float]
    access_count: int

    @classmethod
    def from_row(cls, row: Any) -> "Memory":
        return cls(
            id=row["id"], user_id=row["user_id"], kind=row["kind"], scope=row["scope"],
            scope_id=row["scope_id"], subject=row["subject"], value=row["value"],
            content=row["content"], source=row["source"], source_ref=row["source_ref"],
            confidence=row["confidence"], importance=row["importance"], status=row["status"],
            version=row["version"], supersedes_id=row["supersedes_id"],
            conflict_with=row["conflict_with"], consolidated_into=row["consolidated_into"],
            evidence_count=row["evidence_count"], created_at=row["created_at"],
            updated_at=row["updated_at"], last_accessed_at=row["last_accessed_at"],
            access_count=row["access_count"],
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ScoredMemory:
    memory: Memory
    score: float
    parts: Dict[str, float]


@dataclass
class AddResult:
    action: str  # created|duplicate_merged|superseded|conflict_flagged|rejected_secret|rejected_empty
    memory_id: Optional[str] = None
    detail: str = ""
    related_id: Optional[str] = None


@dataclass
class Candidate:
    """Kandidat memori hasil ekstraksi fakta dari teks user."""
    kind: str
    content: str
    subject: Optional[str] = None
    value: Optional[str] = None
    importance: float = 0.6


@dataclass
class Classification:
    text: str
    intents: Dict[str, float]
    domains: Dict[str, float]
    language: str
    complexity: str
    complexity_score: float
    risk: str
    risk_reasons: List[str]
    needs_memory: bool
    needs_tools: List[str]
    needs_live_data: bool
    needs_approval: bool
    slots: Dict[str, str]
    missing_slots: List[str]
    confidence: float
    top_intent: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def has(self, intent: str, min_score: float = 0.5) -> bool:
        return self.intents.get(intent, 0.0) >= min_score


@dataclass
class Option:
    value: str
    label: str


@dataclass
class Clarification:
    slot: str
    question: str
    options: List[Option]
    reason: str
    allow_other: bool = True

    def to_dict(self) -> Dict[str, Any]:
        opts = [asdict(o) for o in self.options]
        if self.allow_other and not any(o["value"] == "__other__" for o in opts):
            opts.append({"value": "__other__", "label": "Lainnya"})
        return {"slot": self.slot, "question": self.question, "options": opts, "reason": self.reason}


@dataclass
class PlanStep:
    id: str
    kind: str  # memory|think|tool|respond
    desc: str
    capability: Optional[str] = None
    args: Dict[str, Any] = field(default_factory=dict)
    candidates: List[str] = field(default_factory=list)
    depends_on: List[str] = field(default_factory=list)
    status: str = "pending"  # pending|done|failed|skipped|unavailable|awaiting_approval
    note: str = ""


@dataclass
class Plan:
    mode: str  # fast|deep
    steps: List[PlanStep]
    budget: Dict[str, Any]
    confidence: float
    clarification: Optional[Clarification] = None
    notes: List[str] = field(default_factory=list)  # penalaran internal, hanya masuk trace
    unavailable: List[Dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        if self.clarification:
            d["clarification"] = self.clarification.to_dict()
        return d


@dataclass
class ExecResult:
    status: str  # ok|failed|timeout|unavailable|invalid_args|awaiting_approval|denied
    tool: str
    data: Optional[Dict[str, Any]] = None
    error: str = ""
    source: str = ""
    live: bool = False
    fetched_at: Optional[float] = None
    attempts: int = 0
    latency_ms: int = 0
    approval: Optional[Dict[str, Any]] = None
    capability: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@dataclass
class Issue:
    code: str
    detail: str
    blocking: bool = True


@dataclass
class Review:
    issues: List[Issue]

    @property
    def blocking(self) -> List[Issue]:
        return [i for i in self.issues if i.blocking]

    @property
    def ok(self) -> bool:
        return not self.blocking


@dataclass
class Failure:
    check: str
    detail: str


@dataclass
class Verdict:
    passed: bool
    failures: List[Failure]
    fixes: List[str]
    answer: str


@dataclass
class EngineResponse:
    run_id: str
    status: str  # ok|needs_clarification|awaiting_approval|needs_api_key|unavailable|error
    answer: str
    mode: str = "fast"
    clarification: Optional[Dict[str, Any]] = None
    approval_card: Optional[Dict[str, Any]] = None
    files: List[Dict[str, Any]] = field(default_factory=list)
    citations: List[Dict[str, Any]] = field(default_factory=list)
    memories_used: List[Dict[str, Any]] = field(default_factory=list)
    confidence: float = 0.0
    latency_ms: int = 0
    revisions: int = 0
    verified: bool = False
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
