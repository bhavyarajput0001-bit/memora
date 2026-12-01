"""MEMORA relationship queries over stored relationships and entity-linking facts."""
from sqlalchemy import func, or_
from sqlalchemy.orm import aliased

from backend.db import get_session
from backend.models import Entity, Fact, Relationship


def get_entity_relationships(entity_name: str, limit: int = 100) -> list[dict]:
    """Relationships and facts that involve `entity_name` (canonical name, case-insensitive)."""
    name = entity_name.strip().lower()
    out: list[dict] = []
    with get_session() as db:
        subj, obj = aliased(Entity), aliased(Entity)
        rels = (
            db.query(Relationship, subj.canonical_name, obj.canonical_name)
            .join(subj, subj.id == Relationship.subject_entity_id)
            .join(obj, obj.id == Relationship.object_entity_id)
            .filter(or_(func.lower(subj.canonical_name) == name, func.lower(obj.canonical_name) == name))
            .limit(limit).all()
        )
        for r, s, o in rels:
            out.append({"subject": s, "predicate": r.predicate, "object": o, "confidence": r.confidence,
                        "source_id": r.source_id, "origin": "relationship"})
        facts = db.query(Fact).filter(
            or_(func.lower(Fact.subject) == name, func.lower(Fact.object) == name)).limit(limit).all()
        for f in facts:
            out.append({"subject": f.subject, "predicate": f.predicate, "object": f.object,
                        "confidence": f.confidence, "source_id": f.source_id, "origin": "fact"})
    return out[:limit]


def search_relationships(query: str, limit: int = 10) -> list[dict]:
    q = query.strip().lower()
    if not q:
        return []
    with get_session() as db:
        facts = db.query(Fact).filter(or_(
            func.lower(Fact.subject).contains(q),
            func.lower(Fact.predicate).contains(q),
            func.lower(Fact.object).contains(q),
        )).order_by(Fact.confidence.desc()).limit(limit).all()
    return [{"subject": f.subject, "predicate": f.predicate, "object": f.object,
             "confidence": f.confidence, "source_id": f.source_id} for f in facts]
