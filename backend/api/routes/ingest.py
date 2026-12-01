"""MEMORA ingestion API."""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from backend.config import MAX_FILE_SIZE_MB
from backend.db import get_session
from backend.models import Document
from backend.security import rate_limit
from backend.services import ingestion

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/ingest", tags=["ingestion"])

_MAX_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024


class TextIngestRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2_000_000)
    title: Optional[str] = None
    filename: Optional[str] = None


async def _run(file_bytes: bytes, filename: str, title: Optional[str]) -> dict:
    try:
        summary = await run_in_threadpool(ingestion.ingest_file, file_bytes, filename, title)
    except ingestion.DuplicateDocument as dup:
        return {"success": True, "duplicate": True, "document_id": dup.document_id,
                "message": "This file is already in memory"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.exception("Ingestion failed for %s", filename)
        raise HTTPException(status_code=500, detail="Ingestion failed") from e
    return {"success": True, "duplicate": False, "message": "Document ingested successfully", **summary}


@router.post("/file", dependencies=[Depends(rate_limit)])
async def ingest_file(file: UploadFile = File(...), title: Optional[str] = Form(None)):
    """Upload and ingest a document (rejects oversize files before buffering them fully)."""
    data = await file.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise HTTPException(status_code=413, detail=f"File too large (max {MAX_FILE_SIZE_MB}MB)")
    return await _run(data, file.filename or "upload", title)


@router.post("/text", dependencies=[Depends(rate_limit)])
async def ingest_text(request: TextIngestRequest):
    """Ingest raw text as a .txt/.md document."""
    filename = request.filename or "note.txt"
    if not filename.lower().endswith((".txt", ".md")):
        filename += ".txt"
    return await _run(request.text.encode("utf-8"), filename, request.title)


@router.get("/status")
def get_ingest_status():
    from backend.services import retrieval
    with get_session() as db:
        doc_count = db.query(Document).count()
    return {"total_documents": doc_count, "index": retrieval.index.stats()}
