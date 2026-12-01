"""MEMORA entity resolution and graph.

Ingest already merges entities by normalized name/alias; `resolve_entities`
cleans up any remaining duplicates by actually merging them (re-pointing
relationships, document links and fact subjects, then deleting the duplicate).
"""
import logging
from collections import defaultdict

from sqlalchemy import func, or_

from backend.db import get_session
from backend.models import DocumentEntity, Entity, Fact, Relationship
from backend.utils import normalize_name

logger = logging.getLogger(__name__)


def resolve_entities() -> dict:
    """Merge entities of the same type that share a normalized name or alias."""
    with get_session() as db:
        entities = db.query(Entity).order_by(Entity.created_at).all()
        owner: dict[tuple[str, str], Entity] = {}
        merges = []
        for ent in entities:
            keys = {(ent.entity_type, normalize_name(n)) for n in [ent.canonical_name, *(ent.aliases_json or [])]}
            keys = {k for k in keys if k[1]}
            keeper = next((owner[k] for k in keys if k in owner and owner[k].id != ent.id), None)
            if keeper is None:
                for k in keys:
                    owner[k] = ent
                continue
            _merge(db, keeper, ent)
            merges.append({"keep": keeper.id, "merged": ent.id, "name": ent.canonical_name})
            for k in keys:
                owner[k] = keeper
        db.commit()
        remaining = db.query(Entity).count()
    if merges:
        from backend.services import retrieval
        retrieval.index.invalidate()
    return {"merged": len(merges), "entities_count": remaining, "merge_details": merges}


def _merge(db, keeper: Entity, dup: Entity) -> None:
    keeper.aliases_json = sorted(
        {*(keeper.aliases_json or []), dup.canonical_name, *(dup.aliases_json or [])}
        - {keeper.canonical_name}
    )
    keeper.sources_json = list(dict.fromkeys([*(keeper.sources_json or []), *(dup.sources_json or [])]))
    keeper.confidence = max(keeper.confidence or 0, dup.confidence or 0)
    db.query(Relationship).filter(Relationship.subject_entity_id == dup.id).update({"subject_entity_id": keeper.id})
    db.query(Relationship).filter(Relationship.object_entity_id == dup.id).update({"object_entity_id": keeper.id})
    for link in db.query(DocumentEntity).filter(DocumentEntity.entity_id == dup.id).all():
        if not db.get(DocumentEntity, (link.document_id, keeper.id)):
            db.add(DocumentEntity(document_id=link.document_id, entity_id=keeper.id))
        db.delete(link)
    db.query(Fact).filter(func.lower(Fact.subject) == dup.canonical_name.lower()).update(
        {"subject": keeper.canonical_name}, synchronize_session=False)
    db.flush()
    db.delete(dup)


def get_entity_graph(limit: int = 300) -> dict:
    """Nodes = entities; edges = stored relationships + facts linking two known entities."""
    with get_session() as db:
        entities = db.query(Entity).order_by(Entity.confidence.desc()).limit(limit).all()
        ids = {e.id for e in entities}
        by_name = {e.canonical_name.lower(): e.id for e in entities}
        degree: dict[str, int] = defaultdict(int)

        edges = []
        rels = db.query(Relationship).filter(
            Relationship.subject_entity_id.in_(ids), Relationship.object_entity_id.in_(ids)).all() if ids else []
        for r in rels:
            edges.append({"id": r.id, "source": r.subject_entity_id, "target": r.object_entity_id,
                          "type": r.predicate, "confidence": r.confidence, "origin": "relationship"})
        names = list(by_name)
        facts = db.query(Fact.id, Fact.subject, Fact.predicate, Fact.object).filter(
            func.lower(Fact.subject).in_(names), func.lower(Fact.object).in_(names)).all() if names else []
        for f in facts:
            a, b = by_name.get(f.subject.lower()), by_name.get(f.object.lower())
            if a and b and a != b:
                edges.append({"id": f.id, "source": a, "target": b, "type": f.predicate,
                              "confidence": None, "origin": "fact"})
        seen, unique = set(), []
        for e in edges:
            key = (e["source"], e["target"], e["type"])
            if key not in seen:
                seen.add(key)
                unique.append(e)
                degree[e["source"]] += 1
                degree[e["target"]] += 1

        nodes = [{"id": e.id, "label": e.canonical_name, "type": e.entity_type.lower(),
                  "confidence": e.confidence, "aliases": e.aliases_json or [],
                  "source_count": len(e.sources_json or []), "degree": degree[e.id]} for e in entities]
    # `edges` uses from/to for older clients; `links` matches d3's source/target.
    return {
        "nodes": nodes,
        "links": unique,
        "edges": [{**e, "from": e["source"], "to": e["target"]} for e in unique],
        "count": len(nodes),
    }


def search_entities(query: str, limit: int = 10) -> list[dict]:
    q = normalize_name(query)
    if not q:
        return []
    with get_session() as db:
        rows = db.query(Entity).filter(or_(
            func.lower(Entity.canonical_name).contains(q),
            func.lower(Entity.aliases_json.cast(Entity.canonical_name.type)).contains(q),
        )).limit(limit * 3).all()
    results = []
    for e in rows:
        name = normalize_name(e.canonical_name)
        aliases = {normalize_name(a) for a in (e.aliases_json or [])}
        score = 1.0 if name == q else 0.9 if q in aliases else 0.8 if name.startswith(q) else 0.6
        results.append({"id": e.id, "name": e.canonical_name, "entity_type": e.entity_type, "score": score,
                        "aliases": e.aliases_json or [], "sources": e.sources_json or [], "confidence": e.confidence})
    results.sort(key=lambda r: (-r["score"], -(r["confidence"] or 0)))
    return results[:limit]
