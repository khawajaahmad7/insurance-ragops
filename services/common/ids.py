"""Stable identifiers used for de-duplication and incremental indexing."""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from pathlib import Path

# Fixed namespace so that IDs are reproducible across restarts and replicas.
RAGOPS_NAMESPACE = uuid.UUID("6f0a1c2e-7b3d-5a4f-9c8e-1d2b3a4c5d6e")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: str | os.PathLike[str], block_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(block_size), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_source(source: str) -> str:
    """Normalise a path so the same document always maps to the same ID."""
    normalised = source.replace("\\", "/").strip().lower()
    normalised = re.sub(r"/+", "/", normalised)
    return normalised.lstrip("./")


def doc_id_for(source: str) -> str:
    return str(uuid.uuid5(RAGOPS_NAMESPACE, f"doc:{normalize_source(source)}"))


def chunk_point_id(doc_id: str, index: int, text: str) -> str:
    return str(uuid.uuid5(RAGOPS_NAMESPACE, f"{doc_id}:{index}:{sha256_text(text)}"))


def job_id() -> str:
    return uuid.uuid4().hex


def request_id() -> str:
    return uuid.uuid4().hex


def doc_title(path: str | os.PathLike[str]) -> str:
    return Path(path).stem.replace("_", " ").replace("-", " ").strip() or "Untitled"
