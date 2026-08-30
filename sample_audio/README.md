# Sample audio

Place an English mono or stereo PCM WAV recording here, then run:

```text
python main.py --input-file sample_audio/sermon.wav
```

WAV input uses the production capture, recording, translation, transcript, and
playback pipeline. Audio is downmixed to the configured input channel and
resampled to the required 24 kHz PCM16 stream.

