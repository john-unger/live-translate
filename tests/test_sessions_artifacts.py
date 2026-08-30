from __future__ import annotations

import json
from pathlib import Path

from app.sessions.bilingual import create_bilingual_transcript
from app.sessions.manager import SessionManager
from app.sessions.transcript import TranscriptWriter


def test_session_creation_has_one_canonical_transcript_per_language(tmp_path: Path) -> None:
    archive = SessionManager(tmp_path / "sessions").create("Sunday Service")
    files = {path.name for path in archive.paths.directory.iterdir()}
    assert "russian-transcript.txt" in files
    assert "events.jsonl" in files
    assert "session.json" in files
    assert "russian-transcript.json" not in files
    assert "english-transcript.json" not in files
    archive.close()


def test_transcript_deltas_are_visible_before_close(tmp_path: Path) -> None:
    path = tmp_path / "russian-transcript.txt"
    path.touch()
    writer = TranscriptWriter(path)
    writer.append("Доброе")
    assert path.read_text(encoding="utf-8") == "Доброе"
    writer.append(" утро")
    assert path.read_text(encoding="utf-8") == "Доброе утро"
    writer.finish()
    assert path.read_text(encoding="utf-8") == "Доброе утро\n"


def test_events_are_incremental_jsonl(tmp_path: Path) -> None:
    archive = SessionManager(tmp_path / "sessions").create("Test")
    archive.events.write("translation.audio", bytes=9600, elapsed_ms=200)
    lines = archive.paths.events.read_text(encoding="utf-8").splitlines()
    values = [json.loads(line) for line in lines]
    assert values[-1]["type"] == "translation.audio"
    assert "audio" not in values[-1]
    archive.close()


def test_bilingual_transcript_uses_honest_whole_session_alignment(tmp_path: Path) -> None:
    english = tmp_path / "english-transcript.txt"
    russian = tmp_path / "russian-transcript.txt"
    output = tmp_path / "bilingual-transcript.txt"
    english.write_text("Good morning.", encoding="utf-8")
    russian.write_text("Доброе утро.", encoding="utf-8")
    create_bilingual_transcript(
        destination=output,
        session_name="Sunday",
        date="2026-08-30",
        source_language="English",
        target_language="Russian",
        english_path=english,
        russian_path=russian,
    )
    value = output.read_text(encoding="utf-8")
    assert "Whole-session chronological block" in value
    assert "Good morning." in value
    assert "Доброе утро." in value

