from __future__ import annotations

import asyncio
import logging
import os
import wave
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from openai import OpenAI

from app.guidance import GuidanceDocument, build_transcription_prompt

from .base import TranscriptionService

LOGGER = logging.getLogger(__name__)
API_FILE_LIMIT_BYTES = 25 * 1024 * 1024


def _quiet_cut_frame(
    pcm: bytes,
    *,
    channels: int,
    sample_rate: int,
    search_frames: int,
) -> int:
    samples = np.frombuffer(pcm, dtype="<i2")
    total_frames = samples.size // channels
    if total_frames == 0:
        return 0
    values = samples[: total_frames * channels].reshape(total_frames, channels)
    mono = np.mean(values.astype(np.float32), axis=1)
    start = max(total_frames // 2, total_frames - search_frames)
    window = max(1, int(sample_rate * 0.1))
    best_frame = total_frames
    best_energy = float("inf")
    for frame in range(start, max(start + 1, total_frames - window + 1), window):
        candidate = mono[frame : frame + window]
        energy = float(np.mean(candidate * candidate)) if candidate.size else float("inf")
        if energy < best_energy:
            best_energy = energy
            best_frame = frame + window // 2
    return min(max(1, best_frame), total_frames)


def chunk_wav(
    audio_path: Path,
    *,
    target_mb: float = 20.0,
    silence_search_seconds: float = 10.0,
) -> list[Path]:
    """Split a large PCM WAV near the quietest recent 100 ms window."""
    if audio_path.stat().st_size <= API_FILE_LIMIT_BYTES:
        return [audio_path]
    target_bytes = int(target_mb * 1024 * 1024)
    if target_bytes >= API_FILE_LIMIT_BYTES:
        raise ValueError("WAV chunk target must remain below the API's 25 MB limit")
    chunk_directory = audio_path.parent / ".transcription-chunks"
    chunk_directory.mkdir(exist_ok=True)
    chunks: list[Path] = []
    with wave.open(str(audio_path), "rb") as source:
        if source.getcomptype() != "NONE" or source.getsampwidth() != 2:
            raise ValueError("Automatic transcription chunking requires 16-bit PCM WAV")
        channels = source.getnchannels()
        sample_rate = source.getframerate()
        frame_width = channels * 2
        frames_per_chunk = max(1, (target_bytes - 44) // frame_width)
        search_frames = int(sample_rate * silence_search_seconds)
        start_frame = 0
        total_frames = source.getnframes()
        while start_frame < total_frames:
            source.setpos(start_frame)
            wanted = min(frames_per_chunk, total_frames - start_frame)
            payload = source.readframes(wanted)
            if wanted < frames_per_chunk:
                cut_frames = wanted
            else:
                cut_frames = _quiet_cut_frame(
                    payload,
                    channels=channels,
                    sample_rate=sample_rate,
                    search_frames=search_frames,
                )
            payload = payload[: cut_frames * frame_width]
            chunk_path = chunk_directory / f"english-chunk-{len(chunks) + 1:03d}.wav"
            with wave.open(str(chunk_path), "wb") as output:
                output.setparams(
                    (
                        channels,
                        2,
                        sample_rate,
                        0,
                        "NONE",
                        "not compressed",
                    )
                )
                output.writeframes(payload)
            chunks.append(chunk_path)
            start_frame += cut_frames
    return chunks


def load_keywords(path: Path) -> list[str]:
    if not path.exists():
        return []
    keywords = []
    for line in path.read_text(encoding="utf-8").splitlines():
        value = line.strip()
        if value and not any(character in value for character in "<>\r\n"):
            keywords.append(value)
    return keywords


class OpenAITranscriptionService(TranscriptionService):
    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gpt-transcribe",
        prompt: str = "",
        terminology_file: Path,
        source_language: str = "en",
        chunk_target_mb: float = 20.0,
        silence_search_seconds: float = 10.0,
        timeout: float = 1_800.0,
        guidance_documents: Sequence[GuidanceDocument] = (),
        guidance_max_characters: int = 20_000,
    ):
        self.api_key = api_key
        self.model = model
        self.prompt = prompt
        self.terminology_file = terminology_file
        self.source_language = source_language
        self.chunk_target_mb = chunk_target_mb
        self.silence_search_seconds = silence_search_seconds
        self.timeout = timeout
        self.guidance_documents = tuple(guidance_documents)
        self.guidance_max_characters = guidance_max_characters

    async def transcribe(self, audio_path: Path, transcript_path: Path) -> str:
        return await asyncio.to_thread(self._transcribe_sync, audio_path, transcript_path)

    def _transcribe_sync(self, audio_path: Path, transcript_path: Path) -> str:
        chunks = chunk_wav(
            audio_path,
            target_mb=self.chunk_target_mb,
            silence_search_seconds=self.silence_search_seconds,
        )
        client = OpenAI(api_key=self.api_key, timeout=self.timeout)
        keywords = load_keywords(self.terminology_file)
        guidance_prompt, guidance_truncated = build_transcription_prompt(
            self.prompt,
            self.guidance_documents,
            max_characters=self.guidance_max_characters,
        )
        if guidance_truncated:
            LOGGER.warning(
                "Supporting-document context was truncated to %d characters",
                self.guidance_max_characters,
            )
        outputs: list[str] = []
        LOGGER.info("Starting English transcription in %d chunk(s)", len(chunks))
        for index, chunk in enumerate(chunks, start=1):
            prior_context = outputs[-1][-1_500:] if outputs else ""
            prompt = guidance_prompt
            if prior_context:
                prompt += "\nThe previous chronological chunk ended with:\n" + prior_context
            with chunk.open("rb") as audio_file:
                request = {
                    "model": self.model,
                    "file": audio_file,
                    "languages": [self.source_language],
                }
                if prompt:
                    request["prompt"] = prompt
                if keywords:
                    request["keywords"] = keywords
                result = client.audio.transcriptions.create(
                    **request,
                )
            text = str(result if isinstance(result, str) else result.text).strip()
            outputs.append(text)
            LOGGER.info("Finished English transcription chunk %d/%d", index, len(chunks))
        complete = "\n\n".join(value for value in outputs if value).rstrip() + "\n"
        temporary = transcript_path.with_suffix(transcript_path.suffix + ".tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(complete)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(transcript_path)
        if chunks != [audio_path]:
            for chunk in chunks:
                chunk.unlink(missing_ok=True)
            chunk_directory = audio_path.parent / ".transcription-chunks"
            try:
                chunk_directory.rmdir()
            except OSError:
                pass
        return complete.rstrip()
