from __future__ import annotations

import os
import subprocess
import sys
import wave
from pathlib import Path

import yaml


def test_main_wav_mode_runs_the_production_pipeline_without_hardware(
    tmp_path: Path,
) -> None:
    audio_path = tmp_path / "sermon.wav"
    with wave.open(str(audio_path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(24_000)
        output.writeframes(b"\x10\x00" * 2_400)

    sessions = tmp_path / "nested" / "archive" / "sessions"
    notes = tmp_path / "sermon-notes.txt"
    notes.write_text("Romans 8 and adoption", encoding="utf-8")
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "languages": {
                    "source": {"post_transcript": False},
                    "translation": {
                        "live_audio": False,
                        "live_transcript": False,
                        "save_audio": False,
                    },
                },
                "storage": {
                    "sessions_directory": str(sessions),
                    "low_disk_warning_gb": 0,
                    "critical_disk_gb": 0,
                },
                "transcript": {"auto_open_viewer": False},
            }
        ),
        encoding="utf-8",
    )
    environment = os.environ.copy()
    environment.pop("OPENAI_API_KEY", None)
    environment["PYTHONIOENCODING"] = "cp1252"
    project = Path(__file__).resolve().parents[1]

    result = subprocess.run(
        [
            sys.executable,
            "main.py",
            "--config",
            str(config_path),
            "--input-file",
            str(audio_path),
            "--context-file",
            str(notes),
            "--no-viewer",
        ],
        cwd=project,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    archives = list(sessions.iterdir())
    assert len(archives) == 1
    assert (archives[0] / "english-original.wav").stat().st_size > 44
    assert (archives[0] / "russian-transcript.txt").exists()
    assert (archives[0] / "supporting-documents" / notes.name).read_text(
        encoding="utf-8"
    ) == "Romans 8 and adoption"
