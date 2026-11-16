"""LiveKit Agents voice gateway (base B).

The gateway owns WebRTC, VAD, turns, I/O and asyncio. All business decisions
are delegated to an :class:`ccmamaenglish.profiles.base.AgentProfile` loaded at
runtime; no concrete profile is referenced here.
"""
