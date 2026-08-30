from __future__ import annotations

import base64
import json
import time

import pytest

from app.translation.openai_realtime import OpenAIRealtimeTranslation


class FakeSocket:
    def __init__(self):
        self.sent: list[dict] = []
        self.messages = [
            json.dumps(
                {
                    "type": "session.created",
                    "session": {
                        "id": "sess_test",
                        "expires_at": time.time() + 60,
                    },
                }
            )
        ]
        self.closed = False

    async def send(self, raw: str) -> None:
        event = json.loads(raw)
        self.sent.append(event)
        if event["type"] == "session.update":
            self.messages.append(json.dumps({"type": "session.updated", "session": {}}))
        elif event["type"] == "session.input_audio_buffer.append":
            self.messages.extend(
                [
                    json.dumps(
                        {
                            "type": "session.output_transcript.delta",
                            "delta": " Привет",
                            "elapsed_ms": 200,
                        }
                    ),
                    json.dumps(
                        {
                            "type": "session.output_audio.delta",
                            "delta": base64.b64encode(b"\x00\x00" * 10).decode(),
                            "sample_rate": 24000,
                            "channels": 1,
                            "format": "pcm16",
                        }
                    ),
                ]
            )
        elif event["type"] == "session.close":
            self.messages.append(json.dumps({"type": "session.closed"}))

    async def recv(self) -> str:
        for _ in range(100):
            if self.messages:
                return self.messages.pop(0)
            await __import__("asyncio").sleep(0.001)
        raise ConnectionError("no fake message")

    async def close(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_documented_translation_websocket_events(monkeypatch: pytest.MonkeyPatch) -> None:
    socket = FakeSocket()

    async def fake_connect(*_args, **_kwargs):
        return socket

    monkeypatch.setattr("app.translation.openai_realtime.connect", fake_connect)
    transport = OpenAIRealtimeTranslation(
        api_key="test-key",
        model="gpt-realtime-translate",
        target_language="ru",
        source_live_transcript=True,
    )
    await transport.connect()
    await transport.send_audio(b"\x01\x00" * 4_800)
    events = transport.events()
    transcript = await anext(events)
    audio = await anext(events)
    await transport.close_input()
    closed = await anext(events)
    assert transcript.type == "session.output_transcript.delta"
    assert transcript.delta == " Привет"
    assert audio.delta == b"\x00\x00" * 10
    assert closed.type == "session.closed"
    assert socket.sent[0]["session"]["audio"]["output"]["language"] == "ru"
    assert socket.sent[0]["session"]["audio"]["input"]["transcription"]["model"] == "gpt-realtime-whisper"
    appended = socket.sent[1]
    assert appended["type"] == "session.input_audio_buffer.append"
    assert base64.b64decode(appended["audio"]) == b"\x01\x00" * 4_800
    await transport.abort()

