from __future__ import annotations

import asyncio
import contextlib
import copy
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any

from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.prompt import Confirm, FloatPrompt, IntPrompt, Prompt
from rich.table import Table
from rich.text import Text

from app.audio.capture import FileAudioSource, MicrophoneAudioSource
from app.audio.devices import (
    AudioDevice,
    list_audio_devices,
    measure_input,
    play_test_tone,
    resolve_device,
)
from app.audio.playback import NullPlayback, SoundDevicePlayback
from app.config import AppConfig, load_config, save_config
from app.guidance import load_guidance_documents
from app.session import LiveSession, SessionState
from app.sessions.manager import SessionManager
from app.transcript_viewer import launch_transcript_viewer
from app.transcription.openai_transcription import OpenAITranscriptionService
from app.translation.openai_realtime import (
    OpenAIRealtimeTranslation,
    test_openai_connection,
)


class AsyncKeyReader:
    """Single-key input without adding a cross-platform UI dependency."""

    def __init__(self):
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._fd: int | None = None
        self._terminal_state: list[Any] | None = None
        self._windows_thread: threading.Thread | None = None
        self._windows_stop = threading.Event()
        self.active = False

    def start(self) -> None:
        if self.active or not sys.stdin.isatty():
            return
        self._loop = asyncio.get_running_loop()
        self.active = True
        if os.name == "nt":
            self._windows_stop.clear()
            self._windows_thread = threading.Thread(target=self._windows_reader, daemon=True)
            self._windows_thread.start()
            return
        import termios
        import tty

        self._fd = sys.stdin.fileno()
        self._terminal_state = termios.tcgetattr(self._fd)
        tty.setcbreak(self._fd)
        self._loop.add_reader(self._fd, self._posix_readable)

    def stop(self) -> None:
        if not self.active:
            return
        self.active = False
        if os.name == "nt":
            self._windows_stop.set()
            if self._windows_thread and self._windows_thread.is_alive():
                self._windows_thread.join(timeout=0.2)
            self._windows_thread = None
        elif self._loop is not None and self._fd is not None:
            import termios

            self._loop.remove_reader(self._fd)
            if self._terminal_state is not None:
                termios.tcsetattr(self._fd, termios.TCSADRAIN, self._terminal_state)
        self._fd = None
        self._terminal_state = None

    def _posix_readable(self) -> None:
        value = sys.stdin.read(1)
        if value:
            self.queue.put_nowait(value)

    def _windows_reader(self) -> None:
        import msvcrt

        while not self._windows_stop.wait(0.04):
            if msvcrt.kbhit():
                value = msvcrt.getwch()
                if self._loop:
                    self._loop.call_soon_threadsafe(self.queue.put_nowait, value)

    async def get(self, timeout: float) -> str | None:
        try:
            return await asyncio.wait_for(self.queue.get(), timeout=timeout)
        except TimeoutError:
            return None


class TerminalDashboard:
    def __init__(
        self,
        *,
        config: AppConfig,
        project_directory: Path,
        input_file: Path | None = None,
        session_name: str = "Sunday Service",
        no_viewer: bool = False,
        context_files: tuple[Path, ...] = (),
        console: Console | None = None,
    ):
        self.config = config
        self.project_directory = project_directory
        self.input_file = input_file
        self.session_name = session_name
        self.no_viewer = no_viewer
        self.context_files = context_files
        self.console = console or Console()
        self.session: LiveSession | None = None
        self._start_task: asyncio.Task[SessionState] | None = None
        self._stop_task: asyncio.Task[SessionState] | None = None
        self._shutdown = asyncio.Event()
        self._status_message = "Ready"
        self._viewer_opened_for: Path | None = None
        self._device_labels: dict[str, str] = {}

    def request_shutdown(self) -> None:
        self._shutdown.set()

    def _device_label(self, direction: str) -> str:
        if direction in self._device_labels:
            return self._device_labels[direction]
        selection = (
            self.config.audio.input_device
            if direction == "input"
            else self.config.audio.output_device
        )
        try:
            value = resolve_device(selection, direction).name
        except Exception:
            value = "System default" if selection is None else str(selection)
        self._device_labels[direction] = value
        return value

    def _level_bar(self, value: float, width: int = 10) -> str:
        filled = min(width, max(0, round(value * width)))
        return "█" * filled + "─" * (width - filled)

    def render(self) -> Panel:
        session = self.session
        state = session.state.value if session else SessionState.READY.value
        translation = self.config.translation
        grid = Table.grid(padding=(0, 2))
        grid.add_column(style="bold cyan", width=22)
        grid.add_column()
        grid.add_row("CHURCH TRANSLATOR", f"{translation.source_language.upper()} → {translation.target_language.upper()}")
        grid.add_row("API", self._api_status())
        grid.add_row("Input", self._device_label("input") if not self.input_file else str(self.input_file))
        grid.add_row("Output", self._device_label("output"))
        grid.add_row("Session", self._state_style(state))
        if session:
            elapsed = int(session.metrics.elapsed_seconds)
            grid.add_row("Elapsed", f"{elapsed // 3600:02d}:{elapsed % 3600 // 60:02d}:{elapsed % 60:02d}")
            recording = "ACTIVE" if state not in {"COMPLETE", "ERROR"} else "OFF"
            grid.add_row("English Recording", recording)
            grid.add_row("Russian Audio", "ACTIVE" if session.metrics.russian_audio_active else "WAITING")
            grid.add_row("Russian Text", "ACTIVE" if session.metrics.russian_text_active else "WAITING")
            level = self._level_bar(session.metrics.input_level)
            if session.metrics.clipping:
                level += " [bold red]CLIPPING[/bold red]"
            grid.add_row("Input Level", level)
            grid.add_row("Playback Buffer", f"{session.playback_buffer_ms:.0f} ms")
            grid.add_row("Reconnects", str(session.metrics.reconnect_count))
            grid.add_row("Disk Free", f"{session.metrics.disk_free_gb:.1f} GB")
            if session.metrics.last_error:
                grid.add_row("Last Error", f"[red]{session.metrics.last_error[:90]}[/red]")
        else:
            try:
                probe = SessionManager(
                    self.config.storage.sessions_directory
                ).sessions_directory
                while not probe.exists() and probe != probe.parent:
                    probe = probe.parent
                disk = shutil.disk_usage(probe)
                grid.add_row("Disk Free", f"{disk.free / (1024**3):.1f} GB")
            except OSError:
                pass
        grid.add_row("Status", self._status_message)

        controls = Table.grid(padding=(0, 1))
        controls.add_row("[S] Start", "[E] End", "[A] Audio", "[T] Tests")
        controls.add_row("[C] Config", "[V] Viewer", "[L] Sessions", "[Q] Quit")
        return Panel(
            Group(grid, Text(""), controls),
            border_style="cyan",
            box=box.ROUNDED,
            title="Live Church Translation",
        )

    def _api_status(self) -> str:
        if self.session and self.session.metrics.translation_connected:
            return "[green]CONNECTED[/green]"
        return "KEY READY" if self.config.api_key else "[red]KEY MISSING[/red]"

    @staticmethod
    def _state_style(state: str) -> str:
        if state == SessionState.LIVE.value:
            return "[bold green]LIVE[/bold green]"
        if state in {SessionState.RECONNECTING.value, SessionState.FINALIZING.value}:
            return f"[yellow]{state}[/yellow]"
        if state in {SessionState.ERROR.value, SessionState.TRANSLATION_UNAVAILABLE.value}:
            return f"[red]{state}[/red]"
        if state == SessionState.COMPLETE.value:
            return "[bold cyan]COMPLETE[/bold cyan]"
        return state

    async def run(self) -> int:
        keys = AsyncKeyReader()
        live = Live(self.render(), console=self.console, refresh_per_second=4, transient=False)
        live.start(refresh=True)
        keys.start()
        try:
            if self.input_file:
                await self._begin_session(
                    self.session_name or self.input_file.stem,
                    self.context_files,
                )
            while not self._shutdown.is_set():
                self._advance_background_tasks()
                if (
                    self.session
                    and self.input_file
                    and self.session.source_finished
                    and not self._start_task
                    and not self._stop_task
                ):
                    self._status_message = "Input WAV ended; finalizing"
                    self._stop_task = asyncio.create_task(self.session.stop(reason="input_file_ended"))
                live.update(self.render(), refresh=True)
                key = await keys.get(0.25)
                if key:
                    await self._handle_key(key.lower(), keys, live)
            if self._start_task:
                with contextlib.suppress(Exception):
                    await self._start_task
                self._start_task = None
            if self.session and self.session.state not in {SessionState.COMPLETE, SessionState.ERROR}:
                self._status_message = "Quit requested; finalizing safely"
                live.update(self.render(), refresh=True)
                await asyncio.shield(self.session.stop(reason="quit"))
            return 0
        finally:
            keys.stop()
            live.update(self.render(), refresh=True)
            live.stop()

    def _advance_background_tasks(self) -> None:
        if self._start_task and self._start_task.done():
            try:
                state = self._start_task.result()
                self._status_message = f"Session started: {state.value}"
                if (
                    self.session
                    and self.session.paths
                    and self.config.transcript.auto_open_viewer
                    and not self.no_viewer
                ):
                    self._open_viewer()
            except Exception as exc:
                self._status_message = f"Start failed: {exc}"
                if self.input_file:
                    self._shutdown.set()
            self._start_task = None
        if self._stop_task and self._stop_task.done():
            try:
                self._stop_task.result()
                self._status_message = "Session complete; archived files are ready"
            except Exception as exc:
                self._status_message = f"Finalization error: {exc}"
            self._stop_task = None
            if self.input_file:
                self._shutdown.set()

    async def _handle_key(self, key: str, keys: AsyncKeyReader, live: Live) -> None:
        if key == "s":
            if self.session and self.session.state not in {SessionState.COMPLETE, SessionState.ERROR}:
                self._status_message = "A session is already active"
                return
            setup = await self._prompt(keys, live, self._ask_session_setup)
            if setup:
                name, context_files = setup
                await self._begin_session(name, context_files)
        elif key == "e":
            if self.session and not self._stop_task:
                self._status_message = "Finalizing recording, translation, and transcripts"
                self._stop_task = asyncio.create_task(self.session.stop())
        elif key == "a":
            if self._session_is_active():
                self._status_message = "End the live session before changing audio devices"
            else:
                await self._prompt(keys, live, self._audio_menu)
        elif key == "t":
            if self._session_is_active():
                self._status_message = "End the live session before running pre-service tests"
            else:
                choice = await self._prompt(keys, live, self._tests_menu)
                if choice:
                    await self._run_test(str(choice), keys, live)
        elif key == "c":
            if self._session_is_active():
                self._status_message = "End the live session before reloading configuration"
            else:
                await self._prompt(keys, live, self._configuration_menu)
        elif key == "v":
            self._open_viewer()
        elif key == "l":
            await self._prompt(keys, live, self._list_sessions)
        elif key == "q":
            self._shutdown.set()

    def _session_is_active(self) -> bool:
        return bool(
            self.session
            and self.session.state not in {SessionState.COMPLETE, SessionState.ERROR}
        )

    async def _prompt(self, keys: AsyncKeyReader, live: Live, function):
        keys.stop()
        live.stop()
        original_config = copy.deepcopy(self.config)
        try:
            try:
                return await asyncio.to_thread(function)
            except Exception as exc:
                self.config = original_config
                self._status_message = f"Operation failed: {exc}"
                return None
        finally:
            live.start(refresh=True)
            keys.start()

    def _ask_session_setup(self) -> tuple[str, tuple[Path, ...]]:
        name = Prompt.ask("Session name", default=self.session_name)
        paths = list(self.context_files)
        if paths:
            self.console.print("Preselected supporting documents:")
            for path in paths:
                self.console.print(f"  - {path}")
        while Confirm.ask("Add a supporting document (.txt/.md)?", default=False):
            selected = Prompt.ask("Document path").strip().strip("'\"")
            if selected:
                paths.append(Path(selected).expanduser().resolve())
        return name, tuple(paths)

    async def _begin_session(
        self,
        name: str,
        context_files: tuple[Path, ...] = (),
    ) -> None:
        if self._start_task:
            return
        self.context_files = context_files
        try:
            self.session = self._build_session(
                self.config,
                self.input_file,
                context_files,
            )
        except Exception as exc:
            if self.input_file:
                raise
            self._status_message = f"Cannot start session: {exc}"
            return
        self._viewer_opened_for = None
        count = len(self.session.guidance_documents)
        guidance_status = f" with {count} supporting document(s)" if count else ""
        self._status_message = (
            "Starting local recording and OpenAI translation" + guidance_status
        )
        self._start_task = asyncio.create_task(self.session.start(name))

    def _build_session(
        self,
        config: AppConfig,
        input_file: Path | None,
        context_files: tuple[Path, ...] = (),
    ) -> LiveSession:
        guidance_documents = tuple(
            load_guidance_documents(
                background_files=config.guidance.background_files,
                session_files=context_files,
                max_file_bytes=config.guidance.max_file_bytes,
            )
        )
        if input_file:
            source = FileAudioSource(
                input_file, input_channel=config.audio.input_channel, block_ms=config.audio.block_ms
            )
        else:
            source = MicrophoneAudioSource(
                device=config.audio.input_device,
                input_channel=config.audio.input_channel,
                sample_rate=config.audio.capture_sample_rate,
                block_ms=config.audio.block_ms,
            )
        if config.languages.translation.live_audio:
            playback = SoundDevicePlayback(
                device=config.audio.output_device,
                volume=config.audio.output_volume,
                jitter_buffer_ms=config.playback.jitter_buffer_ms,
                max_buffer_ms=config.playback.max_buffer_ms,
            )
        else:
            playback = NullPlayback(
                jitter_buffer_ms=config.playback.jitter_buffer_ms,
                max_buffer_ms=config.playback.max_buffer_ms,
            )
        if config.api_key:
            transport_factory = lambda: OpenAIRealtimeTranslation(
                api_key=config.api_key or "",
                model=config.openai.realtime_model,
                target_language=config.translation.target_language,
                source_live_transcript=config.languages.source.live_transcript,
                source_transcription_model=config.openai.realtime_transcription_model,
                noise_reduction=config.audio.noise_reduction,
                connect_timeout=config.openai.connect_timeout_seconds,
            )
            transcription = OpenAITranscriptionService(
                api_key=config.api_key,
                model=config.openai.transcription_model,
                prompt=config.transcription.prompt,
                terminology_file=config.transcription.terminology_file,
                source_language=config.translation.source_language,
                chunk_target_mb=config.transcription.chunk_target_mb,
                silence_search_seconds=config.transcription.silence_search_seconds,
                timeout=config.openai.transcription_timeout_seconds,
                guidance_documents=guidance_documents,
                guidance_max_characters=config.guidance.max_characters,
            )
        else:
            transport_factory = None
            transcription = None
        return LiveSession(
            config=config,
            source=source,
            playback=playback,
            transport_factory=transport_factory,
            transcription_service=transcription,
            guidance_documents=guidance_documents,
        )

    def _open_viewer(self) -> None:
        if not self.session or not self.session.paths:
            self._status_message = "Start a session before opening the transcript viewer"
            return
        path = self.session.paths.russian_transcript
        success, command = launch_transcript_viewer(
            path,
            self.project_directory,
            self.config.transcript.viewer_poll_ms,
        )
        if success:
            self._viewer_opened_for = path
            self._status_message = "Russian transcript viewer opened"
        else:
            self._status_message = f"Viewer launch failed. Run: {command}"

    def _audio_menu(self) -> None:
        try:
            devices = list_audio_devices()
        except Exception as exc:
            self.console.print(f"[red]Unable to list audio devices: {exc}[/red]")
            Prompt.ask("Press Enter to return", default="")
            return
        self.console.print(self._device_table(devices))
        input_default = "" if self.config.audio.input_device is None else str(self.config.audio.input_device)
        output_default = "" if self.config.audio.output_device is None else str(self.config.audio.output_device)
        input_value = Prompt.ask("Input device index (blank = system default)", default=input_default)
        channel_default = "" if self.config.audio.input_channel is None else str(self.config.audio.input_channel)
        channel = Prompt.ask("Input channel, 1-based (blank = first)", default=channel_default)
        output_value = Prompt.ask("Output device index (blank = system default)", default=output_default)
        volume = FloatPrompt.ask("Output volume 0.0–2.0", default=self.config.audio.output_volume)
        self.config.audio.input_device = int(input_value) if input_value.strip() else None
        self.config.audio.input_channel = int(channel) if channel.strip() else None
        self.config.audio.output_device = int(output_value) if output_value.strip() else None
        self.config.audio.output_volume = volume
        self.config.validate()
        destination = save_config(self.config)
        self._device_labels.clear()
        self.console.print(f"[green]Saved {destination}[/green]")
        Prompt.ask("Press Enter to return", default="")

    @staticmethod
    def _device_table(devices: list[AudioDevice]) -> Table:
        table = Table(title="Audio Devices", box=box.SIMPLE)
        table.add_column("Index", justify="right")
        table.add_column("Name")
        table.add_column("Inputs", justify="right")
        table.add_column("Outputs", justify="right")
        table.add_column("Default")
        for device in devices:
            defaults = []
            if device.is_default_input:
                defaults.append("input")
            if device.is_default_output:
                defaults.append("output")
            table.add_row(
                str(device.index),
                device.name,
                str(device.input_channels),
                str(device.output_channels),
                ", ".join(defaults),
            )
        return table

    def _tests_menu(self) -> str:
        self.console.print(
            "[bold]Pre-service tests[/bold]\n"
            "[I] Input level (3 seconds)\n"
            "[O] Output tone\n"
            "[A] OpenAI translation endpoint\n"
            "[R] 10-second live translation test\n"
            "[P] Automated pytest suite\n"
            "[Q] Return"
        )
        return Prompt.ask("Test", choices=["i", "o", "a", "r", "p", "q"], default="q")

    async def _run_test(self, choice: str, keys: AsyncKeyReader, live: Live) -> None:
        keys.stop()
        live.stop()
        try:
            if choice == "i":
                self.console.print("Speak into the selected input for three seconds…")
                peak, clipping = await measure_input(
                    self.config.audio.input_device,
                    self.config.audio.input_channel,
                    sample_rate=self.config.audio.capture_sample_rate,
                )
                self.console.print(
                    f"Peak: {peak * 100:.1f}% — "
                    + ("[red]CLIPPING[/red]" if clipping else "[green]input detected[/green]")
                )
            elif choice == "o":
                self.console.print("Playing a 440 Hz test tone…")
                await play_test_tone(
                    self.config.audio.output_device,
                    min(1.0, self.config.audio.output_volume * 0.25),
                )
                self.console.print("[green]Output test complete[/green]")
            elif choice == "a":
                await self._openai_test()
            elif choice == "r":
                await self._translation_test()
            elif choice == "p":
                result = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "pytest",
                    "-q",
                    cwd=self.project_directory,
                )
                code = await result.wait()
                self.console.print(f"pytest exited with code {code}")
            if choice != "q":
                await asyncio.to_thread(Prompt.ask, "Press Enter to return", default="")
        except Exception as exc:
            self.console.print(f"[red]Test failed: {exc}[/red]")
            await asyncio.to_thread(Prompt.ask, "Press Enter to return", default="")
        finally:
            live.start(refresh=True)
            keys.start()

    async def _openai_test(self) -> None:
        if not self.config.api_key:
            raise RuntimeError("OPENAI_API_KEY is not set")
        self.console.print("Opening the documented Realtime translation endpoint…")
        session_id, expires_at = await test_openai_connection(
            api_key=self.config.api_key,
            model=self.config.openai.realtime_model,
            target_language=self.config.translation.target_language,
            timeout=self.config.openai.connect_timeout_seconds,
        )
        expiry = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(expires_at)) if expires_at else "not supplied"
        self.console.print(f"[green]OpenAI OK[/green] — session {session_id}, expires {expiry}")

    async def _translation_test(self) -> None:
        if not self.config.api_key:
            raise RuntimeError("OPENAI_API_KEY is not set")
        test_config = copy.deepcopy(self.config)
        test_config.storage.sessions_directory = self.project_directory / ".runtime-tests" / "sessions"
        test_config.languages.source.post_transcript = False
        test_config.transcript.auto_open_viewer = False
        test_session = self._build_session(test_config, None)
        self.console.print("Speak English for 10 seconds. Russian audio should play.")
        await test_session.start("pre-service-translation-test")
        await asyncio.sleep(10)
        await test_session.stop(reason="pre_service_test_complete")
        path = test_session.paths.directory if test_session.paths else "unknown"
        self.console.print(f"[green]Translation test complete[/green] — diagnostics: {path}")

    def _configuration_menu(self) -> None:
        self.console.print(f"Current configuration: {self.config.config_path}")
        self.console.print(
            f"Languages: {self.config.translation.source_language} → "
            f"{self.config.translation.target_language}\n"
            f"Jitter buffer: {self.config.playback.jitter_buffer_ms} ms\n"
            f"Session storage: {self.config.storage.sessions_directory}"
        )
        choice = Prompt.ask("[R] Reload, [E] Edit common values, [Q] Return", choices=["r", "e", "q"], default="q")
        if choice == "r":
            self.config = load_config(self.config.config_path or "config.yaml")
            self._device_labels.clear()
            self.console.print("[green]Configuration reloaded[/green]")
        elif choice == "e":
            self.config.translation.target_language = Prompt.ask(
                "Target language code", default=self.config.translation.target_language
            )
            self.config.playback.jitter_buffer_ms = IntPrompt.ask(
                "Playback jitter buffer ms", default=self.config.playback.jitter_buffer_ms
            )
            self.config.transcript.auto_open_viewer = Confirm.ask(
                "Automatically open Russian transcript viewer?",
                default=self.config.transcript.auto_open_viewer,
            )
            self.config.validate()
            self.console.print(f"[green]Saved {save_config(self.config)}[/green]")
            self._device_labels.clear()
        Prompt.ask("Press Enter to return", default="")

    def _list_sessions(self) -> None:
        sessions = SessionManager(self.config.storage.sessions_directory).list_sessions()
        self.console.print("[bold]Archived sessions[/bold]")
        if not sessions:
            self.console.print("No archived sessions yet.")
        for path in sessions[:20]:
            self.console.print(str(path))
        Prompt.ask("Press Enter to return", default="")


def print_audio_devices(console: Console | None = None) -> int:
    console = console or Console()
    try:
        console.print(TerminalDashboard._device_table(list_audio_devices()))
        return 0
    except Exception as exc:
        console.print(f"[red]Unable to list audio devices: {exc}[/red]")
        return 1
