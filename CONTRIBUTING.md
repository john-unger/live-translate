# Contributing

Thanks for helping improve Church Translator. Changes should preserve the
operator-first goal: the English archive must remain reliable even when network
translation or Russian playback fails.

## Development setup

Use Python 3.11, 3.12, or 3.13 and keep the environment inside the repository:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

On Windows PowerShell, activate the environment with:

```powershell
.\.venv\Scripts\Activate.ps1
```

The automated suite uses fake audio and OpenAI services. It does not need an API
key, microphone, speaker, or network connection. Test artifacts remain in the
ignored `.runtime-tests/` directory.

## Making a change

- Keep capture, playback, reconnect, and upload queues bounded.
- Preserve incremental recording and graceful finalization behavior.
- Do not add real API keys, `.env`, `config.yaml`, sermon recordings,
  transcripts, session directories, or identifiable congregation data.
- Keep the canonical artifact names and structured session metadata stable, or
  document an intentional migration.
- Verify OpenAI model names, endpoints, event shapes, and limits against official
  OpenAI documentation before changing the integration. Record material API
  decisions in `docs/openai-api-notes.md`.
- Add hardware-free tests for behavioral changes. Never describe those tests as
  proof of live translation quality.

Run these checks before opening a pull request:

```bash
python -m compileall -q app scripts tests main.py
python -m pytest -q
git diff --check
```

## Audio and live API changes

Changes involving devices, PortAudio, terminal launching, WebSockets, latency,
or session rotation need a short manual-test note. Include the operating system,
Python version, audio interface, routing, and whether a real OpenAI project was
used. Never upload captured church audio just to reproduce an issue; prefer a
synthetic or explicitly redistributable WAV file.

## Pull requests

Keep commits focused and use imperative summaries such as `fix: drain translated
audio before shutdown`. Explain operator-visible failure modes and recovery in
the pull request. CI runs the hardware-free suite across supported Python
versions and the primary macOS and Windows targets.

