"""MEMORA sources API (alias of documents, kept for the frontend's Sources page)."""
from typing import Optional

from fastapi import APIRouter, Query

from backend.api.routes.documents import get_document_chunks, get_document_detail, list_documents_data

router = APIRouter(prefix="/api/v1/sources", tags=["sources"])


@router.get("")
def get_sources(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), source_type: Optional[str] = None):
    data = list_documents_data(source_type, limit, offset)
    return {"sources": data["documents"], "count": data["count"], "total": data["total"]}


@router.get("/{doc_id}")
def get_source_details(doc_id: str):
    return get_document_detail(doc_id, chunk_limit=200)


@router.get("/{doc_id}/chunks")
def get_source_chunks(doc_id: str, page: Optional[int] = None):
    return get_document_chunks(doc_id, page=page, limit=1000)
