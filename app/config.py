from __future__ import annotations

import copy
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml
from dotenv import load_dotenv


@dataclass(slots=True)
class TranslationConfig:
    source_language: str = "en"
    target_language: str = "ru"


@dataclass(slots=True)
class LanguageCapabilities:
    live_transcript: bool = False
    post_transcript: bool = False
    live_audio: bool = False
    save_audio: bool = False


@dataclass(slots=True)
class LanguagesConfig:
    source: LanguageCapabilities = field(
        default_factory=lambda: LanguageCapabilities(post_transcript=True, save_audio=True)
    )
    translation: LanguageCapabilities = field(
        default_factory=lambda: LanguageCapabilities(
            live_transcript=True, live_audio=True, save_audio=True
        )
    )


@dataclass(slots=True)
class AudioConfig:
    input_device: int | str | None = None
    input_channel: int | None = None
    output_device: int | str | None = None
    capture_sample_rate: int = 48_000
    block_ms: int = 20
    output_volume: float = 1.0
    noise_reduction: str | None = None


@dataclass(slots=True)
class PlaybackConfig:
    jitter_buffer_ms: int = 250
    max_buffer_ms: int = 3_000


@dataclass(slots=True)
class ReconnectConfig:
    enabled: bool = True
    max_backoff_seconds: float = 30.0
    live_recovery_buffer_ms: int = 1_000
    unavailable_after_attempts: int = 5
    close_timeout_seconds: float = 20.0
    rotation_margin_seconds: float = 15.0


@dataclass(slots=True)
class StorageConfig:
    sessions_directory: Path = Path("./sessions")
    low_disk_warning_gb: float = 10.0
    critical_disk_gb: float = 2.0


@dataclass(slots=True)
class OpenAIConfig:
    realtime_model: str = "gpt-realtime-translate"
    realtime_transcription_model: str = "gpt-realtime-whisper"
    transcription_model: str = "gpt-transcribe"
    connect_timeout_seconds: float = 15.0
    transcription_timeout_seconds: float = 1_800.0


@dataclass(slots=True)
class TranscriptConfig:
    auto_open_viewer: bool = True
    viewer_poll_ms: int = 250


@dataclass(slots=True)
class TranscriptionConfig:
    chunk_target_mb: float = 20.0
    silence_search_seconds: float = 10.0
    prompt: str = (
        "A Christian church sermon in English with Bible quotations, Scripture "
        "references, biblical names, and theological vocabulary."
    )
    terminology_file: Path = Path("./evaluation/church-terminology.txt")


@dataclass(slots=True)
class GuidanceConfig:
    background_files: list[Path] = field(default_factory=list)
    max_characters: int = 20_000
    max_file_bytes: int = 1_000_000


@dataclass(slots=True)
class AppConfig:
    translation: TranslationConfig = field(default_factory=TranslationConfig)
    languages: LanguagesConfig = field(default_factory=LanguagesConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    playback: PlaybackConfig = field(default_factory=PlaybackConfig)
    reconnect: ReconnectConfig = field(default_factory=ReconnectConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    openai: OpenAIConfig = field(default_factory=OpenAIConfig)
    transcript: TranscriptConfig = field(default_factory=TranscriptConfig)
    transcription: TranscriptionConfig = field(default_factory=TranscriptionConfig)
    guidance: GuidanceConfig = field(default_factory=GuidanceConfig)
    config_path: Path | None = field(default=None, repr=False, compare=False)

    def validate(self) -> None:
        if not self.translation.source_language:
            raise ValueError("translation.source_language cannot be empty")
        if not self.translation.target_language:
            raise ValueError("translation.target_language cannot be empty")
        if self.translation.source_language == self.translation.target_language:
            raise ValueError("source and target languages must differ")
        if not 0.0 <= self.audio.output_volume <= 2.0:
            raise ValueError("audio.output_volume must be between 0.0 and 2.0")
        if self.audio.block_ms <= 0 or self.audio.capture_sample_rate <= 0:
            raise ValueError("audio block size and sample rate must be positive")
        if self.audio.noise_reduction not in (None, "near_field", "far_field"):
            raise ValueError("audio.noise_reduction must be null, near_field, or far_field")
        if not 0 <= self.playback.jitter_buffer_ms <= self.playback.max_buffer_ms:
            raise ValueError("jitter_buffer_ms must be between 0 and max_buffer_ms")
        if self.reconnect.live_recovery_buffer_ms < 0:
            raise ValueError("live_recovery_buffer_ms cannot be negative")
        if self.storage.critical_disk_gb < 0:
            raise ValueError("critical_disk_gb cannot be negative")
        if self.storage.critical_disk_gb > self.storage.low_disk_warning_gb:
            raise ValueError("critical_disk_gb cannot exceed low_disk_warning_gb")
        if not 1 <= self.transcription.chunk_target_mb < 25:
            raise ValueError("transcription.chunk_target_mb must be at least 1 and below 25")
        if self.guidance.max_characters <= 0:
            raise ValueError("guidance.max_characters must be positive")
        if self.guidance.max_file_bytes <= 0:
            raise ValueError("guidance.max_file_bytes must be positive")

    @property
    def api_key(self) -> str | None:
        return os.getenv("OPENAI_API_KEY") or None


def _merge(base: dict[str, Any], overrides: Mapping[str, Any]) -> dict[str, Any]:
    for key, value in overrides.items():
        if isinstance(value, Mapping) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)
    return base


def _language_capabilities(values: Mapping[str, Any]) -> LanguageCapabilities:
    return LanguageCapabilities(**values)


def _from_mapping(values: Mapping[str, Any], config_path: Path | None) -> AppConfig:
    languages = values["languages"]
    background_files = values["guidance"]["background_files"]
    if not isinstance(background_files, list):
        raise ValueError("guidance.background_files must be a YAML list")
    config = AppConfig(
        translation=TranslationConfig(**values["translation"]),
        languages=LanguagesConfig(
            source=_language_capabilities(languages["source"]),
            translation=_language_capabilities(languages["translation"]),
        ),
        audio=AudioConfig(**values["audio"]),
        playback=PlaybackConfig(**values["playback"]),
        reconnect=ReconnectConfig(**values["reconnect"]),
        storage=StorageConfig(
            **{**values["storage"], "sessions_directory": Path(values["storage"]["sessions_directory"])}
        ),
        openai=OpenAIConfig(**values["openai"]),
        transcript=TranscriptConfig(**values["transcript"]),
        transcription=TranscriptionConfig(
            **{
                **values["transcription"],
                "terminology_file": Path(values["transcription"]["terminology_file"]),
            }
        ),
        guidance=GuidanceConfig(
            **{
                **values["guidance"],
                "background_files": [Path(item) for item in background_files],
            }
        ),
        config_path=config_path,
    )
    config.validate()
    return config


def _defaults_mapping() -> dict[str, Any]:
    result = asdict(AppConfig())
    result.pop("config_path", None)
    result["storage"]["sessions_directory"] = str(result["storage"]["sessions_directory"])
    result["transcription"]["terminology_file"] = str(
        result["transcription"]["terminology_file"]
    )
    result["guidance"]["background_files"] = [
        str(path) for path in result["guidance"]["background_files"]
    ]
    return result


def load_config(path: str | Path = "config.yaml") -> AppConfig:
    """Load YAML, then apply supported non-secret environment overrides."""
    path = Path(path).expanduser().resolve()
    load_dotenv(path.parent / ".env", override=False)
    values = _defaults_mapping()
    if path.exists():
        loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(loaded, Mapping):
            raise ValueError(f"Configuration root must be a mapping: {path}")
        _merge(values, loaded)

    env_overrides: tuple[tuple[str, tuple[str, str]], ...] = (
        ("OPENAI_REALTIME_MODEL", ("openai", "realtime_model")),
        ("OPENAI_TRANSCRIPTION_MODEL", ("openai", "transcription_model")),
        ("CHURCH_TRANSLATOR_SESSIONS_DIR", ("storage", "sessions_directory")),
    )
    for variable, (section, key) in env_overrides:
        if value := os.getenv(variable):
            values[section][key] = value

    config = _from_mapping(values, path)
    base = path.parent
    if not config.storage.sessions_directory.is_absolute():
        config.storage.sessions_directory = (base / config.storage.sessions_directory).resolve()
    if not config.transcription.terminology_file.is_absolute():
        config.transcription.terminology_file = (
            base / config.transcription.terminology_file
        ).resolve()
    config.guidance.background_files = [
        path if path.is_absolute() else (base / path).resolve()
        for path in config.guidance.background_files
    ]
    return config


def save_config(config: AppConfig, path: str | Path | None = None) -> Path:
    destination = Path(path or config.config_path or "config.yaml").expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    values = asdict(config)
    values.pop("config_path", None)
    values["storage"]["sessions_directory"] = str(config.storage.sessions_directory)
    values["transcription"]["terminology_file"] = str(config.transcription.terminology_file)
    values["guidance"]["background_files"] = [
        str(item) for item in config.guidance.background_files
    ]
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(
        yaml.safe_dump(values, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    temporary.replace(destination)
    config.config_path = destination
    return destination
