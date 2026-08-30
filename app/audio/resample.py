from __future__ import annotations

import logging

import numpy as np

LOGGER = logging.getLogger(__name__)


class PCM16Resampler:
    """Stateful mono PCM16 resampling, using libsoxr when available."""

    def __init__(self, input_rate: int, output_rate: int):
        self.input_rate = input_rate
        self.output_rate = output_rate
        self._stream = None
        self._linear_tail = np.empty(0, dtype=np.float32)
        self._linear_position = 0.0
        if input_rate != output_rate:
            try:
                import soxr

                self._stream = soxr.ResampleStream(
                    input_rate,
                    output_rate,
                    1,
                    dtype="float32",
                    quality="HQ",
                )
            except (ImportError, AttributeError, TypeError) as exc:
                LOGGER.warning("libsoxr unavailable; using linear resampling: %s", exc)

    def process(self, pcm16: bytes, *, final: bool = False) -> bytes:
        samples = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
        if self.input_rate == self.output_rate:
            return pcm16
        if self._stream is not None:
            output = self._stream.resample_chunk(samples, last=final)
        else:
            output = self._linear(samples, final=final)
        if output.size == 0:
            return b""
        return (np.clip(output, -1.0, 0.999969) * 32768.0).astype("<i2").tobytes()

    def _linear(self, samples: np.ndarray, *, final: bool) -> np.ndarray:
        if self._linear_tail.size:
            samples = np.concatenate((self._linear_tail, samples))
        if samples.size < 2:
            self._linear_tail = samples
            return np.empty(0, dtype=np.float32)
        step = self.input_rate / self.output_rate
        positions = np.arange(self._linear_position, samples.size - 1, step)
        output = np.interp(positions, np.arange(samples.size), samples).astype(np.float32)
        next_position = self._linear_position + len(positions) * step
        consumed = max(0, min(samples.size - 1, int(next_position)))
        self._linear_tail = samples[consumed:]
        self._linear_position = next_position - consumed
        if final and self._linear_tail.size:
            tail = self._linear_tail[-1:]
            self._linear_tail = np.empty(0, dtype=np.float32)
            self._linear_position = 0.0
            output = np.concatenate((output, tail))
        return output


class PCMFrameAssembler:
    def __init__(self, sample_rate: int = 24_000, frame_ms: int = 200):
        self.frame_bytes = int(sample_rate * frame_ms / 1_000) * 2
        self._buffer = bytearray()

    def add(self, pcm16: bytes) -> list[bytes]:
        self._buffer.extend(pcm16)
        frames: list[bytes] = []
        while len(self._buffer) >= self.frame_bytes:
            frames.append(bytes(self._buffer[: self.frame_bytes]))
            del self._buffer[: self.frame_bytes]
        return frames

    def finish(self) -> bytes:
        remainder = bytes(self._buffer)
        self._buffer.clear()
        return remainder

