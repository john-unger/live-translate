from __future__ import annotations

import argparse
from pathlib import Path

from app.audio.recording import repair_wav_header


def main() -> int:
    parser = argparse.ArgumentParser(description="Repair a standard PCM WAV header after a crash")
    parser.add_argument("wav_file", type=Path)
    args = parser.parse_args()
    repaired = repair_wav_header(args.wav_file.resolve())
    print(f"Repaired {args.wav_file}: {repaired} audio bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

