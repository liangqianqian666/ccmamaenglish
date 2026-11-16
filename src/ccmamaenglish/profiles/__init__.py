"""Pluggable business logic behind the :class:`AgentProfile` seam.

This package deliberately does not re-export concrete profiles. The gateway
imports :mod:`ccmamaenglish.profiles.base` and
:mod:`ccmamaenglish.profiles.loader` only, so swapping a profile never touches
gateway code.
"""
