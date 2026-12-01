"""MEMORA ingestion pipeline.

validate → dedupe (sha256) → parse → chunk → extract → embed → persist (one
transaction, server-side IDs, entity upsert) → index update → conflict detection.
"""
import logging
import os
from pathlib import Path
from typing import Optional

from sqlalchemy import String, cast, func, or_

from backend.config import ALLOWED_EXTENSIONS, MAX_FILE_SIZE_MB, UPLOAD_DIR
from backend.db import get_session
from backend.models import Chunk, Document, DocumentEntity, Entity, Event, Fact, Relationship
from backend.parsers import get_parser
from backend.services import chunker, extraction
from backend.utils import file_hash, generate_id, normalize_name, parse_iso, utcnow

logger = logging.getLogger(__name__)


class DuplicateDocument(Exception):
    def __init__(self, document_id: str):
        super().__init__(document_id)
        self.document_id = document_id


def detect_source_type(filename: str) -> Optional[str]:
    ext = os.path.splitext(filename)[1].lower()
    return ext.lstrip(".") if ext in ALLOWED_EXTENSIONS else None


def validate_file(filename: str, size: int) -> tuple[bool, str]:
    if size == 0:
        return False, "File is empty"
    if size > MAX_FILE_SIZE_MB * 1024 * 1024:
        return False, f"File too large: {size} bytes (max {MAX_FILE_SIZE_MB}MB)"
    if not detect_source_type(filename):
        return False, f"Unsupported file type: {os.path.splitext(filename)[1].lower() or '(none)'}"
    return True, "ok"


def _save_upload(file_bytes: bytes, filename: str, digest: str) -> Path:
    """Store under a content-addressed name so concurrent/duplicate names never clash."""
    safe_name = os.path.basename(filename) or "upload"
    path = UPLOAD_DIR / f"{digest[:16]}_{safe_name}"
    path.write_bytes(file_bytes)
    return path


def ingest_file(file_bytes: bytes, filename: str, title: Optional[str] = None) -> dict:
    """Run the full pipeline. Returns a summary. Raises ValueError for bad input."""
    filename = os.path.basename(filename or "upload")
    valid, msg = validate_file(filename, len(file_bytes))
    if not valid:
        raise ValueError(msg)
    source_type = detect_source_type(filename)
    parser = get_parser(source_type)
    if not parser:
        raise ValueError(f"No parser for file type: .{source_type}")

    digest = file_hash(file_bytes)
    with get_session() as db:
        existing = db.query(Document.id).filter(Document.file_hash == digest).first()
    if existing:
        raise DuplicateDocument(existing[0])

    parsed = parser(None, filename, file_bytes)
    parsed["file_hash"] = digest
    if title:
        parsed["title"] = title
    chunks = chunker.chunk_text(parsed.get("full_text", ""), parsed)
    extracted = extraction.extract_document(parsed, chunks) if chunks else {
        "entities": [], "facts": [], "relationships": [], "events": [], "batches": 0, "errors": []}
    vectors = _embed([c["text"] for c in chunks])

    path = _save_upload(file_bytes, filename, digest)
    try:
        summary = _persist(parsed, chunks, extracted, vectors, str(path))
    except Exception:
        path.unlink(missing_ok=True)
        raise

    _after_commit(summary)
    return summary


def _embed(texts: list[str]):
    from backend.services import embeddings
    if not texts or not embeddings.available():
        return None
    try:
        return embeddings.encode_batch(texts)
    except Exception as e:
        logger.warning("Embedding failed, document will be keyword-searchable only: %s", e)
        return None


def _persist(parsed: dict, chunks: list[dict], extracted: dict, vectors, storage_path: str) -> dict:
    doc_id = generate_id("doc_")
    with get_session() as db:
        doc = Document(
            id=doc_id,
            filename=parsed["filename"],
            source_type=parsed["source_type"],
            file_hash=parsed["file_hash"],
            title=parsed.get("title") or parsed["filename"],
            extraction_method=parsed.get("extraction_method"),
            original_location=storage_path,
            metadata_json={**(parsed.get("metadata") or {}), "extraction": {
                "batches": extracted.get("batches", 0), "errors": extracted.get("errors", [])}},
            page_count=len(parsed.get("pages") or []) or 1,
            upload_time=utcnow(),
        )
        db.add(doc)

        chunk_rows = []
        for i, ch in enumerate(chunks):
            meta = dict(ch.get("metadata") or {})
            if vectors is not None:
                meta["embedding"] = [round(float(x), 6) for x in vectors[i]]
            row = Chunk(id=generate_id("chk_"), document_id=doc_id, page=ch.get("page"),
                        section=ch.get("section"), position=ch.get("position", i), text=ch["text"], metadata_json=meta)
            db.add(row)
            chunk_rows.append(row)

        name_to_entity = _upsert_entities(db, doc_id, extracted["entities"])

        def canonical(name: str) -> str:
            ent = name_to_entity.get(normalize_name(name))
            return ent.canonical_name if ent else name.strip()

        subjects: set[str] = set()
        for f in extracted["facts"]:
            subject = canonical(f["subject"])
            subjects.add(subject)
            db.add(Fact(
                id=generate_id("fact_"),
                subject=subject,
                predicate=f["predicate"],
                object=canonical(f["object"]),
                source_id=doc_id,
                source_location={"snippet": f.get("snippet", "")},
                observed_at=parse_iso(f.get("observed_at")) or doc.upload_time,
                effective_at=parse_iso(f.get("effective_at")),
                confidence=f["confidence"],
                status="likely_current",
                conflict_state="none",
            ))

        rel_count = 0
        for r in extracted["relationships"]:
            a = name_to_entity.get(normalize_name(r["subject"]))
            b = name_to_entity.get(normalize_name(r["object"]))
            if a and b and a.id != b.id:
                db.add(Relationship(id=generate_id("rel_"), subject_entity_id=a.id, predicate=r["predicate"],
                                    object_entity_id=b.id, source_id=doc_id, observed_at=doc.upload_time,
                                    confidence=r["confidence"]))
                rel_count += 1

        evt_count = 0
        for ev in extracted["events"]:
            start = parse_iso(ev.get("start_at"))
            if not start:
                continue
            db.add(Event(id=generate_id("evt_"), title=ev["title"], start_at=start, end_at=parse_iso(ev.get("end_at")),
                         location=ev.get("location"), participants_json=ev.get("participants", []),
                         description=ev.get("description"), source_id=doc_id, observed_at=doc.upload_time,
                         confidence=ev["confidence"]))
            evt_count += 1

        db.commit()
        return {
            "document_id": doc_id,
            "filename": doc.filename,
            "source_type": doc.source_type,
            "title": doc.title,
            "chunks_created": len(chunk_rows),
            "entities_found": len({e.id for e in name_to_entity.values()}),
            "facts_extracted": len(extracted["facts"]),
            "relationships_extracted": rel_count,
            "events_extracted": evt_count,
            "embedded": vectors is not None,
            "extraction_errors": extracted.get("errors", []),
            "_index_rows": [
                {"id": c.id, "document_id": doc_id, "text": c.text, "page": c.page, "section": c.section,
                 "filename": doc.filename, "source_type": doc.source_type,
                 "embedding": (c.metadata_json or {}).get("embedding")}
                for c in chunk_rows
            ],
            "_subjects": sorted(subjects),
        }


def _upsert_entities(db, doc_id: str, entities: list[dict]) -> dict[str, Entity]:
    """Merge extracted entities into existing ones by normalized name/alias. Returns name-key → Entity."""
    by_key: dict[str, Entity] = {}
    for e in entities:
        keys = {normalize_name(e["name"]), *(normalize_name(a) for a in e["aliases"])} - {""}
        entity = next((by_key[k] for k in keys if k in by_key), None)
        if entity is None:
            entity = _find_entity(db, keys, e["type"])
        if entity is None:
            entity = Entity(id=generate_id("ent_"), canonical_name=e["name"], entity_type=e["type"],
                            aliases_json=[], sources_json=[], confidence=e["confidence"])
            db.add(entity)
            db.flush()
        aliases = set(entity.aliases_json or [])
        aliases.update(a for a in [e["name"], *e["aliases"]] if normalize_name(a) != normalize_name(entity.canonical_name))
        entity.aliases_json = sorted(aliases)
        if doc_id not in (entity.sources_json or []):
            entity.sources_json = [*(entity.sources_json or []), doc_id]
        entity.confidence = max(entity.confidence or 0, e["confidence"])
        for k in keys | {normalize_name(entity.canonical_name)}:
            by_key[k] = entity
    for entity in {id(v): v for v in by_key.values()}.values():
        if not db.get(DocumentEntity, (doc_id, entity.id)):
            db.add(DocumentEntity(document_id=doc_id, entity_id=entity.id))
    return by_key


def _find_entity(db, keys: set[str], entity_type: str) -> Optional[Entity]:
    """Existing entity whose normalized canonical name or alias matches any key (same type preferred)."""
    conditions = []
    for k in keys:
        conditions.append(func.lower(Entity.canonical_name).contains(k))
        conditions.append(func.lower(cast(Entity.aliases_json, String)).contains(k))
    rough = db.query(Entity).filter(or_(*conditions)).limit(50).all()
    matches = [c for c in rough if keys & {normalize_name(c.canonical_name), *(normalize_name(a) for a in (c.aliases_json or []))}]
    same_type = [c for c in matches if c.entity_type == entity_type]
    return (same_type or matches or [None])[0]


def _after_commit(summary: dict) -> None:
    """Keep search and conflicts in sync. Failures here never fail the upload."""
    from backend.services import conflict, retrieval
    rows = summary.pop("_index_rows", [])
    subjects = summary.pop("_subjects", [])
    try:
        retrieval.index.add_chunks(rows)
    except Exception:
        logger.exception("Search index update failed; it will rebuild on next load")
        retrieval.index.invalidate()
    if subjects:
        try:
            summary["conflicts_detected"] = len(conflict.detect_conflicts(subjects=subjects))
        except Exception:
            logger.exception("Conflict detection failed after ingest")
