"""MEMORA extraction — entities, facts, relationships, events via the LLM.

The whole document is processed in chunk batches (not just its head and tail).
IDs in the model's output are ignored; the server assigns IDs at persist time.
If the LLM is unreachable, extraction returns empty results and the document is
still searchable through its chunks.
"""
import logging
import os

from backend.config import LLM_MODEL_FAST
from backend.llm import LLMError, chat, parse_json_content

logger = logging.getLogger(__name__)

BATCH_CHARS = int(os.environ.get("MEMORA_EXTRACTION_BATCH_CHARS", "6000"))
MAX_BATCHES = int(os.environ.get("MEMORA_EXTRACTION_MAX_BATCHES", "12"))

ENTITY_TYPES = {"PERSON", "ORGANIZATION", "PROJECT", "LOCATION", "EVENT", "DATE", "TOPIC", "TASK", "DOCUMENT"}

EXTRACTION_PROMPT = """Extract structured memory from this excerpt of "{filename}" ({source_type}).

TEXT:
{text}

Return ONLY a JSON object:
{{
  "entities": [{{"name": "Project Atlas", "type": "PROJECT", "aliases": ["Atlas"], "confidence": 0.9}}],
  "facts": [{{"subject": "Project Atlas", "predicate": "has_deadline", "object": "2026-09-26", "snippet": "exact supporting words", "effective_at": "2026-09-26", "confidence": 0.9}}],
  "relationships": [{{"subject": "Rahul", "predicate": "works_on", "object": "Project Atlas", "confidence": 0.9}}],
  "events": [{{"title": "Atlas demo", "start_at": "2026-09-26T10:00:00", "end_at": null, "location": null, "participants": ["Rahul"], "description": "..."}}]
}}

Rules:
- Entity type is one of: PERSON, ORGANIZATION, PROJECT, LOCATION, EVENT, TOPIC, TASK.
- Predicates: has_deadline, has_status, assigned_to, works_on, owns, created, scheduled_for, located_at, has_priority, has_description, has_value, has_date, reports_to, member_of.
- Fact subjects and relationship endpoints must use an entity's "name".
- Dates as ISO 8601 (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS). Omit fields you cannot determine.
- "snippet" must be copied verbatim from TEXT.
- Confidence: 0.9+ explicit, 0.7-0.9 implied. Extract only what the text states. Never invent."""


def _batches(chunks: list[dict]) -> list[str]:
    batches: list[str] = []
    current = ""
    for ch in chunks:
        text = ch.get("text", "")
        if current and len(current) + len(text) > BATCH_CHARS:
            batches.append(current)
            current = ""
        current = f"{current}\n\n{text}" if current else text
    if current:
        batches.append(current)
    return batches


def _clean(raw) -> dict:
    """Coerce model output into the expected shape, dropping malformed items."""
    out = {"entities": [], "facts": [], "relationships": [], "events": []}
    if not isinstance(raw, dict):
        return out
    for e in raw.get("entities") or []:
        if not isinstance(e, dict):
            continue
        name = str(e.get("name") or e.get("canonical_name") or "").strip()
        if not name:
            continue
        etype = str(e.get("type") or e.get("entity_type") or "TOPIC").upper()
        out["entities"].append({
            "name": name,
            "type": etype if etype in ENTITY_TYPES else "TOPIC",
            "aliases": [str(a).strip() for a in (e.get("aliases") or []) if str(a).strip()],
            "confidence": _conf(e.get("confidence"), 0.7),
        })
    for f in raw.get("facts") or []:
        if isinstance(f, dict) and f.get("subject") and f.get("predicate") and f.get("object") not in (None, ""):
            out["facts"].append({
                "subject": str(f["subject"]).strip(),
                "predicate": str(f["predicate"]).strip().lower(),
                "object": str(f["object"]).strip(),
                "snippet": str(f.get("snippet") or (f.get("source_location") or {}).get("snippet") or "")[:500],
                "observed_at": f.get("observed_at"),
                "effective_at": f.get("effective_at"),
                "confidence": _conf(f.get("confidence"), 0.8),
            })
    for r in raw.get("relationships") or []:
        if not isinstance(r, dict):
            continue
        subj = r.get("subject") or r.get("subject_entity")
        obj = r.get("object") or r.get("object_entity")
        if subj and obj and r.get("predicate"):
            out["relationships"].append({
                "subject": str(subj).strip(),
                "predicate": str(r["predicate"]).strip().lower(),
                "object": str(obj).strip(),
                "confidence": _conf(r.get("confidence"), 0.8),
            })
    for ev in raw.get("events") or []:
        if isinstance(ev, dict) and ev.get("title"):
            out["events"].append({
                "title": str(ev["title"]).strip()[:300],
                "start_at": ev.get("start_at"),
                "end_at": ev.get("end_at"),
                "location": ev.get("location"),
                "participants": [str(p) for p in (ev.get("participants") or [])],
                "description": ev.get("description"),
                "confidence": _conf(ev.get("confidence"), 0.8),
            })
    return out


def _conf(value, default: float) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return default


def extract_document(parsed_doc: dict, chunks: list[dict]) -> dict:
    """Extract from every chunk batch and merge. Stops early if the LLM is down."""
    merged = {"entities": [], "facts": [], "relationships": [], "events": [], "batches": 0, "errors": []}
    batches = _batches(chunks)
    if len(batches) > MAX_BATCHES:
        logger.warning("%s: %d extraction batches, processing first %d", parsed_doc.get("filename"), len(batches), MAX_BATCHES)
        merged["errors"].append(f"truncated to {MAX_BATCHES} batches")
        batches = batches[:MAX_BATCHES]

    for text in batches:
        prompt = EXTRACTION_PROMPT.format(
            filename=parsed_doc.get("filename", "unknown"),
            source_type=parsed_doc.get("source_type", "txt"),
            text=text,
        )
        try:
            response = chat(
                messages=[
                    {"role": "system", "content": "You are a precise information extraction system. Return valid JSON only."},
                    {"role": "user", "content": prompt},
                ],
                model=LLM_MODEL_FAST,
                temperature=0.0,
                max_tokens=3000,
                timeout_s=60,
            )
            result = _clean(parse_json_content(response["choices"][0]["message"]["content"]))
        except LLMError as e:
            logger.warning("Extraction stopped for %s: %s", parsed_doc.get("filename"), e)
            merged["errors"].append(str(e))
            break
        except (KeyError, IndexError, TypeError) as e:
            logger.warning("Malformed extraction response: %s", e)
            merged["errors"].append("malformed response")
            continue
        merged["batches"] += 1
        for key in ("entities", "facts", "relationships", "events"):
            merged[key].extend(result[key])
    return merged
