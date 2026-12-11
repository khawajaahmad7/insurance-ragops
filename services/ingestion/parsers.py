"""Document parsing for PDF and plain-text policy files."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from common.chunking import clean_text
from common.ids import doc_title, sha256_file


class UnsupportedDocument(Exception):
    pass


class EmptyDocument(Exception):
    pass


@dataclass
class ParsedDocument:
    path: str
    source: str
    title: str
    pages: list[tuple[int, str]] = field(default_factory=list)
    sha256: str = ""
    content_type: str = "text"


def parse_file(path: str, extensions: set[str]) -> ParsedDocument:
    file_path = Path(path)
    if not file_path.exists() or not file_path.is_file():
        raise FileNotFoundError(f"file not found: {path}")
    suffix = file_path.suffix.lower()
    if suffix not in extensions:
        raise UnsupportedDocument(f"unsupported extension: {suffix or '<none>'}")
    if file_path.stat().st_size == 0:
        raise EmptyDocument("file is empty")

    digest = sha256_file(file_path)
    source = str(file_path).replace("\\", "/")

    if suffix == ".pdf":
        pages, title = _parse_pdf(file_path)
        content_type = "pdf"
    else:
        text = file_path.read_text(encoding="utf-8", errors="replace")
        pages = [(1, text)]
        title = doc_title(file_path)
        content_type = "text"

    cleaned_pages = []
    for page, text in pages:
        cleaned = clean_text(text)
        if cleaned:
            cleaned_pages.append((page, cleaned))
    pages = cleaned_pages
    if not pages:
        raise EmptyDocument("no extractable text")
    total_chars = sum(len(t) for _, t in pages)
    if total_chars < 20:
        raise EmptyDocument("document too short after cleaning")
    return ParsedDocument(
        path=str(file_path),
        source=source,
        title=title or doc_title(file_path),
        pages=pages,
        sha256=digest,
        content_type=content_type,
    )


def _parse_pdf(file_path: Path) -> tuple[list[tuple[int, str]], str]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover
        raise UnsupportedDocument("pypdf is not installed") from exc

    reader = PdfReader(str(file_path))
    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")
        except Exception as exc:
            raise UnsupportedDocument("encrypted PDF") from exc

    pages: list[tuple[int, str]] = []
    for number, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - skip a single corrupt page
            text = ""
        if text.strip():
            pages.append((number, text))

    title = ""
    metadata = getattr(reader, "metadata", None)
    if metadata is not None:
        try:
            title = (metadata.title or "").strip()
        except Exception:  # noqa: BLE001
            title = ""
    return pages, title
