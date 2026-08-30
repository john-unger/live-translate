from __future__ import annotations

import argparse
import json
import platform
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from rich.console import Console


def manual_viewer_command(transcript_path: Path, poll_ms: int = 250) -> str:
    arguments = [
        sys.executable,
        "-m",
        "app.transcript_viewer",
        str(transcript_path.resolve()),
        "--poll-ms",
        str(poll_ms),
    ]
    if platform.system() == "Windows":
        return subprocess.list2cmdline(arguments)
    return shlex.join(arguments)


def launch_transcript_viewer(
    transcript_path: Path, project_directory: Path, poll_ms: int = 250
) -> tuple[bool, str]:
    command = manual_viewer_command(transcript_path, poll_ms)
    shell_command = f"cd {shlex.quote(str(project_directory))} && {command}"
    try:
        system = platform.system()
        if system == "Darwin":
            escaped = shell_command.replace("\\", "\\\\").replace('"', '\\"')
            script = f'tell application "Terminal" to do script "{escaped}"'
            subprocess.Popen(["osascript", "-e", script], start_new_session=True)
        elif system == "Windows":
            flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            executable = shutil.which("wt.exe")
            if executable:
                subprocess.Popen(
                    [
                        executable,
                        "new-tab",
                        sys.executable,
                        "-m",
                        "app.transcript_viewer",
                        str(transcript_path),
                        "--poll-ms",
                        str(poll_ms),
                    ],
                    cwd=project_directory,
                    creationflags=flags,
                )
            else:
                subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "app.transcript_viewer",
                        str(transcript_path),
                        "--poll-ms",
                        str(poll_ms),
                    ],
                    cwd=project_directory,
                    creationflags=flags,
                )
        else:
            terminal = shutil.which("x-terminal-emulator") or shutil.which("gnome-terminal")
            if not terminal:
                return False, command
            subprocess.Popen([terminal, "-e", "sh", "-lc", shell_command], start_new_session=True)
        return True, command
    except (OSError, subprocess.SubprocessError):
        return False, command


def _session_finished(transcript_path: Path) -> bool:
    metadata = transcript_path.parent / "session.json"
    try:
        state = json.loads(metadata.read_text(encoding="utf-8")).get("state")
    except (OSError, json.JSONDecodeError):
        return False
    return state in {"COMPLETE", "ERROR"}


def watch(transcript_path: Path, poll_ms: int = 250) -> int:
    console = Console()
    console.rule("Live Russian Transcript")
    console.print(f"[dim]{transcript_path} — Ctrl+C to close this viewer[/dim]\n")
    offset = 0
    finished_at: float | None = None
    try:
        while True:
            try:
                with transcript_path.open("r", encoding="utf-8") as handle:
                    handle.seek(offset)
                    value = handle.read()
                    offset = handle.tell()
            except FileNotFoundError:
                value = ""
            if value:
                console.print(value, end="", markup=False, soft_wrap=True)
                finished_at = None
            if _session_finished(transcript_path):
                finished_at = finished_at or time.monotonic()
                if time.monotonic() - finished_at >= 1.0:
                    console.print("\n[dim]Session complete. Viewer closed.[/dim]")
                    return 0
            time.sleep(max(0.05, poll_ms / 1_000))
    except KeyboardInterrupt:
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Watch the canonical live Russian transcript")
    parser.add_argument("transcript", type=Path)
    parser.add_argument("--poll-ms", type=int, default=250)
    args = parser.parse_args()
    return watch(args.transcript.resolve(), args.poll_ms)


if __name__ == "__main__":
    raise SystemExit(main())
