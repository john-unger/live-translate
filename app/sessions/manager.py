from __future__ import annotations

import re
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from app import __version__

from .artifacts import EventWriter, atomic_json_write, utc_now


@dataclass(frozen=True, slots=True)
class SessionPaths:
    directory: Path
    metadata: Path
    events: Path
    log: Path
    english_audio: Path
    russian_audio: Path
    english_transcript: Path
    russian_transcript: Path
    bilingual_transcript: Path
    supporting_documents: Path


class SessionArchive:
    def __init__(self, paths: SessionPaths, metadata: dict[str, Any], events: EventWriter):
        self.paths = paths
        self.metadata = metadata
        self.events = events
        self._lock = threading.RLock()

    def update(self, **fields: Any) -> None:
        with self._lock:
            self.metadata.update(fields)
            atomic_json_write(self.paths.metadata, self.metadata)

    def add_warning(self, message: str) -> None:
        with self._lock:
            self.metadata.setdefault("warnings", []).append(message)
            atomic_json_write(self.paths.metadata, self.metadata)

    def add_error(self, message: str) -> None:
        with self._lock:
            self.metadata.setdefault("errors", []).append(message)
            atomic_json_write(self.paths.metadata, self.metadata)

    def close(self) -> None:
        self.events.close()


class SessionManager:
    def __init__(self, sessions_directory: Path):
        self.sessions_directory = sessions_directory

    @staticmethod
    def _slug(name: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        return slug[:48] or "sermon"

    def create(self, name: str, metadata: dict[str, Any] | None = None) -> SessionArchive:
        self.sessions_directory.mkdir(parents=True, exist_ok=True)
        now = datetime.now().astimezone()
        session_id = f"{now:%Y-%m-%d_%H%M%S}_{self._slug(name)}_{uuid.uuid4().hex[:6]}"
        directory = self.sessions_directory / session_id
        directory.mkdir(parents=False, exist_ok=False)
        paths = SessionPaths(
            directory=directory,
            metadata=directory / "session.json",
            events=directory / "events.jsonl",
            log=directory / "application.log",
            english_audio=directory / "english-original.wav",
            russian_audio=directory / "russian-live.wav",
            english_transcript=directory / "english-transcript.txt",
            russian_transcript=directory / "russian-transcript.txt",
            bilingual_transcript=directory / "bilingual-transcript.txt",
            supporting_documents=directory / "supporting-documents",
        )
        paths.russian_transcript.touch()
        paths.events.touch()
        paths.log.touch()
        values: dict[str, Any] = {
            "session_id": session_id,
            "session_name": name,
            "start_time": utc_now(),
            "end_time": None,
            "state": "READY",
            "reconnect_count": 0,
            "reconnect_boundaries": [],
            "translation_status": "pending",
            "transcription_status": "pending",
            "completion_status": "in_progress",
            "generated_files": {
                "english_audio": paths.english_audio.name,
                "russian_transcript": paths.russian_transcript.name,
                "events": paths.events.name,
                "log": paths.log.name,
            },
            "warnings": [],
            "errors": [],
            "application_version": __version__,
        }
        if metadata:
            values.update(metadata)
        atomic_json_write(paths.metadata, values)
        events = EventWriter(paths.events)
        events.write("session.started", session_id=session_id, name=name)
        return SessionArchive(paths, values, events)

    def list_sessions(self) -> list[Path]:
        if not self.sessions_directory.exists():
            return []
        return sorted(
            (path for path in self.sessions_directory.iterdir() if path.is_dir()),
            reverse=True,
        )
