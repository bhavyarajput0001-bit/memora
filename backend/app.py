"""MEMORA — Personal AI Memory Server.

A production-grade memory infrastructure layer for humans and agents.
TRUTH != LLM: The LLM is NOT the database, NOT the source of truth.
Source documents and structured records ARE the source of truth.
"""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.config import API_KEY, AUTH_DISABLED, CORS_ORIGINS, DEMO_MODE
from backend.db import init_db
from backend.security import require_api_key
from backend.api.routes import (
    ingest_router,
    query_router,
    memory_router,
    timeline_router,
    conflicts_router,
    sources_router,
    actions_router,
    documents_router,
    connectors_router,
    graph_router,
    events_router,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("memora")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize database and demo data on startup."""
    # Initialize database
    logger.info("Initializing MEMORA database...")
    init_db()
    logger.info("Database initialized successfully")
    if AUTH_DISABLED:
        logger.warning("MEMORA_AUTH_DISABLED=true: API is unauthenticated (local dev only)")
    elif not API_KEY:
        logger.error("MEMORA_API_KEY is not set: all /api routes will return 503")
    
    # Warm up embedding cache
    logger.info("Warming up embedding cache...")
    try:
        from backend.services.retrieval import warmup_cache
        count = warmup_cache()
        logger.info(f"Embedding cache warmed: {count} chunks cached")
    except Exception as e:
        logger.warning(f"Failed to warm up cache: {e}")
    
    # Load demo data if enabled
    if DEMO_MODE:
        logger.info("Loading demo data...")
        from backend.services import demo_data
        asyncio.create_task(demo_data.seed_demo_data())
    
    from backend.services import jobs
    jobs.recover()

    yield

    jobs.shutdown()
    
    logger.info("MEMORA shutting down")


app = FastAPI(
    title="MEMORA",
    description="Personal AI Memory / Evidence / Context / Action System",
    version="0.1.0",
    lifespan=lifespan,
)

# CORS: explicit allow-list (MEMORA_CORS_ORIGINS). Auth is a header, not cookies.
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Content-Type", "X-API-Key"],
)

# Every /api router requires X-API-Key. /health and / stay public.
_protected = [Depends(require_api_key)]
for _router in (
    ingest_router,
    query_router,
    memory_router,
    timeline_router,
    conflicts_router,
    sources_router,
    actions_router,
    documents_router,
    connectors_router,
    graph_router,
    events_router,
):
    app.include_router(_router, dependencies=_protected)


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "service": "MEMORA",
        "version": "0.1.0",
        "demo_mode": DEMO_MODE,
    }


@app.get("/")
async def root():
    """Root endpoint with API information."""
    return {
        "name": "MEMORA",
        "description": "Personal AI Memory / Evidence / Context / Action System",
        "version": "0.1.0",
        "endpoints": {
            "ingest": "/api/v1/ingest",
            "query": "/api/v1/query",
            "memory": "/api/v1/memory",
            "timeline": "/api/v1/timeline",
            "conflicts": "/api/v1/conflicts",
            "sources": "/api/v1/sources",
            "actions": "/api/v1/actions",
            "documents": "/api/v1/documents",
        },
    }


if __name__ == "__main__":
    import uvicorn
    from backend.config import HOST, PORT
    uvicorn.run(
        "backend.app:app",
        host=HOST,
        port=PORT,
        log_level="info",
    )
