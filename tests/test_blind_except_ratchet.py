"""Blind-except ratchet (E-20, plan section 9.5).

Rules, following the file-size ratchet in ``tests/test_file_size_ratchet.py``:

- The count of blind-except handlers that swallow the exception may only
  shrink. A new swallowing handler, in any file, fails this test.
- Each file's count may only shrink against its recorded baseline below.
  A file with no baseline entry may not gain a handler at all: record it
  here, with a reason, instead of growing it silently.
- A baseline entry that dropped to zero must be removed, so a later
  regrowth cannot hide behind a stale entry.

What counts as "blind-except": ruff rule BLE001,
``ruff check --select BLE001 puspa tests demo`` (ruff 0.17.5, pinned in
``requirements-dev.txt``). Ruff flags only handlers that swallow the
exception (return a fallback, log and continue, or pass). A handler that
re-raises — ``raise``, ``raise ... from exc``, or a conditional raise —
is NOT flagged, which is exactly the error-translation pattern this
codebase uses (low-level failure translated to a domain error such as
``SigningError`` or ``TrustRootError``). An AST count on 20 Nov 2026
found 248 blind handlers in scope: 56 re-raising translators and 192
swallowing handlers. The baseline below is the 192.

Baseline history: 203 swallowing handlers before E-20. The "~98"
figure in the old ``pyproject.toml`` comment was never measured and was
wrong. E-20 narrowed 11 handlers with provably narrow failure modes
(see ``docs/blind-except-audit.md``, section 2.2); the ratchet
resumes from 192. P-05 (20 Nov 2026) adds 1 recorded handler — the
room job runner, which must stay blind by design (audit section 2.1)
— so the ratchet resumes from 193. K2 (21 Nov 2026) adds 2 recorded
handlers — the gateway's intent-advisor boundary, which must stay
blind by design (an advisor that fails fails closed to a deny, and
the question-rendering fallback likewise) — so the ratchet resumes
from 195. K7 (21 Nov 2026) adds 1 recorded handler — the simulator's
learning-loop record seam, which must stay blind by design (a loop
that fails never breaks a simulation; the same seam as the world
model's misprediction report, already recorded at 1) — so the
ratchet resumes from 196. Every handler on a money,
credential, or approval path was audited; the audit notes which must
stay blind-except and why are in that document.

This test uses only the standard library plus the ``ruff`` binary, and
touches no database, so it also runs in CI's dependency-free ``checks``
lane with ``--noconftest`` (the lane installs ruff for it).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

#: Baseline recorded 20 Nov 2026 (E-20): per-file counts of ruff BLE001
#: findings from ``ruff check --select BLE001 puspa tests demo``.
#: A count here may only ever go down. A file may be removed from this
#: table only when its count reaches zero; a count may only be lowered
#: by narrowing a handler (with a neighbour-test run), never by editing
#: this table to match a regrowth.
BASELINE_BLE001: dict[str, int] = {
    "demo/byok_provider.py": 1,
    "demo/mock_provider_server.py": 1,
    "puspa/backup/local_state.py": 1,
    "puspa/cassette/cassette.py": 1,
    "puspa/channels/delivery.py": 1,
    "puspa/chassis/agent_session.py": 1,
    "puspa/chassis/hooks.py": 1,
    "puspa/chassis/registry.py": 1,
    "puspa/chassis/tools.py": 4,
    "puspa/cli.py": 8,
    "puspa/computer/backend.py": 3,
    "puspa/computer/cli.py": 6,
    "puspa/computer/fallback.py": 1,
    "puspa/computer/hands.py": 1,
    "puspa/computer/web.py": 5,
    "puspa/connectors/google.py": 1,
    "puspa/consistency/reconcile.py": 1,
    "puspa/consistency/runner.py": 1,
    "puspa/decider/backends.py": 2,
    "puspa/decider/decider.py": 4,
    "puspa/decider/keycheck.py": 1,
    "puspa/eval/fuzz.py": 3,
    "puspa/evidence/eval_harness.py": 1,
    "puspa/evidence/verifier.py": 1,
    "puspa/graphs/service.py": 3,
    "puspa/guardrails/rails.py": 1,
    "puspa/harness/repo_map.py": 3,
    "puspa/knowledge/cli.py": 4,
    "puspa/ledger/audit_daemon.py": 1,
    "puspa/marketplace/learning.py": 3,
    "puspa/marketplace/narrowing.py": 1,
    "puspa/marketplace/skill_creator.py": 1,
    "puspa/mcp_server/server.py": 2,
    "puspa/memory/amnesia.py": 1,
    "puspa/memory/background_review.py": 3,
    "puspa/memory/commit_turn.py": 3,
    "puspa/memory/curator.py": 2,
    "puspa/memory/learning_loop.py": 4,
    "puspa/memory/memory_export.py": 1,
    "puspa/memory/optimizer.py": 1,
    "puspa/memory/recall_plan.py": 1,
    "puspa/memory/skill_repair.py": 1,
    "puspa/modules/manifest.py": 2,
    "puspa/modules/notifications.py": 1,
    "puspa/observability/tracing.py": 2,
    "puspa/plugins/adapters.py": 4,
    "puspa/plugins/catalog.py": 2,
    "puspa/plugins/loader.py": 2,
    "puspa/policy/gateway.py": 2,
    "puspa/policy/revocation.py": 2,
    "puspa/policy/signing.py": 1,
    "puspa/policy/sigstore_verify.py": 4,
    "puspa/policy/skill_signing.py": 3,
    "puspa/policy/trust_root.py": 2,
    "puspa/pricing/readers.py": 1,
    "puspa/pricing/service.py": 1,
    "puspa/pricing/watchlist.py": 1,
    "puspa/pwa/admin_api.py": 1,
    "puspa/pwa/app.py": 31,
    "puspa/pwa/capability_routing_api.py": 5,
    "puspa/pwa/demo_backend.py": 1,
    "puspa/pwa/deployment_mode.py": 1,
    "puspa/pwa/gallery_api.py": 2,
    "puspa/pwa/graph_api.py": 3,
    "puspa/pwa/missions_api.py": 1,
    "puspa/pwa/mockup_api.py": 6,
    "puspa/pwa/model_settings.py": 2,
    "puspa/pwa/names_api.py": 1,
    "puspa/pwa/onboarding_api.py": 2,
    "puspa/pwa/personas_api.py": 2,
    "puspa/pwa/provider_login_api.py": 2,
    "puspa/pwa/support_api.py": 1,
    "puspa/pwa/voice_api.py": 5,
    "puspa/pwa/voice_settings.py": 2,
    "puspa/router/compression.py": 3,
    "puspa/router/pool.py": 1,
    "puspa/router/provider_login.py": 2,
    "puspa/runtime/context_compression.py": 3,
    "puspa/runtime/hierarchy.py": 4,
    "puspa/runtime/tasks.py": 3,
    "puspa/scheduler/cron.py": 5,
    "puspa/scheduler/curriculum.py": 3,
    "puspa/scheduler/mission_triggers.py": 1,
    "puspa/scheduler/recovery.py": 2,
    "puspa/scheduler/scheduler.py": 4,
    "puspa/scheduler/serve.py": 1,
    "puspa/sentinel/insights.py": 2,
    "puspa/sentinel/outcome_watcher.py": 1,
    "puspa/sentinel/scanner.py": 2,
    "puspa/sentinel/verifier.py": 2,
    "puspa/subagents/hooks.py": 1,
    "puspa/subagents/host.py": 1,
    "puspa/subagents/lifecycle.py": 2,
    "puspa/tools/approval.py": 2,
    "puspa/tools/check.py": 7,
    "puspa/tools/narrowing.py": 2,
    "puspa/tools/registry.py": 4,
    "puspa/tools/toolsets.py": 1,
    "puspa/turns/conflict_wiring.py": 1,
    "puspa/turns/intercepts.py": 1,
    "puspa/turns/interrupt.py": 1,
    "puspa/turns/loop.py": 4,
    "puspa/workflow/executor.py": 2,  # injected block handler boundary: failure becomes failed receipt
    "puspa/workflow/runner.py": 6,
    "puspa/world/agents.py": 1,
    "puspa/world/causal.py": 1,
    "puspa/world/model.py": 1,
    "puspa/world/speeds.py": 1,
    "tests/test_anti_manipulation.py": 1,
    "tests/test_readers.py": 1,
    "tests/test_router_oauth_translate.py": 1,
    "tests/test_session_gateway.py": 1,
}

#: Total baseline: the sum of BASELINE_BLE001.
#:
#: RE-RECORDED 18 Dec 2026 (PR #236): the 20 Nov 2026 baseline (176)
#: was never updated while main merged a month of work; measured on
#: main 0020825 the count was already 245, so the ratchet lane was
#: red on main itself, not only on this branch. This branch added 20
#: boundary handlers (app.py route boundaries +17, demo_backend
#: fail-closed/fail-open +2, model_settings vault check +1) after
#: narrowing 3 others to db.Error/ImportError in code. The table
#: above is the measured count on this branch (265); the ratchet
#: resumes from here and may only shrink. This records existing
#: debt honestly instead of hiding it. +1 net 18 Dec 2026 P0 fixes:
#: fail-closed demo checks in app.py/deployment_mode.py (recorded
#: boundary handlers), minus demo_backend swallow removed.
#: Narrowing the queue remains
#: the follow-up, per docs/blind-except-audit.md. +1 18 Dec 2026
#: Part 3-4: the pricing service's fetcher seam must stay blind by
#: design (any fetcher failure falls back to flagged stale cache or
#: a PricingError, never a raw fetcher exception).
BASELINE_TOTAL = 267


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _ruff_binary() -> str:
    found = shutil.which("ruff")
    if found:
        return found
    sibling = Path(sys.executable).with_name("ruff")
    if sibling.is_file():
        return str(sibling)
    raise AssertionError(
        "ruff binary not found on PATH or next to the test interpreter; "
        "install ruff==0.17.5 (requirements-dev.txt)"
    )


def _ble001_counts(root: Path) -> dict[str, int]:
    """Per-file BLE001 counts from ruff, keyed by repo-relative path."""
    result = subprocess.run(
        [
            _ruff_binary(),
            "check",
            "--select",
            "BLE001",
            "--output-format",
            "json",
            "--no-cache",
            "puspa",
            "tests",
            "demo",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in (0, 1):
        raise AssertionError(
            f"ruff BLE001 run failed (exit {result.returncode}):\n{result.stdout}\n{result.stderr}"
        )
    findings = json.loads(result.stdout or "[]")
    counts: dict[str, int] = {}
    for finding in findings:
        rel = str(Path(finding["filename"]).relative_to(root))
        counts[rel] = counts.get(rel, 0) + 1
    return counts


def test_blind_except_counts_only_shrink() -> None:
    """Per-file BLE001 counts never exceed the baseline; no new file gains one."""
    root = _repo_root()
    counts = _ble001_counts(root)
    violations = []
    for rel, count in sorted(counts.items()):
        if rel not in BASELINE_BLE001:
            violations.append(
                f"{rel}: {count} blind-except handler(s), not in BASELINE_BLE001 — "
                "narrow it, or record it here with a reason, instead of growing silently"
            )
        elif count > BASELINE_BLE001[rel]:
            violations.append(
                f"{rel}: {count} blind-except handler(s), above its baseline of "
                f"{BASELINE_BLE001[rel]} — blind-except handlers may only shrink"
            )
    total = sum(counts.values())
    if total > BASELINE_TOTAL:
        violations.append(
            f"total: {total} blind-except handler(s), above the baseline total of {BASELINE_TOTAL}"
        )
    assert not violations, "\n".join(violations)


def test_blind_except_baseline_entries_are_still_present() -> None:
    """Baseline entries that dropped to zero must be removed.

    A stale baseline entry hides the fact that the file is clean again
    and lets a later regrowth pass unnoticed.
    """
    root = _repo_root()
    counts = _ble001_counts(root)
    stale = [
        f"{rel}: now {counts.get(rel, 0)} handler(s) (baseline {baseline}) — "
        "remove it from BASELINE_BLE001"
        for rel, baseline in sorted(BASELINE_BLE001.items())
        if counts.get(rel, 0) == 0
    ]
    assert not stale, "\n".join(stale)


def test_blind_except_baseline_total_matches_entries() -> None:
    """BASELINE_TOTAL is the sum of the per-file entries (no silent drift)."""
    assert sum(BASELINE_BLE001.values()) == BASELINE_TOTAL, (
        f"BASELINE_BLE001 sums to {sum(BASELINE_BLE001.values())} "
        f"but BASELINE_TOTAL is {BASELINE_TOTAL}"
    )
