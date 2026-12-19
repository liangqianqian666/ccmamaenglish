"""Voice identity and per-level speed for one turn.

The single source of truth for CC Mama's voices lives here: the selectable
``cosyvoice-v3-flash`` catalog, the default voice and the calibrated ADR
0.6-1.0x speed targets mapped to CosyVoice's ``rate`` multiplier. No other
module hard-codes a voice id.

CosyVoice's run-task ``rate`` is a direct speed multiplier in ``[0.5, 2.0]``
(1.0 = natural speed), so the ADR target multipliers are used unchanged. The
API floor of 0.5 leaves margin below L1. The values match the speeds in
``data/constraint_cards.json``; a test keeps the two in sync.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from ...config import DEFAULT_TTS_VOICE_ID, tts_voice_id
from ..base import Voice, validate_level

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class VoiceChoice:
    """One selectable CosyVoice system voice shown to parents."""

    voice_id: str
    label: str
    group: str
    is_default: bool = False


#: The six ``cosyvoice-v3-flash`` system voices Sisi auditioned and approved
#: (2026-12-19): three adult-female voices and three child voices. All support
#: zh+en mixed reading and stay on the same model, so voice choice never
#: changes the per-character price. The cloud parent app keeps its own copy of
#: this list for its form; both sides validate against it (ADR-0007).
VOICE_CATALOG: tuple[VoiceChoice, ...] = (
    VoiceChoice("longyingtao_v3", "龙应桃 · 温柔淡定", "成年女声"),
    VoiceChoice("longxing_v3", "龙星 · 温婉邻家", "成年女声", is_default=True),
    VoiceChoice("longwanjun_v3", "龙婉君 · 细腻柔声", "成年女声"),
    VoiceChoice("longjielidou_v3", "龙杰力豆 · 阳光顽皮", "童声"),
    VoiceChoice("longhuhu_v3", "龙呼呼 · 天真烂漫", "童声"),
    VoiceChoice("longshanshan_v3", "龙闪闪 · 戏剧化童声", "童声"),
)
VOICE_IDS = frozenset(choice.voice_id for choice in VOICE_CATALOG)

#: 龙星 (longxing_v3): 温婉邻家女, 20-25, cosyvoice-v3-flash, Beijing, zh+en.
#: The whole-product default; parents may pick any catalog voice per child
#: profile. The neutral default lives in ``ccmamaenglish.config`` so
#: non-profile callers never import this module just for the voice id.
DEFAULT_VOICE_ID = DEFAULT_TTS_VOICE_ID
DEFAULT_PITCH = 1.0


def resolve_voice_id(voice_id: str | None) -> str:
    """Resolve a session-selected voice against the catalog.

    An empty value means \"no parent choice\" and uses the configured default.
    An unknown id (stale metadata, tampered token) falls back to that default
    with a warning: a bad field must never stop a session from starting.
    """
    if not voice_id:
        return tts_voice_id()
    if voice_id in VOICE_IDS:
        return voice_id
    fallback = tts_voice_id()
    logger.warning("unknown voice id %r; falling back to %s", voice_id, fallback)
    return fallback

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
    """The voice CC Mama uses for a session, with pitch fixed for this slice.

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
