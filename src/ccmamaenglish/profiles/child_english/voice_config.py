"""Voice identity and per-level speed for one turn.

The single source of truth for CC Mama's voice lives here. Ticket 05 picked a
warm adult-female ``cosyvoice-v3-flash`` system voice and calibrated the ADR's
0.6-1.0x placement targets to CosyVoice's ``rate`` multiplier. No other module
hard-codes the voice id.

CosyVoice's run-task ``rate`` is a direct speed multiplier in ``[0.5, 2.0]``
(1.0 = natural speed), so the ADR target multipliers are used unchanged. The
API floor of 0.5 leaves margin below L1. The values match the speeds in
``data/constraint_cards.json``; a test keeps the two in sync.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from ...config import DEFAULT_TTS_VOICE_ID, tts_voice_id
from ..base import Voice, validate_level

#: 龙媛 (longyuan_v3): 温暖治愈女, 35-40, cosyvoice-v3-flash, Beijing, zh+en.
#: The official "warm healing" trait and maternal age band best match the
#: "CC 妈妈" brief; Sisi's human audition is still pending. The neutral default
#: lives in ``ccmamaenglish.config`` so non-profile callers never import this
#: module just for the voice id.
DEFAULT_VOICE_ID = DEFAULT_TTS_VOICE_ID
DEFAULT_PITCH = 1.0

#: ADR targets: L1 0.6-0.7x, L2 0.7-0.8x, L3 0.8x, L4 0.9x, L5 1.0x.
#: L1/L2 use the midpoint of their window; the rest are exact.
CALIBRATED_SPEED_BY_LEVEL: Mapping[int, float] = MappingProxyType(
    {
        1: 0.65,
        2: 0.75,
        3: 0.8,
        4: 0.9,
        5: 1.0,
    }
)


@dataclass(frozen=True)
class VoiceConfig:
    """The one warm voice CC Mama uses, with pitch fixed for this slice.

    ``speed_by_level`` holds the calibrated CosyVoice ``rate`` for each level.
    An entry overrides the level card's target speed; a level missing from the
    map falls back to the card speed, which keeps injected test configs simple.
    """

    voice_id: str = field(default_factory=tts_voice_id)
    pitch: float = DEFAULT_PITCH
    speed_by_level: Mapping[int, float] = field(
        default_factory=lambda: CALIBRATED_SPEED_BY_LEVEL
    )

    def voice_for_level(self, level: int, card_speed: float) -> Voice:
        """Pair the configured voice identity with the level's speaking speed."""
        validate_level(level)
        return Voice(
            voice_id=self.voice_id,
            speed=self.speed_by_level.get(level, card_speed),
            pitch=self.pitch,
        )


DEFAULT_VOICE_CONFIG = VoiceConfig()
