"""MEMORA hybrid retrieval: dense vectors + TF-IDF keywords, fused by reciprocal rank.

One in-process index holds every chunk. It loads once (backfilling missing
embeddings into the DB), grows incrementally on ingest, and bumps `version` on
every change so result caches can never go stale. Dense search is a single
matrix multiply; the TF-IDF matrix is refit only when the corpus changes.
"""
import logging
import threading
from collections import OrderedDict
from typing import Optional

import numpy as np

from backend.db import get_session
from backend.models import Chunk, Document, Entity
from backend.utils import normalize_name

logger = logging.getLogger(__name__)

RRF_K = 60
DENSE_MIN_SCORE = 0.2
SPARSE_MIN_SCORE = 0.02
CACHE_SIZE = 256
SNIPPET_CHARS = 1500


class SearchIndex:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.loaded = False
        self.version = 0
        self._rows: list[dict] = []
        self._vectors: Optional[np.ndarray] = None
        self._tfidf = None
        self._tfidf_matrix = None
        self._tfidf_version = -1
        self._entities: list[tuple[str, str]] = []
        self._entities_version = -1
        self._cache: OrderedDict = OrderedDict()

    # -- lifecycle ----------------------------------------------------------
    def invalidate(self) -> None:
        with self._lock:
            self.loaded = False
            self._bump()

    def _bump(self) -> None:
        self.version += 1
        self._cache.clear()

    def ensure_loaded(self) -> None:
        if self.loaded:
            return
        with self._lock:
            if not self.loaded:
                self._load()

    def _load(self) -> None:
        with get_session() as db:
            rows = (
                db.query(Chunk.id, Chunk.document_id, Chunk.text, Chunk.page, Chunk.section, Chunk.metadata_json,
                         Document.filename, Document.source_type)
                .join(Document, Document.id == Chunk.document_id)
                .order_by(Chunk.document_id, Chunk.position)
                .all()
            )
        self._rows = [
            {"id": r.id, "document_id": r.document_id, "text": r.text, "page": r.page, "section": r.section,
             "filename": r.filename, "source_type": r.source_type,
             "embedding": (r.metadata_json or {}).get("embedding")}
            for r in rows
        ]
        self._vectors = self._build_vectors(self._rows, backfill=True)
        for row in self._rows:
            row.pop("embedding", None)
        self.loaded = True
        self._bump()
        logger.info("Search index loaded: %d chunks, dense=%s", len(self._rows), self._vectors is not None)

    def _build_vectors(self, rows: list[dict], backfill: bool) -> Optional[np.ndarray]:
        from backend.services import embeddings
        if not rows or not embeddings.available():
            return None
        dim = embeddings.dim()
        missing = [i for i, r in enumerate(rows) if not r.get("embedding") or len(r["embedding"]) != dim]
        if missing:
            try:
                fresh = embeddings.encode_batch([rows[i]["text"] for i in missing])
            except Exception as e:
                logger.warning("Embedding %d chunks failed, dense search disabled: %s", len(missing), e)
                return None
            for j, i in enumerate(missing):
                rows[i]["embedding"] = fresh[j].tolist()
            if backfill:
                self._persist_embeddings({rows[i]["id"]: rows[i]["embedding"] for i in missing})
        return np.asarray([r["embedding"] for r in rows], dtype=np.float32)

    @staticmethod
    def _persist_embeddings(by_id: dict[str, list]) -> None:
        with get_session() as db:
            for chunk in db.query(Chunk).filter(Chunk.id.in_(list(by_id))).all():
                chunk.metadata_json = {**(chunk.metadata_json or {}), "embedding": [round(float(x), 6) for x in by_id[chunk.id]]}
            db.commit()
        logger.info("Backfilled embeddings for %d chunks", len(by_id))

    def add_chunks(self, rows: list[dict]) -> None:
        """Append freshly ingested chunks (called after the ingest transaction commits)."""
        if not rows:
            return
        with self._lock:
            if not self.loaded:
                self._load()  # the new rows are already in the DB
                return
            rows = [dict(r) for r in rows]
            dense_active = self._vectors is not None or not self._rows
            new_vectors = self._build_vectors(rows, backfill=True) if dense_active else None
            for r in rows:
                r.pop("embedding", None)
            if not self._rows:
                self._vectors = new_vectors
            elif self._vectors is not None:
                # Rows and vectors must stay aligned: if the new batch can't be embedded, go keyword-only.
                self._vectors = np.vstack([self._vectors, new_vectors]) if new_vectors is not None else None
            self._rows.extend(rows)
            self._bump()

    # -- search -------------------------------------------------------------
    def search(self, query: str, limit: int = 8, source_type: Optional[str] = None) -> list[dict]:
        self.ensure_loaded()
        key = (query.strip().lower(), limit, source_type, self.version)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return [dict(r) for r in self._cache[key]]
            rows, vectors = self._rows, self._vectors
        if not rows:
            return []

        allowed = None
        if source_type:
            allowed = np.array([r["source_type"] == source_type for r in rows])
            if not allowed.any():
                return []

        pool = max(limit * 4, 20)
        dense = self._dense(query, vectors, allowed, pool)
        sparse = self._sparse(query, rows, allowed, pool)

        fused: dict[int, float] = {}
        for ranking in (dense, sparse):
            for rank, (i, _) in enumerate(ranking):
                fused[i] = fused.get(i, 0.0) + 1.0 / (RRF_K + rank + 1)
        dense_s, sparse_s = dict(dense), dict(sparse)
        best = sorted(fused, key=fused.get, reverse=True)[:limit]
        top = max(fused.values()) if fused else 1.0

        results = []
        for i in best:
            r = rows[i]
            results.append({
                "type": "chunk",
                "id": r["id"],
                "document_id": r["document_id"],
                "filename": r["filename"],
                "source_type": r["source_type"],
                "page": r["page"],
                "section": r["section"],
                "text": r["text"][:SNIPPET_CHARS],
                "score": round(fused[i] / top, 4),
                "dense_score": round(dense_s[i], 4) if i in dense_s else None,
                "keyword_score": round(sparse_s[i], 4) if i in sparse_s else None,
            })
        with self._lock:
            self._cache[key] = results
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return [dict(r) for r in results]

    def _dense(self, query: str, vectors, allowed, pool: int) -> list[tuple[int, float]]:
        if vectors is None:
            return []
        from backend.services import embeddings
        try:
            q = embeddings.encode_single(query)
        except Exception as e:
            logger.warning("Query embedding failed: %s", e)
            return []
        sims = vectors @ q
        if allowed is not None:
            sims = np.where(allowed, sims, -1.0)
        return _top(sims, pool, DENSE_MIN_SCORE)

    def _sparse(self, query: str, rows: list[dict], allowed, pool: int) -> list[tuple[int, float]]:
        from sklearn.feature_extraction.text import TfidfVectorizer
        with self._lock:
            if self._tfidf_version != self.version or self._tfidf is None:
                vec = TfidfVectorizer(sublinear_tf=True, ngram_range=(1, 2), stop_words="english",
                                      max_features=100_000, min_df=1)
                try:
                    self._tfidf_matrix = vec.fit_transform([r["text"] for r in rows])
                    self._tfidf = vec
                except ValueError:  # empty vocabulary (e.g. only stop words)
                    self._tfidf, self._tfidf_matrix = None, None
                self._tfidf_version = self.version
            vec, matrix = self._tfidf, self._tfidf_matrix
        if vec is None:
            return []
        sims = (matrix @ vec.transform([query]).T).toarray().ravel()
        if allowed is not None:
            sims = np.where(allowed, sims, 0.0)
        return _top(sims, pool, SPARSE_MIN_SCORE)

    # -- entities -----------------------------------------------------------
    def match_entities(self, text: str) -> list[str]:
        """Canonical names of known entities (or their aliases) mentioned in `text`."""
        with self._lock:
            if self._entities_version != self.version:
                with get_session() as db:
                    pairs = []
                    for e in db.query(Entity.canonical_name, Entity.aliases_json).all():
                        for name in [e.canonical_name, *(e.aliases_json or [])]:
                            key = normalize_name(name)
                            if len(key) >= 3:
                                pairs.append((key, e.canonical_name))
                self._entities = sorted(pairs, key=lambda p: -len(p[0]))
                self._entities_version = self.version
            entities = self._entities
        haystack = f" {normalize_name(text)} "
        seen: list[str] = []
        for key, canonical in entities:
            if f" {key} " in haystack and canonical not in seen:
                seen.append(canonical)
        return seen

    def stats(self) -> dict:
        return {
            "loaded": self.loaded,
            "chunks": len(self._rows),
            "dense": self._vectors is not None,
            "version": self.version,
            "cached_queries": len(self._cache),
        }


def _top(scores: np.ndarray, k: int, min_score: float) -> list[tuple[int, float]]:
    if scores.size == 0:
        return []
    k = min(k, scores.size)
    idx = np.argpartition(-scores, k - 1)[:k]
    idx = idx[np.argsort(-scores[idx])]
    return [(int(i), float(scores[i])) for i in idx if scores[i] >= min_score]


index = SearchIndex()


def warmup_cache() -> int:
    index.ensure_loaded()
    return index.stats()["chunks"]


def hybrid_search(query: str, limit: int = 10, source_type: Optional[str] = None, **_ignored) -> list[dict]:
    """Backwards-compatible entry point."""
    return index.search(query, limit=limit, source_type=source_type)


def get_cache_info() -> dict:
    return index.stats()
