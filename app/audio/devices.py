from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np


@dataclass(frozen=True, slots=True)
class AudioDevice:
    index: int
    name: str
    input_channels: int
    output_channels: int
    default_sample_rate: float
    is_default_input: bool = False
    is_default_output: bool = False


def list_audio_devices() -> list[AudioDevice]:
    import sounddevice as sd

    raw_devices = sd.query_devices()
    defaults = sd.default.device
    default_input = defaults[0] if defaults else -1
    default_output = defaults[1] if defaults else -1
    return [
        AudioDevice(
            index=index,
            name=str(value["name"]),
            input_channels=int(value["max_input_channels"]),
            output_channels=int(value["max_output_channels"]),
            default_sample_rate=float(value["default_samplerate"]),
            is_default_input=index == default_input,
            is_default_output=index == default_output,
        )
        for index, value in enumerate(raw_devices)
    ]


def resolve_device(
    selection: int | str | None,
    direction: Literal["input", "output"],
    devices: list[AudioDevice] | None = None,
) -> AudioDevice:
    devices = devices if devices is not None else list_audio_devices()
    capable = [
        device
        for device in devices
        if (device.input_channels if direction == "input" else device.output_channels) > 0
    ]
    if selection is None:
        default_attr = "is_default_input" if direction == "input" else "is_default_output"
        match = next((device for device in capable if getattr(device, default_attr)), None)
        if match:
            return match
        if capable:
            return capable[0]
        raise ValueError(f"No {direction} audio devices are available")
    if isinstance(selection, int) or str(selection).isdigit():
        index = int(selection)
        match = next((device for device in capable if device.index == index), None)
    else:
        needle = str(selection).casefold()
        exact = [device for device in capable if device.name.casefold() == needle]
        partial = [device for device in capable if needle in device.name.casefold()]
        candidates = exact or partial
        if len(candidates) > 1:
            raise ValueError(f"Audio device name is ambiguous: {selection}")
        match = candidates[0] if candidates else None
    if match is None:
        raise ValueError(f"Unknown or incapable {direction} device: {selection}")
    return match


async def play_test_tone(
    device: int | str | None, volume: float = 0.25, duration: float = 1.0
) -> None:
    import sounddevice as sd

    sample_rate = 48_000
    times = np.arange(int(sample_rate * duration), dtype=np.float32) / sample_rate
    envelope = np.minimum(1.0, np.minimum(times * 20, (duration - times) * 20))
    tone = (np.sin(2 * np.pi * 440 * times) * envelope * volume).astype(np.float32)
    await asyncio.to_thread(sd.play, tone, sample_rate, device=device, blocking=True)


async def measure_input(
    device: int | str | None,
    input_channel: int | None,
    duration: float = 3.0,
    sample_rate: int = 48_000,
) -> tuple[float, bool]:
    import sounddevice as sd

    channel = input_channel or 1
    recording: Any = await asyncio.to_thread(
        sd.rec,
        int(sample_rate * duration),
        samplerate=sample_rate,
        channels=channel,
        dtype="float32",
        device=device,
        blocking=True,
    )
    samples = np.asarray(recording)[:, channel - 1]
    peak = float(np.max(np.abs(samples))) if samples.size else 0.0
    return peak, peak >= 0.99

