from __future__ import annotations

import types
import wave
from pathlib import Path

import pytest

import app.transcription.openai_transcription as module
from app.guidance import load_guidance_documents
from app.transcription.openai_transcription import OpenAITranscriptionService, chunk_wav


def _write_wav(path: Path, frames: int, sample_rate: int = 8_000) -> None:
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(b"\x10\x00" * frames)


def test_large_wav_is_automatically_chunked_inside_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "english-original.wav"
    _write_wav(source, 160_000)
    monkeypatch.setattr(module, "API_FILE_LIMIT_BYTES", 200_000)
    chunks = chunk_wav(source, target_mb=0.1, silence_search_seconds=0.2)
    assert len(chunks) > 1
    assert all(path.parent == tmp_path / ".transcription-chunks" for path in chunks)
    with wave.open(str(chunks[0]), "rb") as value:
        assert value.getnchannels() == 1


@pytest.mark.asyncio
async def test_gpt_transcribe_receives_documented_context_hints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "english-original.wav"
    destination = tmp_path / "english-transcript.txt"
    terminology = tmp_path / "terms.txt"
    _write_wav(source, 8_000)
    terminology.write_text("Jesus Christ\nJohn 3:16\n", encoding="utf-8")
    notes = tmp_path / "sermon-notes.md"
    notes.write_text("# Romans 8\nAdoption and assurance", encoding="utf-8")
    calls: list[dict] = []

    class FakeTranscriptions:
        def create(self, **kwargs):
            calls.append(kwargs)
            return types.SimpleNamespace(text="Good morning, church.")

    class FakeClient:
        def __init__(self, **_kwargs):
            self.audio = types.SimpleNamespace(transcriptions=FakeTranscriptions())

    monkeypatch.setattr(module, "OpenAI", FakeClient)
    service = OpenAITranscriptionService(
        api_key="test",
        model="gpt-transcribe",
        prompt="A church sermon.",
        terminology_file=terminology,
        source_language="en",
        guidance_documents=load_guidance_documents(session_files=[notes]),
    )
    text = await service.transcribe(source, destination)
    assert text == "Good morning, church."
    assert destination.read_text(encoding="utf-8") == "Good morning, church.\n"
    assert calls[0]["model"] == "gpt-transcribe"
    assert calls[0]["languages"] == ["en"]
    assert "John 3:16" in calls[0]["keywords"]
    assert "Adoption and assurance" in calls[0]["prompt"]
    assert "never insert document text that was not spoken" in calls[0]["prompt"]
    assert "extra_body" not in calls[0]
