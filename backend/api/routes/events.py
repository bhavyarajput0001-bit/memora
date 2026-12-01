"""MEMORA events API — manual calendar entries (extracted events come from ingest)."""
from datetime import datetime, time as dtime
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.db import get_session
from backend.models import Document, Event
from backend.utils import generate_id, utcnow

router = APIRouter(prefix="/api/v1/events", tags=["events"])

MANUAL_DOC_HASH = "manual-entries"


class EventBody(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    time: Optional[str] = Field(None, pattern=r"^(\d{2}:\d{2})?$")
    endTime: Optional[str] = Field(None, pattern=r"^(\d{2}:\d{2})?$")
    location: Optional[str] = Field(None, max_length=500)
    description: Optional[str] = Field(None, max_length=5000)
    color: Optional[str] = Field(None, max_length=20)


def _manual_doc_id(db) -> str:
    doc = db.query(Document).filter(Document.file_hash == MANUAL_DOC_HASH).first()
    if doc is None:
        doc = Document(id=generate_id("doc_"), filename="Manual entries", source_type="manual",
                       file_hash=MANUAL_DOC_HASH, title="Manual entries", upload_time=utcnow(), page_count=0)
        db.add(doc)
        db.flush()
    return doc.id


def _when(day: str, hhmm: Optional[str]) -> datetime:
    d = datetime.strptime(day, "%Y-%m-%d").date()
    t = datetime.strptime(hhmm, "%H:%M").time() if hhmm else dtime(0, 0)
    return datetime.combine(d, t)


def _view(e: Event) -> dict:
    return {
        "id": e.id, "title": e.title, "date": e.start_at.date().isoformat(),
        "time": e.start_at.strftime("%H:%M") if (e.start_at.hour or e.start_at.minute) else None,
        "start_at": e.start_at.isoformat(), "end_at": e.end_at.isoformat() if e.end_at else None,
        "location": e.location, "description": e.description, "type": "event",
    }


@router.post("", status_code=201)
def create_event(body: EventBody):
    with get_session() as db:
        event = Event(id=generate_id("evt_"), title=body.title, start_at=_when(body.date, body.time),
                      end_at=_when(body.date, body.endTime) if body.endTime else None, location=body.location,
                      description=body.description, participants_json=[], source_id=_manual_doc_id(db),
                      observed_at=utcnow(), confidence=1.0)
        db.add(event)
        db.commit()
        return _view(event)


@router.put("/{event_id}")
def update_event(event_id: str, body: EventBody):
    with get_session() as db:
        event = db.get(Event, event_id)
        if not event:
            raise HTTPException(status_code=404, detail="Event not found")
        event.title, event.location, event.description = body.title, body.location, body.description
        event.start_at = _when(body.date, body.time)
        event.end_at = _when(body.date, body.endTime) if body.endTime else None
        db.commit()
        return _view(event)


@router.delete("/{event_id}")
def delete_event(event_id: str):
    with get_session() as db:
        event = db.get(Event, event_id)
        if not event:
            raise HTTPException(status_code=404, detail="Event not found")
        db.delete(event)
        db.commit()
    return {"success": True, "id": event_id}
