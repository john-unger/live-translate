# Church Translator

[![Tests](https://github.com/john-unger/live-translate/actions/workflows/tests.yml/badge.svg)](https://github.com/john-unger/live-translate/actions/workflows/tests.yml)

A production-oriented terminal application that records a church sermon in
English, streams it to OpenAI's dedicated Realtime Translation API, plays and
archives the Russian translated speech, writes the Russian transcript live, and
transcribes the completed English recording after the service.

The primary command is:

```bash
python main.py
```

The application is designed for macOS and Windows. The core is portable to
Linux, but Linux audio/terminal combinations are not a required support target.

## What it does

The default pipeline is:

```text
Church mixer or microphone
  -> durable English PCM WAV recording
  -> 24 kHz PCM16 mono Realtime translation stream
  -> Russian PCM playback + optional Russian WAV archive
  -> the one canonical live/final russian-transcript.txt

STOP
  -> graceful translation flush and playback drain
  -> chunked gpt-transcribe English transcription
  -> english-transcript.txt
  -> conservative whole-session bilingual-transcript.txt
```

Local English recording begins before the application reports `LIVE` and
continues independently of OpenAI, Russian playback, and the transcript viewer.
All in-memory audio queues are bounded. A network failure drops stale translation
audio in favor of returning listeners to approximately the live point while the
English archive continues uninterrupted.

## Current OpenAI API behavior

The OpenAI integration was verified against the official documentation on
2026-08-31. The implementation uses:

- `gpt-realtime-translate`
- `wss://api.openai.com/v1/realtime/translations?model=gpt-realtime-translate`
- `session.update` with `audio.output.language`, optional source transcription,
  and optional input noise reduction
- base64-encoded 24 kHz PCM16 mono little-endian input in 200 ms engine frames
- `session.input_audio_buffer.append`
- `session.output_audio.delta`
- `session.output_transcript.delta`
- optional `session.input_transcript.delta`
- `session.created`, `session.updated`, `error`, and `session.closed`
- graceful shutdown through `session.close`, continuing to receive until
  `session.closed`
- `gpt-transcribe` through `POST /v1/audio/transcriptions` after STOP

Translation sessions are not general Realtime assistant conversations. They do
not use `response.create`. The current translation-session configuration does not
document prompts, instructions, keywords, a glossary, or file inputs.
Accordingly, this app does not send a fake terminology prompt to live
translation. The terminology file and selected guidance documents are used only
with the documented `prompt`, `keywords`, and `languages` fields of post-session
`gpt-transcribe`.

Neither `gpt-realtime-translate` nor `gpt-transcribe` supports fine-tuning. For
the current dedicated live translator, planned sermon notes cannot be preloaded
to steer Russian output. A different future architecture could use a prompted
general Realtime model, or context-aware live transcription followed by text
translation and speech generation, but that would add latency and different
turn/voice behavior. This project keeps the purpose-built continuous translator
as its live production path.

`session.created` supplies an `expires_at` timestamp. The official translation
guide does not publish a single fixed maximum session duration, so the app
rotates shortly before that server-supplied expiry rather than hard-coding an
assumed limit. Rotation creates a new independent translation session; OpenAI
does not document cross-session translation continuity. A short bounded audio
tail reduces the gap, but wording/voice continuity across a reconnect or
rotation is not guaranteed.

The Transcriptions API accepts files up to 25 MB. Larger English WAV files are
automatically divided below that limit, preferentially near a quiet 100 ms
window, sent chronologically, and recombined. Work chunks live inside the sermon
session as `.transcription-chunks` so a crash never depends on an operating-system
temporary folder.

Official references:

- [Realtime translation guide](https://developers.openai.com/api/docs/guides/realtime-translation)
- [Translation client events](https://developers.openai.com/api/reference/resources/realtime/translation-client-events)
- [Translation server events](https://developers.openai.com/api/reference/resources/realtime/translation-server-events)
- [GPT-Realtime-Translate](https://developers.openai.com/api/docs/models/gpt-realtime-translate)
- [File transcription guide](https://developers.openai.com/api/docs/guides/speech-to-text)
- [GPT-Transcribe](https://developers.openai.com/api/docs/models/gpt-transcribe)

The detailed verification record is in
[`docs/openai-api-notes.md`](docs/openai-api-notes.md).

## Requirements

- Python 3.11, 3.12, or 3.13
- A stable internet connection
- An OpenAI API project/key with access to `gpt-realtime-translate` and
  `gpt-transcribe` (the model catalog currently shows no Free-tier Realtime
  Translation access)
- A separate audio input and Russian listening output for a live service
- PortAudio through the `sounddevice` package

The dependency ranges in `requirements.txt` were tested on 2026-08-31 against
the current stable releases, including OpenAI Python SDK `3.6.0`, Rich `15.0.0`,
soxr `1.1.0`, and websockets `17.1`. `constraints.txt` pins the exact verified
direct and transitive environment used by normal installs and CI. Upper bounds
also document the supported major-version envelope.

Do not use the macOS system Python 3.9. Create the virtual environment with a
supported Python explicitly.

## General setup

Copy the example configuration and create a virtual environment:

```bash
cp config.example.yaml config.yaml
python3.11 -m venv .venv
```

Activate it and install runtime dependencies:

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

For development and tests:

```bash
python -m pip install -r requirements-dev.txt
```

Set the API key in the environment or in a local `.env` copied from
`.env.example`:

```bash
export OPENAI_API_KEY="your_api_key_here"
```

`.env`, `config.yaml`, archived sessions, `.venv`, and runtime-test artifacts are
ignored by Git. The application never logs or writes the API key.

## macOS installation

1. Install Python 3.11–3.13 from [python.org](https://www.python.org/downloads/)
   or Homebrew:

   ```bash
   brew install python@3.11
   ```

2. Create and activate the environment:

   ```bash
   /opt/homebrew/bin/python3.11 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   ```

3. The `sounddevice` macOS wheel normally provides what is needed. If PortAudio
   cannot be loaded, install it and reinstall dependencies:

   ```bash
   brew install portaudio
   python -m pip install --force-reinstall sounddevice
   ```

4. In **System Settings → Privacy & Security → Microphone**, allow Terminal (or
   the terminal application used to run Python) microphone access.
5. Copy `config.example.yaml` to `config.yaml`, set `OPENAI_API_KEY`, list audio
   devices, and start:

   ```bash
   python main.py --list-devices
   python main.py
   ```

The live viewer is opened with Terminal.app. If macOS blocks automation of
Terminal, the main dashboard prints the exact manual `python -m
app.transcript_viewer ...` command. Viewer failure never affects translation.

## Windows installation

1. Install 64-bit Python 3.11–3.13 from
   [python.org](https://www.python.org/downloads/windows/) and enable **Add Python
   to PATH**, or use the `py` launcher.
2. In PowerShell:

   ```powershell
   py -3.11 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   python -m pip install -r requirements.txt
   Copy-Item config.example.yaml config.yaml
   $env:OPENAI_API_KEY="your_api_key_here"
   python main.py --list-devices
   python main.py
   ```

   If PowerShell blocks activation for the current process:

   ```powershell
   Set-ExecutionPolicy -Scope Process Bypass
   .\.venv\Scripts\Activate.ps1
   ```

3. In **Settings → Privacy & security → Microphone**, allow desktop applications
   microphone access.

The `sounddevice` Windows wheel includes the normal PortAudio runtime. The viewer
prefers Windows Terminal when `wt.exe` is available, then falls back to a new
console window. The dashboard prints a manual command if launch fails.

## Configuration

Normal settings belong in `config.yaml`, not `main.py`. Environment variables
override selected values:

- `OPENAI_API_KEY` — required secret
- `OPENAI_REALTIME_MODEL` — optional model override
- `OPENAI_TRANSCRIPTION_MODEL` — optional model override
- `CHURCH_TRANSLATOR_SESSIONS_DIR` — optional archive location override

Important settings:

```yaml
translation:
  source_language: en
  target_language: ru

languages:
  source:
    live_transcript: false
    post_transcript: true
  translation:
    live_audio: true
    live_transcript: true
    save_audio: true

audio:
  input_device: null       # index, exact name, partial name, or default
  input_channel: null      # 1-based; null means channel 1/downmix in WAV mode
  output_device: null
  capture_sample_rate: 48000
  output_volume: 1.0
  noise_reduction: null    # null, near_field, or far_field

playback:
  jitter_buffer_ms: 250
  max_buffer_ms: 3000

guidance:
  background_files: []   # e.g. ./guidance/church-background.txt
  max_characters: 20000
  max_file_bytes: 1000000
```

The dashboard's **Audio** menu lists indexes, names, channel counts, and defaults,
then saves selections to `config.yaml`. Its **Config** menu reloads configuration
or edits common settings. The source/translation capability switches control
local persistence/playback and the currently documented optional source
transcription. The dedicated translation endpoint always produces its documented
translated audio and transcript events; disabled local modes are discarded
rather than represented as unsupported API settings.

## Running

Normal dashboard:

```bash
python main.py
```

Alternate configuration:

```bash
python main.py --config path/to/config.yaml
```

Prerecorded 16-bit PCM WAV integration mode:

```bash
python main.py --input-file sample_audio/sermon.wav
```

Add sermon-specific supporting documents by repeating `--context-file`:

```bash
python main.py \
  --context-file guidance/romans-8-sermon.txt \
  --context-file guidance/current-series-background.md
```

WAV mode uses the same session, resampling, WebSocket, transcript, playback,
recording, shutdown, and transcription pipeline as a microphone session. Stereo
files are downmixed unless a 1-based `audio.input_channel` is selected. The file
is paced in real time and the session finalizes automatically at EOF.

Useful diagnostics:

```bash
python main.py --list-devices
python main.py --test-openai
python -m app.transcript_viewer sessions/.../russian-transcript.txt
python -m scripts.repair_wav sessions/.../english-original.wav
```

Dashboard controls:

- **S** — name and start a sermon session, optionally selecting supporting
  documents
- **E** — gracefully end and post-transcribe it
- **A** — choose input/output devices, input channel, and volume
- **T** — input-level, clipping, output-tone, OpenAI, 10-second translation, or
  automated test
- **C** — inspect, edit, reload, and save common configuration
- **V** — reopen the canonical Russian transcript viewer
- **L** — list archived sessions
- **Q** — safely finalize an active session and quit

The session does not show `LIVE` until capture/recording, playback, and the
Realtime translation session have initialized. Failed translation shows
`RECONNECTING` and eventually `TRANSLATION UNAVAILABLE` while local English
recording continues. `FINALIZING` can remain visible for several minutes because
it includes Realtime draining and whole-sermon transcription.

## Pre-service tests

Use **T** in the dashboard:

- **Input** records no archive; it reports peak level and clipping.
- **Output** plays a short 440 Hz tone through the selected Russian device and
  applies the configured volume.
- **OpenAI** opens the dedicated translation endpoint, verifies model access,
  and gracefully closes it without starting a sermon.
- **Translation** runs the production microphone pipeline for 10 seconds. Its
  diagnostics are retained under `.runtime-tests/sessions`, not in the sermon
  archive and not in an operating-system temp directory.
- **pytest** runs the hardware-free automated suite.

## Session files

Each service receives a durable directory such as:

```text
sessions/2026-08-30_103015_sunday-service_a1b2c3/
├── session.json
├── english-original.wav
├── russian-live.wav
├── english-transcript.txt
├── russian-transcript.txt
├── bilingual-transcript.txt
├── supporting-documents/
│   └── sermon-notes.txt
├── events.jsonl
└── application.log
```

`russian-live.wav` exists when translated-audio saving is enabled. There is
exactly one plain-text transcript per language. The live viewer watches the same
`russian-transcript.txt` that becomes the final archive. Timing, reconnects,
rotation, queue warnings, and lifecycle data belong in `events.jsonl`; session
metadata belongs in `session.json`. Raw base64 audio and secrets are never logged.

## Sermon and classroom guidance

There are two levels of guidance:

- Reusable background documents under `guidance.background_files` can describe
  the church/class purpose, a book or chapter, recurring doctrine, spelling of
  names, and teaching conventions.
- Session documents are selected after pressing **S**, or supplied with one or
  more `--context-file` arguments. These can contain the planned sermon outline,
  likely Scripture references, names, or the current series background.

Session-specific documents receive the context budget before reusable
background documents, so the current sermon outline cannot be crowded out by a
long general background file.

Supported files are UTF-8 `.txt`, `.text`, `.md`, `.markdown`, and `.rst`, up to
the configured per-file limit. Up to 20 files are accepted. Every selected file
is validated before recording starts and snapshotted under that session's
`supporting-documents/` directory, so finalization never depends on an external
or operating-system temporary file. `session.json` records filenames, origins,
sizes, and hashes without recording the original absolute paths.

At STOP, the configured prompt and bounded document text are sent as
`gpt-transcribe` context. The prompt explicitly treats the documents as likely
subject/spelling context and requires transcription of audible speech only,
because a speaker may not follow the notes verbatim. This improves the final
English source transcript; it does **not** guide the live Russian translation.
The app does not create persistent OpenAI Files objects; it includes the bounded
text directly in the transcription request.

Copy `guidance/church-background.example.txt` to the ignored local file
`guidance/church-background.txt`, customize it, and list it in `config.yaml`.
Church-specific background and archived sessions remain outside Git by default.

`english-original.wav` is written incrementally. WAV sizes are finalized on
normal STOP. If a crash leaves a stale header, preserve the file and run the
repair command above; it repairs standard 44-byte 16-bit PCM WAV files using the
actual data length.

The bilingual transcript deliberately uses one whole-session chronological block
because live Russian deltas have timing while recommended `gpt-transcribe` file
output does not provide reliable phrase timestamps. It does not invent
phrase-level alignment.

## Church mixer routing and feedback prevention

Recommended wiring:

```text
Pastor microphone
  -> main mixer
  -> dedicated AUX/MATRIX/USB send
  -> translation computer INPUT

Translation computer OUTPUT
  -> separate mixer channel
  -> Russian headphones, receiver, or isolated speaker feed
```

**Never include the Russian return channel in the AUX/MATRIX send feeding the
translation computer.** Doing so captures translated Russian speech again,
causing a feedback/retranslation loop. Prefer a clean, post-preamp pastor feed;
avoid room microphones when a direct mixer send is available. Use headphones or
an isolated distribution system during setup, then confirm that the Russian
channel is absent from the translation send.

## Long-sermon reliability

- English and Russian WAV data is written incrementally, never retained as a
  whole sermon in memory.
- Capture, reconnect recovery, and playback queues are bounded.
- Playback discards the oldest translated audio after `max_buffer_ms`; returning
  listeners close to live speech has priority over preserving a delayed backlog.
- WebSocket pings detect dead connections. Reconnect uses capped exponential
  backoff and records boundaries in both structured artifacts.
- Only the recent `live_recovery_buffer_ms` can survive reconnect. A large stale
  backlog is never replayed.
- The local recording does not rotate when an OpenAI session rotates.
- Server-provided `expires_at` schedules near-expiry translation rotation.
- Disk space is monitored. A warning is archived below
  `low_disk_warning_gb`; below `critical_disk_gb` the app attempts safe
  finalization instead of recording until filesystem failure.
- Ctrl+C, SIGINT, SIGTERM, **E**, and **Q** request graceful finalization.

An internet outage necessarily creates a gap in Russian audio/text. The API does
not document resuming the same translation session or retranslating a long missed
interval while staying live. Reconnect starts an independent session. The English
recording remains the recovery source and can still be transcribed afterward.

## Sunday startup checklist

1. Connect the clean pastor/mixer input.
2. Connect the isolated Russian output and verify it is excluded from the input
   AUX/MATRIX send.
3. Verify internet access and sufficient disk space.
4. Activate `.venv` and run `python main.py`.
5. Open **Audio** and verify the input device/channel and output device.
6. Run the input test; speak normally and check signal without clipping.
7. Run the output tone and set Russian listening volume.
8. Run the OpenAI test.
9. Optionally run the 10-second live translation test.
10. Press **S**, select any sermon notes, and do not begin until the dashboard
    shows `LIVE`.
11. Confirm Russian audio and the growing Russian transcript in the second
    terminal.
12. After the sermon press **E**, wait for `COMPLETE`, and inspect the archived
    files.

## Automated tests

Install development dependencies and run:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Pytest writes its working files under the ignored repository-local
`.runtime-tests/pytest` directory. Tests use fake audio capture/playback,
translation transports, and transcription services; no microphone, mixer,
speaker, or real API key is required. Coverage includes configuration and
environment overrides, device selection, session artifacts, incremental
transcripts, WAV writing/repair, resampling, bounded playback, underruns,
documented WebSocket events, reconnect, server-expiry rotation, local recording
during translation failure, finalization, supporting-document validation and
archiving, transcription context, automatic WAV chunking, bilingual output,
errors, and the one-transcript-per-language rule.

Automated tests do not establish English-to-Russian quality. Use the script and
fluent-reviewer procedure in `evaluation/` before deployment.

GitHub Actions runs this hardware-free suite on every pull request and push to
`main` across Python 3.11–3.13, macOS, and Windows. See
[`CONTRIBUTING.md`](CONTRIBUTING.md) for development expectations, live-audio
testing notes, and the pre-pull-request checklist.

## What still requires physical testing

Before use in a service, test on the exact computer, mixer/interface, output
device, network, and OpenAI project:

- device indexes/names after every OS or interface change
- whether the interface accepts configured capture and 24 kHz playback rates
- the correct 1-based mixer input channel
- macOS/Windows permissions and terminal-window launching
- clipping and signal-to-noise ratio from the actual AUX/MATRIX feed
- isolation of the Russian return from the English send
- end-to-end latency, jitter-buffer size, and comfortable listening volume
- a full 90+ minute rehearsal including API expiry rotation and final upload
- current project rate limits and model access

Translation latency varies with speech cadence, network conditions, service load,
jitter buffering, and output hardware. Biblical names, verse numbers, quotations,
fast speech, accents, and overlapping speech can still be mistranslated. Live
translation has no documented glossary control, so use the evaluation set and a
fluent Russian reviewer; never represent automated tests as proof of theological
or translation correctness.

## Architecture

- `main.py` — small CLI and signal-aware entry point
- `app/dashboard.py` — Rich operator dashboard and pre-service controls
- `app/config.py` — typed YAML configuration and environment overrides
- `app/guidance.py` — safe text-document loading, session snapshots, and bounded
  transcription context
- `app/audio/` — device discovery, physical/WAV capture, resampling, incremental
  WAV recording, bounded jitter playback
- `app/translation/` — transport interface, exact OpenAI translation WebSocket,
  and deterministic fake
- `app/transcription/` — post-session service, near-silence chunking, and fake
- `app/session.py` — lifecycle, reconnect, rotation, metrics, graceful STOP
- `app/sessions/` — canonical transcripts, metadata, events, bilingual artifact
- `app/transcript_viewer.py` — independent cross-platform file follower/launcher
- `evaluation/` — terminology and manual quality evaluation material
- `scripts/repair_wav.py` — crash-recovery utility
- `tests/` — hardware/API-independent suite
