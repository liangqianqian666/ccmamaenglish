"""The deterministic three-level scaffolding ladder for stuck turns.

``ARCHITECTURE.md`` §2.3 defines the ladder: ① an immersion hint (synonym,
two-choice question, slow down) → ② an English model sentence with a very short
Chinese backing phrase → ③ a new topic/activity reset. This module is a pure
state machine. It consumes the :class:`TurnSignal` values the classifier already
produces and returns an :class:`Intervention` for the next ``TurnInstruction``.
It never touches the level layer, the topic engine or gateway code; the profile
orchestrator applies ``reset_topic`` through its existing ``reprompt()`` path.

Only HELP and STUCK advance the ladder. PENDING is transparent: one silence
neither advances nor resets the run and fires no intervention. FLUENT and
PARTIAL_SUCCESS are positive signals, so they break the stuck run and reset the
ladder instead of escalating it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import IntEnum
from typing import Any

from ..base import Mode
from .signal_classifier import TurnSignal


class LadderStep(IntEnum):
    """The ladder rungs exposed to the session report.

    ``NONE`` is the resting state: no intervention fires and the next stuck
    turn starts again at ``IMMERSION_HINT``.
    """

    NONE = 0
    IMMERSION_HINT = 1
    SCAFFOLD = 2
    RESET_TOPIC = 3


@dataclass(frozen=True)
class Intervention:
    """One ladder intervention to apply to the next turn instruction."""

    step: LadderStep
    mode: Mode
    prompt_hint: str
    reset_topic: bool = False


NO_INTERVENTION = Intervention(
    step=LadderStep.NONE,
    mode="immersion",
    prompt_hint="",
)

#: Distinct ① hints. The cursor advances even across a fluent reset so the
#: same hint never fires twice in a row.
IMMERSION_HINTS: tuple[str, ...] = (
    (
        "Scaffolding step 1 (immersion hint, synonym): Offer one simple "
        "synonym for the key word, then wait for the child."
    ),
    (
        "Scaffolding step 1 (immersion hint, two-choice): Ask a two-choice "
        "question such as 'A or B?' and let the child pick."
    ),
    (
        "Scaffolding step 1 (immersion hint, slow down): Say the key word "
        "very slowly, then repeat the question once."
    ),
)

#: ② English model sentence plus a deliberately tiny Chinese backing phrase, so
#: the child hears the target once more without a stiff word-for-word gloss.
SCAFFOLD_HINT = (
    "Scaffolding step 2 (model and backing): Say one short English model "
    "sentence using the current pattern, then add a very short Chinese backing "
    "phrase of three to five characters."
)

#: ③ Reset the activity, never the difficulty. The topic hint carries the new
#: activity; the level, patterns, vocabulary and speed stay exactly as they are.
RESET_HINT = (
    "Scaffolding step 3 (new activity reset): Move to the activity in the "
    "topic hint and ask one fresh question about it. Keep the same level, "
    "sentence patterns, vocabulary and speaking speed."
)


class ScaffoldingLadder:
    """Track consecutive stuck signals and select the next intervention."""

    def __init__(self) -> None:
        self._step = LadderStep.NONE
        self._stuck_streak = 0
        self._scaffold_count = 0
        self._hint_cursor = 0

    @property
    def step(self) -> LadderStep:
        """The current rung (ticket 11 reads this)."""
        return self._step

    @property
    def scaffold_count(self) -> int:
        """How many ladder interventions have fired (ticket 11 reads this)."""
        return self._scaffold_count

    def dump_state(self) -> dict[str, object]:
        """Serialize the ladder cursor and counters for state snapshots."""
        return {
            "step": int(self._step),
            "stuck_streak": self._stuck_streak,
            "scaffold_count": self._scaffold_count,
            "hint_cursor": self._hint_cursor,
        }

    def load_state(self, data: Mapping[str, Any]) -> None:
        """Restore a snapshot produced by :meth:`dump_state`."""
        self._step = LadderStep(int(data["step"]))
        self._stuck_streak = int(data["stuck_streak"])
        self._scaffold_count = int(data["scaffold_count"])
        self._hint_cursor = int(data["hint_cursor"])

    def on_signal(self, signal: TurnSignal) -> Intervention:
        """Update the ladder for one classified signal.

        Returns the intervention the next instruction should carry. PENDING
        leaves the ladder untouched; the caller decides whether to surface an
        instruction at all.
        """
        if signal is TurnSignal.PENDING:
            return NO_INTERVENTION

        if signal is not TurnSignal.HELP and signal is not TurnSignal.STUCK:
            self._stuck_streak = 0
            self._step = LadderStep.NONE
            return NO_INTERVENTION

        self._stuck_streak += 1
        self._step = LadderStep(
            min(self._stuck_streak, int(LadderStep.RESET_TOPIC))
        )
        self._scaffold_count += 1
        return self._intervention()

    def _intervention(self) -> Intervention:
        if self._step is LadderStep.SCAFFOLD:
            return Intervention(
                step=LadderStep.SCAFFOLD,
                mode="scaffolding",
                prompt_hint=SCAFFOLD_HINT,
            )
        if self._step is LadderStep.RESET_TOPIC:
            return Intervention(
                step=LadderStep.RESET_TOPIC,
                mode="immersion",
                prompt_hint=RESET_HINT,
                reset_topic=True,
            )
        text = IMMERSION_HINTS[self._hint_cursor % len(IMMERSION_HINTS)]
        self._hint_cursor += 1
        return Intervention(
            step=LadderStep.IMMERSION_HINT,
            mode="immersion",
            prompt_hint=text,
        )
