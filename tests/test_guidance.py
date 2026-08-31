from __future__ import annotations

from pathlib import Path

import pytest

from app.guidance import (
    archive_guidance_documents,
    build_transcription_prompt,
    load_guidance_documents,
)


def test_guidance_is_validated_deduplicated_and_archived(tmp_path: Path) -> None:
    source = tmp_path / "church background.md"
    source.write_text("Purpose\r\nGrace and discipleship\r\n", encoding="utf-8")
    documents = load_guidance_documents(
        background_files=[source],
        session_files=[source],
    )

    assert len(documents) == 1
    assert documents[0].source_kind == "session"
    destination = tmp_path / "session" / "supporting-documents"
    destination.parent.mkdir()
    records = archive_guidance_documents(documents, destination)
    assert records[0]["filename"] == source.name
    assert (destination / source.name).read_text(encoding="utf-8") == (
        "Purpose\nGrace and discipleship\n"
    )


def test_guidance_prompt_is_bounded_and_warns_against_invention(tmp_path: Path) -> None:
    source = tmp_path / "notes.txt"
    source.write_text("Romans chapter eight", encoding="utf-8")
    documents = load_guidance_documents(session_files=[source])
    prompt, truncated = build_transcription_prompt(
        "A church sermon.",
        documents,
        max_characters=6,
    )

    assert "A church sermon." in prompt
    assert "Romans" in prompt
    assert "Transcribe only audible speech" in prompt
    assert truncated is True


def test_session_notes_take_priority_over_reusable_background(tmp_path: Path) -> None:
    background = tmp_path / "background.txt"
    session = tmp_path / "sunday.txt"
    background.write_text("B" * 100, encoding="utf-8")
    session.write_text("Romans eight", encoding="utf-8")
    documents = load_guidance_documents(
        background_files=[background],
        session_files=[session],
    )
    prompt, truncated = build_transcription_prompt(
        "",
        documents,
        max_characters=len("Romans eight"),
    )

    assert "Romans eight" in prompt
    assert "BBBB" not in prompt
    assert truncated is True


def test_guidance_rejects_binary_or_unsupported_files(tmp_path: Path) -> None:
    binary = tmp_path / "notes.pdf"
    binary.write_bytes(b"%PDF")
    with pytest.raises(ValueError, match="Unsupported guidance"):
        load_guidance_documents(session_files=[binary])

    invalid = tmp_path / "notes.txt"
    invalid.write_bytes(b"\xff\xfe")
    with pytest.raises(ValueError, match="UTF-8"):
        load_guidance_documents(session_files=[invalid])
