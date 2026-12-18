"""Konfigurasi engine. Semua nilai punya default yang aman dan bisa dioverride per deployment."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Tuple


@dataclass
class RetrievalWeights:
    bm25: float = 0.30
    vector: float = 0.30
    graph: float = 0.15
    recency: float = 0.10
    importance: float = 0.15
    min_relevance: float = 0.18  # gerbang relevansi: tanpa ini recency/importance menarik memori tak relevan


# (max_steps, max_seconds, max_tokens, max_revisions)
BudgetSpec = Tuple[int, float, int, int]


@dataclass
class EngineConfig:
    persona: str = (
        "Kamu adalah Puspa, asisten AI pribadi berbahasa Indonesia yang jujur, ringkas, dan teliti."
    )
    # Perilaku chat live saat ini: tanpa API key, chat jujur meminta key.
    require_key_for_generation: bool = True
    # Approval card sudah ada; eksekusi setelah approve di-flag. Mulai dari False di produksi
    # sampai jalur eksekusi terbukti lewat QA.
    execute_after_approval: bool = True
    store_episodic: bool = True
    auto_extract_facts: bool = True
    live_ttl_s: float = 300.0
    approval_ttl_s: float = 900.0
    memory_k: int = 6
    history_window: int = 6
    consolidate_every_n_runs: int = 25
    low_confidence_threshold: float = 0.45
    fast_path_min_confidence: float = 0.6
    budgets: Dict[str, BudgetSpec] = field(
        default_factory=lambda: {
            "trivial": (2, 15.0, 800, 0),
            "simple": (4, 30.0, 2000, 1),
            "moderate": (8, 60.0, 6000, 2),
            "complex": (14, 120.0, 12000, 2),
        }
    )
    weights: RetrievalWeights = field(default_factory=RetrievalWeights)
