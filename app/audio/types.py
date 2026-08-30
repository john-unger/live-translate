from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AudioChunk:
    pcm16: bytes
    sample_rate: int
    channels: int = 1

    @property
    def frames(self) -> int:
        return len(self.pcm16) // (2 * self.channels)

    @property
    def duration_ms(self) -> float:
        return self.frames * 1_000.0 / self.sample_rate

