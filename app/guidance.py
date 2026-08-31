from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Sequence


SUPPORTED_TEXT_EXTENSIONS = frozenset({".txt", ".text", ".md", ".markdown", ".rst"})
MAX_GUIDANCE_FILES = 20


@dataclass(frozen=True, slots=True)
class GuidanceDocument:
    source: Path
    source_kind: Literal["background", "session"]
    filename: str
    text: str
    byte_count: int
    sha256: str


def load_guidance_documents(
    *,
    background_files: Sequence[Path] = (),
    session_files: Sequence[Path] = (),
    max_file_bytes: int = 1_000_000,
) -> list[GuidanceDocument]:
    """Validate and snapshot UTF-8 guidance before a service starts."""
    candidates: list[tuple[Path, Literal["background", "session"]]] = []
    candidates.extend((path, "background") for path in background_files)
    candidates.extend((path, "session") for path in session_files)
    if len(candidates) > MAX_GUIDANCE_FILES:
        raise ValueError(f"At most {MAX_GUIDANCE_FILES} guidance documents may be selected")

    documents: list[GuidanceDocument] = []
    seen: set[Path] = set()
    for value, source_kind in candidates:
        path = Path(value).expanduser().resolve()
        if path in seen:
            continue
        seen.add(path)
        if not path.is_file():
            raise FileNotFoundError(f"Guidance document does not exist: {path}")
        if path.suffix.lower() not in SUPPORTED_TEXT_EXTENSIONS:
            supported = ", ".join(sorted(SUPPORTED_TEXT_EXTENSIONS))
            raise ValueError(f"Unsupported guidance document {path.name}; use {supported}")
        payload = path.read_bytes()
        if len(payload) > max_file_bytes:
            raise ValueError(
                f"Guidance document {path.name} is larger than "
                f"{max_file_bytes / (1024 * 1024):.1f} MB"
            )
        try:
            text = payload.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError(f"Guidance document must be UTF-8 text: {path}") from exc
        if "\x00" in text:
            raise ValueError(f"Guidance document contains binary data: {path}")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        normalized = text.encode("utf-8")
        documents.append(
            GuidanceDocument(
                source=path,
                source_kind=source_kind,
                filename=path.name,
                text=text,
                byte_count=len(normalized),
                sha256=hashlib.sha256(normalized).hexdigest(),
            )
        )
    return documents


def archive_guidance_documents(
    documents: Sequence[GuidanceDocument], destination: Path
) -> list[dict[str, object]]:
    """Write the in-memory snapshots into a durable session directory."""
    if not documents:
        return []
    destination.mkdir(parents=False, exist_ok=False)
    used_names: set[str] = set()
    records: list[dict[str, object]] = []
    for document in documents:
        safe_name = re.sub(r"[^\w._ -]+", "-", document.filename).strip(" .-")
        safe_name = safe_name or f"guidance{document.source.suffix.lower()}"
        stem = Path(safe_name).stem
        suffix = Path(safe_name).suffix
        archived_name = safe_name
        counter = 2
        while archived_name.casefold() in used_names:
            archived_name = f"{stem}-{counter}{suffix}"
            counter += 1
        used_names.add(archived_name.casefold())
        archived_path = destination / archived_name
        archived_path.write_text(document.text, encoding="utf-8", newline="\n")
        records.append(
            {
                "filename": archived_name,
                "source_kind": document.source_kind,
                "bytes": archived_path.stat().st_size,
                "characters": len(document.text),
                "sha256": document.sha256,
            }
        )
    return records


def build_transcription_prompt(
    base_prompt: str,
    documents: Sequence[GuidanceDocument],
    *,
    max_characters: int,
) -> tuple[str, bool]:
    """Combine planning notes with a guard against inventing unspoken material."""
    if not documents:
        return base_prompt.strip(), False

    remaining = max_characters
    sections: list[str] = []
    truncated = False
    for document in documents:
        if remaining <= 0:
            truncated = True
            break
        content = document.text.strip()
        if not content:
            continue
        selected = content[:remaining]
        if len(selected) < len(content):
            truncated = True
        sections.append(f"--- {document.filename} ({document.source_kind}) ---\n{selected}")
        remaining -= len(selected)

    if not sections:
        return base_prompt.strip(), truncated
    guidance = (
        "The following documents are background and planned-sermon notes. Use them only "
        "to recognize likely names, terminology, Scripture references, and subject matter. "
        "The speaker may depart from the plan. Transcribe only audible speech; never insert "
        "document text that was not spoken.\n\n"
        + "\n\n".join(sections)
    )
    parts = [value for value in (base_prompt.strip(), guidance) if value]
    return "\n\n".join(parts), truncated
