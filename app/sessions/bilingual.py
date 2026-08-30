from __future__ import annotations

import os
from pathlib import Path


def create_bilingual_transcript(
    *,
    destination: Path,
    session_name: str,
    date: str,
    source_language: str,
    target_language: str,
    english_path: Path,
    russian_path: Path,
) -> None:
    english = english_path.read_text(encoding="utf-8").strip()
    russian = russian_path.read_text(encoding="utf-8").strip()
    content = (
        f"SESSION: {session_name}\n"
        f"DATE: {date}\n"
        f"LANGUAGES: {source_language} -> {target_language}\n"
        "ALIGNMENT: Whole-session chronological block; phrase-level timing was unavailable.\n\n"
        "----------------------------------------\n\n"
        f"ENGLISH\n{english}\n\n"
        f"RUSSIAN\n{russian}\n"
    )
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(destination)

