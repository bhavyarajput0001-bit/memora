"""MEMORA graph API."""
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_

from backend.db import get_session
from backend.models import Entity, Fact
from backend.services import entity_resolution, relationship_inference

router = APIRouter(prefix="/api/v1/graph", tags=["graph"])


class GraphQueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(10, ge=1, le=100)


@router.get("/graph")
def get_entity_graph(limit: int = Query(300, ge=1, le=2000)):
    return entity_resolution.get_entity_graph(limit=limit)


@router.get("/entities/{entity_id}")
def get_entity_details(entity_id: str):
    with get_session() as db:
        entity = db.get(Entity, entity_id)
        if not entity:
            raise HTTPException(status_code=404, detail="Entity not found")
        name = entity.canonical_name.lower()
        facts = db.query(Fact).filter(or_(func.lower(Fact.subject) == name, func.lower(Fact.object) == name)).limit(200).all()
        return {
            "id": entity.id, "name": entity.canonical_name, "type": entity.entity_type,
            "aliases": entity.aliases_json or [], "sources": entity.sources_json or [], "confidence": entity.confidence,
            "facts": [{"id": f.id, "subject": f.subject, "predicate": f.predicate, "object": f.object,
                       "confidence": f.confidence, "source_id": f.source_id} for f in facts],
        }


@router.post("/resolve")
def resolve_entities():
    return {"success": True, "result": entity_resolution.resolve_entities()}


@router.post("/search")
def search_entities(request: GraphQueryRequest):
    results = entity_resolution.search_entities(request.query, limit=request.limit)
    return {"results": results, "count": len(results)}


@router.get("/relationships/{entity_name}")
def get_entity_relationships(entity_name: str):
    relationships = relationship_inference.get_entity_relationships(entity_name)
    return {"relationships": relationships, "count": len(relationships)}


@router.post("/relationships/search")
def search_relationships(request: GraphQueryRequest):
    results = relationship_inference.search_relationships(request.query, limit=request.limit)
    return {"results": results, "count": len(results)}
