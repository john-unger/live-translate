from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class TranscriptionService(ABC):
    @abstractmethod
    async def transcribe(self, audio_path: Path, transcript_path: Path) -> str: ...

