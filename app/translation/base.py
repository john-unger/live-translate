from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncIterator


@dataclass(frozen=True, slots=True)
class TranslationEvent:
    type: str
    delta: str | bytes | None = None
    elapsed_ms: int | None = None
    data: dict[str, Any] = field(default_factory=dict)


class TranslationTransport(ABC):
    session_id: str | None = None
    expires_at: float | None = None

    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def send_audio(self, pcm16_24khz_mono: bytes) -> None: ...

    @abstractmethod
    def events(self) -> AsyncIterator[TranslationEvent]: ...

    @abstractmethod
    async def close_input(self) -> None: ...

    @abstractmethod
    async def abort(self) -> None: ...

