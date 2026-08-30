from __future__ import annotations

import asyncio
import base64
import getpass
import hashlib
import json
import platform
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlencode

from websockets.asyncio.client import ClientConnection, connect

from .base import TranslationEvent, TranslationTransport

REALTIME_TRANSLATION_URL = "wss://api.openai.com/v1/realtime/translations"


def safety_identifier() -> str:
    local_identity = f"{getpass.getuser()}@{platform.node()}".encode("utf-8")
    return "church-translator-" + hashlib.sha256(local_identity).hexdigest()[:32]


class RealtimeAPIError(RuntimeError):
    pass


class OpenAIRealtimeTranslation(TranslationTransport):
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        target_language: str,
        source_live_transcript: bool = False,
        source_transcription_model: str = "gpt-realtime-whisper",
        noise_reduction: str | None = None,
        connect_timeout: float = 15.0,
    ):
        self.api_key = api_key
        self.model = model
        self.target_language = target_language
        self.source_live_transcript = source_live_transcript
        self.source_transcription_model = source_transcription_model
        self.noise_reduction = noise_reduction
        self.connect_timeout = connect_timeout
        self.session_id: str | None = None
        self.expires_at: float | None = None
        self._socket: ClientConnection | None = None
        self._closing = False

    async def connect(self) -> None:
        url = f"{REALTIME_TRANSLATION_URL}?{urlencode({'model': self.model})}"
        self._socket = await asyncio.wait_for(
            connect(
                url,
                additional_headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "OpenAI-Safety-Identifier": safety_identifier(),
                },
                open_timeout=self.connect_timeout,
                ping_interval=20,
                ping_timeout=20,
                max_size=4 * 1024 * 1024,
            ),
            timeout=self.connect_timeout,
        )
        created = await self._receive_json(timeout=self.connect_timeout)
        if created.get("type") == "error":
            await self.abort()
            raise RealtimeAPIError(self._error_message(created))
        if created.get("type") != "session.created":
            await self.abort()
            raise RealtimeAPIError(f"Expected session.created, received {created.get('type')}")
        session = created.get("session", {})
        self.session_id = session.get("id")
        self.expires_at = float(session["expires_at"]) if session.get("expires_at") else None
        audio_input: dict[str, Any] = {"noise_reduction": None}
        if self.noise_reduction:
            audio_input["noise_reduction"] = {"type": self.noise_reduction}
        if self.source_live_transcript:
            audio_input["transcription"] = {"model": self.source_transcription_model}
        update = {
            "type": "session.update",
            "session": {
                "audio": {
                    "input": audio_input,
                    "output": {"language": self.target_language},
                }
            },
        }
        await self._socket.send(json.dumps(update))
        updated = await self._receive_json(timeout=self.connect_timeout)
        if updated.get("type") == "error":
            await self.abort()
            raise RealtimeAPIError(self._error_message(updated))
        if updated.get("type") != "session.updated":
            await self.abort()
            raise RealtimeAPIError(f"Expected session.updated, received {updated.get('type')}")
        self._closing = False

    async def _receive_json(self, timeout: float | None = None) -> dict[str, Any]:
        if self._socket is None:
            raise RuntimeError("Realtime translation socket is not connected")
        raw = await asyncio.wait_for(self._socket.recv(), timeout) if timeout else await self._socket.recv()
        if not isinstance(raw, str):
            raw = raw.decode("utf-8")
        return json.loads(raw)

    @staticmethod
    def _error_message(event: dict[str, Any]) -> str:
        error = event.get("error") or {}
        return str(error.get("message") or error.get("code") or "Realtime API error")

    async def send_audio(self, pcm16_24khz_mono: bytes) -> None:
        if self._socket is None or self._closing:
            raise RuntimeError("Realtime translation session is not accepting audio")
        await self._socket.send(
            json.dumps(
                {
                    "type": "session.input_audio_buffer.append",
                    "audio": base64.b64encode(pcm16_24khz_mono).decode("ascii"),
                },
                separators=(",", ":"),
            )
        )

    async def events(self) -> AsyncIterator[TranslationEvent]:
        while self._socket is not None:
            event = await self._receive_json()
            event_type = str(event.get("type", "unknown"))
            if event_type == "session.output_audio.delta":
                yield TranslationEvent(
                    event_type,
                    base64.b64decode(event.get("delta", "")),
                    event.get("elapsed_ms"),
                    event,
                )
            elif event_type in (
                "session.output_transcript.delta",
                "session.input_transcript.delta",
            ):
                yield TranslationEvent(
                    event_type, event.get("delta", ""), event.get("elapsed_ms"), event
                )
            elif event_type == "error":
                yield TranslationEvent(event_type, self._error_message(event), data=event)
            else:
                yield TranslationEvent(event_type, data=event)
            if event_type == "session.closed":
                return

    async def close_input(self) -> None:
        if self._socket is not None and not self._closing:
            self._closing = True
            await self._socket.send(json.dumps({"type": "session.close"}))

    async def abort(self) -> None:
        socket, self._socket = self._socket, None
        if socket is not None:
            await socket.close()


async def test_openai_connection(
    *,
    api_key: str,
    model: str = "gpt-realtime-translate",
    target_language: str = "ru",
    timeout: float = 15.0,
) -> tuple[str | None, float | None]:
    transport = OpenAIRealtimeTranslation(
        api_key=api_key,
        model=model,
        target_language=target_language,
        connect_timeout=timeout,
    )
    try:
        await transport.connect()
        await transport.close_input()
        async for event in transport.events():
            if event.type == "session.closed":
                break
        return transport.session_id, transport.expires_at
    finally:
        await transport.abort()

