"""MEMORA actions API: suggest → approve → execute (nothing runs without approval)."""
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from backend.services import actions as action_service

router = APIRouter(prefix="/api/v1/actions", tags=["actions"])


class ProposeActionRequest(BaseModel):
    type: str
    description: str = Field(min_length=1, max_length=2000)
    parameters: Optional[dict] = None


def _call(fn, *args):
    try:
        return fn(*args)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("")
def list_actions(status: Optional[str] = None, limit: int = Query(100, ge=1, le=500)):
    """`status` may be comma-separated, e.g. `executed,rejected,failed`."""
    items = action_service.get_actions(status=status, limit=limit)
    return {"actions": items, "count": len(items)}


@router.post("/suggest")
def suggest(horizon_days: int = Query(60, ge=1, le=365)):
    """Propose reminders for upcoming deadlines and reviews for unresolved conflicts."""
    created = action_service.suggest_actions(horizon_days)
    return {"created": created, "count": len(created)}


@router.post("/propose")
def propose(request: ProposeActionRequest):
    return {"success": True, "action": _call(action_service.propose_action, request.type, request.description, request.parameters)}


@router.post("/{action_id}/approve")
def approve(action_id: str):
    return {"success": True, "action": _call(action_service.approve_action, action_id)}


@router.post("/{action_id}/reject")
def reject(action_id: str):
    return {"success": True, "action": _call(action_service.reject_action, action_id)}


@router.post("/{action_id}/execute")
def execute(action_id: str):
    action = _call(action_service.execute_action, action_id)
    return {"success": action["status"] == "executed", "action": action}
