from __future__ import annotations

import asyncio
import json
import wave
from pathlib import Path

import pytest

from app.audio.playback import NullPlayback
from app.guidance import load_guidance_documents
from app.session import LiveSession, SessionState
from app.transcription.mock import MockTranscriptionService
from app.translation.mock import MockTranslationTransport
from tests.conftest import FakeAudioSource


@pytest.mark.asyncio
async def test_full_mock_session_creates_required_artifacts(app_config) -> None:
    source = FakeAudioSource(chunks=30)
    notes = app_config.storage.sessions_directory.parent / "notes.txt"
    notes.write_text("The Sermon on the Mount", encoding="utf-8")
    transports: list[MockTranslationTransport] = []

    def factory() -> MockTranslationTransport:
        value = MockTranslationTransport(transcript_deltas=["Доброе утро."])
        transports.append(value)
        return value

    session = LiveSession(
        config=app_config,
        source=source,
        playback=NullPlayback(),
        transport_factory=factory,
        transcription_service=MockTranscriptionService("Good morning, church."),
        guidance_documents=tuple(load_guidance_documents(session_files=[notes])),
    )
    assert await session.start("Sunday Service") == SessionState.LIVE
    await session.wait_until_source_ends()
    assert await session.stop() == SessionState.COMPLETE
    paths = session.paths
    assert paths is not None
    assert paths.english_audio.exists()
    assert paths.russian_audio.exists()
    assert "Доброе утро." in paths.russian_transcript.read_text(encoding="utf-8")
    assert paths.english_transcript.read_text(encoding="utf-8") == "Good morning, church.\n"
    assert paths.bilingual_transcript.exists()
    assert not (paths.directory / "russian-transcript.json").exists()
    assert not (paths.directory / "english-transcript.json").exists()
    with wave.open(str(paths.english_audio), "rb") as recording:
        assert recording.getnframes() > 0
    metadata = json.loads(paths.metadata.read_text(encoding="utf-8"))
    assert metadata["state"] == "COMPLETE"
    assert metadata["completion_status"] == "complete"
    assert metadata["metrics"]["recording_bytes"] > 0
    assert metadata["guidance"]["live_translation_applied"] is False
    assert metadata["guidance"]["post_transcription_applied"] is True
    assert metadata["guidance"]["documents"][0]["filename"] == "notes.txt"


@pytest.mark.asyncio
async def test_disconnect_reconnect_does_not_stop_local_recording(app_config) -> None:
    source = FakeAudioSource(chunks=100, delay=0.005)
    transports: list[MockTranslationTransport] = []

    def factory() -> MockTranslationTransport:
        value = (
            MockTranslationTransport(fail_after_sends=0)
            if not transports
            else MockTranslationTransport(transcript_deltas=["Снова в эфире."])
        )
        transports.append(value)
        return value

    session = LiveSession(
        config=app_config,
        source=source,
        playback=NullPlayback(),
        transport_factory=factory,
        transcription_service=MockTranscriptionService(),
    )
    await session.start("Reconnect Test")
    for _ in range(100):
        if len(transports) >= 2:
            break
        await asyncio.sleep(0.01)
    await session.stop()
    assert len(transports) >= 2
    assert session.metrics.reconnect_count >= 1
    assert session.metrics.recording_bytes > 0
    events = session.paths.events.read_text(encoding="utf-8")
    assert "reconnect.started" in events
    assert "reconnect.succeeded" in events


@pytest.mark.asyncio
async def test_server_expiry_rotates_translation_session(app_config) -> None:
    source = FakeAudioSource(chunks=150, delay=0.01)
    transports: list[MockTranslationTransport] = []

    def factory() -> MockTranslationTransport:
        value = MockTranslationTransport(expires_in=0.05 if not transports else 3_600)
        transports.append(value)
        return value

    session = LiveSession(
        config=app_config,
        source=source,
        playback=NullPlayback(),
        transport_factory=factory,
        transcription_service=MockTranscriptionService(),
    )
    await session.start("Rotation Test")
    for _ in range(150):
        if len(transports) >= 2:
            break
        await asyncio.sleep(0.01)
    await session.stop()
    assert len(transports) >= 2
    assert "session.rotation" in session.paths.events.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_transcription_failure_preserves_recording_and_metadata(app_config) -> None:
    class FailingTranscription(MockTranscriptionService):
        async def transcribe(self, audio_path: Path, transcript_path: Path) -> str:
            raise ConnectionError("offline")

    session = LiveSession(
        config=app_config,
        source=FakeAudioSource(chunks=10),
        playback=NullPlayback(),
        transport_factory=lambda: MockTranslationTransport(),
        transcription_service=FailingTranscription(),
    )
    await session.start("Failure Test")
    await session.wait_until_source_ends()
    await session.stop()
    metadata = json.loads(session.paths.metadata.read_text(encoding="utf-8"))
    assert session.paths.english_audio.exists()
    assert metadata["state"] == "COMPLETE"
    assert metadata["completion_status"] == "complete_with_errors"
    assert metadata["transcription_status"] == "failed"
