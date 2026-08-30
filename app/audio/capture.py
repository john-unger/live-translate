from __future__ import annotations

import asyncio
import contextlib
import wave
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import numpy as np

from .types import AudioChunk


class AudioSource(ABC):
    sample_rate: int
    channels: int = 1
    dropped_chunks: int = 0

    @abstractmethod
    async def start(self) -> None: ...

    @abstractmethod
    async def read(self) -> AudioChunk | None: ...

    @abstractmethod
    async def stop(self) -> None: ...


class MicrophoneAudioSource(AudioSource):
    def __init__(
        self,
        *,
        device: int | str | None,
        input_channel: int | None,
        sample_rate: int,
        block_ms: int,
        queue_seconds: float = 5.0,
    ):
        self.device = device
        self.input_channel = input_channel
        self.sample_rate = sample_rate
        self.block_ms = block_ms
        self.channels = 1
        self.dropped_chunks = 0
        self._stream: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        queue_chunks = max(5, int(queue_seconds * 1_000 / block_ms))
        self._queue: asyncio.Queue[AudioChunk | None] = asyncio.Queue(maxsize=queue_chunks)

    async def start(self) -> None:
        import sounddevice as sd

        self._loop = asyncio.get_running_loop()
        device_info = sd.query_devices(self.device, "input")
        available = int(device_info["max_input_channels"])
        requested_channel = self.input_channel or 1
        if not 1 <= requested_channel <= available:
            raise ValueError(
                f"Input channel {requested_channel} is unavailable; device has {available} channels"
            )
        stream_channels = requested_channel
        frames = max(1, int(self.sample_rate * self.block_ms / 1_000))
        sd.check_input_settings(
            device=self.device,
            channels=stream_channels,
            dtype="int16",
            samplerate=self.sample_rate,
        )

        def callback(indata: Any, frame_count: int, _time: Any, status: Any) -> None:
            if self._loop is None:
                return
            raw = bytes(indata)
            if stream_channels > 1:
                values = np.frombuffer(raw, dtype="<i2").reshape(frame_count, stream_channels)
                raw = values[:, requested_channel - 1].astype("<i2", copy=False).tobytes()
            chunk = AudioChunk(raw, self.sample_rate)
            self._loop.call_soon_threadsafe(self._enqueue, chunk, bool(status))

        self._stream = sd.RawInputStream(
            samplerate=self.sample_rate,
            blocksize=frames,
            device=self.device,
            channels=stream_channels,
            dtype="int16",
            callback=callback,
        )
        self._stream.start()

    def _enqueue(self, chunk: AudioChunk, status_error: bool = False) -> None:
        if status_error:
            self.dropped_chunks += 1
        try:
            self._queue.put_nowait(chunk)
        except asyncio.QueueFull:
            self.dropped_chunks += 1

    async def read(self) -> AudioChunk | None:
        return await self._queue.get()

    async def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        with contextlib.suppress(asyncio.QueueFull):
            self._queue.put_nowait(None)


class FileAudioSource(AudioSource):
    """Realtime-paced PCM WAV source used by the production session pipeline."""

    def __init__(self, path: Path, *, input_channel: int | None = None, block_ms: int = 20):
        self.path = path
        self.input_channel = input_channel
        self.block_ms = block_ms
        self.channels = 1
        self.dropped_chunks = 0
        self._wave: wave.Wave_read | None = None
        self._frames_per_block = 0
        self._stopped = False

    async def start(self) -> None:
        self._wave = wave.open(str(self.path), "rb")
        if self._wave.getcomptype() != "NONE":
            raise ValueError("WAV integration mode supports uncompressed PCM WAV files")
        if self._wave.getsampwidth() != 2:
            raise ValueError("WAV integration mode currently requires 16-bit PCM")
        source_channels = self._wave.getnchannels()
        selected = self.input_channel
        if selected is not None and not 1 <= selected <= source_channels:
            raise ValueError(
                f"Input channel {selected} is unavailable; WAV has {source_channels} channels"
            )
        self.sample_rate = self._wave.getframerate()
        self._frames_per_block = max(1, int(self.sample_rate * self.block_ms / 1_000))
        self._stopped = False

    async def read(self) -> AudioChunk | None:
        if self._wave is None or self._stopped:
            return None
        started = asyncio.get_running_loop().time()
        raw = self._wave.readframes(self._frames_per_block)
        if not raw:
            return None
        channels = self._wave.getnchannels()
        if channels > 1:
            values = np.frombuffer(raw, dtype="<i2").reshape(-1, channels)
            if self.input_channel is None:
                mono = np.mean(values.astype(np.int32), axis=1).astype("<i2")
            else:
                mono = values[:, self.input_channel - 1].astype("<i2", copy=False)
            raw = mono.tobytes()
        chunk = AudioChunk(raw, self.sample_rate)
        delay = chunk.duration_ms / 1_000 - (asyncio.get_running_loop().time() - started)
        if delay > 0:
            await asyncio.sleep(delay)
        return chunk

    async def stop(self) -> None:
        self._stopped = True
        if self._wave is not None:
            self._wave.close()
            self._wave = None

