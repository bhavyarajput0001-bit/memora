"""MEMORA conflicts API."""
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from backend.services import conflict as conflict_service

router = APIRouter(prefix="/api/v1/conflicts", tags=["conflicts"])


class ResolveRequest(BaseModel):
    resolution: str
    explanation: str = ""


@router.get("")
def get_conflicts(status: Optional[str] = "unresolved", limit: int = Query(100, ge=1, le=500)):
    status = None if status in (None, "", "all") else status
    conflicts = conflict_service.get_conflicts(status=status, limit=limit)
    return {"conflicts": conflicts, "count": len(conflicts), "status": status or "all"}


@router.post("/detect")
def detect_conflicts():
    """Full re-scan (ingest already checks the subjects it touches)."""
    conflicts = conflict_service.detect_conflicts()
    return {"new_conflicts_detected": len(conflicts), "conflicts": conflicts}


@router.post("/{conflict_id}/resolve")
def resolve_conflict(conflict_id: str, request: ResolveRequest):
    try:
        ok = conflict_service.resolve_conflict(conflict_id, request.resolution, request.explanation)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not ok:
        raise HTTPException(status_code=404, detail="Conflict not found")
    from backend.services import query
    query.clear_cache()
    return {"success": True, "conflict_id": conflict_id, "resolution": request.resolution}
