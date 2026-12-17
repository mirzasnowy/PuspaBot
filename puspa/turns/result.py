"""Turn outcome types: status constants and ``TurnResult``.

Split out of ``puspa.turns.loop`` (size ratchet); re-exported
there so existing imports keep working.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .messages import InternalMessage

#: Turn statuses. "failed" covers timeouts, all-tiers failures,
#: and Rupiah-budget exhaustion; the message says which.
TURN_COMPLETED = "completed"
TURN_INTERRUPTED = "interrupted"
TURN_BUDGET_EXCEEDED = "budget_exceeded"
TURN_FAILED = "failed"


@dataclass
class TurnResult:
    """What one turn produced, and what it cost."""

    status: str
    text: str = ""
    message: str = ""
    messages: list[InternalMessage] = field(default_factory=list)
    iterations_used: int = 0
    iterations_limit: int = 0
    subagent_iterations_used: int = 0
    cost_rp: int = 0
    tier_used: str = ""
    attempts: list = field(default_factory=list)
    hops: list = field(default_factory=list)
    repairs: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    #: Act-vs-ask verdicts the intent advisor gave during this turn
    #: (K1, ``puspa.intent.turn_wiring.IntentTurnAdvisor``): one
    #: ``ActAskDecision`` per tool call the advisor was consulted
    #: on, in order. Empty when no advisor is wired in — the loop's
    #: behaviour without an advisor is unchanged.
    intent_decisions: list = field(default_factory=list)
    #: Autonomy-dial verdicts the dial gave during this turn (K11,
    #: ``puspa.autonomy.dial.AutonomyDial``): one ``DialDecision``
    #: per tool call the dial was consulted on, in order. Empty
    #: when no dial is wired in — the loop's behaviour without a
    #: dial is unchanged.
    dial_decisions: list = field(default_factory=list)
    #: Conflict verdicts the gate gave during this turn (K13), one per tool call, in order.
    conflict_decisions: list = field(default_factory=list)


def _result_text(result) -> str:
    """Render a tool result as the text of a tool-result message."""
    import json

    if isinstance(result, str):
        return result
    if isinstance(result, dict) and "error" in result and len(result) == 1:
        return str(result["error"])
    return json.dumps(result, ensure_ascii=False, default=str)


def _last_user_text(messages: list[InternalMessage]) -> str:
    """Text of the last user message, or "" when there is none.

    Only ``text`` blocks count; a user message with no text
    (images only) narrows on "" and therefore fails open.
    """
    for message in reversed(messages):
        if message.role != "user":
            continue
        parts = [
            block.get("text", "")
            for block in message.blocks
            if block.get("type") == "text" and block.get("text")
        ]
        return " ".join(parts)
    return ""
