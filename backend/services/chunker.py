"""MEMORA chunking — structure-aware chunks (page → heading → paragraph → sentence).

Chunks stay under `max_chars` so the whole chunk fits the embedding model and can
be quoted to the LLM as evidence. Chunk IDs are assigned at persist time.
"""
import re
from typing import Optional

DEFAULT_MAX_CHARS = 1200

_HEADING = re.compile(r"^(#{1,6}\s+\S.*|\d+(\.\d+)*[.)]\s+\S.{0,80}|[A-Z][A-Z0-9 &/-]{3,60})$")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def chunk_text(full_text: str, parsed_doc: dict, max_chunk_chars: int = DEFAULT_MAX_CHARS) -> list[dict]:
    """Split a parsed document into chunks: {page, section, position, text, metadata}."""
    pages = parsed_doc.get("pages") or [{"page": 1, "text": full_text or ""}]
    chunks: list[dict] = []
    for page in pages:
        for section, text in _chunk_page(page.get("text") or "", max_chunk_chars):
            chunks.append({
                "page": page.get("page", 1),
                "section": section,
                "position": len(chunks),
                "text": text,
                "metadata": {},
            })
    return chunks


def _paragraphs(text: str) -> list[tuple[Optional[str], str]]:
    """Yield (heading, paragraph) pairs; a heading line starts a new section."""
    out: list[tuple[Optional[str], str]] = []
    heading: Optional[str] = None
    for block in re.split(r"\n\s*\n", text):
        lines = [ln.strip() for ln in block.strip().splitlines() if ln.strip()]
        if not lines:
            continue
        if _HEADING.match(lines[0]) and len(lines[0]) <= 100:
            heading = lines[0].lstrip("# ").strip()
            lines = lines[1:]
        if lines:
            out.append((heading, " ".join(lines) if len(lines) > 1 and all(len(l) > 40 for l in lines) else "\n".join(lines)))
    return out


def _split_long(text: str, max_chars: int) -> list[str]:
    """Split text longer than max_chars on sentence boundaries, hard-wrapping as a last resort."""
    if len(text) <= max_chars:
        return [text]
    parts: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(text):
        while len(sentence) > max_chars:
            if current:
                parts.append(current)
                current = ""
            cut = sentence.rfind(" ", 0, max_chars)
            cut = cut if cut > max_chars // 2 else max_chars
            parts.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) > max_chars:
            parts.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        parts.append(current)
    return [p for p in parts if p]


def _chunk_page(text: str, max_chars: int) -> list[tuple[Optional[str], str]]:
    chunks: list[tuple[Optional[str], str]] = []
    current, current_heading = "", None
    for heading, para in _paragraphs(text):
        if heading != current_heading and current:
            chunks.append((current_heading, current))
            current = ""
        current_heading = heading
        for piece in _split_long(para, max_chars):
            candidate = f"{current}\n\n{piece}" if current else piece
            if len(candidate) > max_chars and current:
                chunks.append((current_heading, current))
                current = piece
            else:
                current = candidate
    if current:
        chunks.append((current_heading, current))
    return chunks
