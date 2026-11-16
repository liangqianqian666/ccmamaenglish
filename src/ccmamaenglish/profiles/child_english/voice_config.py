"""Voice identity and per-level speed for one turn.

Ticket 04 only needs a stable voice id plus a speed that comes from the level's
constraint card (the ADR's 0.6-1.0x placement multipliers). Ticket 05 owns the
real calibration: it will replace these placeholders with measured CosyVoice
rate values and may add a per-level speed map here. Nothing in ``profile.py``
hard-codes a voice.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..base import Voice, validate_level

DEFAULT_VOICE_ID = "longanyang"
DEFAULT_PITCH = 1.0


@dataclass(frozen=True)
class VoiceConfig:
    """The one warm voice CC Mama uses, with pitch fixed for this slice.

    ``speed_by_level`` starts empty so the ADR target multiplier from the
    constraint card is the placeholder. Ticket 05 fills it with calibrated
    CosyVoice rate values; an entry overrides the card's target for that level.
    """

    voice_id: str = DEFAULT_VOICE_ID
    pitch: float = DEFAULT_PITCH
    speed_by_level: Mapping[int, float] = field(default_factory=dict)

    def voice_for_level(self, level: int, card_speed: float) -> Voice:
        """Pair the configured voice identity with the level's speaking speed."""
        validate_level(level)
        return Voice(
            voice_id=self.voice_id,
            speed=self.speed_by_level.get(level, card_speed),
            pitch=self.pitch,
        )


DEFAULT_VOICE_CONFIG = VoiceConfig()
