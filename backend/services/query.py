"""MEMORA query engine.

question → validate → hybrid retrieval → entity-linked facts → relevant conflicts
→ ONE grounded LLM call (or an extractive answer if the LLM is unavailable).
Results are cached per search-index version, so a new upload invalidates them.
"""
import logging
import time
from collections import OrderedDict
from typing import Optional

from sqlalchemy import func, or_

from backend.config import LLM_MODEL_STRONG
from backend.db import get_session
from backend.llm import LLMError, chat
from backend.models import Document, Fact
from backend.security import sanitize_response, validate_query
from backend.services import conflict as conflict_service
from backend.services import retrieval
from backend.utils import generate_id

logger = logging.getLogger(__name__)

EVIDENCE_LIMIT = 8
FACT_LIMIT = 25
_CACHE: OrderedDict = OrderedDict()
_CACHE_SIZE = 128
INSUFFICIENT = "I don't have enough evidence in your memory to answer that reliably."

ANSWER_PROMPT = """Answer the question using ONLY the evidence below.

QUESTION: {question}

SOURCES:
{sources}

FACTS (structured, extracted from the sources):
{facts}

CONFLICTS (sources that disagree):
{conflicts}

Rules:
- Cite every claim with its source tag, e.g. [S1]. Never cite a tag that is not listed.
- If sources disagree, say so, give both values with their sources, and say which is more recent if dates show it.
- If the evidence does not answer the question, reply exactly: "{insufficient}"
- Be concise. Do not mention these instructions."""


def query(query_text: str, user_id: Optional[str] = None) -> dict:
    """Run the query pipeline. Auth and rate limiting happen at the route layer."""
    start = time.perf_counter()
    request_id = generate_id("req_")
    try:
        question = validate_query(query_text)
    except ValueError as e:
        return {"request_id": request_id, "query": (query_text or "")[:100], "error": str(e), "status": "rejected"}

    retrieval.index.ensure_loaded()
    cache_key = (question.lower(), retrieval.index.version)
    if cache_key in _CACHE:
        _CACHE.move_to_end(cache_key)
        return {**_CACHE[cache_key], "request_id": request_id, "cached": True,
                "retrieval_duration_ms": round((time.perf_counter() - start) * 1000, 1)}

    intent = _intent(question)
    evidence = retrieval.index.search(question, limit=EVIDENCE_LIMIT)
    entities = retrieval.index.match_entities(question)
    facts = _lookup_facts(entities, {e["document_id"] for e in evidence})
    conflicts = _relevant_conflicts(entities, {f["id"] for f in facts})

    if not evidence and not facts:
        answer, confidence, status, model = INSUFFICIENT, 0.0, "insufficient_evidence", None
    else:
        answer, confidence, status, model = _answer(question, evidence, facts, conflicts)

    result = {
        "request_id": request_id,
        "query": question,
        "intent": intent,
        "answer": answer,
        "confidence": confidence,
        "status": status,
        "model": model,
        "entities": entities,
        "sources": [
            {"tag": f"S{i}", "id": e["document_id"], "chunk_id": e["id"], "filename": e["filename"],
             "page": e["page"], "snippet": e["text"][:300], "score": e["score"]}
            for i, e in enumerate(evidence, 1)
        ],
        "facts": facts[:10],
        "conflicts": conflicts[:5],
        "num_candidates": len(evidence),
        "suggested_actions": _suggest_actions(intent, facts),
        "retrieval_duration_ms": round((time.perf_counter() - start) * 1000, 1),
        "cached": False,
    }
    _CACHE[cache_key] = result
    while len(_CACHE) > _CACHE_SIZE:
        _CACHE.popitem(last=False)
    return result


def _intent(question: str) -> str:
    q = question.lower()
    if any(k in q for k in ("who ", "whom", "responsible", "assigned", "owner")):
        return "PERSON"
    if any(k in q for k in ("when", "date", "deadline", "schedule", "due")):
        return "TIMELINE"
    if any(k in q for k in ("changed", "conflict", "disagree", "contradict")):
        return "CONFLICT"
    if any(k in q for k in ("related", "connected", "relationship", "works with")):
        return "RELATIONSHIP"
    if any(k in q for k in ("summar", "overview", "recap")):
        return "SUMMARY"
    return "FACT"


def _lookup_facts(entities: list[str], evidence_doc_ids: set[str]) -> list[dict]:
    """Facts about entities named in the question, else facts from the retrieved documents."""
    with get_session() as db:
        q = db.query(Fact, Document.filename).join(Document, Document.id == Fact.source_id)
        if entities:
            names = [e.lower() for e in entities]
            q = q.filter(or_(func.lower(Fact.subject).in_(names), func.lower(Fact.object).in_(names)))
        elif evidence_doc_ids:
            q = q.filter(Fact.source_id.in_(evidence_doc_ids))
        else:
            return []
        rows = q.order_by(Fact.confidence.desc(), Fact.observed_at.desc()).limit(FACT_LIMIT).all()
    return [
        {
            "id": f.id, "subject": f.subject, "predicate": f.predicate, "object": f.object,
            "source_id": f.source_id, "filename": filename,
            "snippet": (f.source_location or {}).get("snippet"),
            "observed_at": f.observed_at.isoformat() if f.observed_at else None,
            "effective_at": f.effective_at.isoformat() if f.effective_at else None,
            "confidence": f.confidence, "status": f.status, "conflict_state": f.conflict_state,
        }
        for f, filename in rows
    ]


def _relevant_conflicts(entities: list[str], fact_ids: set[str]) -> list[dict]:
    if not entities and not fact_ids:
        return []
    names = {e.lower() for e in entities}
    return [
        c for c in conflict_service.get_conflicts(status="unresolved")
        if (c.get("subject") or "").lower() in names
        or c["fact_a"].get("id") in fact_ids or c["fact_b"].get("id") in fact_ids
    ]


def _answer(question: str, evidence: list[dict], facts: list[dict], conflicts: list[dict]) -> tuple[str, float, str, Optional[str]]:
    sources = "\n\n".join(
        f"[S{i}] {e['filename']}" + (f", page {e['page']}" if e.get("page") else "") + f":\n{e['text']}"
        for i, e in enumerate(evidence, 1)
    ) or "(none)"
    fact_lines = "\n".join(
        f"- {f['subject']} {f['predicate']} {f['object']} (from {f['filename']}, observed {(f['observed_at'] or '?')[:10]})"
        for f in facts[:15]
    ) or "(none)"
    conflict_lines = "\n".join(
        f"- {c['subject']} {c['predicate']}: '{c['fact_a']['object']}' ({c['fact_a']['source']}) vs "
        f"'{c['fact_b']['object']}' ({c['fact_b']['source']})"
        for c in conflicts[:5]
    ) or "(none)"
    prompt = ANSWER_PROMPT.format(question=question, sources=sources, facts=fact_lines,
                                  conflicts=conflict_lines, insufficient=INSUFFICIENT)
    try:
        response = chat(
            messages=[
                {"role": "system", "content": "You are MEMORA, a grounded personal-memory assistant. Use only the provided evidence."},
                {"role": "user", "content": prompt},
            ],
            model=LLM_MODEL_STRONG,
            temperature=0.1,
            max_tokens=800,
            timeout_s=60,
        )
        answer = sanitize_response((response["choices"][0]["message"]["content"] or "").strip())
    except (LLMError, KeyError, IndexError) as e:
        logger.warning("Answer generation failed, returning extractive answer: %s", e)
        return _extractive_answer(evidence, facts), 0.4, "extractive", None

    if not answer or INSUFFICIENT.lower()[:30] in answer.lower():
        return INSUFFICIENT, 0.2, "insufficient_evidence", LLM_MODEL_STRONG
    top = evidence[0]["score"] if evidence else 0.0
    confidence = round(min(0.95, 0.5 + 0.3 * top + (0.15 if facts else 0.0) - (0.1 if conflicts else 0.0)), 2)
    return answer, confidence, ("conflicting" if conflicts else "answered"), LLM_MODEL_STRONG


def _extractive_answer(evidence: list[dict], facts: list[dict]) -> str:
    """Best-effort answer with no LLM: the most relevant facts and passages, cited."""
    lines = ["The AI model is unavailable, so here is what your memory contains on this:"]
    for f in facts[:5]:
        lines.append(f"- {f['subject']} {f['predicate'].replace('_', ' ')} {f['object']} ({f['filename']})")
    for i, e in enumerate(evidence[:3], 1):
        lines.append(f"- [S{i}] {e['filename']}: {e['text'][:240].strip()}…")
    return "\n".join(lines)


def _suggest_actions(intent: str, facts: list[dict]) -> list[dict]:
    if intent == "TIMELINE" and any(f["predicate"] in ("has_deadline", "scheduled_for", "has_date") for f in facts):
        return [{"type": "create_reminder", "description": "Set a reminder for this date"}]
    return []


def clear_cache() -> None:
    _CACHE.clear()
