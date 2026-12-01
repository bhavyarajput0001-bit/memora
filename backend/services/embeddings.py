"""MEMORA embeddings — OpenAI-compatible API or local sentence-transformers.

`available()` is checked once; when no backend works, callers fall back to
keyword search instead of retrying (and logging) on every request.
"""
import logging
import time
from typing import Optional

import httpx
import numpy as np

from backend.config import EMBEDDING_ENABLED
from backend.config.embeddings import (
    EMBEDDING_API_BASE_URL,
    EMBEDDING_API_KEY,
    EMBEDDING_API_MODEL,
    EMBEDDING_BACKEND,
    EMBEDDING_BATCH_SIZE,
    EMBEDDING_DIM,
    EMBEDDING_MODEL,
)

logger = logging.getLogger(__name__)

# Characters per text sent to the model. Local MiniLM truncates at 256 tokens itself.
MAX_CHARS = 2000

_model = None
_available: Optional[bool] = None


def _backend() -> str:
    if EMBEDDING_BACKEND == "api" or (EMBEDDING_BACKEND == "auto" and EMBEDDING_API_BASE_URL):
        return "api"
    return "local"


def available() -> bool:
    """True if embeddings can be produced. Result is cached after the first check."""
    global _available
    if _available is not None:
        return _available
    if not EMBEDDING_ENABLED:
        _available = False
    elif _backend() == "api":
        _available = bool(EMBEDDING_API_BASE_URL)
        if not _available:
            logger.warning("MEMORA_EMBEDDING_BACKEND=api but MEMORA_EMBEDDING_API_BASE_URL is unset; using keyword search only")
    else:
        try:
            _get_local_model()
            _available = True
        except Exception as e:  # ImportError when sentence-transformers isn't installed
            logger.warning("Local embeddings unavailable (%s); using keyword search only", e)
            _available = False
    return _available


def dim() -> int:
    if _backend() == "local" and _model is not None:
        return int(_model.get_sentence_embedding_dimension())
    return EMBEDDING_DIM


def _get_local_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer
        t0 = time.time()
        _model = SentenceTransformer(EMBEDDING_MODEL, device="cpu")
        logger.info("Embedding model %s loaded in %.1fs", EMBEDDING_MODEL, time.time() - t0)
    return _model


def _normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (m / norms).astype(np.float32)


def _encode_api(texts: list[str]) -> np.ndarray:
    headers = {"Content-Type": "application/json"}
    if EMBEDDING_API_KEY:
        headers["Authorization"] = f"Bearer {EMBEDDING_API_KEY}"
    url = f"{EMBEDDING_API_BASE_URL.rstrip('/')}/embeddings"
    rows: list[np.ndarray] = []
    with httpx.Client(timeout=30) as client:
        for i in range(0, len(texts), EMBEDDING_BATCH_SIZE):
            batch = texts[i : i + EMBEDDING_BATCH_SIZE]
            resp = client.post(url, headers=headers, json={"model": EMBEDDING_API_MODEL, "input": batch})
            resp.raise_for_status()
            items = sorted(resp.json().get("data", []), key=lambda d: d.get("index", 0))
            if len(items) != len(batch):
                raise RuntimeError(f"Embedding API returned {len(items)} vectors for {len(batch)} inputs")
            rows.extend(np.asarray(it["embedding"], dtype=np.float32) for it in items)
    return _normalize(np.vstack(rows))


def encode_batch(texts: list[str]) -> np.ndarray:
    """Encode texts into L2-normalized vectors, shape (N, dim). Raises if unavailable."""
    if not texts:
        return np.zeros((0, dim()), dtype=np.float32)
    if not available():
        raise RuntimeError("Embeddings unavailable")
    texts = [(t or "")[:MAX_CHARS] for t in texts]
    if _backend() == "api":
        return _encode_api(texts)
    model = _get_local_model()
    return model.encode(texts, convert_to_numpy=True, normalize_embeddings=True, batch_size=EMBEDDING_BATCH_SIZE).astype(np.float32)


def encode_single(text: str) -> np.ndarray:
    return encode_batch([text])[0]


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    norm_a, norm_b = np.linalg.norm(a), np.linalg.norm(b)
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return float(np.dot(a, b) / (norm_a * norm_b))
