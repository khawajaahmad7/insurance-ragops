"""Ingestion API: accepts uploads/folders and enqueues async ingestion jobs."""

from __future__ import annotations

import asyncio
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from common import qdrant_store as store
from common.cache import get_cache
from common.config import get_settings
from common.http import close_client
from common.ids import job_id as new_job_id
from common.logging import configure_logging, get_logger
from common.metrics import metrics_app
from common.middleware import ObservabilityMiddleware
from common.schemas import (
    DocumentResult,
    IngestFolderRequest,
    JobStatus,
    JobSubmitResponse,
)
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from prometheus_client import Gauge

from .pipeline import IngestionPipeline, create_job, enqueue_job, get_job, process_job

settings = get_settings()
SERVICE = "ingestion-api"
configure_logging(SERVICE, settings.log_level)
logger = get_logger(SERVICE)

READY = Gauge("ragops_ingestion_ready", "1 when Redis and Qdrant are reachable")

ALLOWED_ROOTS = [
    Path(p.strip()).resolve()
    for p in os.getenv("INGEST_ALLOWED_ROOTS", "/data").split(",")
    if p.strip()
]
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_MB", "100")) * 1024 * 1024
pipeline: IngestionPipeline | None = None
_background_tasks: set[asyncio.Task] = set()


async def _ensure_collection(attempts: int = 10) -> None:
    for attempt in range(1, attempts + 1):
        try:
            await store.ensure_collection(settings)
            return
        except Exception as exc:  # noqa: BLE001
            logger.warning("qdrant_not_ready", attempt=attempt, error=type(exc).__name__)
            await asyncio.sleep(min(2 * attempt, 10))


@asynccontextmanager
async def lifespan(app: FastAPI):
    global pipeline
    Path(settings.ingest_incoming_dir).mkdir(parents=True, exist_ok=True)
    await _ensure_collection()
    pipeline = IngestionPipeline(settings, get_cache())
    status = await get_cache().ping() and await store.ping(settings)
    READY.set(1 if status else 0)
    logger.info("service_started", incoming_dir=settings.ingest_incoming_dir, inline=settings.ingest_inline)
    yield
    READY.set(0)
    await get_cache().close()
    await store.close_client()
    await close_client()
    logger.info("service_stopped")


app = FastAPI(title="RAGOps Ingestion API", version="1.0.0", lifespan=lifespan)
app.add_middleware(ObservabilityMiddleware, service_name=SERVICE)
app.mount("/metrics", metrics_app())


@app.get("/health")
async def health():
    return {"status": "ok", "service": SERVICE}


@app.get("/ready")
async def ready():
    redis_ok = await get_cache().ping()
    qdrant_ok = await store.ping(settings)
    if not (redis_ok and qdrant_ok):
        raise HTTPException(
            status_code=503,
            detail={"redis": redis_ok, "qdrant": qdrant_ok},
        )
    return {"status": "ready", "redis": True, "qdrant": True, "inline": settings.ingest_inline}


@app.get("/config")
async def config():
    return {
        "chunk_size": settings.chunk_size,
        "chunk_overlap": settings.chunk_overlap,
        "embedding_model": settings.embedding_model,
        "collection": settings.qdrant_collection,
        "inline": settings.ingest_inline,
        "allowed_roots": [str(p) for p in ALLOWED_ROOTS],
    }


@app.get("/stats")
async def stats():
    cache = get_cache()
    try:
        vectors = await store.count(settings)
    except Exception:  # noqa: BLE001
        vectors = -1
    return {
        "collection": settings.qdrant_collection,
        "vectors": vectors,
        "queue_length": await cache.llen(settings.ingest_queue),
    }


@app.get("/queue")
async def queue():
    return {"queue_length": await get_cache().llen(settings.ingest_queue)}


async def _submit(paths: list[str], force: bool) -> JobSubmitResponse:
    if pipeline is None:
        raise HTTPException(status_code=503, detail="ingestion pipeline not ready")
    job_id = new_job_id()
    await create_job(get_cache(), paths, force, job_id)
    item = {"job_id": job_id, "paths": paths, "force": force, "enqueued_at": time.time()}
    if settings.ingest_inline:
        task = asyncio.create_task(process_job(pipeline, get_cache(), item))
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)
        status = "running"
    else:
        await enqueue_job(get_cache(), job_id, paths, force, settings.ingest_queue)
        status = "queued"
    logger.info("job_submitted", job_id=job_id, files=len(paths), force=force, status=status)
    return JobSubmitResponse(job_id=job_id, status=status, files=len(paths))


@app.post("/ingest", response_model=JobSubmitResponse)
async def ingest_uploads(
    files: list[UploadFile] = File(...),
    force: bool = Query(default=False),
):
    paths: list[str] = []
    incoming = Path(settings.ingest_incoming_dir)
    incoming.mkdir(parents=True, exist_ok=True)
    for upload in files:
        original = Path(upload.filename or "upload").name
        suffix = Path(original).suffix.lower()
        if suffix not in settings.parse_extensions:
            raise HTTPException(
                status_code=415,
                detail=f"unsupported file type: {suffix or '<none>'} (allowed: {sorted(settings.parse_extensions)})",
            )
        content = await upload.read()
        if not content:
            raise HTTPException(status_code=400, detail=f"empty file: {original}")
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=f"file too large: {original}")
        destination = incoming / original
        await asyncio.to_thread(destination.write_bytes, content)
        paths.append(str(destination))
        logger.info("file_received", filename=original, bytes=len(content))
    return await _submit(paths, force)


def _validate_path(raw: str) -> Path:
    root = Path(raw).resolve()
    if not root.exists():
        raise HTTPException(status_code=404, detail=f"path not found: {raw}")
    if ALLOWED_ROOTS and not any(root == allowed or allowed in root.parents for allowed in ALLOWED_ROOTS):
        raise HTTPException(
            status_code=403,
            detail=f"path outside allowed roots: {[str(p) for p in ALLOWED_ROOTS]}",
        )
    return root


def _collect_files(root: Path, recursive: bool) -> list[str]:
    extensions = settings.parse_extensions
    if root.is_file():
        return [str(root)] if root.suffix.lower() in extensions else []
    iterator = root.rglob("*") if recursive else root.iterdir()
    return sorted(
        str(path)
        for path in iterator
        if path.is_file() and path.suffix.lower() in extensions
    )


async def _submit_folder(request: IngestFolderRequest, force_override: bool | None = None) -> JobSubmitResponse:
    root = _validate_path(request.path)
    paths = _collect_files(root, request.recursive)
    if not paths:
        raise HTTPException(status_code=400, detail="no supported documents found")
    force = request.force if force_override is None else force_override
    return await _submit(paths, force)


@app.post("/ingest/folder", response_model=JobSubmitResponse)
async def ingest_folder(request: IngestFolderRequest):
    return await _submit_folder(request)


@app.post("/reindex", response_model=JobSubmitResponse)
async def reindex(request: IngestFolderRequest):
    return await _submit_folder(request, force_override=True)


@app.get("/jobs/{job_id}", response_model=JobStatus)
async def job_status(job_id: str):
    job = await get_job(get_cache(), job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


@app.get("/jobs", response_model=list[JobStatus])
async def list_jobs(limit: int = Query(default=20, ge=1, le=200)):
    cache = get_cache()
    keys = await cache.keys("ragops:job:*")
    jobs: list[JobStatus] = []
    for key in keys:
        raw = await cache.hgetall(key)
        if not raw:
            continue
        filtered = {k: v for k, v in raw.items() if k in JobStatus.model_fields}
        try:
            jobs.append(JobStatus(**filtered))
        except Exception:  # noqa: BLE001
            continue
    jobs.sort(key=lambda j: j.created_at, reverse=True)
    return jobs[:limit]


@app.get("/documents", response_model=list[DocumentResult])
async def list_documents(limit: int = Query(default=100, ge=1, le=1000)):
    cache = get_cache()
    keys = await cache.keys("ragops:doc:*")
    documents: list[DocumentResult] = []
    for key in keys:
        if ":sha:" in key:
            continue
        raw = await cache.get_json(key)
        if not raw:
            continue
        documents.append(
            DocumentResult(
                path=raw.get("source", ""),
                doc_id=raw.get("doc_id", ""),
                status="indexed",
                chunks=int(raw.get("chunks", 0)),
                reason=f"version={str(raw.get('sha256', ''))[:12]}",
            )
        )
    documents.sort(key=lambda d: d.doc_id)
    return documents[:limit]
