from __future__ import annotations

import struct
import threading
import wave
from pathlib import Path


class WavRecorder:
    """Incremental PCM WAV writer with explicit flushes for crash resilience."""

    def __init__(self, path: Path, sample_rate: int, channels: int = 1):
        self.path = path
        self.sample_rate = sample_rate
        self.channels = channels
        self.bytes_written = 0
        self._lock = threading.Lock()
        self._raw_handle = path.open("wb")
        self._wave = wave.open(self._raw_handle, "wb")
        self._wave.setnchannels(channels)
        self._wave.setsampwidth(2)
        self._wave.setframerate(sample_rate)
        self._closed = False

    def write(self, pcm16: bytes) -> None:
        if not pcm16:
            return
        with self._lock:
            if self._closed:
                raise RuntimeError("cannot write to a closed WAV recorder")
            self._wave.writeframesraw(pcm16)
            self._raw_handle.flush()
            self.bytes_written += len(pcm16)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._wave.close()
            self._raw_handle.close()
            self._closed = True

    def __enter__(self) -> "WavRecorder":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def repair_wav_header(path: Path) -> int:
    """Repair RIFF/data sizes for a standard PCM WAV left open after a crash."""
    file_size = path.stat().st_size
    if file_size < 44:
        raise ValueError(f"Not a repairable PCM WAV file: {path}")
    with path.open("r+b") as handle:
        header = handle.read(44)
        if header[:4] != b"RIFF" or header[8:12] != b"WAVE" or header[36:40] != b"data":
            raise ValueError("Only standard 44-byte PCM WAV headers are supported")
        data_size = file_size - 44
        handle.seek(4)
        handle.write(struct.pack("<I", file_size - 8))
        handle.seek(40)
        handle.write(struct.pack("<I", data_size))
        handle.flush()
    return data_size

