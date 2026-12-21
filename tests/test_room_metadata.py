"""Room metadata wait: tolerate metadata landing just after connect."""

from __future__ import annotations

import asyncio

from ccmamaenglish.gateway.main import wait_for_room_metadata


class FakeRoom:
    def __init__(self, metadata: str = "") -> None:
        self.metadata = metadata
        self.handlers: dict[str, list] = {}

    def on(self, event: str, callback) -> None:
        self.handlers.setdefault(event, []).append(callback)

    def off(self, event: str, callback) -> None:
        if event in self.handlers and callback in self.handlers[event]:
            self.handlers[event].remove(callback)

    def emit_metadata_changed(self, new_metadata: str) -> None:
        old = self.metadata
        self.metadata = new_metadata
        for callback in list(self.handlers.get("room_metadata_changed", [])):
            callback(old, new_metadata)


def test_returns_existing_metadata_immediately() -> None:
    room = FakeRoom('{"child": {"name": "Mia"}}')

    result = asyncio.run(wait_for_room_metadata(room, timeout=0.5))

    assert result == '{"child": {"name": "Mia"}}'


def test_waits_for_metadata_arriving_just_after_connect() -> None:
    async def run() -> None:
        room = FakeRoom("")
        loop = asyncio.get_running_loop()
        loop.call_soon(room.emit_metadata_changed, '{"session_id": "s1"}')

        result = await wait_for_room_metadata(room, timeout=0.5)

        assert result == '{"session_id": "s1"}'
        assert room.handlers.get("room_metadata_changed") == []

    asyncio.run(run())


def test_times_out_to_empty_string_when_there_is_no_metadata() -> None:
    async def run() -> None:
        room = FakeRoom("")

        result = await wait_for_room_metadata(room, timeout=0.05)

        assert result == ""
        assert room.handlers.get("room_metadata_changed") == []

    asyncio.run(run())


def test_local_mode_does_not_wait_for_metadata_by_default() -> None:
    async def run() -> None:
        room = FakeRoom("")
        loop = asyncio.get_running_loop()
        started = loop.time()

        result = await wait_for_room_metadata(room)

        assert result == ""
        # Local mode must return without idling for a grace timeout.
        assert loop.time() - started < 0.05
        assert not room.handlers.get("room_metadata_changed")

    asyncio.run(run())
