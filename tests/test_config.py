from __future__ import annotations

from pathlib import Path

import pytest

from app.config import AppConfig, load_config, save_config


def test_load_defaults_when_config_is_missing(tmp_path: Path) -> None:
    config = load_config(tmp_path / "config.yaml")
    assert config.translation.source_language == "en"
    assert config.translation.target_language == "ru"
    assert config.openai.realtime_model == "gpt-realtime-translate"
    assert config.openai.transcription_model == "gpt-transcribe"
    assert config.languages.source.post_transcript is True
    assert config.languages.translation.live_audio is True


def test_yaml_and_environment_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(
        "translation:\n  target_language: uk\nplayback:\n  jitter_buffer_ms: 100\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("OPENAI_REALTIME_MODEL", "verified-model")
    monkeypatch.setenv("CHURCH_TRANSLATOR_SESSIONS_DIR", "./archives")
    config = load_config(path)
    assert config.translation.target_language == "uk"
    assert config.playback.jitter_buffer_ms == 100
    assert config.openai.realtime_model == "verified-model"
    assert config.storage.sessions_directory == (tmp_path / "archives").resolve()


def test_save_never_serializes_api_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "super-secret-value")
    config = AppConfig()
    destination = save_config(config, tmp_path / "config.yaml")
    saved = destination.read_text(encoding="utf-8")
    assert "super-secret-value" not in saved
    assert "OPENAI_API_KEY" not in saved


def test_validation_rejects_impossible_settings() -> None:
    config = AppConfig()
    config.playback.jitter_buffer_ms = 4_000
    with pytest.raises(ValueError, match="jitter_buffer"):
        config.validate()

