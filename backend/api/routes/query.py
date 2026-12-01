"""MEMORA query API route."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional

from backend.security import rate_limit
from backend.services import query as query_service

router = APIRouter(prefix="/api/v1/query", tags=["query"])


class QueryRequest(BaseModel):
    query: str
    user_id: Optional[str] = None


@router.post("/", dependencies=[Depends(rate_limit)])
async def execute_query(request: QueryRequest):
    """Execute a query against the knowledge base."""
    if not request.query.strip():
        raise HTTPException(status_code=400, detail="Query cannot be empty")
    
    result = query_service.query(request.query, request.user_id)
    if result.get("status") == "rejected":
        raise HTTPException(status_code=400, detail=result["error"])
    return result
