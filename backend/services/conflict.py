"""MEMORA conflict detection.

Two facts conflict when they share a subject and a single-valued predicate
(a deadline, a status, ...) but their normalized values differ. Multi-valued
predicates (works_on, owns, ...) never conflict. Nothing is overwritten: both
facts stay, the pair is recorded, and the newer one is flagged as likely current.
"""
from collections import defaultdict
from itertools import combinations
from typing import Iterable, Optional

from sqlalchemy import func

from backend.db import get_session
from backend.models import Conflict, Document, Fact
from backend.utils import generate_id, normalize_value, utcnow

SINGLE_VALUED_PREDICATES = {
    "has_deadline", "has_status", "scheduled_for", "has_date", "located_at",
    "has_priority", "has_value", "reports_to", "assigned_to",
}
RESOLUTIONS = {"keep_a", "keep_b", "both_valid", "dismissed", "likely_superseded"}


def detect_conflicts(subjects: Optional[Iterable[str]] = None) -> list[dict]:
    """Record new conflicts (optionally only for `subjects`). Returns the newly created ones."""
    with get_session() as db:
        q = db.query(Fact).filter(
            Fact.predicate.in_(SINGLE_VALUED_PREDICATES),
            Fact.status.notin_(("outdated", "superseded")),
        )
        if subjects is not None:
            names = {s.lower() for s in subjects}
            if not names:
                return []
            q = q.filter(func.lower(Fact.subject).in_(names))
        facts = q.all()

        groups: dict[tuple[str, str], list[Fact]] = defaultdict(list)
        for f in facts:
            groups[(f.subject.lower(), f.predicate)].append(f)

        existing = {
            (a, b) for a, b in db.query(Conflict.fact_a_id, Conflict.fact_b_id)
            .filter(Conflict.fact_a_id.in_([f.id for f in facts])).all()
        }

        created = []
        for (_, predicate), group in groups.items():
            for f1, f2 in combinations(group, 2):
                if normalize_value(f1.object) == normalize_value(f2.object):
                    continue
                a, b = sorted((f1, f2), key=lambda f: f.id)
                if (a.id, b.id) in existing:
                    continue
                newer, older = _order_by_recency(a, b)
                resolution = "likely_superseded" if newer is not None else "unresolved"
                conflict = Conflict(
                    id=generate_id("cfl_"),
                    fact_a_id=a.id,
                    fact_b_id=b.id,
                    field="object",
                    resolution=resolution,
                    explanation=_explain(a, b, newer),
                    status="unresolved",
                    created_at=utcnow(),
                )
                db.add(conflict)
                existing.add((a.id, b.id))
                a.conflict_state = b.conflict_state = "conflicting"
                created.append(conflict.id)
        db.commit()
    return [c for c in get_conflicts() if c["id"] in set(created)]


def _order_by_recency(a: Fact, b: Fact) -> tuple[Optional[Fact], Optional[Fact]]:
    if a.observed_at and b.observed_at and a.observed_at != b.observed_at:
        return (a, b) if a.observed_at > b.observed_at else (b, a)
    return None, None


def _explain(a: Fact, b: Fact, newer: Optional[Fact]) -> str:
    text = f"'{a.subject}' {a.predicate.replace('_', ' ')}: '{a.object}' vs '{b.object}'."
    if newer is not None:
        text += f" The value '{newer.object}' was observed more recently."
    return text


def get_conflicts(status: Optional[str] = None, limit: int = 200) -> list[dict]:
    """Conflicts with both facts and their source documents, in two queries."""
    with get_session() as db:
        q = db.query(Conflict)
        if status:
            q = q.filter(Conflict.status == status)
        conflicts = q.order_by(Conflict.created_at.desc()).limit(limit).all()
        fact_ids = {c.fact_a_id for c in conflicts} | {c.fact_b_id for c in conflicts}
        rows = (
            db.query(Fact, Document.filename)
            .join(Document, Document.id == Fact.source_id)
            .filter(Fact.id.in_(fact_ids))
            .all()
        ) if fact_ids else []
        facts = {f.id: (f, filename) for f, filename in rows}

        out = []
        for c in conflicts:
            if c.fact_a_id not in facts or c.fact_b_id not in facts:
                continue
            fa, fname_a = facts[c.fact_a_id]
            fb, fname_b = facts[c.fact_b_id]
            out.append({
                "id": c.id,
                "subject": fa.subject,
                "predicate": fa.predicate,
                "value_a": fa.object,
                "value_b": fb.object,
                "fact_a": _fact_view(fa, fname_a),
                "fact_b": _fact_view(fb, fname_b),
                "resolution": c.resolution,
                "explanation": c.explanation,
                "status": c.status,
                "severity": "high" if fa.predicate in ("has_deadline", "scheduled_for", "has_date") else "medium",
                "created_at": c.created_at.isoformat() if c.created_at else None,
            })
        return out


def _fact_view(f: Fact, filename: str) -> dict:
    observed = f.observed_at.isoformat() if f.observed_at else None
    return {
        "id": f.id,
        "object": f.object,
        "value": f.object,
        "source_id": f.source_id,
        "source": filename,
        "observed_at": observed,
        "date": observed[:10] if observed else None,
        "confidence": f.confidence,
        "snippet": (f.source_location or {}).get("snippet"),
    }


def resolve_conflict(conflict_id: str, resolution: str, explanation: str = "") -> bool:
    """Resolve a conflict. keep_a/keep_b mark the other fact as superseded."""
    if resolution not in RESOLUTIONS:
        raise ValueError(f"resolution must be one of {sorted(RESOLUTIONS)}")
    with get_session() as db:
        conflict = db.get(Conflict, conflict_id)
        if not conflict:
            return False
        conflict.resolution = resolution
        conflict.status = "resolved"
        if explanation:
            conflict.explanation = explanation
        if resolution in ("keep_a", "keep_b"):
            loser_id = conflict.fact_b_id if resolution == "keep_a" else conflict.fact_a_id
            winner_id = conflict.fact_a_id if resolution == "keep_a" else conflict.fact_b_id
            loser, winner = db.get(Fact, loser_id), db.get(Fact, winner_id)
            if loser:
                loser.status, loser.conflict_state = "superseded", "superseded"
            if winner:
                winner.status, winner.conflict_state = "confirmed", "superseding"
        db.commit()
        return True
