from __future__ import annotations

from pathlib import Path

from app.transcript_viewer import manual_viewer_command


def test_manual_viewer_command_targets_canonical_transcript(tmp_path: Path) -> None:
    path = tmp_path / "russian-transcript.txt"
    command = manual_viewer_command(path, 400)
    assert "app.transcript_viewer" in command
    assert "russian-transcript.txt" in command
    assert "--poll-ms 400" in command
