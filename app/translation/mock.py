from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

from .base import TranslationEvent, TranslationTransport


class MockTranslationTransport(TranslationTransport):
    def __init__(
        self,
        *,
        transcript_deltas: list[str] | None = None,
        echo_audio: bool = True,
        fail_after_sends: int | None = None,
        expires_in: float = 3_600,
    ):
        self.transcript_deltas = list(transcript_deltas or [])
        self.echo_audio = echo_audio
        self.fail_after_sends = fail_after_sends
        self.expires_in = expires_in
        self.session_id: str | None = None
        self.expires_at: float | None = None
        self.sent_audio: list[bytes] = []
        self._events: asyncio.Queue[TranslationEvent | None] = asyncio.Queue()
        self._send_count = 0
        self._connected = False

    async def connect(self) -> None:
        self._connected = True
        self.session_id = f"mock-{id(self)}"
        self.expires_at = time.time() + self.expires_in

    async def send_audio(self, pcm16_24khz_mono: bytes) -> None:
        if not self._connected:
            raise ConnectionError("mock transport is disconnected")
        self._send_count += 1
        if self.fail_after_sends is not None and self._send_count > self.fail_after_sends:
            self._connected = False
            raise ConnectionError("injected mock disconnect")
        self.sent_audio.append(pcm16_24khz_mono)
        elapsed = self._send_count * 200
        if self.echo_audio:
            await self._events.put(
                TranslationEvent("session.output_audio.delta", pcm16_24khz_mono, elapsed)
            )
        if self.transcript_deltas:
            await self._events.put(
                TranslationEvent(
                    "session.output_transcript.delta",
                    self.transcript_deltas.pop(0),
                    elapsed,
                )
            )

    async def events(self) -> AsyncIterator[TranslationEvent]:
        while True:
            event = await self._events.get()
            if event is None:
                return
            yield event
            if event.type == "session.closed":
                return

    async def close_input(self) -> None:
        if self._connected:
            self._connected = False
            await self._events.put(TranslationEvent("session.closed"))

    async def abort(self) -> None:
        self._connected = False
        await self._events.put(None)

