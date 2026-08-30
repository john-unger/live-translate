# Manual translation-quality evaluation

1. Record the evaluation script at normal speed, then repeat it with faster
   speech, long pauses, and realistic room noise.
2. Run it through WAV integration mode and keep the generated session directory.
3. Ask a fluent Russian reviewer familiar with Christian terminology to compare
   the source recording, `russian-transcript.txt`, and `russian-live.wav`.
4. Record errors involving names, Bible references, numbers, quotations,
   theology, omissions, latency, and unnatural phrasing.
5. Repeat after model or audio-routing changes and compare against the previous
   reviewed run.

Automated tests verify application behavior, not translation or theological
correctness.

