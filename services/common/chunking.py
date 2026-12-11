"""Token-aware cleaning and chunking used identically for indexing + querying.

`tiktoken` is used when available; a deterministic regex tokeniser is used as a
fallback so the module (and its tests) work offline.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_TOKEN_RE = re.compile(r"\S+\s*")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_MULTISPACE_RE = re.compile(r"[ \t]+")
_MULTINEWLINE_RE = re.compile(r"\n{3,}")
_PAGE_NUMBER_RE = re.compile(r"(?im)^\s*(page\s+\d+(\s+of\s+\d+)?|\d{1,4})\s*$")
_HEADING_RE = re.compile(
    r"^(\d+(\.\d+)*[\.\)]?\s+\S|"
    r"(section|article|clause|part|schedule|appendix|annex|exclusion|exclusions|"
    r"coverage|coverages|definition|definitions|general\s+conditions?)\b)",
    re.IGNORECASE,
)
_MD_HEADING_RE = re.compile(r"^#{1,6}\s*")

_ENCODER: object | None = None
_ENCODER_TRIED = False


def _get_encoder():
    global _ENCODER, _ENCODER_TRIED
    if not _ENCODER_TRIED:
        _ENCODER_TRIED = True
        try:  # pragma: no cover - depends on the environment
            import tiktoken

            _ENCODER = tiktoken.get_encoding("cl100k_base")
        except Exception:  # noqa: BLE001 - fall back to regex tokeniser
            _ENCODER = None
    return _ENCODER


def count_tokens(text: str) -> int:
    if not text:
        return 0
    encoder = _get_encoder()
    if encoder is not None:
        return len(encoder.encode(text, disallowed_special=()))
    return len(_TOKEN_RE.findall(text))


def clean_text(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_RE.sub(" ", text)
    text = _MULTISPACE_RE.sub(" ", text)
    text = _PAGE_NUMBER_RE.sub("", text)
    text = _MULTINEWLINE_RE.sub("\n\n", text)
    return text.strip()


def is_heading(line: str) -> bool:
    stripped = line.strip().lstrip("#").strip()
    if not (2 <= len(stripped) <= 90):
        return False
    if stripped.endswith((".", ",", ";")):
        return False
    if _HEADING_RE.match(stripped):
        return True
    if any(ch.isalpha() for ch in stripped) and stripped.isupper():
        return True
    words = stripped.split()
    return len(words) <= 10 and stripped.istitle() and not stripped.endswith(":")


@dataclass
class ChunkPiece:
    text: str
    page: int
    section: str
    index: int


def _chunk_with_offsets(text: str, chunk_size: int, overlap: int) -> list[tuple[str, int]]:
    """Return (chunk_text, approximate_char_offset) pairs."""
    chunk_size = max(32, int(chunk_size))
    overlap = max(0, int(overlap))
    if overlap >= chunk_size:
        overlap = chunk_size // 4
    step = max(1, chunk_size - overlap)

    encoder = _get_encoder()
    pieces: list[tuple[str, int]] = []

    if encoder is not None:
        ids = encoder.encode(text, disallowed_special=())
        total = len(ids)
        if total == 0:
            return []
        for start in range(0, total, step):
            end = min(start + chunk_size, total)
            piece = encoder.decode(ids[start:end]).strip()
            if piece:
                approx = int(start / total * len(text))
                pieces.append((piece, approx))
            if end >= total:
                break
        return pieces

    spans = [(m.group(0), m.start()) for m in _TOKEN_RE.finditer(text)]
    total = len(spans)
    for start in range(0, total, step):
        end = min(start + chunk_size, total)
        piece = "".join(tok for tok, _ in spans[start:end]).strip()
        if piece:
            pieces.append((piece, spans[start][1]))
        if end >= total:
            break
    return pieces


def chunk_text(text: str, chunk_size: int = 512, overlap: int = 64) -> list[str]:
    cleaned = clean_text(text)
    return [piece for piece, _ in _chunk_with_offsets(cleaned, chunk_size, overlap)]


def _split_sections(text: str, initial: str) -> tuple[list[tuple[str, str]], str]:
    """Split a page into (section_title, text) segments at heading lines."""
    segments: list[tuple[str, str]] = []
    current = initial
    buffer: list[str] = []

    for line in text.splitlines(keepends=True):
        if is_heading(line):
            chunk = "".join(buffer)
            if chunk.strip():
                segments.append((current, chunk))
            current = _MD_HEADING_RE.sub("", line.strip())[:90]
            buffer = [line]
        else:
            buffer.append(line)

    chunk = "".join(buffer)
    if chunk.strip():
        segments.append((current, chunk))
    if not segments:
        segments.append((initial, text))
    return segments, current


def chunk_pages(
    pages: list[tuple[int, str]],
    chunk_size: int = 512,
    overlap: int = 64,
) -> list[ChunkPiece]:
    """Chunk a document into sections, then token windows inside each section.

    Chunks never span sections, so every citation points at exactly the section
    its text came from. Section headings are tracked across pages.
    """
    chunks: list[ChunkPiece] = []
    index = 0
    running_section = "General"
    for page_no, raw in pages:
        text = clean_text(raw)
        if not text:
            continue
        segments, running_section = _split_sections(text, running_section)
        for section, segment in segments:
            if not segment.strip():
                continue
            for piece, _ in _chunk_with_offsets(segment, chunk_size, overlap):
                chunks.append(ChunkPiece(text=piece, page=page_no, section=section, index=index))
                index += 1
    return chunks
