"""End-to-end pipeline tests over HTTP with a stub LLM (no network).

Each test maps to a bug from AUDIT.md: ID collisions, duplicate uploads, dead
conflict detection, missing timeline, stale search, truncated extraction, etc.
"""
import json

import numpy as np
import pytest

DOC1 = (
    "Project Atlas kickoff notes.\n\n"
    "The Atlas demo is on September 24, 2026. Rahul works on Project Atlas and owns the demo prep."
)
DOC2 = "Message from Rahul: the Atlas demo moved to 2026-09-26 because the venue changed."
DOC3 = "Atlas status note: demo date confirmed as Sep 26, 2026."


def _reply(content) -> dict:
    return {"choices": [{"message": {"content": content if isinstance(content, str) else json.dumps(content)}}]}


def stub_extraction(messages, **kwargs):
    """Mimics an LLM that reuses the same IDs for every document (the old collision trigger)."""
    text = messages[-1]["content"]
    out = {"entities": [], "facts": [], "relationships": [], "events": []}
    if "September 24, 2026" in text:
        out["entities"] = [
            {"id": "ent_001", "name": "Project Atlas", "type": "PROJECT", "aliases": ["Atlas"], "confidence": 0.95},
            {"id": "ent_002", "name": "Rahul", "type": "PERSON", "confidence": 0.9},
        ]
        out["facts"] = [
            {"id": "fact_001", "subject": "Project Atlas", "predicate": "has_deadline", "object": "September 24, 2026",
             "snippet": "The Atlas demo is on September 24, 2026."},
            {"id": "fact_002", "subject": "Rahul", "predicate": "works_on", "object": "Project Atlas"},
        ]
        out["relationships"] = [{"subject": "Rahul", "predicate": "works_on", "object": "Project Atlas"}]
        out["events"] = [{"title": "Atlas demo", "start_at": "2026-09-24T10:00:00"}]
    if "moved to 2026-09-26" in text:
        out["entities"] = [{"id": "ent_001", "name": "Atlas", "type": "PROJECT", "confidence": 0.9}]
        out["facts"] = [{"id": "fact_001", "subject": "Atlas", "predicate": "has_deadline", "object": "2026-09-26"}]
    if "Sep 26, 2026" in text:
        out["entities"] = [{"name": "the Atlas", "type": "PROJECT"}]
        out["facts"] = [{"subject": "Atlas", "predicate": "has_deadline", "object": "Sep 26, 2026"}]
    if "MIDDLE-MARKER" in text:
        out["entities"] = [{"name": "Zephyr Initiative", "type": "PROJECT"}]
    return _reply(out)


def stub_answer(messages, **kwargs):
    prompt = messages[-1]["content"]
    assert "[S1]" in prompt
    return _reply("The Atlas demo is on 2026-09-26 [S1]; an older note said September 24 [S2].")


@pytest.fixture
def fresh(monkeypatch):
    """Empty database + index + caches, stub LLM."""
    from backend.db import engine
    from backend.models import Base
    from backend.services import extraction, query, retrieval
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    retrieval.index.invalidate()
    query.clear_cache()
    monkeypatch.setattr(extraction, "chat", stub_extraction)
    monkeypatch.setattr(query, "chat", stub_answer)
    yield
    retrieval.index.invalidate()
    query.clear_cache()


def upload(client, auth, name, text):
    r = client.post("/api/v1/ingest/file?wait=true", headers=auth, files={"file": (name, text.encode(), "text/plain")})
    assert r.status_code == 200, r.text
    return r.json()


def test_second_document_no_id_collision_and_entities_merge(client, auth, fresh):
    a = upload(client, auth, "notes.txt", DOC1)
    b = upload(client, auth, "rahul.txt", DOC2)
    assert a["document_id"] != b["document_id"]
    entities = client.get("/api/v1/memory/entities", headers=auth).json()["entities"]
    names = sorted(e["name"] for e in entities)
    assert names == ["Project Atlas", "Rahul"]  # "Atlas" merged into "Project Atlas" via alias
    atlas = next(e for e in entities if e["name"] == "Project Atlas")
    assert set(atlas["sources"]) == {a["document_id"], b["document_id"]}
    facts = client.get("/api/v1/memory/facts", headers=auth).json()["facts"]
    assert {f["subject"] for f in facts if f["predicate"] == "has_deadline"} == {"Project Atlas"}


def test_duplicate_upload_is_idempotent(client, auth, fresh):
    from backend.config import UPLOAD_DIR
    first = upload(client, auth, "notes.txt", DOC1)
    files_before = len(list(UPLOAD_DIR.iterdir()))
    again = upload(client, auth, "copy-of-notes.txt", DOC1)
    assert again["duplicate"] is True and again["document_id"] == first["document_id"]
    assert len(list(UPLOAD_DIR.iterdir())) == files_before
    assert client.get("/api/v1/memory", headers=auth).json()["total_documents"] == 1


def test_conflict_detected_on_ingest_with_normalized_values(client, auth, fresh):
    upload(client, auth, "notes.txt", DOC1)
    second = upload(client, auth, "rahul.txt", DOC2)
    assert second["conflicts_detected"] == 1
    third = upload(client, auth, "status.txt", DOC3)  # same date as DOC2, different format
    assert third.get("conflicts_detected", 0) == 1  # conflicts only with DOC1's Sep 24

    conflicts = client.get("/api/v1/conflicts", headers=auth).json()["conflicts"]
    assert len(conflicts) == 2
    c = conflicts[0]
    assert c["subject"] == "Project Atlas" and c["predicate"] == "has_deadline"
    assert {c["fact_a"]["source"], c["fact_b"]["source"]} <= {"notes.txt", "rahul.txt", "status.txt"}
    assert c["resolution"] == "likely_superseded"
    # works_on is multi-valued: never a conflict
    assert all(x["predicate"] != "works_on" for x in conflicts)


def test_resolve_conflict_supersedes_loser(client, auth, fresh):
    upload(client, auth, "notes.txt", DOC1)
    upload(client, auth, "rahul.txt", DOC2)
    c = client.get("/api/v1/conflicts", headers=auth).json()["conflicts"][0]
    keep = "keep_a" if c["fact_a"]["value"] == "2026-09-26" else "keep_b"
    r = client.post(f"/api/v1/conflicts/{c['id']}/resolve", headers=auth, json={"resolution": keep})
    assert r.status_code == 200
    assert client.get("/api/v1/conflicts", headers=auth).json()["count"] == 0
    facts = {f["object"]: f for f in client.get("/api/v1/memory/facts", headers=auth).json()["facts"]}
    assert facts["September 24, 2026"]["status"] == "superseded"
    assert client.post(f"/api/v1/conflicts/{c['id']}/resolve", headers=auth,
                       json={"resolution": "nonsense"}).status_code == 400
    # a full rescan must not resurrect it
    assert client.post("/api/v1/conflicts/detect", headers=auth).json()["new_conflicts_detected"] == 0


def test_timeline_returns_extracted_events(client, auth, fresh):
    upload(client, auth, "notes.txt", DOC1)
    r = client.get("/api/v1/timeline?days=3650", headers=auth)
    assert r.status_code == 200
    events = r.json()["events"]
    assert [e["title"] for e in events] == ["Atlas demo"]
    assert events[0]["date"] == "2026-09-24" and events[0]["source"] == "notes.txt"


def test_new_upload_is_searchable_immediately_and_invalidates_cache(client, auth, fresh):
    upload(client, auth, "notes.txt", DOC1)
    first = client.post("/api/v1/query", headers=auth, json={"query": "When is the venue change?"}).json()
    assert all(s["filename"] != "rahul.txt" for s in first["sources"])
    upload(client, auth, "rahul.txt", DOC2)
    second = client.post("/api/v1/query", headers=auth, json={"query": "When is the venue change?"}).json()
    assert second["cached"] is False
    assert second["sources"][0]["filename"] == "rahul.txt"


def test_query_answer_is_grounded_with_sources_facts_conflicts(client, auth, fresh):
    upload(client, auth, "notes.txt", DOC1)
    upload(client, auth, "rahul.txt", DOC2)
    r = client.post("/api/v1/query", headers=auth, json={"query": "When is the Atlas demo?"}).json()
    assert r["status"] == "conflicting"
    assert "[S1]" in r["answer"]
    assert r["entities"] == ["Project Atlas"]
    assert {s["filename"] for s in r["sources"]} == {"notes.txt", "rahul.txt"}
    assert any(f["predicate"] == "has_deadline" for f in r["facts"])
    assert len(r["conflicts"]) == 1
    again = client.post("/api/v1/query", headers=auth, json={"query": "when is the atlas demo?"}).json()
    assert again["cached"] is True


def test_no_evidence_skips_llm(client, auth, fresh, monkeypatch):
    from backend.services import query
    monkeypatch.setattr(query, "chat", lambda *a, **k: pytest.fail("LLM should not be called"))
    r = client.post("/api/v1/query", headers=auth, json={"query": "anything at all?"}).json()
    assert r["status"] == "insufficient_evidence"


def test_llm_down_still_ingests_and_answers_extractively(client, auth, fresh, monkeypatch):
    from backend.llm import LLMError
    from backend.services import extraction, query

    def down(*a, **k):
        raise LLMError("LLM unreachable")

    monkeypatch.setattr(extraction, "chat", down)
    monkeypatch.setattr(query, "chat", down)
    doc = upload(client, auth, "notes.txt", DOC1)
    assert doc["chunks_created"] >= 1 and doc["facts_extracted"] == 0
    assert doc["extraction_errors"]
    r = client.post("/api/v1/query", headers=auth, json={"query": "Atlas demo date"}).json()
    assert r["status"] == "extractive"
    assert "notes.txt" in r["answer"]


def test_long_document_extracts_middle_and_all_batches(client, auth, fresh, monkeypatch):
    from backend.services import extraction
    calls = []

    def counting(messages, **k):
        calls.append(messages[-1]["content"])
        return stub_extraction(messages, **k)

    monkeypatch.setattr(extraction, "chat", counting)
    filler = "\n\n".join(f"Paragraph {i}. " + "Routine status update with no notable content. " * 12 for i in range(40))
    text = filler + "\n\nMIDDLE-MARKER: the Zephyr Initiative launched.\n\n" + filler
    doc = upload(client, auth, "long.txt", text)
    assert len(calls) > 2  # whole document, not just the head and tail
    assert any("MIDDLE-MARKER" in c for c in calls)
    assert doc["entities_found"] == 1
    hits = client.post("/api/v1/documents/search", headers=auth, json={"query": "Zephyr Initiative launched"}).json()
    assert hits["results"][0]["document_id"] == doc["document_id"]


def test_graph_has_relationship_edges(client, auth, fresh):
    upload(client, auth, "notes.txt", DOC1)
    g = client.get("/api/v1/memory/graph", headers=auth).json()
    labels = {n["id"]: n["label"] for n in g["nodes"]}
    assert set(labels.values()) == {"Project Atlas", "Rahul"}
    assert any(labels[l["source"]] == "Rahul" and labels[l["target"]] == "Project Atlas" and l["type"] == "works_on"
               for l in g["links"])


def test_documents_list_counts(client, auth, fresh):
    doc = upload(client, auth, "notes.txt", DOC1)
    listing = client.get("/api/v1/documents", headers=auth).json()
    row = listing["documents"][0]
    assert row["id"] == doc["document_id"]
    assert row["fact_count"] == 2 and row["entity_count"] == 2 and row["chunk_count"] >= 1
    assert client.get("/api/v1/sources", headers=auth).json()["sources"][0]["id"] == doc["document_id"]


def test_dashboard_single_call(client, auth, fresh):
    upload(client, auth, "notes.txt", DOC1)
    upload(client, auth, "rahul.txt", DOC2)
    d = client.get("/api/v1/memory/dashboard?days=3650", headers=auth).json()
    assert d["stats"]["total_documents"] == 2 and d["stats"]["unresolved_conflicts"] == 1
    assert len(d["conflicts"]) == 1 and len(d["events"]) == 1


def test_rejects_bad_uploads(client, auth, fresh):
    r = client.post("/api/v1/ingest/file", headers=auth, files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    assert r.status_code == 400
    r = client.post("/api/v1/ingest/file", headers=auth, files={"file": ("empty.txt", b"", "text/plain")})
    assert r.status_code == 400


def test_entity_resolution_merges_existing_duplicates(client, auth, fresh):
    from backend.db import get_session
    from backend.models import Entity, Fact
    upload(client, auth, "notes.txt", DOC1)
    with get_session() as db:
        doc_id = db.query(Fact.source_id).first()[0]
        db.add(Entity(id="ent_dupe", canonical_name="ATLAS", entity_type="PROJECT", aliases_json=[], sources_json=[doc_id]))
        db.add(Fact(id="fact_dupe", subject="ATLAS", predicate="has_status", object="on track", source_id=doc_id))
        db.commit()
    result = client.post("/api/v1/graph/resolve", headers=auth).json()["result"]
    assert result["merged"] == 1
    facts = client.get("/api/v1/memory/facts?subject=Project%20Atlas", headers=auth).json()["facts"]
    assert any(f["predicate"] == "has_status" for f in facts)


# --- dense retrieval path with a deterministic fake embedder ----------------
def _fake_encode(texts):
    vecs = []
    for t in texts:
        v = np.zeros(64, dtype=np.float32)
        for word in t.lower().split():
            v[hash(word.strip(".,:")) % 64] += 1.0
        n = np.linalg.norm(v)
        vecs.append(v / n if n else v)
    return np.vstack(vecs)


def test_dense_embeddings_persisted_and_used(client, auth, fresh, monkeypatch):
    from backend.db import get_session
    from backend.models import Chunk
    from backend.services import embeddings, retrieval
    monkeypatch.setattr(embeddings, "available", lambda: True)
    monkeypatch.setattr(embeddings, "dim", lambda: 64)
    monkeypatch.setattr(embeddings, "encode_batch", _fake_encode)
    monkeypatch.setattr(embeddings, "encode_single", lambda t: _fake_encode([t])[0])
    retrieval.index.invalidate()

    doc = upload(client, auth, "notes.txt", DOC1)
    assert doc["embedded"] is True
    with get_session() as db:
        emb = db.query(Chunk).first().metadata_json["embedding"]
    assert len(emb) == 64
    retrieval.index.invalidate()  # reload from DB: must reuse stored vectors
    hits = retrieval.index.search("Atlas demo September", limit=3)
    assert hits and hits[0]["dense_score"] is not None
    assert retrieval.index.stats()["dense"] is True


def test_chunker_respects_max_size():
    from backend.services.chunker import chunk_text
    giant = "A sentence that keeps going. " * 400 + "\n\n" + "x" * 5000
    chunks = chunk_text(giant, {"pages": [{"page": 1, "text": giant}]}, max_chunk_chars=1000)
    assert chunks and all(len(c["text"]) <= 1000 for c in chunks)
    assert "".join(c["text"] for c in chunks).count("x") == 5000


def test_manual_events_crud(client, auth, fresh):
    created = client.post("/api/v1/events", headers=auth, json={
        "title": "Dentist", "date": "2026-12-03", "time": "09:30", "location": "", "description": "checkup"})
    assert created.status_code == 201, created.text
    ev = created.json()
    assert ev["time"] == "09:30" and ev["date"] == "2026-12-03"
    timeline = client.get("/api/v1/timeline?days=3650", headers=auth).json()["events"]
    assert [e["title"] for e in timeline] == ["Dentist"] and timeline[0]["filename"] == "Manual entries"
    updated = client.put(f"/api/v1/events/{ev['id']}", headers=auth, json={"title": "Dentist (moved)", "date": "2026-12-04", "time": ""})
    assert updated.status_code == 200 and updated.json()["date"] == "2026-12-04"
    assert client.delete(f"/api/v1/events/{ev['id']}", headers=auth).status_code == 200
    assert client.delete(f"/api/v1/events/{ev['id']}", headers=auth).status_code == 404
    assert client.post("/api/v1/events", headers=auth, json={"title": "x", "date": "tomorrow"}).status_code == 422


# --- background jobs ------------------------------------------------------
def _poll(client, auth, job_id, timeout=10.0):
    import time
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/v1/ingest/jobs/{job_id}", headers=auth).json()
        if job["status"] in ("done", "duplicate", "failed"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish")


def test_upload_is_queued_and_completes_in_background(client, auth, fresh):
    r = client.post("/api/v1/ingest/file", headers=auth, files={"file": ("notes.txt", DOC1.encode(), "text/plain")})
    assert r.status_code == 202
    job = _poll(client, auth, r.json()["job_id"])
    assert job["status"] == "done" and job["result"]["chunks_created"] >= 1
    assert client.get("/api/v1/ingest/jobs", headers=auth).json()["jobs"][0]["job_id"] == job["job_id"]
    again = client.post("/api/v1/ingest/file", headers=auth, files={"file": ("copy.txt", DOC1.encode(), "text/plain")})
    assert again.status_code == 200 and again.json()["status"] == "duplicate"


def test_interrupted_jobs_are_recovered(client, auth, fresh):
    from backend.db import get_session
    from backend.models import IngestJob
    from backend.services import jobs
    jobs.PENDING_DIR.mkdir(parents=True, exist_ok=True)
    pending = jobs.PENDING_DIR / "job_crash_rahul.txt"
    pending.write_bytes(DOC2.encode())
    with get_session() as db:
        db.add(IngestJob(id="job_crash", filename="rahul.txt", status="processing", pending_path=str(pending)))
        db.commit()
    assert jobs.recover() == 1
    job = _poll(client, auth, "job_crash")
    assert job["status"] == "done" and not pending.exists()


def test_failed_job_reports_error(client, auth, fresh, monkeypatch):
    from backend.services import ingestion

    def boom(*a, **k):
        raise RuntimeError("parser exploded")

    monkeypatch.setattr(ingestion, "ingest_file", boom)
    r = client.post("/api/v1/ingest/file?wait=true", headers=auth, files={"file": ("x.txt", b"hello", "text/plain")})
    assert r.status_code == 422 and "RuntimeError" in r.json()["detail"]


def test_connectors_queue_fetched_items(client, auth, fresh, monkeypatch):
    from backend.api.routes import connectors as routes
    from backend.services import jobs

    class FakeNotes:
        def fetch(self, limit=100):
            return [
                {"filename": "note_Atlas.txt", "title": "Atlas", "full_text": DOC2},
                {"filename": "note_Empty.txt", "title": "Empty", "full_text": "  "},
            ]

    class FakeCalendar:
        def fetch(self):
            return [{"filename": "event_Demo.ics", "title": "Demo", "full_text": "Event: Atlas demo\nStart: 2026-09-26"}]

    mgr = routes.get_connector_manager()
    monkeypatch.setattr(mgr, "get_gmail", lambda: None)
    monkeypatch.setattr(mgr, "get_notes", lambda: FakeNotes())
    monkeypatch.setattr(mgr, "get_calendar", lambda: FakeCalendar())
    out = client.post("/api/v1/connectors/ingest", headers=auth, json={"calendar": {}, "notes": {}}).json()
    assert out["queued"] == 2 and out["duplicates"] == 0
    for job_id in out["job_ids"]:
        assert jobs.wait(job_id, 10)["status"] == "done"
    names = {d["filename"] for d in client.get("/api/v1/documents", headers=auth).json()["documents"]}
    assert names == {"note_Atlas.txt", "event_Demo.txt"}
    rerun = client.post("/api/v1/connectors/ingest", headers=auth, json={"calendar": {}, "notes": {}}).json()
    assert rerun["queued"] == 0 and rerun["duplicates"] == 2


# --- actions --------------------------------------------------------------
def test_actions_suggest_approve_execute(client, auth, fresh, monkeypatch):
    from datetime import date, timedelta
    from backend.services import extraction
    due = (date.today() + timedelta(days=10)).isoformat()

    def stub(messages, **k):
        return _reply({"entities": [{"name": "Orion Launch", "type": "PROJECT"}],
                       "facts": [{"subject": "Orion Launch", "predicate": "has_deadline", "object": due}]})

    monkeypatch.setattr(extraction, "chat", stub)
    upload(client, auth, "orion.txt", f"Orion launch deadline is {due}.")
    upload(client, auth, "notes.txt", DOC1)  # past deadline: no reminder

    created = client.post("/api/v1/actions/suggest", headers=auth).json()["created"]
    assert [a["type"] for a in created] == ["create_reminder"]
    action = created[0]
    assert action["status"] == "proposed" and action["evidence"] == "orion.txt"
    assert client.post("/api/v1/actions/suggest", headers=auth).json()["count"] == 0  # de-duplicated

    assert client.post(f"/api/v1/actions/{action['id']}/execute", headers=auth).status_code == 400  # not approved
    assert client.post(f"/api/v1/actions/{action['id']}/approve", headers=auth).json()["action"]["status"] == "approved"
    done = client.post(f"/api/v1/actions/{action['id']}/execute", headers=auth).json()
    assert done["success"] and done["action"]["result"]["type"] == "event"
    titles = [e["title"] for e in client.get("/api/v1/timeline?days=60", headers=auth).json()["events"]]
    assert "Reminder: Orion Launch deadline" in titles
    assert client.get("/api/v1/actions?status=executed", headers=auth).json()["count"] == 1
    assert client.post("/api/v1/actions/nope/approve", headers=auth).status_code == 404


def test_conflicts_become_review_suggestions(client, auth, fresh):
    upload(client, auth, "notes.txt", DOC1)
    upload(client, auth, "rahul.txt", DOC2)
    created = client.post("/api/v1/actions/suggest", headers=auth).json()["created"]
    review = [a for a in created if a["type"] == "review_conflict"]
    assert len(review) == 1 and "Project Atlas" in review[0]["title"]
    rejected = client.post(f"/api/v1/actions/{review[0]['id']}/reject", headers=auth).json()["action"]
    assert rejected["status"] == "rejected"
