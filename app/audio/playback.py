from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from typing import Any

import numpy as np


class BoundedPCMBuffer:
    def __init__(
        self,
        *,
        sample_rate: int = 24_000,
        channels: int = 1,
        jitter_buffer_ms: int = 250,
        max_buffer_ms: int = 3_000,
    ):
        self.sample_rate = sample_rate
        self.channels = channels
        self.bytes_per_frame = channels * 2
        self.jitter_bytes = int(sample_rate * jitter_buffer_ms / 1_000) * self.bytes_per_frame
        self.max_bytes = int(sample_rate * max_buffer_ms / 1_000) * self.bytes_per_frame
        self._data = bytearray()
        self._lock = threading.Lock()
        self._started = self.jitter_bytes == 0
        self._finishing = False
        self.underruns = 0
        self.overruns = 0
        self.dropped_bytes = 0

    def put(self, pcm16: bytes) -> None:
        if not pcm16:
            return
        with self._lock:
            self._data.extend(pcm16)
            overflow = len(self._data) - self.max_bytes
            if overflow > 0:
                overflow -= overflow % self.bytes_per_frame
                del self._data[:overflow]
                self.dropped_bytes += overflow
                self.overruns += 1
            if len(self._data) >= self.jitter_bytes:
                self._started = True

    def read(self, byte_count: int) -> bytes:
        with self._lock:
            if not self._started and not self._finishing:
                return bytes(byte_count)
            available = min(byte_count, len(self._data))
            output = bytes(self._data[:available])
            del self._data[:available]
            if available < byte_count:
                if self._started and not (self._finishing and available == 0):
                    self.underruns += 1
                output += bytes(byte_count - available)
            return output

    def finish_input(self) -> None:
        with self._lock:
            self._finishing = True
            self._started = True

    @property
    def buffered_ms(self) -> float:
        with self._lock:
            frames = len(self._data) / self.bytes_per_frame
        return frames * 1_000 / self.sample_rate

    @property
    def empty(self) -> bool:
        with self._lock:
            return not self._data


class AudioPlayback(ABC):
    buffer: BoundedPCMBuffer

    @abstractmethod
    async def start(self) -> None: ...

    @abstractmethod
    async def write(self, pcm16: bytes) -> None: ...

    @abstractmethod
    async def drain_and_stop(self, timeout: float = 10.0) -> None: ...


class SoundDevicePlayback(AudioPlayback):
    def __init__(
        self,
        *,
        device: int | str | None,
        volume: float,
        jitter_buffer_ms: int,
        max_buffer_ms: int,
        sample_rate: int = 24_000,
    ):
        self.device = device
        self.volume = volume
        self.buffer = BoundedPCMBuffer(
            sample_rate=sample_rate,
            jitter_buffer_ms=jitter_buffer_ms,
            max_buffer_ms=max_buffer_ms,
        )
        self._stream: Any = None

    async def start(self) -> None:
        import sounddevice as sd

        sd.check_output_settings(
            device=self.device,
            channels=1,
            dtype="int16",
            samplerate=self.buffer.sample_rate,
        )

        def callback(outdata: Any, frames: int, _time: Any, _status: Any) -> None:
            outdata[:] = self.buffer.read(frames * 2)

        self._stream = sd.RawOutputStream(
            samplerate=self.buffer.sample_rate,
            device=self.device,
            channels=1,
            dtype="int16",
            callback=callback,
        )
        self._stream.start()

    async def write(self, pcm16: bytes) -> None:
        if self.volume != 1.0 and pcm16:
            samples = np.frombuffer(pcm16, dtype="<i2").astype(np.float32)
            pcm16 = np.clip(samples * self.volume, -32768, 32767).astype("<i2").tobytes()
        self.buffer.put(pcm16)

    async def drain_and_stop(self, timeout: float = 10.0) -> None:
        import asyncio

        self.buffer.finish_input()
        deadline = asyncio.get_running_loop().time() + timeout
        while not self.buffer.empty and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.025)
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None


class NullPlayback(AudioPlayback):
    def __init__(self, *, jitter_buffer_ms: int = 0, max_buffer_ms: int = 3_000):
        self.buffer = BoundedPCMBuffer(
            jitter_buffer_ms=jitter_buffer_ms, max_buffer_ms=max_buffer_ms
        )
        self.received = bytearray()

    async def start(self) -> None:
        return None

    async def write(self, pcm16: bytes) -> None:
        self.received.extend(pcm16)

    async def drain_and_stop(self, timeout: float = 10.0) -> None:
        self.buffer.finish_input()

