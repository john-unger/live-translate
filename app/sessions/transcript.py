from __future__ import annotations

import os
import threading
from pathlib import Path


class TranscriptWriter:
    """The single canonical transcript file for one language."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._handle = path.open("a", encoding="utf-8", buffering=1, newline="\n")
        self.characters_written = path.stat().st_size
        self._last_character = ""

    def append(self, delta: str) -> None:
        if not delta:
            return
        with self._lock:
            self._handle.write(delta)
            self._handle.flush()
            self.characters_written += len(delta)
            self._last_character = delta[-1]

    def finish(self) -> None:
        with self._lock:
            if self._handle.closed:
                return
            self._handle.flush()
            if self.characters_written and self._last_character not in ("", "\n"):
                self._handle.write("\n")
            self._handle.flush()
            os.fsync(self._handle.fileno())
            self._handle.close()

    def __enter__(self) -> "TranscriptWriter":
        return self

    def __exit__(self, *_: object) -> None:
        self.finish()
