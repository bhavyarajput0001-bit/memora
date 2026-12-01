# MEMORA — Full Codebase Audit (2026-11-29)

Scope: every backend route/service/parser/connector, the Next.js frontend + its API routes, config, DB, deploy files, and the live site (memora-2k7j.vercel.app).

**Bottom line:** the deployed site is a UI shell over mock data, and the backend pipeline has bugs that stop its headline features (conflicts, graph, multi-document ingest) from working with real data. Fix order: P0 → P1 → P2 → P3.

---

## Pathway map (as it actually runs today)

```
Browser ──► Next.js (Vercel)
   ├─ Ask page ............ setTimeout → same hardcoded "Atlas Sep 26" answer (never calls /query)
   ├─ Dashboard ........... /api/v1/dashboard → hardcoded mock JSON
   ├─ Memory/Timeline/Conflicts/Sources/Graph → /api/v1/... → 404 on prod (no Next route) → silent empty UI / demo fallback
   ├─ Actions ............. hardcoded mockActions
   ├─ /api/v1/query ........ local TF-IDF over an empty in-memory store → "No relevant memories found"
   └─ Upload .............. /api/v1/ingest/file → proxy to MEMORA_BACKEND_URL (unset → 503)

FastAPI backend (never deployed)
   ingest:  read whole file → save → parse → chunk → LLM extract (first+last 4k chars only)
            → embed chunks (result DISCARDED) → persist (LLM-chosen IDs as PKs)
   query:   regex blacklist → HTML-escape query → retrieval (emb cache + TF-IDF refit + LLM rerank)
            → fact lookup by first 3 words → LLM answer from 200-char snippets
   conflicts/detect: crashes (TypeError);  timeline: crashes (missing function)
```

---

## P0 — Security / broken-by-design (do first)

| # | Issue | Where | Fix |
|---|---|---|---|
| 1 | **Live NVIDIA API key committed to a public repo** (3 places at HEAD + 3 commits of history) | `backend/config.py:15`, `LLM_PROVIDER_GUIDE.md:19,74` | Revoke key at NVIDIA now. Remove default, require env var. Optionally purge history (git filter-repo) — revocation is what matters. |
| 2 | `backend/config.py` is dead — shadowed by `backend/config/` package; the two have different defaults (NVIDIA vs Hermes, 120s vs 60s timeout) | `backend/config.py`, `backend/config/__init__.py` | Delete `config.py`; one config module (pydantic-settings) with validated env vars. |
| 3 | No authentication on any endpoint; CORS `*` with `allow_credentials=True`; Gmail app password sent in request body | `app.py`, `routes/connectors.py` | Add auth (Supabase Auth JWT or API key), restrict CORS to the frontend origin, store connector creds server-side. |
| 4 | AppleScript built with f-strings from user values → shell injection via `do shell script` (dormant: not routed yet) | `services/action_executor.py` | Pass values as `osascript` argv (`on run argv`) — never interpolate. |
| 5 | Regex "security" blacklist rejects normal questions. Verified: 6/7 ordinary queries blocked (`"What's the budget (in $)?"`, `"R&D"`, `"Atlas or Orion's launch"`, `"earlier message"`) | `security/middleware.py` | Delete blacklist. ORM params already prevent SQLi; React escapes output. Keep length cap + rate limit by IP. |
| 6 | Query is HTML-escaped *before* retrieval/LLM (`What's` → `What&#x27;s`) — hurts search + cache keys | `query.py:130`, `sanitize_input` | Escape only on render (already done by React). |
| 7 | Rate limit only applies if client sends `user_id` → trivially bypassed; per-process dict | `query.py:119` | Key by IP / auth subject; middleware-level. |

## P1 — Correctness bugs that kill core features

| # | Bug | Where | Effect |
|---|---|---|---|
| 8 | LLM-returned IDs (`ent_001`, `fact_001`, `evt_001`) used as primary keys | `ingestion.py:129,154,194` | **2nd document with LLM extraction → IntegrityError → 500.** Generate IDs server-side. |
| 9 | Re-uploading same file → `file_hash` unique violation → 500; file already written to disk first | `ingestion.py:64`, `models Document.file_hash` | Check hash first; return existing doc (idempotent). Save file after validation/dedupe. |
| 10 | Persist is not atomic with the saved file; parse failure leaves orphan uploads | `ingestion.py` | Write to temp, move on commit. |
| 11 | `detect_conflicts` uses Python `and` on SQL expressions (TypeError), `fact_b_id=row[1]` is the *subject*, `Conflict` has no `id` | `services/conflict.py:48-62` | Rewrite with `and_()`, correct columns, generate IDs; run automatically after ingest. |
| 12 | `get_conflicts` queries `type('D',(),...)` (not a model) + N+1 + crashes if fact missing | `conflict.py:103-106` | Single join query on Fact/Document. |
| 13 | Conflict matching is exact string on subject/object → "Project Atlas" vs "Atlas" never match; "Sep 24" vs "2026-09-24" false conflicts | `conflict.py` | Match on resolved entity IDs; normalize values (dates → ISO) before comparing. |
| 14 | `/api/v1/timeline` calls `retrieval.get_timeline` which doesn't exist → 500 always | `routes/timeline.py:12` | Query `Event` table directly. |
| 15 | Relationships extracted by LLM are never persisted | `ingestion.py` | Persist to `relationships` with entity-ID resolution. |
| 16 | Entities never deduped across documents; "resolve" merges aliases but never deletes/re-points duplicates | `ingestion.py:127`, `entity_resolution.py` | Upsert entities by normalized name+type at ingest; real merge (re-point facts/relationships, delete loser). |
| 17 | Graph co-occurrence reads `chunk.metadata["entities"]` which is never written → edges always empty; also appends duplicate nodes | `entity_resolution.get_entity_graph` | Build graph from `relationships` table. |
| 18 | Docs > 8k chars: extraction sees only first + last 4k chars; middle is lost | `extraction.py:60` | Extract per chunk (batched), merge results. |
| 19 | `model="auto"` hardcoded in every LLM call; `LLM_MODEL_FAST/STRONG` ignored → fails on NVIDIA/OpenRouter | `extraction.py:89`, `query.py:226,391`, `retrieval.py:301` | Use config models (fast for extract/rerank, strong for answers). |
| 20 | LLM rerank: prompt is 1-indexed, code treats as 0-indexed (off-by-one) and only shows 5 candidates then returns only ranked ones → drops 10 of 15 results | `retrieval.py:282-316` | Drop LLM rerank (use a cross-encoder or none); if kept, fix indexing and append unranked. |
| 21 | Fact lookup uses first 3 words of the question (`"What is the"`) as keywords; `intent.subject` always None | `query.py:260-315` | Use extracted query entities → indexed subject lookup via entity IDs. |
| 22 | LLM answer sees only 200 chars per chunk; embeddings only 256 chars of 2000-char chunks | `query.py:449`, `ingestion.py:82`, `embedding_cache.py:64` | Chunk at ~800-1200 chars w/ overlap; embed full chunk (model max 256 *tokens*, not chars); pass full chunks to LLM within token budget. |
| 23 | `_filter_conflicts` hardcodes `"rahul"` and always returns the conflict; prompt has typo `FA TS`, says "use the structured format below" with no format | `query.py` | Remove hack; filter conflicts by query entities; fix prompt, request JSON schema. |
| 24 | `.docx`, `.gif` allowed but no parser | `config ALLOWED_EXTENSIONS`, `parsers/__init__.py` | Add parsers or remove from allowlist. |
| 25 | `documents` list counts entities via `sources_json.contains([doc.id])` but sources store filenames → always 0 | `routes/documents.py:55` | Link entities↔documents via a join table or facts. |

## P1 — Deployment can't work as shipped

| # | Issue | Fix |
|---|---|---|
| 26 | Requirements miss `requests`, `pypdf` (code imports `pypdf`, reqs pin `PyPDF2`), `sentence-transformers`, `Pillow`, `pytesseract` → backend fails to import on a clean install | One `pyproject.toml` with real deps; switch `requests` → `httpx` (already a dep). |
| 27 | Three divergent requirements files; pins (numpy 1.26 / pandas 2.2 / sklearn 1.4) don't install on Python 3.14 (README's version) — resolver fails | Single lock (`uv lock`); drop unused `pandas`, `openpyxl`, `aiohttp`, `aiofiles`, `python-docx`, `gunicorn`. |
| 28 | `Procfile` runs `--reload` in production; Dockerfile Python 3.11 vs README 3.14 | Remove `--reload`; align versions. |
| 29 | SQLite on Render/Vercel = ephemeral disk → data lost on every deploy | Use Supabase Postgres (+ pgvector — migration already defines `VECTOR(384)` but ORM models don't). |
| 30 | Migration SQL and SQLAlchemy models diverge (migration has `users`, `embedding VECTOR`; models don't); no Alembic | Alembic migrations generated from models. |
| 31 | `.env.example` var names don't match code (`MEMORA_DB_URL` vs `MEMORA_DATABASE_URL`, `NVIDIA_API_KEY` vs `MEMORA_LLM_API_KEY`, unused `MEMORA_SECRET_KEY`, rate-limit vars) | Regenerate from the settings class. |
| 32 | `backend/main.py` hand-rolled "Vercel handler" builds a broken Starlette scope; unused | Delete. If deploying on Vercel, export the FastAPI `app` directly (Vercel runs FastAPI natively). |
| 33 | Frontend CSP `connect-src 'self' http://127.0.0.1:8000` | Add the real backend origin (or keep same-origin proxy only). |

## P2 — Performance

| # | Issue | Where | Fix |
|---|---|---|---|
| 34 | All routes `async def` but call blocking code (sync `requests` LLM calls up to 120s × 3 retries, parsing, SQLite) → one ingest freezes the whole server | all routes | Make routes plain `def` (threadpool) or go async end-to-end (`httpx.AsyncClient`, async SQLAlchemy). |
| 35 | Ingest runs synchronously in the request (parse + LLM + embed) | `routes/ingest.py` | Return 202 + job id; process in background worker/queue; poll status. |
| 36 | Embeddings computed at ingest then thrown away; every startup re-embeds the entire corpus | `ingestion.py:79-90`, `embedding_cache.py` | Persist vectors (pgvector column / numpy blob); load or query, never recompute. |
| 37 | New chunks never added to the embedding cache (`add_chunk_embedding` never called) → new docs invisible to semantic search until restart | `embedding_cache.py`, `ingestion.py` | Update cache/index on ingest — or just use pgvector and drop the cache. |
| 38 | Two independent query caches (60s + 120s), never invalidated on ingest → stale answers; cached dict mutated on hit | `query.py`, `embedding_cache.py` | One cache keyed by (query, corpus_version); bump version on ingest. |
| 39 | TF-IDF refits over **all chunks on every query** + lazy-loads `c.document` per chunk (N+1) | `retrieval._tfidf_search` | Postgres full-text search (`tsvector` + GIN) or a persisted BM25 index. |
| 40 | Per-result DB session/query in embedding search; `_get_doc_map` loads every Document per query | `retrieval._cached_embedding_search` | One query `WHERE id IN (...)` joined to documents. |
| 41 | Python loop cosine over every vector | `embedding_cache.cosine_similarity_search` | Matrix op (`M @ q`) or pgvector `<=>` with HNSW index. |
| 42 | Up to 2-3 sequential LLM calls per query (rerank + answer; intent fn exists) | `query.py`, `retrieval.py` | One answer call; stream it (SSE) to the Ask page. |
| 43 | N+1 counts in documents list; `get_conflicts` N+1; `search_entities`/`resolve_entities` load whole tables, O(n²) merge | routes/services | Aggregate queries; indexed `lower(canonical_name)`; blocking-key dedupe. |
| 44 | No pagination caps (`limit` unbounded) | list routes | `Query(le=100)`. |
| 45 | Local sentence-transformers pulls torch (~1-2 GB RAM) — wrong fit for 8 GB Mac and serverless | `embeddings.py` | Use an embeddings API (or `fastembed`/ONNX MiniLM ≈ 100 MB). |
| 46 | Whole upload read into memory before size check | `routes/ingest.py:16` | Check `Content-Length` / stream to disk with cap. |

## P2 — Frontend

| # | Issue | Fix |
|---|---|---|
| 47 | Ask page never calls the backend — `setTimeout` returns the same mock answer for any question | Wire to `/api/v1/query` (streamed). |
| 48 | 6 client paths 404 in prod: `/api?action=stats`, `/api?action=entities`, `/v1/timeline`, `/v1/conflicts`, `/v1/memory/facts`, `/v1/sources`, `/v1/memory/graph` | One catch-all proxy `app/api/[...path]/route.ts` → `MEMORA_BACKEND_URL`; delete mock routes. |
| 49 | Response shapes inconsistent (events route returns `{success,data:{events}}`, client expects `{events}`; client wraps again in `{data}`) | Generate types from FastAPI OpenAPI (`openapi-typescript`), single `request<T>`. |
| 50 | `request()` swallows every error → pages silently render empty or fall back to demo data | Surface errors via existing `ErrorProvider`/toasts; show empty states honestly. |
| 51 | Dashboard fires 5 requests (consolidated + 4 fallbacks) | One `/dashboard` backend endpoint. |
| 52 | Hardcoded demo data in Ask, Actions, Graph, Memory pages | Remove; drive from API. |
| 53 | `typescript.ignoreBuildErrors: true` | Turn off; fix errors. |
| 54 | Every page is client-rendered; no data caching | Server components for initial data, or SWR/React Query for client caching + revalidation on ingest. |
| 55 | `/api/health` hardcodes `demo_mode: true` | Proxy real backend health. |
| 56 | Dead UI code: `CursorGlow`/`CursorEffect` (not mounted; CursorGlow sets state on every mousemove), calendar components | Delete. |

## P3 — Repo hygiene

- 20 status/report `.md` files at root (`FINAL_REPORT`, `UPGRADE_COMPLETE`, `UI_OPTIMIZATION_V2`, …) → keep `README.md` + `docs/`.
- 7 versions of `scripts/import_timetable*` → keep one.
- `tests/` = 10 ad-hoc security scripts + 1 eval; no real unit/integration tests for ingest → query → conflicts. Add pytest integration tests on a temp DB with a stub LLM.
- Dead code: `retrieval_v2.py`, `backend/main.py`, `config.py`, `services/actions.py` "execute" just echoes params, `_understand_intent`, `_analyze_temporal` stub, `Trace` table never written.
- No lint/CI: add ruff + mypy + `next lint` + GitHub Actions.
- Duplicate endpoints: `/memory/documents`, `/sources`, `/documents` all list documents.

---

## Recommended target architecture (lean, fits 8 GB + free tiers)

- **DB:** Supabase Postgres + pgvector (HNSW) + `tsvector` FTS → replaces SQLite, in-memory cache, TF-IDF refits.
- **Backend:** FastAPI on Vercel (native Python) or Render; `httpx.AsyncClient`; ingest as background job; one settings module; auth via Supabase JWT.
- **Retrieval:** hybrid = pgvector top-k ∪ FTS top-k → reciprocal-rank fusion → one LLM answer call (streamed).
- **Extraction:** per-chunk, JSON-schema output, server-side IDs, entity upsert, auto conflict detection on normalized values.
- **Frontend:** single proxy route, generated types, real Ask wiring, no mocks.

Suggested sequence: (1) revoke key + delete dead config → (2) fix deps so backend boots → (3) P1 ingest/conflict bugs with integration tests → (4) Postgres/pgvector + deploy backend → (5) frontend proxy + Ask wiring → (6) perf items.

---

## Progress

**P0 — done** (PR #1, `fix/p0-security`): items 1–7, plus deps/boot fixes 26–28, 31.

**P1/P2 core pipeline — done** (`fix/core-pipeline`):
- Ingest: server-side IDs (8), hash dedupe before saving the file (9), file removed if persist fails (10), relationships persisted (15), cross-document entity upsert by normalized name/alias (16), whole-document batched extraction (18), configured models instead of `"auto"` (19), `.docx`/`.gif` still allowlisted without parsers (24 — open).
- Conflicts rewritten: correct pairs, server IDs, single-valued predicates only, date/text normalization, auto-run on ingest, two-query listing, resolve marks winner/loser (11–13). Rahul hack and prompt typos gone (23).
- Timeline reads `Event` (14); graph built from relationships + linking facts (17); entity resolution really merges (16); document counts via `document_entities` (25).
- Retrieval: one in-memory index, persisted embeddings with backfill, matrix cosine, TF-IDF fit once per corpus version, RRF fusion, no LLM rerank, cache keyed by index version (20, 22, 36–41). Fact lookup via entities named in the question (21). One LLM answer call, extractive fallback when the LLM is down (42).
- Routes: blocking handlers are sync (threadpool) (34); N+1s removed and limits capped (40, 43, 44); upload size checked while reading (46); embeddings default to API backend when configured (45).
- Frontend: single streaming proxy `app/api/[...path]` replaces all mock routes (48, 55); typed client surfaces errors (49, 50); Ask page wired to `/api/v1/query` (47); dashboard is one call (51); graph demo fallback removed (52 — Actions page still mock); CSP tightened (33); calendar CRUD backed by `/api/v1/events`.

**Jobs, connectors, actions — done** (`feat/jobs-connectors-actions`):
- Background ingestion (35): uploads return 202 + job; one worker thread; crash-interrupted jobs re-queued on startup; `?wait=true` for serverless/scripts; upload dialog shows per-file progress.
- Connectors now ingest: fetched Gmail/Calendar/Notes items are queued as documents (dedupe makes re-runs cheap); Gmail auto-connects; app password used once and dropped.
- Actions page on real data (52): suggestions from upcoming deadlines and unresolved conflicts, approve → run; reminders become timeline events, summaries run the query pipeline, emails are drafts only.
- `ignoreBuildErrors` removed and all type errors fixed (53).

**Still open:** 29–30 (Postgres/pgvector + Alembic — needs a database provisioned), 54, 56, P3 hygiene.
