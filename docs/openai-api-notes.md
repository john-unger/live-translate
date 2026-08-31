# OpenAI API verification (2026-08-31)

The implementation follows the current official OpenAI documentation rather
than the older general Realtime conversation protocol.

## Realtime translation

- Model: `gpt-realtime-translate`
- Server WebSocket: `wss://api.openai.com/v1/realtime/translations?model=...`
- Authentication: `Authorization: Bearer $OPENAI_API_KEY`
- Input: base64-encoded 24 kHz, PCM16, mono, little-endian raw audio. OpenAI
  recommends 200 ms appends and continuing to send real silence.
- Configuration: `session.update`. Translation sessions currently document only
  `audio.output.language`, optional `audio.input.transcription`, and optional
  `audio.input.noise_reduction` as mutable fields.
- Input event: `session.input_audio_buffer.append`
- Output events: `session.output_audio.delta`,
  `session.output_transcript.delta`, and optional
  `session.input_transcript.delta`.
- Lifecycle events: `session.created`, `session.updated`, `session.closed`, and
  `error`.
- Shutdown: send `session.close`, stop appending, keep receiving until
  `session.closed`, then close the WebSocket.
- Output transcript deltas are append-only; clients must not insert spaces.
- Audio events may include their actual `sample_rate`, `channels`, and `format`.
- `session.created` includes `expires_at`. The official translation guide does
  not publish one fixed maximum duration, so this application schedules rotation
  from that server-provided timestamp instead of hard-coding an assumed limit.

The translation-session schema has no documented prompt, instructions, keyword,
glossary, text-input, or file-input field. This application therefore does not
pretend to send church terminology or sermon notes to live translation. Any
disconnected interval is not recoverable as a continuous server session;
reconnect creates a new session and only a small, bounded recent-audio buffer may
be replayed.

The model catalog marks fine-tuning as unsupported for
`gpt-realtime-translate`. General Realtime sessions can accept instructions, but
they use a different assistant/response lifecycle rather than the dedicated
continuous translation architecture. Moving to that path would be a deliberate
pipeline change, not a configuration switch.

Official references:

- https://developers.openai.com/api/docs/guides/realtime-translation
- https://developers.openai.com/api/reference/resources/realtime/translation-client-events
- https://developers.openai.com/api/reference/resources/realtime/translation-server-events
- https://developers.openai.com/api/docs/models/gpt-realtime-translate

## Post-session file transcription

- Model: `gpt-transcribe`
- Endpoint: `POST /v1/audio/transcriptions`
- Limit: 25 MB per uploaded file; larger recordings must be compressed or
  automatically chunked without cutting phrases where practical.
- Context: `prompt`, `keywords`, and `languages` are documented for
  `gpt-transcribe`. This application uses native OpenAI Python SDK 3.6 parameters
  for Christian terminology, English-language hints, persistent background, and
  per-session planned-sermon documents.
- Guidance is bounded and says to use notes only for expected topics, spellings,
  names, and Scripture references. It explicitly forbids inserting planned text
  that was not audible.
- The model catalog marks fine-tuning as unsupported for `gpt-transcribe`.
- The recommended model returns the original-language transcript. Timestamped
  formats are specialized-model features, so the bilingual artifact uses an
  honest whole-session chronological block rather than fabricated phrase-level
  alignment.

Official references:

- https://developers.openai.com/api/docs/guides/speech-to-text
- https://developers.openai.com/api/docs/models/gpt-transcribe
- https://developers.openai.com/api/docs/models/gpt-live-transcribe

`gpt-live-transcribe` also documents unstructured context, keyword hints, and
multiple-language hints. A future context-aware live pipeline could transcribe
first, translate text, and synthesize Russian audio, but that is not the current
low-latency dedicated translation path and would require separate latency,
quality, and failure-mode evaluation.

## Python SDK and dependency verification

- OpenAI Python SDK: `3.6.0` (released 2026-08-28, Python 3.10+)
- The file-transcription call uses SDK-native `prompt`, `keywords`, and
  `languages` arguments rather than an untyped `extra_body` escape hatch.
- The complete hardware-free suite passes with the current supported runtime
  dependency ranges recorded in `requirements.txt` and the exact direct and
  transitive versions pinned in `constraints.txt`.

Release reference:

- https://pypi.org/project/openai/
