from __future__ import annotations

import argparse
import asyncio
import signal
import sys
from pathlib import Path

from rich.console import Console

from app.config import load_config
from app.dashboard import TerminalDashboard, print_audio_devices
from app.logging_setup import configure_root_logging
from app.translation.openai_realtime import test_openai_connection


def configure_standard_streams() -> None:
    """Use UTF-8 when Windows redirects output through a legacy code page."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="English → Russian live church translation")
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument("--input-file", type=Path, help="Use a prerecorded PCM WAV instead of a microphone")
    parser.add_argument("--session-name", default="Sunday Service")
    parser.add_argument(
        "--context-file",
        type=Path,
        action="append",
        default=[],
        help="Add a UTF-8 sermon/background text document (repeatable)",
    )
    parser.add_argument("--no-viewer", action="store_true", help="Do not open a second transcript terminal")
    parser.add_argument("--list-devices", action="store_true", help="List audio devices and exit")
    parser.add_argument("--test-openai", action="store_true", help="Test Realtime translation access and exit")
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    project_directory = Path(__file__).resolve().parent
    config = load_config(args.config)
    if args.input_file:
        args.input_file = args.input_file.expanduser().resolve()
        if not args.input_file.exists():
            raise FileNotFoundError(args.input_file)
    context_files = tuple(path.expanduser().resolve() for path in args.context_file)
    if args.test_openai:
        if not config.api_key:
            raise RuntimeError("OPENAI_API_KEY is not set")
        session_id, expires_at = await test_openai_connection(
            api_key=config.api_key,
            model=config.openai.realtime_model,
            target_language=config.translation.target_language,
            timeout=config.openai.connect_timeout_seconds,
        )
        Console().print(f"[green]OpenAI OK[/green] — session {session_id}, expires_at={expires_at}")
        return 0
    dashboard = TerminalDashboard(
        config=config,
        project_directory=project_directory,
        input_file=args.input_file,
        session_name=args.session_name,
        no_viewer=args.no_viewer,
        context_files=context_files,
    )
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, dashboard.request_shutdown)
        except (NotImplementedError, RuntimeError):
            pass
    return await dashboard.run()


def main() -> int:
    configure_standard_streams()
    args = parse_args()
    configure_root_logging()
    if args.list_devices:
        return print_audio_devices()
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        Console(stderr=True).print(f"[bold red]Error:[/bold red] {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
