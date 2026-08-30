# OpenAI API verification (2026-08-30)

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
or glossary field. This application therefore does not pretend to send church
terminology to live translation. Any disconnected interval is not recoverable as
a continuous server session; reconnect creates a new session and only a small,
bounded recent-audio buffer may be replayed.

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
  `gpt-transcribe`. This application uses those fields for Christian terminology
  and English-language hints.
- The recommended model returns the original-language transcript. Timestamped
  formats are specialized-model features, so the bilingual artifact uses an
  honest whole-session chronological block rather than fabricated phrase-level
  alignment.

Official references:

- https://developers.openai.com/api/docs/guides/speech-to-text
- https://developers.openai.com/api/docs/models/gpt-transcribe

