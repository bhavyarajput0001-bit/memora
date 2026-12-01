"""MEMORA memory API: stats, dashboard, entities, facts."""
from typing import Optional

from fastapi import APIRouter, Query

from backend.db import get_session
from backend.models import Conflict, Document, Entity, Event, Fact, Relationship

router = APIRouter(prefix="/api/v1/memory", tags=["memory"])


def _fact_view(f: Fact) -> dict:
    return {
        "id": f.id, "subject": f.subject, "predicate": f.predicate, "object": f.object,
        "content": f"{f.subject} {f.predicate.replace('_', ' ')} {f.object}",
        "source_id": f.source_id, "sourceId": f.source_id,
        "observed_at": f.observed_at.isoformat() if f.observed_at else None,
        "effective_at": f.effective_at.isoformat() if f.effective_at else None,
        "timestamp": f.observed_at.isoformat() if f.observed_at else None,
        "confidence": f.confidence, "status": f.status, "conflict_state": f.conflict_state,
        "entities": [f.subject],
    }


def _stats(db) -> dict:
    return {
        "total_documents": db.query(Document).count(),
        "total_entities": db.query(Entity).count(),
        "total_facts": db.query(Fact).count(),
        "total_events": db.query(Event).count(),
        "total_relationships": db.query(Relationship).count(),
        "unresolved_conflicts": db.query(Conflict).filter(Conflict.status == "unresolved").count(),
    }


@router.get("")
def get_memory(limit: int = Query(20, ge=1, le=200), offset: int = Query(0, ge=0)):
    with get_session() as db:
        recent = db.query(Fact).order_by(Fact.observed_at.desc()).offset(offset).limit(limit).all()
        return {**_stats(db), "recent_facts": [_fact_view(f) for f in recent]}


@router.get("/dashboard")
def get_dashboard(days: int = Query(30, ge=1, le=3650)):
    """Everything the dashboard renders, in one request."""
    from backend.api.routes.timeline import _events
    from backend.services import conflict
    with get_session() as db:
        stats = _stats(db)
        recent = [_fact_view(f) for f in db.query(Fact).order_by(Fact.observed_at.desc()).limit(8).all()]
        docs = db.query(Document).order_by(Document.upload_time.desc()).limit(5).all()
        recent_docs = [{"id": d.id, "filename": d.filename, "source_type": d.source_type,
                        "upload_time": d.upload_time.isoformat() if d.upload_time else None} for d in docs]
    events = _events(days, 20)
    return {
        "stats": {**stats, "recent_facts": recent},
        "recent_documents": recent_docs,
        "events": events,
        "activities": events,
        "conflicts": conflict.get_conflicts(status="unresolved", limit=5),
    }


@router.get("/documents")
def get_documents(limit: int = Query(20, ge=1, le=200), offset: int = Query(0, ge=0)):
    from backend.api.routes.documents import list_documents_data
    return list_documents_data(None, limit, offset)


@router.get("/entities")
def get_entities(limit: int = Query(100, ge=1, le=1000), entity_type: Optional[str] = None):
    with get_session() as db:
        q = db.query(Entity)
        if entity_type:
            q = q.filter(Entity.entity_type == entity_type.upper())
        entities = q.order_by(Entity.confidence.desc()).limit(limit).all()
        return {
            "entities": [{"id": e.id, "name": e.canonical_name, "type": e.entity_type, "entity_type": e.entity_type,
                          "aliases": e.aliases_json or [], "sources": e.sources_json or [], "confidence": e.confidence}
                         for e in entities],
            "count": len(entities),
        }


@router.get("/facts")
def get_facts(limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0), subject: Optional[str] = None):
    with get_session() as db:
        q = db.query(Fact)
        if subject:
            q = q.filter(Fact.subject.ilike(subject))
        facts = q.order_by(Fact.observed_at.desc()).offset(offset).limit(limit).all()
        return {"facts": [_fact_view(f) for f in facts], "count": len(facts)}


@router.get("/graph")
def get_graph(limit: int = Query(300, ge=1, le=2000)):
    from backend.services import entity_resolution
    return entity_resolution.get_entity_graph(limit=limit)
