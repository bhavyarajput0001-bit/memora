"""MEMORA ingestion API."""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.config import MAX_FILE_SIZE_MB
from backend.db import get_session
from backend.models import Document
from backend.security import rate_limit
from backend.services import jobs

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/ingest", tags=["ingestion"])

_MAX_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024


class TextIngestRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2_000_000)
    title: Optional[str] = None
    filename: Optional[str] = None


def _respond(job: dict):
    """202 for queued work; with wait=true, the finished job flattened for convenience."""
    if job["status"] in ("queued", "processing"):
        return JSONResponse(status_code=202, content={"success": True, **job})
    if job["status"] == "failed":
        raise HTTPException(status_code=422, detail=job["error"] or "Ingestion failed")
    return {
        "success": True,
        "duplicate": job["status"] == "duplicate",
        "message": "This file is already in memory" if job["status"] == "duplicate" else "Document ingested successfully",
        **(job.get("result") or {}),
        **{k: v for k, v in job.items() if k != "result"},
    }


async def _enqueue(file_bytes: bytes, filename: str, title: Optional[str], wait: bool, source: str = "upload"):
    try:
        job = await run_in_threadpool(jobs.enqueue, file_bytes, filename, title, source)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if wait and job["status"] not in jobs.TERMINAL:
        job = await run_in_threadpool(jobs.wait, job["job_id"], 600)
    return _respond(job)


@router.post("/file", dependencies=[Depends(rate_limit)])
async def ingest_file(file: UploadFile = File(...), title: Optional[str] = Form(None), wait: bool = False):
    """Queue a document for ingestion (202 + job). `wait=true` returns the finished result instead."""
    data = await file.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise HTTPException(status_code=413, detail=f"File too large (max {MAX_FILE_SIZE_MB}MB)")
    return await _enqueue(data, file.filename or "upload", title, wait)


@router.post("/text", dependencies=[Depends(rate_limit)])
async def ingest_text(request: TextIngestRequest, wait: bool = False):
    """Queue raw text as a .txt/.md document."""
    filename = request.filename or "note.txt"
    if not filename.lower().endswith((".txt", ".md")):
        filename += ".txt"
    return await _enqueue(request.text.encode("utf-8"), filename, request.title, wait, source="text")


@router.get("/jobs")
def list_jobs(limit: int = Query(50, ge=1, le=500), status: Optional[str] = None):
    items = jobs.list_jobs(limit=limit, status=status)
    return {"jobs": items, "count": len(items)}


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.get("/status")
def get_ingest_status():
    from backend.services import retrieval
    with get_session() as db:
        doc_count = db.query(Document).count()
    return {"total_documents": doc_count, "index": retrieval.index.stats(),
            "queued": len(jobs.list_jobs(limit=500, status="queued")),
            "processing": len(jobs.list_jobs(limit=500, status="processing"))}
