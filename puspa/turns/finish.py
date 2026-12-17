"""Turn finishing: build the ``TurnResult`` for each ending.

Split out of ``puspa.turns.loop`` (size ratchet) as a mixin:
``TurnLoop`` inherits these methods unchanged. Each finish records
its ledger event through ``self._record`` and restores the
checkpoint where the ending requires it.
"""

from __future__ import annotations

from .result import (
    TURN_BUDGET_EXCEEDED,
    TURN_COMPLETED,
    TURN_FAILED,
    TURN_INTERRUPTED,
    TurnResult,
)
from .turn_recover import interruption_note, recovery_note, restore_checkpoint


class TurnFinishMixin:
    """The four turn endings, mixed into ``TurnLoop``."""

    def _record(self, event_type: str, content: dict) -> None:
        raise NotImplementedError

    def _finish_completed(
        self,
        history,
        budget,
        reply,
        repairs,
        notes,
        attempts,
        hops,
        cost_rp,
        tier_used,
        agent_id,
        task_id,
        intent_decisions=None,
        dial_decisions=None,
        conflict_decisions=None,
    ) -> TurnResult:
        self._record(
            "turn_completed",
            {
                "agent_id": agent_id,
                "task_id": task_id,
                "iterations_used": budget.used,
                "cost_rp": cost_rp,
            },
        )
        return TurnResult(
            status=TURN_COMPLETED,
            text=reply.text,
            message="turn completed",
            messages=history,
            iterations_used=budget.used,
            iterations_limit=budget.max_iterations,
            cost_rp=cost_rp,
            tier_used=tier_used,
            attempts=attempts,
            hops=hops,
            repairs=repairs,
            notes=notes,
            intent_decisions=list(intent_decisions) if intent_decisions is not None else [],
            dial_decisions=list(dial_decisions) if dial_decisions is not None else [],
            conflict_decisions=list(conflict_decisions) if conflict_decisions is not None else [],
        )

    def _finish_interrupted(
        self,
        checkpoint,
        budget,
        repairs,
        notes,
        attempts,
        hops,
        cost_rp,
        agent_id,
        task_id,
        reason: str | None = None,
    ) -> TurnResult:
        restored = restore_checkpoint(checkpoint)
        note = interruption_note()
        event_content: dict = {
            "agent_id": agent_id,
            "task_id": task_id,
            "iterations_used": budget.used,
        }
        result_notes = [*notes, recovery_note("interrupted by the user")]
        if reason is not None:
            # A takeover hold, not a user interrupt: the message
            # says so, and the sink event carries the reason so
            # the live view can tell the two apart.
            note = reason
            event_content["reason"] = reason
            result_notes = [*notes, recovery_note(reason)]
        self._record("turn_interrupted", event_content)
        return TurnResult(
            status=TURN_INTERRUPTED,
            text="",
            message=note,
            messages=restored,
            iterations_used=budget.used,
            iterations_limit=budget.max_iterations,
            cost_rp=cost_rp,
            attempts=attempts,
            hops=hops,
            repairs=repairs,
            notes=result_notes,
        )

    def _finish_budget(
        self,
        checkpoint,
        budget,
        exc,
        repairs,
        notes,
        attempts,
        hops,
        cost_rp,
        agent_id,
        task_id,
    ) -> TurnResult:
        restored = restore_checkpoint(checkpoint)
        self._record(
            "budget_exceeded",
            {
                "agent_id": agent_id,
                "task_id": task_id,
                "iterations_used": budget.used,
                "limit": budget.max_iterations,
            },
        )
        return TurnResult(
            status=TURN_BUDGET_EXCEEDED,
            text="",
            message=str(exc),
            messages=restored,
            iterations_used=budget.used,
            iterations_limit=budget.max_iterations,
            cost_rp=cost_rp,
            attempts=attempts,
            hops=hops,
            repairs=repairs,
            notes=[*notes, recovery_note("iteration budget exhausted")],
        )

    def _finish_failed(
        self,
        checkpoint,
        budget,
        message,
        repairs,
        notes,
        attempts,
        hops,
        cost_rp,
        agent_id,
        task_id,
    ) -> TurnResult:
        restored = restore_checkpoint(checkpoint)
        self._record(
            "turn_failed",
            {"agent_id": agent_id, "task_id": task_id, "reason": message},
        )
        return TurnResult(
            status=TURN_FAILED,
            text="",
            message=message,
            messages=restored,
            iterations_used=budget.used,
            iterations_limit=budget.max_iterations,
            cost_rp=cost_rp,
            attempts=attempts,
            hops=hops,
            repairs=repairs,
            notes=[*notes, recovery_note(message)],
        )
