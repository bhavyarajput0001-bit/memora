"""MEMORA request security: API-key auth, per-client rate limiting, query validation.

Injection is handled where it belongs: SQLAlchemy binds parameters, React escapes
output, and LLM output is redacted for secrets. User text is NOT pattern-filtered
or HTML-escaped on the way in — that rejected normal questions and corrupted search.
"""
import hmac
import os
import re
import time
from collections import defaultdict, deque
from typing import Optional

from fastapi import HTTPException, Request, status

from backend.config import (
    API_KEY,
    AUTH_DISABLED,
    MAX_QUERY_LENGTH,
    RATE_LIMIT_MAX,
    RATE_LIMIT_WINDOW_S,
)

TRUST_PROXY = os.environ.get("MEMORA_TRUST_PROXY", "false").strip().lower() in ("1", "true", "yes")


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
async def require_api_key(request: Request) -> None:
    """FastAPI dependency: require a valid X-API-Key header (fails closed)."""
    if AUTH_DISABLED:
        return
    if not API_KEY:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Server auth not configured: set MEMORA_API_KEY (or MEMORA_AUTH_DISABLED=true for local dev)",
        )
    supplied = request.headers.get("x-api-key", "")
    if not supplied or not hmac.compare_digest(supplied.encode(), API_KEY.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key")


# ---------------------------------------------------------------------------
# Rate limiting (in-process sliding window; swap for Redis when running >1 instance)
# ---------------------------------------------------------------------------
_hits: dict[str, deque] = defaultdict(deque)
_MAX_TRACKED_CLIENTS = 10_000


def client_id(request: Request) -> str:
    """Identify the caller. X-Forwarded-For is honored only behind a trusted proxy."""
    if TRUST_PROXY:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def check_rate_limit(key: str, now: Optional[float] = None) -> tuple[bool, int]:
    """Record a hit for `key`. Returns (allowed, retry_after_seconds)."""
    now = time.monotonic() if now is None else now
    window_start = now - RATE_LIMIT_WINDOW_S
    hits = _hits[key]
    while hits and hits[0] <= window_start:
        hits.popleft()
    if len(hits) >= RATE_LIMIT_MAX:
        return False, max(1, int(hits[0] - window_start) + 1)
    hits.append(now)
    if len(_hits) > _MAX_TRACKED_CLIENTS:
        for stale in [k for k, v in _hits.items() if not v or v[-1] <= window_start]:
            del _hits[stale]
    return True, 0


async def rate_limit(request: Request) -> None:
    """FastAPI dependency for expensive endpoints (query, ingest)."""
    allowed, retry_after = check_rate_limit(client_id(request))
    if not allowed:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Rate limit exceeded: max {RATE_LIMIT_MAX} requests per {RATE_LIMIT_WINDOW_S}s",
            headers={"Retry-After": str(retry_after)},
        )


# ---------------------------------------------------------------------------
# Input / output
# ---------------------------------------------------------------------------
def validate_query(text: str) -> str:
    """Return the cleaned query or raise ValueError. Never alters meaningful characters."""
    cleaned = (text or "").replace("\x00", "").strip()
    if not cleaned:
        raise ValueError("Query cannot be empty")
    if len(cleaned) > MAX_QUERY_LENGTH:
        raise ValueError(f"Query too long (max {MAX_QUERY_LENGTH} characters)")
    return cleaned


_SECRET_PATTERNS = [
    re.compile(r"nvapi-[A-Za-z0-9_-]{20,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{20,}", re.IGNORECASE),
    re.compile(r"password\s*[:=]\s*[^\s,;}{]{4,}", re.IGNORECASE),
]


def sanitize_response(text: str) -> str:
    """Redact anything that looks like a credential from LLM output."""
    if not text:
        return ""
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text


__all__ = [
    "require_api_key",
    "rate_limit",
    "client_id",
    "check_rate_limit",
    "validate_query",
    "sanitize_response",
]
