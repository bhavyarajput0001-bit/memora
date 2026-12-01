"""MEMORA actions: suggest → approve → execute, always with a human in the loop.

Suggestions come from the user's own memory (upcoming deadlines, unresolved
conflicts) and are de-duplicated by a stable key. Executing never sends anything
externally: reminders become timeline events, summaries run the query pipeline,
and emails are drafts only.
"""
from datetime import timedelta
from typing import Optional

from backend.db import get_session
from backend.models import Action, Conflict, Document, Event, Fact
from backend.utils import generate_id, normalize_value, parse_date_flexible, parse_iso, utcnow

ACTION_TYPES = {"create_reminder", "create_task", "draft_email", "generate_summary", "review_conflict"}
DEADLINE_PREDICATES = ("has_deadline", "scheduled_for", "has_date")
REMINDER_LEAD_DAYS = 3


def view(a: Action) -> dict:
    p = a.parameters_json or {}
    return {
        "id": a.id,
        "type": a.type,
        "title": p.get("title") or a.description,
        "description": a.description,
        "based_on": p.get("based_on"),
        "evidence": p.get("evidence"),
        "scheduled_for": p.get("scheduled_for"),
        "parameters": p,
        "status": a.status,
        "result": a.result_json,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "executed_at": a.executed_at.isoformat() if a.executed_at else None,
    }


def propose_action(action_type: str, description: str, parameters: Optional[dict] = None) -> dict:
    if action_type not in ACTION_TYPES:
        raise ValueError(f"Unknown action type '{action_type}'. Use one of {sorted(ACTION_TYPES)}")
    with get_session() as db:
        action = Action(id=generate_id("act_"), type=action_type, description=description,
                        parameters_json=parameters or {}, status="proposed", user_approval=False, created_at=utcnow())
        db.add(action)
        db.commit()
        return view(action)


def _transition(action_id: str, allowed_from: set[str], to: str) -> dict:
    with get_session() as db:
        action = db.get(Action, action_id)
        if not action:
            raise LookupError(f"Action not found: {action_id}")
        if action.status not in allowed_from:
            raise ValueError(f"Action is '{action.status}', expected one of {sorted(allowed_from)}")
        action.status = to
        action.user_approval = to == "approved" or action.user_approval
        db.commit()
        return view(action)


def approve_action(action_id: str) -> dict:
    return _transition(action_id, {"proposed"}, "approved")


def reject_action(action_id: str) -> dict:
    return _transition(action_id, {"proposed", "approved"}, "rejected")


def execute_action(action_id: str) -> dict:
    with get_session() as db:
        action = db.get(Action, action_id)
        if not action:
            raise LookupError(f"Action not found: {action_id}")
        if action.status != "approved":
            raise ValueError(f"Action must be approved before executing (is '{action.status}')")
        action_type, params = action.type, dict(action.parameters_json or {})

    try:
        result, status = _execute(action_type, params), "executed"
    except Exception as e:
        result, status = {"error": str(e)}, "failed"

    with get_session() as db:
        action = db.get(Action, action_id)
        action.status, action.result_json, action.executed_at = status, result, utcnow()
        db.commit()
        return view(action)


def _execute(action_type: str, p: dict) -> dict:
    if action_type in ("create_reminder", "create_task"):
        when = parse_iso(p.get("scheduled_for")) or parse_date_flexible(p.get("scheduled_for") or "")
        if when is None:
            raise ValueError("A reminder needs a valid 'scheduled_for' date")
        from backend.api.routes.events import _manual_doc_id
        with get_session() as db:
            event = Event(id=generate_id("evt_"), title=p.get("title") or "Reminder", start_at=when.replace(tzinfo=None),
                          description=p.get("note") or p.get("based_on"), participants_json=[],
                          source_id=_manual_doc_id(db), observed_at=utcnow(), confidence=1.0)
            db.add(event)
            db.commit()
            return {"type": "event", "event_id": event.id, "date": event.start_at.date().isoformat(), "title": event.title}
    if action_type == "generate_summary":
        from backend.services import query
        answer = query.query(p.get("query") or f"Summarize everything about {p.get('subject', 'my recent documents')}")
        return {"type": "summary", "content": answer.get("answer"), "sources": [s["filename"] for s in answer.get("sources", [])]}
    if action_type == "draft_email":
        return {"type": "email_draft", "to": p.get("to"), "subject": p.get("subject"), "body": p.get("body"),
                "note": "Draft only; nothing was sent."}
    if action_type == "review_conflict":
        return {"type": "review", "conflict_id": p.get("conflict_id"), "note": "Resolve it on the Conflicts page."}
    raise ValueError(f"Unsupported action type: {action_type}")


def get_actions(status: Optional[str] = None, limit: int = 100) -> list[dict]:
    with get_session() as db:
        q = db.query(Action)
        if status:
            q = q.filter(Action.status.in_(status.split(",")))
        return [view(a) for a in q.order_by(Action.created_at.desc()).limit(limit).all()]


def suggest_actions(horizon_days: int = 60) -> list[dict]:
    """Create proposals from memory that don't exist yet. Returns the new ones."""
    now = utcnow().replace(tzinfo=None)
    created: list[dict] = []
    with get_session() as db:
        seen = {(a.parameters_json or {}).get("key") for a in db.query(Action.parameters_json).all()}

        rows = (
            db.query(Fact, Document.filename)
            .join(Document, Document.id == Fact.source_id)
            .filter(Fact.predicate.in_(DEADLINE_PREDICATES), Fact.status.notin_(("superseded", "outdated")))
            .all()
        )
        for fact, filename in rows:
            due = fact.effective_at or parse_date_flexible(fact.object) or parse_iso(fact.object)
            if due is None:
                continue
            due = due.replace(tzinfo=None)
            if not (now <= due <= now + timedelta(days=horizon_days)):
                continue
            key = f"reminder:{fact.subject.lower()}:{normalize_value(fact.object)}"
            if key in seen:
                continue
            remind_at = max(now, due - timedelta(days=REMINDER_LEAD_DAYS)).replace(hour=9, minute=0, second=0, microsecond=0)
            label = fact.predicate.replace("has_", "").replace("_", " ")
            action = Action(
                id=generate_id("act_"), type="create_reminder", status="proposed", user_approval=False, created_at=utcnow(),
                description=f"Remind me {REMINDER_LEAD_DAYS} days before the {fact.subject} {label} ({due.date().isoformat()})",
                parameters_json={
                    "key": key, "title": f"Reminder: {fact.subject} {label}",
                    "scheduled_for": remind_at.isoformat(), "based_on": f"{fact.subject} → {fact.object}",
                    "evidence": filename, "fact_id": fact.id,
                },
            )
            db.add(action)
            seen.add(key)
            created.append(action)

        for c in db.query(Conflict).filter(Conflict.status == "unresolved").all():
            key = f"conflict:{c.id}"
            if key in seen:
                continue
            fa, fb = db.get(Fact, c.fact_a_id), db.get(Fact, c.fact_b_id)
            if not fa or not fb:
                continue
            action = Action(
                id=generate_id("act_"), type="review_conflict", status="proposed", user_approval=False, created_at=utcnow(),
                description=f"Your sources disagree on {fa.subject} {fa.predicate.replace('_', ' ')}: '{fa.object}' vs '{fb.object}'",
                parameters_json={"key": key, "title": f"Review conflict: {fa.subject}", "conflict_id": c.id,
                                 "based_on": c.explanation, "evidence": "2 sources"},
            )
            db.add(action)
            seen.add(key)
            created.append(action)
        db.commit()
        return [view(a) for a in created]
