from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

import numpy as np

from app.audio.capture import AudioSource
from app.audio.playback import AudioPlayback
from app.audio.recording import WavRecorder
from app.audio.resample import PCM16Resampler, PCMFrameAssembler
from app.config import AppConfig
from app.guidance import GuidanceDocument, archive_guidance_documents
from app.logging_setup import add_session_log, remove_session_log
from app.sessions.artifacts import utc_now
from app.sessions.bilingual import create_bilingual_transcript
from app.sessions.manager import SessionArchive, SessionManager
from app.sessions.transcript import TranscriptWriter
from app.transcription.base import TranscriptionService
from app.translation.base import TranslationEvent, TranslationTransport

LOGGER = logging.getLogger(__name__)
TRANSLATION_SAMPLE_RATE = 24_000


class SessionState(StrEnum):
    READY = "READY"
    LIVE = "LIVE"
    RECONNECTING = "RECONNECTING"
    TRANSLATION_UNAVAILABLE = "TRANSLATION UNAVAILABLE"
    FINALIZING = "FINALIZING"
    COMPLETE = "COMPLETE"
    ERROR = "ERROR"


@dataclass(slots=True)
class SessionMetrics:
    started_monotonic: float | None = None
    input_level: float = 0.0
    clipping: bool = False
    recording_bytes: int = 0
    input_queue_drops: int = 0
    reconnect_count: int = 0
    translation_connected: bool = False
    russian_audio_active: bool = False
    russian_text_active: bool = False
    disk_free_gb: float = 0.0
    last_error: str | None = None

    @property
    def elapsed_seconds(self) -> float:
        if self.started_monotonic is None:
            return 0.0
        return max(0.0, time.monotonic() - self.started_monotonic)


class LiveSession:
    """Owns one durable sermon from first local frame through final transcripts."""

    def __init__(
        self,
        *,
        config: AppConfig,
        source: AudioSource,
        playback: AudioPlayback,
        transport_factory: Callable[[], TranslationTransport] | None,
        transcription_service: TranscriptionService | None,
        guidance_documents: tuple[GuidanceDocument, ...] = (),
    ):
        self.config = config
        self.source = source
        self.playback = playback
        self.transport_factory = transport_factory
        self.transcription_service = transcription_service
        self.guidance_documents = guidance_documents
        self.state = SessionState.READY
        self.metrics = SessionMetrics()
        self.archive: SessionArchive | None = None
        self._english_recorder: WavRecorder | None = None
        self._russian_recorder: WavRecorder | None = None
        self._russian_writer: TranscriptWriter | None = None
        self._english_live_writer: TranscriptWriter | None = None
        recovery_frames = max(2, config.reconnect.live_recovery_buffer_ms // 200 + 1)
        self._translation_queue: asyncio.Queue[bytes | None] = asyncio.Queue(
            maxsize=recovery_frames
        )
        self._recent_frames: deque[bytes] = deque(maxlen=recovery_frames)
        self._capture_task: asyncio.Task[None] | None = None
        self._translation_task: asyncio.Task[None] | None = None
        self._disk_task: asyncio.Task[None] | None = None
        self._current_transport: TranslationTransport | None = None
        self._stop_requested = asyncio.Event()
        self._source_finished = asyncio.Event()
        self._first_connection: asyncio.Future[bool] | None = None
        self._stop_lock = asyncio.Lock()
        self._session_log: logging.Handler | None = None
        self._warning_low_disk = False
        self._output_resampler: PCM16Resampler | None = None
        self._output_rate = TRANSLATION_SAMPLE_RATE

    @property
    def paths(self):
        return self.archive.paths if self.archive else None

    @property
    def playback_buffer_ms(self) -> float:
        return self.playback.buffer.buffered_ms

    @property
    def playback_underruns(self) -> int:
        return self.playback.buffer.underruns

    @property
    def playback_overruns(self) -> int:
        return self.playback.buffer.overruns

    @property
    def source_finished(self) -> bool:
        return self._source_finished.is_set()

    def _translation_enabled(self) -> bool:
        capabilities = self.config.languages.translation
        return bool(
            capabilities.live_audio
            or capabilities.live_transcript
            or capabilities.save_audio
        )

    async def start(self, name: str = "Sunday Service") -> SessionState:
        if self.archive is not None:
            raise RuntimeError("This LiveSession has already been started")
        manager = SessionManager(self.config.storage.sessions_directory)
        free_gb = self._disk_free_gb()
        if free_gb < self.config.storage.critical_disk_gb:
            raise RuntimeError(
                f"Only {free_gb:.1f} GB is free; at least "
                f"{self.config.storage.critical_disk_gb:.1f} GB is required"
            )
        self.archive = manager.create(
            name,
            {
                "source_language": self.config.translation.source_language,
                "target_language": self.config.translation.target_language,
                "input_device": self.config.audio.input_device,
                "input_channel": self.config.audio.input_channel,
                "output_device": self.config.audio.output_device,
                "output_volume": self.config.audio.output_volume,
                "models": {
                    "realtime": self.config.openai.realtime_model,
                    "transcription": self.config.openai.transcription_model,
                },
            },
        )
        self._session_log = add_session_log(self.archive.paths.log)
        self.metrics.disk_free_gb = free_gb
        LOGGER.info("Starting session", extra={"session_id": self.archive.metadata["session_id"]})
        try:
            self._archive_guidance()
            await self.source.start()
            self._english_recorder = WavRecorder(
                self.archive.paths.english_audio, self.source.sample_rate
            )
            self._russian_writer = TranscriptWriter(self.archive.paths.russian_transcript)
            if self.config.languages.source.live_transcript:
                self._english_live_writer = TranscriptWriter(
                    self.archive.paths.english_transcript
                )
            if self.config.languages.translation.save_audio:
                self._russian_recorder = WavRecorder(
                    self.archive.paths.russian_audio, TRANSLATION_SAMPLE_RATE
                )
                self.archive.metadata["generated_files"]["russian_audio"] = (
                    self.archive.paths.russian_audio.name
                )
            await self.playback.start()
        except Exception as exc:
            await self._fail_start(exc)
            raise

        self.metrics.started_monotonic = time.monotonic()
        self.archive.update(
            state=SessionState.READY.value,
            recording_status="active",
            generated_files=self.archive.metadata["generated_files"],
        )
        self._first_connection = asyncio.get_running_loop().create_future()
        self._capture_task = asyncio.create_task(self._capture_loop(), name="audio-capture")
        self._disk_task = asyncio.create_task(self._disk_monitor(), name="disk-monitor")
        if self._translation_enabled():
            if self.transport_factory is None:
                error = "Translation outputs are enabled but no transport is configured"
                self.metrics.last_error = error
                self.archive.add_error(error)
                self._set_state(SessionState.TRANSLATION_UNAVAILABLE)
                self._first_connection.set_result(False)
            else:
                self._translation_task = asyncio.create_task(
                    self._translation_supervisor(), name="translation-supervisor"
                )
        else:
            self._set_state(SessionState.LIVE)
            self._first_connection.set_result(True)

        try:
            await asyncio.wait_for(
                asyncio.shield(self._first_connection),
                timeout=self.config.openai.connect_timeout_seconds + 1,
            )
        except TimeoutError:
            self._set_state(SessionState.RECONNECTING)
        return self.state

    def _archive_guidance(self) -> None:
        assert self.archive is not None
        guidance_records = archive_guidance_documents(
            self.guidance_documents,
            self.archive.paths.supporting_documents,
        )
        guidance_metadata = {
            "documents": guidance_records,
            "live_translation_applied": False,
            "post_transcription_configured": bool(
                guidance_records
                and self.config.languages.source.post_transcript
                and self.transcription_service is not None
            ),
            "post_transcription_applied": False,
            "post_transcription_max_characters": self.config.guidance.max_characters,
            "context_truncated": sum(
                int(record["characters"]) for record in guidance_records
            )
            > self.config.guidance.max_characters,
        }
        if guidance_records:
            self.archive.metadata["generated_files"]["supporting_documents"] = [
                f"{self.archive.paths.supporting_documents.name}/{record['filename']}"
                for record in guidance_records
            ]
            self.archive.events.write(
                "guidance.archived",
                document_count=len(guidance_records),
                post_transcription_configured=guidance_metadata[
                    "post_transcription_configured"
                ],
                live_translation_applied=False,
            )
        self.archive.update(
            guidance=guidance_metadata,
            generated_files=self.archive.metadata["generated_files"],
        )

    async def _fail_start(self, exc: Exception) -> None:
        self.metrics.last_error = str(exc)
        if self.archive:
            self.archive.add_error(str(exc))
            self.archive.events.write("session.start_failed", error=str(exc))
            self.archive.update(
                state=SessionState.ERROR.value,
                completion_status="failed_to_start",
                end_time=utc_now(),
            )
        with contextlib.suppress(Exception):
            await self.source.stop()
        with contextlib.suppress(Exception):
            await self.playback.drain_and_stop(timeout=0)
        if self._english_recorder:
            self._english_recorder.close()
        if self._russian_recorder:
            self._russian_recorder.close()
        if self._russian_writer:
            self._russian_writer.finish()
        self.state = SessionState.ERROR
        if self.archive:
            self.archive.close()
        remove_session_log(self._session_log)
        self._session_log = None

    def _set_state(self, state: SessionState) -> None:
        self.state = state
        if self.archive:
            self.archive.update(state=state.value)

    def _disk_free_gb(self) -> float:
        probe = self.config.storage.sessions_directory
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        return shutil.disk_usage(probe).free / (1024**3)

    async def _disk_monitor(self) -> None:
        while not self._stop_requested.is_set():
            try:
                free_gb = self._disk_free_gb()
                self.metrics.disk_free_gb = free_gb
                if free_gb < self.config.storage.low_disk_warning_gb and not self._warning_low_disk:
                    message = f"Low disk space: {free_gb:.1f} GB free"
                    self._warning_low_disk = True
                    if self.archive:
                        self.archive.add_warning(message)
                        self.archive.events.write("storage.low_disk", free_gb=free_gb)
                    LOGGER.warning(message)
                if free_gb < self.config.storage.critical_disk_gb:
                    message = f"Critical disk space: {free_gb:.1f} GB free; finalizing session"
                    if self.archive:
                        self.archive.add_error(message)
                        self.archive.events.write("storage.critical", free_gb=free_gb)
                    self.metrics.last_error = message
                    asyncio.create_task(self.stop(reason=message))
                    return
                await asyncio.wait_for(self._stop_requested.wait(), timeout=5.0)
            except TimeoutError:
                continue
            except asyncio.CancelledError:
                return

    async def _capture_loop(self) -> None:
        resampler = PCM16Resampler(self.source.sample_rate, TRANSLATION_SAMPLE_RATE)
        assembler = PCMFrameAssembler(TRANSLATION_SAMPLE_RATE, 200)
        previous_source_drops = 0
        try:
            while not self._stop_requested.is_set():
                chunk = await self.source.read()
                if chunk is None:
                    break
                if self._english_recorder:
                    self._english_recorder.write(chunk.pcm16)
                    self.metrics.recording_bytes = self._english_recorder.bytes_written
                samples = np.frombuffer(chunk.pcm16, dtype="<i2")
                peak = float(np.max(np.abs(samples.astype(np.int32)))) / 32768 if samples.size else 0.0
                self.metrics.input_level = min(1.0, peak)
                self.metrics.clipping = peak >= 0.99
                if self.source.dropped_chunks != previous_source_drops:
                    dropped = self.source.dropped_chunks - previous_source_drops
                    previous_source_drops = self.source.dropped_chunks
                    self.metrics.input_queue_drops += dropped
                    if self.archive:
                        self.archive.events.write("audio.input_overrun", dropped_chunks=dropped)
                if self._translation_enabled():
                    converted = resampler.process(chunk.pcm16)
                    for frame in assembler.add(converted):
                        self._recent_frames.append(frame)
                        self._put_translation_frame(frame)
            if self._translation_enabled():
                converted = resampler.process(b"", final=True)
                for frame in assembler.add(converted):
                    self._recent_frames.append(frame)
                    self._put_translation_frame(frame)
                if remainder := assembler.finish():
                    self._recent_frames.append(remainder)
                    self._put_translation_frame(remainder)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.metrics.last_error = str(exc)
            if self.archive:
                self.archive.add_error(f"Audio capture failed: {exc}")
                self.archive.events.write("audio.capture_failed", error=str(exc))
            LOGGER.exception("Audio capture failed")
        finally:
            self._source_finished.set()

    def _put_translation_frame(self, frame: bytes) -> None:
        if self._translation_queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                discarded = self._translation_queue.get_nowait()
                if discarded is not None:
                    self.metrics.input_queue_drops += 1
                    if self.archive:
                        self.archive.events.write(
                            "translation.input_queue_overrun",
                            dropped_ms=len(discarded) * 1_000 / (TRANSLATION_SAMPLE_RATE * 2),
                        )
        with contextlib.suppress(asyncio.QueueFull):
            self._translation_queue.put_nowait(frame)

    async def wait_until_source_ends(self) -> None:
        await self._source_finished.wait()

    async def _translation_supervisor(self) -> None:
        attempt = 0
        reconnecting = False
        while not self._stop_requested.is_set():
            transport = self.transport_factory() if self.transport_factory else None
            if transport is None:
                return
            self._current_transport = transport
            sender: asyncio.Task[str] | None = None
            receiver: asyncio.Task[None] | None = None
            rotation: asyncio.Task[None] | None = None
            try:
                await transport.connect()
                self.metrics.translation_connected = True
                if self._first_connection and not self._first_connection.done():
                    self._first_connection.set_result(True)
                if reconnecting and self.archive:
                    self.archive.events.write(
                        "reconnect.succeeded",
                        session_id=transport.session_id,
                        reconnect_count=self.metrics.reconnect_count,
                    )
                if self.archive:
                    self.archive.events.write(
                        "openai.connected",
                        realtime_session_id=transport.session_id,
                        expires_at=transport.expires_at,
                    )
                    self.archive.update(translation_status="active")
                self._set_state(SessionState.LIVE)
                attempt = 0
                reconnecting = False
                sender = asyncio.create_task(self._send_audio(transport))
                receiver = asyncio.create_task(self._receive_translation(transport))
                rotation = asyncio.create_task(self._rotation_timer(transport))
                done, pending = await asyncio.wait(
                    {sender, receiver, rotation}, return_when=asyncio.FIRST_COMPLETED
                )
                if sender in done:
                    result = sender.result()
                    if result == "stop":
                        rotation.cancel()
                        await transport.close_input()
                        try:
                            await asyncio.wait_for(
                                receiver,
                                timeout=self.config.reconnect.close_timeout_seconds,
                            )
                        except TimeoutError:
                            if self.archive:
                                self.archive.add_warning(
                                    "Timed out waiting for OpenAI session.closed; socket aborted"
                                )
                        return
                if rotation in done:
                    if self.archive:
                        self.archive.events.write(
                            "session.rotation", realtime_session_id=transport.session_id
                        )
                    sender.cancel()
                    await transport.close_input()
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(
                            receiver,
                            timeout=self.config.reconnect.close_timeout_seconds,
                        )
                    continue
                if receiver in done:
                    receiver.result()
                    if self._stop_requested.is_set():
                        return
                    raise ConnectionError("Realtime translation session closed unexpectedly")
                for task in pending:
                    task.cancel()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if self._stop_requested.is_set():
                    return
                if self._first_connection and not self._first_connection.done():
                    self._first_connection.set_result(False)
                attempt += 1
                reconnecting = True
                self.metrics.translation_connected = False
                self.metrics.reconnect_count += 1
                self.metrics.last_error = str(exc)
                self._record_reconnect(exc)
                if not self.config.reconnect.enabled:
                    self._set_state(SessionState.TRANSLATION_UNAVAILABLE)
                    return
                if attempt >= self.config.reconnect.unavailable_after_attempts:
                    self._set_state(SessionState.TRANSLATION_UNAVAILABLE)
                else:
                    self._set_state(SessionState.RECONNECTING)
                delay = min(self.config.reconnect.max_backoff_seconds, 2 ** (attempt - 1))
                try:
                    await asyncio.wait_for(self._stop_requested.wait(), timeout=delay)
                except TimeoutError:
                    pass
            finally:
                self.metrics.translation_connected = False
                self._current_transport = None
                for task in (sender, receiver, rotation):
                    if task and not task.done():
                        task.cancel()
                await transport.abort()

    def _record_reconnect(self, exc: Exception) -> None:
        if not self.archive:
            return
        boundary = {
            "timestamp": utc_now(),
            "error": str(exc),
            "count": self.metrics.reconnect_count,
        }
        boundaries = self.archive.metadata.setdefault("reconnect_boundaries", [])
        boundaries.append(boundary)
        self.archive.events.write("reconnect.started", **boundary)
        self.archive.update(
            reconnect_count=self.metrics.reconnect_count,
            reconnect_boundaries=boundaries,
            translation_status="reconnecting",
        )
        LOGGER.warning(
            "Realtime translation disconnected: %s",
            exc,
            extra={"reconnect_count": self.metrics.reconnect_count},
        )

    async def _send_audio(self, transport: TranslationTransport) -> str:
        while True:
            frame = await self._translation_queue.get()
            if frame is None:
                return "stop"
            try:
                await transport.send_audio(frame)
            except Exception:
                self._put_translation_frame(frame)
                raise

    async def _rotation_timer(self, transport: TranslationTransport) -> None:
        if not transport.expires_at:
            await asyncio.Future()
        delay = max(
            1.0,
            transport.expires_at
            - time.time()
            - self.config.reconnect.rotation_margin_seconds,
        )
        await asyncio.sleep(delay)

    def _normalize_output_audio(self, event: TranslationEvent) -> bytes:
        pcm = bytes(event.delta or b"")
        channels = int(event.data.get("channels") or 1)
        if channels > 1 and pcm:
            values = np.frombuffer(pcm, dtype="<i2").reshape(-1, channels)
            pcm = np.mean(values.astype(np.int32), axis=1).astype("<i2").tobytes()
        rate = int(event.data.get("sample_rate") or TRANSLATION_SAMPLE_RATE)
        if rate != self._output_rate or self._output_resampler is None:
            self._output_rate = rate
            self._output_resampler = PCM16Resampler(rate, TRANSLATION_SAMPLE_RATE)
        return self._output_resampler.process(pcm)

    async def _receive_translation(self, transport: TranslationTransport) -> None:
        async for event in transport.events():
            if event.type == "session.output_audio.delta":
                pcm = self._normalize_output_audio(event)
                if self._russian_recorder:
                    self._russian_recorder.write(pcm)
                if self.config.languages.translation.live_audio:
                    await self.playback.write(pcm)
                    self.metrics.russian_audio_active = True
                if self.archive:
                    self.archive.events.write(
                        "translation.audio",
                        elapsed_ms=event.elapsed_ms,
                        bytes=len(pcm),
                    )
            elif event.type == "session.output_transcript.delta":
                delta = str(event.delta or "")
                if self.config.languages.translation.live_transcript and self._russian_writer:
                    self._russian_writer.append(delta)
                    self.metrics.russian_text_active = True
                if self.archive:
                    self.archive.events.write(
                        "translation.transcript_delta",
                        elapsed_ms=event.elapsed_ms,
                        characters=len(delta),
                    )
            elif event.type == "session.input_transcript.delta":
                delta = str(event.delta or "")
                if self._english_live_writer:
                    self._english_live_writer.append(delta)
                if self.archive:
                    self.archive.events.write(
                        "source.transcript_delta",
                        elapsed_ms=event.elapsed_ms,
                        characters=len(delta),
                    )
            elif event.type == "error":
                message = str(event.delta or "Realtime API error")
                self.metrics.last_error = message
                if self.archive:
                    self.archive.events.write("openai.error", error=message)
                LOGGER.error("Realtime API error: %s", message)

    async def stop(self, *, reason: str = "operator") -> SessionState:
        async with self._stop_lock:
            if self.state in {SessionState.COMPLETE, SessionState.ERROR}:
                return self.state
            if not self.archive:
                return self.state
            self._set_state(SessionState.FINALIZING)
            self.archive.events.write("session.stop_requested", reason=reason)
            self.archive.events.write("session.finalization_started")
            self._stop_requested.set()
            await self.source.stop()
            if self._capture_task:
                with contextlib.suppress(Exception):
                    await self._capture_task
            while self._translation_queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    self._translation_queue.get_nowait()
            self._translation_queue.put_nowait(None)
            if self._translation_task:
                try:
                    await asyncio.wait_for(
                        self._translation_task,
                        timeout=self.config.reconnect.close_timeout_seconds * 2,
                    )
                except TimeoutError:
                    self._translation_task.cancel()
                    if self._current_transport:
                        await self._current_transport.abort()
                    with contextlib.suppress(asyncio.CancelledError):
                        await self._translation_task
                    self.archive.add_warning("Realtime finalization timed out")
            current = asyncio.current_task()
            if self._disk_task and self._disk_task is not current:
                self._disk_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self._disk_task
            await self.playback.drain_and_stop(
                timeout=max(5.0, self.config.playback.max_buffer_ms / 1_000 + 2)
            )
            if self._russian_writer:
                self._russian_writer.finish()
            if self._english_live_writer:
                self._english_live_writer.finish()
            if self._russian_recorder:
                self._russian_recorder.close()
            if self._english_recorder:
                self._english_recorder.close()
            self.archive.update(recording_status="complete", translation_status="complete")
            await self._post_transcribe()
            self._finalize_metadata()
            return self.state

    async def _post_transcribe(self) -> None:
        assert self.archive is not None
        if not self.config.languages.source.post_transcript:
            self.archive.update(transcription_status="disabled")
            return
        if self.transcription_service is None:
            message = "English post-session transcription is enabled but unavailable"
            self.archive.add_error(message)
            self.archive.update(transcription_status="failed")
            return
        self.archive.events.write("english_transcription.started")
        self.archive.update(transcription_status="active")
        try:
            await self.transcription_service.transcribe(
                self.archive.paths.english_audio,
                self.archive.paths.english_transcript,
            )
            guidance_metadata = self.archive.metadata.get("guidance", {})
            if guidance_metadata.get("post_transcription_configured"):
                guidance_metadata["post_transcription_applied"] = True
                self.archive.events.write(
                    "guidance.post_transcription_applied",
                    document_count=len(guidance_metadata.get("documents", [])),
                )
                self.archive.update(guidance=guidance_metadata)
            self.archive.metadata["generated_files"]["english_transcript"] = (
                self.archive.paths.english_transcript.name
            )
            self.archive.update(
                transcription_status="complete",
                generated_files=self.archive.metadata["generated_files"],
            )
            self.archive.events.write("english_transcription.finished")
            create_bilingual_transcript(
                destination=self.archive.paths.bilingual_transcript,
                session_name=str(self.archive.metadata["session_name"]),
                date=str(self.archive.metadata["start_time"])[:10],
                source_language=self.config.translation.source_language,
                target_language=self.config.translation.target_language,
                english_path=self.archive.paths.english_transcript,
                russian_path=self.archive.paths.russian_transcript,
            )
            self.archive.metadata["generated_files"]["bilingual_transcript"] = (
                self.archive.paths.bilingual_transcript.name
            )
            self.archive.update(generated_files=self.archive.metadata["generated_files"])
        except Exception as exc:
            message = f"English transcription failed: {exc}"
            self.metrics.last_error = message
            self.archive.add_error(message)
            self.archive.events.write("english_transcription.failed", error=str(exc))
            self.archive.update(transcription_status="failed")
            LOGGER.exception("English post-session transcription failed")

    def _finalize_metadata(self) -> None:
        assert self.archive is not None
        has_errors = bool(self.archive.metadata.get("errors"))
        self.state = SessionState.COMPLETE
        self.archive.events.write(
            "session.complete", complete_with_errors=has_errors
        )
        self.archive.update(
            state=SessionState.COMPLETE.value,
            end_time=utc_now(),
            reconnect_count=self.metrics.reconnect_count,
            completion_status="complete_with_errors" if has_errors else "complete",
            metrics={
                "elapsed_seconds": round(self.metrics.elapsed_seconds, 3),
                "recording_bytes": self.metrics.recording_bytes,
                "input_queue_drops": self.metrics.input_queue_drops,
                "playback_underruns": self.playback_underruns,
                "playback_overruns": self.playback_overruns,
                "playback_dropped_bytes": self.playback.buffer.dropped_bytes,
            },
        )
        LOGGER.info(
            "Session complete", extra={"session_id": self.archive.metadata["session_id"]}
        )
        self.archive.close()
        remove_session_log(self._session_log)
        self._session_log = None
