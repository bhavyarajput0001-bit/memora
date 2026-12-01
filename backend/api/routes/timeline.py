"""MEMORA timeline API — events extracted from documents."""
from collections import Counter
from datetime import timedelta

from fastapi import APIRouter, Query

from backend.db import get_session
from backend.models import Document, Event
from backend.utils import utcnow

router = APIRouter(prefix="/api/v1/timeline", tags=["timeline"])


def _events(days: int, limit: int) -> list[dict]:
    now = utcnow().replace(tzinfo=None)
    with get_session() as db:
        rows = (
            db.query(Event, Document.filename)
            .join(Document, Document.id == Event.source_id)
            .filter(Event.start_at >= now - timedelta(days=days), Event.start_at <= now + timedelta(days=days))
            .order_by(Event.start_at)
            .limit(limit)
            .all()
        )
    return [
        {
            "id": e.id,
            "title": e.title,
            "start_at": e.start_at.isoformat(),
            "end_at": e.end_at.isoformat() if e.end_at else None,
            "date": e.start_at.date().isoformat(),
            "time": e.start_at.strftime("%H:%M") if (e.start_at.hour or e.start_at.minute) else None,
            "location": e.location,
            "description": e.description,
            "participants": e.participants_json or [],
            "type": "event",
            "source_id": e.source_id,
            "source": filename,
            "filename": filename,
            "confidence": e.confidence,
        }
        for e, filename in rows
    ]


@router.get("")
def get_timeline(days: int = Query(30, ge=1, le=3650), limit: int = Query(100, ge=1, le=500)):
    """Events within `days` before or after today, oldest first."""
    events = _events(days, limit)
    return {"events": events, "count": len(events), "days": days}


@router.get("/summary")
def get_timeline_summary(days: int = Query(30, ge=1, le=3650)):
    events = _events(days, 500)
    return {
        "total_events": len(events),
        "monthly_counts": dict(Counter(e["date"][:7] for e in events)),
        "days_covered": days,
    }
