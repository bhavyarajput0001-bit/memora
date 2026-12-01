"""Background ingestion jobs.

Uploads are written to a pending file and recorded as an IngestJob, then
processed one at a time by a single worker thread. One worker keeps memory and
LLM load flat on small machines and avoids SQLite write contention. Jobs left
queued/processing by a crash or restart are re-queued on startup.

Requires a long-running process (uvicorn on Render/a VM). On serverless hosts,
call `enqueue(..., wait=True)` so work finishes inside the request.
"""
import logging
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from backend.config import UPLOAD_DIR
from backend.db import get_session
from backend.models import Document, IngestJob
from backend.utils import file_hash, generate_id, utcnow

logger = logging.getLogger(__name__)

PENDING_DIR = UPLOAD_DIR / "pending"
TERMINAL = {"done", "duplicate", "failed"}

_executor: Optional[ThreadPoolExecutor] = None
_lock = threading.Lock()
_futures: dict[str, Future] = {}


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="memora-ingest")
        return _executor


def enqueue(file_bytes: bytes, filename: str, title: Optional[str] = None, source: str = "upload") -> dict:
    """Record a job and schedule it. Returns the job view (duplicates resolve immediately)."""
    from backend.services import ingestion

    filename = os.path.basename(filename or "upload")
    ok, msg = ingestion.validate_file(filename, len(file_bytes))
    if not ok:
        raise ValueError(msg)

    job_id = generate_id("job_")
    digest = file_hash(file_bytes)
    with get_session() as db:
        existing = db.query(Document.id).filter(Document.file_hash == digest).first()
        job = IngestJob(id=job_id, filename=filename, title=title, source=source, created_at=utcnow())
        if existing:
            job.status, job.document_id, job.finished_at = "duplicate", existing[0], utcnow()
            db.add(job)
            db.commit()
            return view(job)
        PENDING_DIR.mkdir(parents=True, exist_ok=True)
        pending = PENDING_DIR / f"{job_id}_{filename}"
        pending.write_bytes(file_bytes)
        job.pending_path = str(pending)
        db.add(job)
        db.commit()
        result = view(job)
    _submit(job_id)
    return result


def _submit(job_id: str) -> Future:
    future = _get_executor().submit(_process, job_id)
    _futures[job_id] = future
    future.add_done_callback(lambda _f: _futures.pop(job_id, None))
    return future


def wait(job_id: str, timeout: Optional[float] = None) -> dict:
    """Block until the job finishes (used for ?wait=true and tests)."""
    future = _futures.get(job_id)
    if future is not None:
        future.result(timeout=timeout)
    return get(job_id)


def _process(job_id: str) -> None:
    from backend.services import ingestion

    with get_session() as db:
        job = db.get(IngestJob, job_id)
        if job is None or job.status in TERMINAL:
            return
        job.status, job.started_at = "processing", utcnow()
        db.commit()
        pending, filename, title = job.pending_path, job.filename, job.title

    status, document_id, result, error = "failed", None, None, None
    try:
        data = Path(pending).read_bytes()
        result = ingestion.ingest_file(data, filename, title)
        status, document_id = "done", result["document_id"]
    except ingestion.DuplicateDocument as dup:
        status, document_id = "duplicate", dup.document_id
    except FileNotFoundError:
        error = "Pending upload file is missing"
    except ValueError as e:
        error = str(e)
    except Exception as e:  # keep the worker alive whatever a parser/LLM does
        logger.exception("Ingest job %s failed", job_id)
        error = f"Ingestion failed: {type(e).__name__}"

    with get_session() as db:
        job = db.get(IngestJob, job_id)
        if job is not None:
            job.status, job.document_id, job.result_json, job.error = status, document_id, result, error
            job.finished_at = utcnow()
            if status != "failed":
                job.pending_path = None
            db.commit()
    if status != "failed" and pending:
        Path(pending).unlink(missing_ok=True)


def recover() -> int:
    """Re-queue jobs interrupted by a restart. Called on app startup."""
    with get_session() as db:
        stuck = db.query(IngestJob).filter(IngestJob.status.in_(("queued", "processing"))).order_by(IngestJob.created_at).all()
        for job in stuck:
            job.status = "queued"
        db.commit()
        ids = [j.id for j in stuck]
    for job_id in ids:
        _submit(job_id)
    if ids:
        logger.info("Re-queued %d interrupted ingest jobs", len(ids))
    return len(ids)


def get(job_id: str) -> Optional[dict]:
    with get_session() as db:
        job = db.get(IngestJob, job_id)
        return view(job) if job else None


def list_jobs(limit: int = 50, status: Optional[str] = None) -> list[dict]:
    with get_session() as db:
        q = db.query(IngestJob)
        if status:
            q = q.filter(IngestJob.status == status)
        return [view(j) for j in q.order_by(IngestJob.created_at.desc()).limit(limit).all()]


def view(job: IngestJob) -> dict:
    return {
        "job_id": job.id,
        "filename": job.filename,
        "source": job.source,
        "status": job.status,
        "document_id": job.document_id,
        "result": job.result_json,
        "error": job.error,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def shutdown() -> None:
    global _executor
    with _lock:
        if _executor is not None:
            _executor.shutdown(wait=False, cancel_futures=False)
            _executor = None
