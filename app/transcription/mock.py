from __future__ import annotations

import os
from pathlib import Path

from .base import TranscriptionService


class MockTranscriptionService(TranscriptionService):
    def __init__(self, text: str = "Good morning, church."):
        self.text = text
        self.calls: list[Path] = []

    async def transcribe(self, audio_path: Path, transcript_path: Path) -> str:
        self.calls.append(audio_path)
        temporary = transcript_path.with_suffix(transcript_path.suffix + ".tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(self.text.rstrip() + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(transcript_path)
        return self.text

