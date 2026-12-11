"""Pydantic contracts shared across the pipeline (REST payloads)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


# --------------------------- Embedding ------------------------------------
class EmbedRequest(_Model):
    texts: list[str]
    is_query: bool = False


class EmbedResponse(_Model):
    vectors: list[list[float]]
    dim: int
    model: str
    cached: list[bool] = Field(default_factory=list)


# --------------------------- Retrieval ------------------------------------
class Chunk(_Model):
    id: str
    text: str
    score: float = 0.0
    doc_id: str = ""
    title: str = ""
    page: int | None = None
    section: str = ""
    source: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class RetrieveRequest(_Model):
    query: str = Field(min_length=1)
    top_k: int | None = None
    filters: dict[str, Any] | None = None
    rerank: bool | None = None


class RetrieveResponse(_Model):
    query: str
    chunks: list[Chunk] = Field(default_factory=list)
    candidates: int = 0
    model: str = ""
    timings: dict[str, float] = Field(default_factory=dict)
    cached: bool = False


# --------------------------- Generation -----------------------------------
class Citation(_Model):
    index: int
    doc_id: str = ""
    title: str = ""
    page: int | None = None
    section: str = ""
    source: str = ""
    score: float = 0.0


class Usage(_Model):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0


class GenerateRequest(_Model):
    query: str = Field(min_length=1)
    contexts: list[Chunk] = Field(default_factory=list)
    model: str | None = None
    use_cache: bool = True


class GenerateResponse(_Model):
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    abstained: bool = False
    abstain_reason: str | None = None
    usage: Usage = Field(default_factory=Usage)
    provider: str = ""
    model: str = ""
    timings: dict[str, float] = Field(default_factory=dict)
    cached: bool = False


# --------------------------- Gateway --------------------------------------
class QueryRequest(_Model):
    question: str = Field(min_length=1, max_length=4000)
    top_k: int | None = Field(default=None, ge=1, le=50)
    filters: dict[str, Any] | None = None
    rerank: bool | None = None
    use_cache: bool = True


class QueryResponse(_Model):
    request_id: str
    question: str
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    contexts: list[Chunk] = Field(default_factory=list)
    abstained: bool = False
    abstain_reason: str | None = None
    retrieved: int = 0
    usage: Usage = Field(default_factory=Usage)
    provider: str = ""
    model: str = ""
    cached: bool = False
    timings: dict[str, float] = Field(default_factory=dict)


# --------------------------- Ingestion ------------------------------------
class IngestFolderRequest(_Model):
    path: str = "/data"
    force: bool = False
    recursive: bool = True


class DocumentResult(_Model):
    path: str
    doc_id: str = ""
    status: str  # indexed | skipped | failed
    chunks: int = 0
    reason: str = ""
    error: str = ""


class JobStatus(_Model):
    job_id: str
    status: str  # queued | running | completed | completed_with_errors | failed
    total: int = 0
    processed: int = 0
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    documents: list[DocumentResult] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    created_at: float = 0.0
    updated_at: float = 0.0


class JobSubmitResponse(_Model):
    job_id: str
    status: str
    files: int = 0
