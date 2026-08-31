# Translation guidance documents

Keep reusable church/classroom background in this directory. Copy
`church-background.example.txt` to `church-background.txt`, customize it, and
add that local path under `guidance.background_files` in `config.yaml`.

Actual background files are ignored by Git because they may contain private or
church-specific material. The example and this README remain shareable.

For one sermon, either select one or more UTF-8 documents one path at a time
when pressing **S** or
pass `--context-file path/to/sermon-notes.txt` (repeat the flag for multiple
files). Supported extensions are `.txt`, `.text`, `.md`, `.markdown`, and
`.rst`.

The app snapshots selected files into that sermon's `supporting-documents/`
directory. Their text guides post-session English transcription. OpenAI's
dedicated live translation endpoint does not currently accept prompts or files,
so these documents do not steer live Russian audio or text.
