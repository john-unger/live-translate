from __future__ import annotations

import struct
import wave
from pathlib import Path

from app.audio.playback import BoundedPCMBuffer
from app.audio.recording import WavRecorder, repair_wav_header
from app.audio.resample import PCM16Resampler, PCMFrameAssembler


def test_wav_recording_is_incremental_and_repairable(tmp_path: Path) -> None:
    path = tmp_path / "recording.wav"
    recorder = WavRecorder(path, 24_000)
    recorder.write(b"\x01\x00" * 4_800)
    assert path.stat().st_size > 44
    recorder.close()
    with wave.open(str(path), "rb") as value:
        assert value.getnframes() == 4_800
    with path.open("r+b") as handle:
        handle.seek(4)
        handle.write(struct.pack("<I", 0))
        handle.seek(40)
        handle.write(struct.pack("<I", 0))
    repaired = repair_wav_header(path)
    assert repaired == 9_600
    with wave.open(str(path), "rb") as value:
        assert value.getnframes() == 4_800


def test_resampling_and_200ms_frame_assembly() -> None:
    source = b"\x10\x00" * 9_600  # 200 ms at 48 kHz mono
    resampled = PCM16Resampler(48_000, 24_000).process(source, final=True)
    assembler = PCMFrameAssembler(24_000, 200)
    frames = assembler.add(resampled)
    remainder = assembler.finish()
    assert len(frames) >= 1
    assert len(frames[0]) == 9_600
    assert len(remainder) <= 4


def test_playback_queue_is_bounded_and_drops_oldest_audio() -> None:
    buffer = BoundedPCMBuffer(jitter_buffer_ms=0, max_buffer_ms=100)
    for _ in range(1_000):
        buffer.put(b"\x01\x00" * 4_800)
    assert buffer.buffered_ms <= 100
    assert buffer.overruns > 0
    assert buffer.dropped_bytes > 0


def test_playback_underrun_returns_silence() -> None:
    buffer = BoundedPCMBuffer(jitter_buffer_ms=0, max_buffer_ms=100)
    output = buffer.read(960)
    assert output == bytes(960)
    assert buffer.underruns == 1

