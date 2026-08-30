from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.audio.capture import AudioSource
from app.audio.types import AudioChunk
from app.config import AppConfig


def pytest_configure(config: pytest.Config) -> None:
    """Make the repository-local temp parent available in a fresh clone."""
    base_temp = config.getoption("basetemp")
    if base_temp:
        Path(base_temp).parent.mkdir(parents=True, exist_ok=True)


class FakeAudioSource(AudioSource):
    def __init__(
        self,
        *,
        chunks: int = 20,
        sample_rate: int = 48_000,
        block_ms: int = 20,
        delay: float = 0.0,
    ):
        self.sample_rate = sample_rate
        self.channels = 1
        self.dropped_chunks = 0
        self.total_chunks = chunks
        self.block_ms = block_ms
        self.delay = delay
        self.index = 0
        self.started = False
        self.stopped = False

    async def start(self) -> None:
        self.started = True

    async def read(self) -> AudioChunk | None:
        if self.stopped or self.index >= self.total_chunks:
            return None
        if self.delay:
            await asyncio.sleep(self.delay)
        frames = int(self.sample_rate * self.block_ms / 1_000)
        amplitude = min(30_000, 1_000 + self.index * 10)
        self.index += 1
        return AudioChunk(amplitude.to_bytes(2, "little", signed=True) * frames, self.sample_rate)

    async def stop(self) -> None:
        self.stopped = True


@pytest.fixture
def app_config(tmp_path: Path) -> AppConfig:
    config = AppConfig()
    config.storage.sessions_directory = tmp_path / "sessions"
    config.storage.low_disk_warning_gb = 0
    config.storage.critical_disk_gb = 0
    config.transcription.terminology_file = tmp_path / "terminology.txt"
    config.transcription.terminology_file.write_text("Jesus Christ\nJohn 3:16\n", encoding="utf-8")
    config.reconnect.max_backoff_seconds = 0.01
    config.reconnect.close_timeout_seconds = 1
    config.reconnect.rotation_margin_seconds = 0
    config.transcript.auto_open_viewer = False
    return config
