"""Cross-platform audio sources, recording, and playback."""

from .capture import AudioSource, FileAudioSource, MicrophoneAudioSource
from .playback import BoundedPCMBuffer, NullPlayback, SoundDevicePlayback
from .recording import WavRecorder, repair_wav_header
from .types import AudioChunk

__all__ = [
    "AudioChunk",
    "AudioSource",
    "BoundedPCMBuffer",
    "FileAudioSource",
    "MicrophoneAudioSource",
    "NullPlayback",
    "SoundDevicePlayback",
    "WavRecorder",
    "repair_wav_header",
]

