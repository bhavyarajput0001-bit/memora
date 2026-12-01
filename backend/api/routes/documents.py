"""MEMORA documents API."""
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func

from backend.db import get_session
from backend.models import Chunk, Document, DocumentEntity, Fact
from backend.services import retrieval

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    source_type: Optional[str] = None
    limit: int = Field(10, ge=1, le=50)


def list_documents_data(source_type: Optional[str], limit: int, offset: int) -> dict:
    """Documents with chunk/fact/entity counts — 4 queries total regardless of page size."""
    with get_session() as db:
        q = db.query(Document)
        if source_type:
            q = q.filter(Document.source_type == source_type)
        total = q.count()
        docs = q.order_by(Document.upload_time.desc()).offset(offset).limit(limit).all()
        ids = [d.id for d in docs]

        def counts(column):
            if not ids:
                return {}
            return dict(db.query(column, func.count()).filter(column.in_(ids)).group_by(column).all())

        chunks = counts(Chunk.document_id)
        facts = counts(Fact.source_id)
        entities = counts(DocumentEntity.document_id)
        return {
            "documents": [
                {
                    "id": d.id, "filename": d.filename, "source_type": d.source_type, "title": d.title,
                    "page_count": d.page_count,
                    "upload_time": d.upload_time.isoformat() if d.upload_time else None,
                    "chunk_count": chunks.get(d.id, 0), "fact_count": facts.get(d.id, 0),
                    "entity_count": entities.get(d.id, 0),
                }
                for d in docs
            ],
            "count": len(docs),
            "total": total,
        }


@router.get("")
def list_documents(source_type: Optional[str] = None,
                   limit: int = Query(20, ge=1, le=200), offset: int = Query(0, ge=0)):
    return list_documents_data(source_type, limit, offset)


@router.post("/search")
def search_documents(request: SearchRequest):
    results = retrieval.index.search(request.query, limit=request.limit, source_type=request.source_type)
    return {"results": results, "count": len(results)}


@router.get("/{doc_id}")
def get_document_detail(doc_id: str, chunk_limit: int = Query(50, ge=1, le=1000)):
    with get_session() as db:
        doc = db.get(Document, doc_id)
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found")
        chunks = db.query(Chunk).filter(Chunk.document_id == doc_id).order_by(Chunk.position).limit(chunk_limit).all()
        facts = db.query(Fact).filter(Fact.source_id == doc_id).limit(200).all()
        total_chunks = db.query(func.count(Chunk.id)).filter(Chunk.document_id == doc_id).scalar()
        return {
            "document": {
                "id": doc.id, "filename": doc.filename, "source_type": doc.source_type, "title": doc.title,
                "page_count": doc.page_count, "upload_time": doc.upload_time.isoformat() if doc.upload_time else None,
                "extraction_method": doc.extraction_method,
                "extraction": (doc.metadata_json or {}).get("extraction"),
            },
            "chunks": [{"id": c.id, "page": c.page, "section": c.section, "text": c.text, "position": c.position}
                       for c in chunks],
            "facts": [{"id": f.id, "subject": f.subject, "predicate": f.predicate, "object": f.object,
                       "confidence": f.confidence, "status": f.status,
                       "snippet": (f.source_location or {}).get("snippet")} for f in facts],
            "stats": {"total_chunks": total_chunks, "total_facts": len(facts)},
        }


@router.get("/{doc_id}/chunks")
def get_document_chunks(doc_id: str, page: Optional[int] = None, limit: int = Query(50, ge=1, le=1000)):
    with get_session() as db:
        if not db.get(Document, doc_id):
            raise HTTPException(status_code=404, detail="Document not found")
        q = db.query(Chunk).filter(Chunk.document_id == doc_id)
        if page is not None:
            q = q.filter(Chunk.page == page)
        chunks = q.order_by(Chunk.position).limit(limit).all()
        return {"document_id": doc_id,
                "chunks": [{"id": c.id, "page": c.page, "section": c.section, "text": c.text, "position": c.position}
                           for c in chunks],
                "total": len(chunks)}
