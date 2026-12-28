"""Local attachment sandboxing and text/vision extraction for composer uploads.

Uses Android/Desktop Storage Access Framework (`ft.FilePicker`) paths without requesting
broad `READ_MEDIA_IMAGES` or `READ_EXTERNAL_STORAGE` permissions (Play Store compliant).
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import mimetypes
from pathlib import Path
import re
import shutil
import zlib

from core.db import DEFAULT_DB_PATH

MAX_IMAGE_BYTES = 8 * 1024 * 1024   # 8 MB
MAX_DOC_BYTES = 10 * 1024 * 1024    # 10 MB
MAX_EXTRACTED_CHARS = 24_000

IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})
TEXT_EXTENSIONS: frozenset[str] = frozenset(
    {".txt", ".md", ".csv", ".json", ".yaml", ".yml", ".py", ".toml", ".log", ".tex", ".html"}
)
PDF_EXTENSIONS: frozenset[str] = frozenset({".pdf"})


@dataclass(frozen=True)
class StagedAttachment:
    """Validated attachment copied into app-private storage before message submission."""

    kind: str  # 'image' | 'pdf' | 'text'
    file_name: str
    mime_type: str
    byte_size: int
    sha256: str
    local_rel_path: str
    abs_path: Path
    extracted_text: str = ""

    def to_base64_data(self) -> str:
        """Return base64-encoded bytes for multimodal vision API payloads."""
        return base64.b64encode(self.abs_path.read_bytes()).decode("ascii")


def resolve_attachments_dir(db_path: str | Path = DEFAULT_DB_PATH) -> Path:
    """Return app-private attachments directory adjacent to `dialectic_os.db`."""
    base = Path.cwd() if str(db_path) == ":memory:" else Path(db_path).resolve().parent
    target = base / "dialectic_attachments"
    target.mkdir(parents=True, exist_ok=True)
    return target


def _extract_pdf_text_stdlib(raw_bytes: bytes) -> str:
    """Lightweight pure-Python PDF text extractor (uses pypdf if installed, else FlateDecode text scan)."""
    try:
        import io
        import pypdf  # type: ignore[import-not-found]

        reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
        chunks = [page.extract_text() or "" for page in reader.pages[:25]]
        joined = "\n".join(chunks).strip()
        if joined:
            return joined[:MAX_EXTRACTED_CHARS]
    except Exception:  # noqa: BLE001
        pass

    # Pure-stdlib fallback extracting literal strings from uncompressed and Flate-compressed PDF streams.
    buffers: list[bytes] = [raw_bytes]
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw_bytes, flags=re.DOTALL):
        stream_data = match.group(1)
        try:
            buffers.append(zlib.decompress(stream_data))
        except zlib.error:
            continue

    extracted_parts: list[str] = []
    for buf in buffers:
        for lit in re.finditer(rb"\(([^()\\]{2,200})\)", buf):
            piece = lit.group(1).decode("latin-1", errors="ignore")
            if any(ch.isalpha() for ch in piece):
                extracted_parts.append(piece)
    text = re.sub(r"\s+", " ", " ".join(extracted_parts)).strip()
    return text[:MAX_EXTRACTED_CHARS]


def stage_attachment(
    source_path: str | Path,
    *,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> StagedAttachment:
    """Validate, hash, copy into app-private storage, and extract text where applicable."""
    src = Path(source_path)
    if not src.exists() or not src.is_file():
        raise FileNotFoundError(f"Attachment file not found: {src}")

    ext = src.suffix.lower()
    size = src.stat().st_size
    if size == 0:
        raise ValueError(f"Attachment {src.name!r} is empty.")

    if ext in IMAGE_EXTENSIONS:
        kind = "image"
        if size > MAX_IMAGE_BYTES:
            raise ValueError(f"Image {src.name!r} exceeds 8 MB limit.")
    elif ext in PDF_EXTENSIONS:
        kind = "pdf"
        if size > MAX_DOC_BYTES:
            raise ValueError(f"PDF {src.name!r} exceeds 10 MB limit.")
    elif ext in TEXT_EXTENSIONS:
        kind = "text"
        if size > MAX_DOC_BYTES:
            raise ValueError(f"Document {src.name!r} exceeds 10 MB limit.")
    else:
        raise ValueError(
            f"Unsupported file type {ext or '(none)'!r}. Supported: PNG/JPG/WEBP images, PDF, TXT/MD/JSON/CSV/PY."
        )

    raw_bytes = src.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    guessed_mime, _ = mimetypes.guess_type(src.name)
    mime = guessed_mime or (
        "image/png" if kind == "image" else ("application/pdf" if kind == "pdf" else "text/plain")
    )

    att_dir = resolve_attachments_dir(db_path=db_path)
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", src.name)[:80]
    dest_name = f"{digest[:12]}_{safe_name}"
    dest_path = att_dir / dest_name
    if not dest_path.exists():
        shutil.copy2(src, dest_path)

    extracted = ""
    if kind == "text":
        extracted = raw_bytes.decode("utf-8", errors="replace")[:MAX_EXTRACTED_CHARS]
    elif kind == "pdf":
        extracted = _extract_pdf_text_stdlib(raw_bytes)

    return StagedAttachment(
        kind=kind,
        file_name=src.name,
        mime_type=mime,
        byte_size=size,
        sha256=digest,
        local_rel_path=f"dialectic_attachments/{dest_name}",
        abs_path=dest_path,
        extracted_text=extracted,
    )
