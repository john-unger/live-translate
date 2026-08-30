from __future__ import annotations

import pytest

from app.audio.devices import AudioDevice, resolve_device


DEVICES = [
    AudioDevice(0, "Built-in Mic", 2, 0, 48_000, is_default_input=True),
    AudioDevice(1, "Church Mixer USB", 8, 2, 48_000),
    AudioDevice(2, "Russian Output", 0, 2, 48_000, is_default_output=True),
]


def test_resolve_default_devices_by_direction() -> None:
    assert resolve_device(None, "input", DEVICES).index == 0
    assert resolve_device(None, "output", DEVICES).index == 2


def test_resolve_device_by_index_or_partial_name() -> None:
    assert resolve_device(1, "input", DEVICES).name == "Church Mixer USB"
    assert resolve_device("Russian", "output", DEVICES).index == 2


def test_reject_incapable_or_unknown_device() -> None:
    with pytest.raises(ValueError):
        resolve_device(2, "input", DEVICES)

