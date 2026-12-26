"""Deterministic pure-Python BM25 retriever over local Markdown SOPs (no vector DB)."""

import math
import re
from collections import Counter
from pathlib import Path

from apps.core.ai_investigator.schemas import SOPChunk

DEFAULT_KB_DIR = Path(__file__).resolve().parents[3] / "simulation" / "knowledge_base"
_TOKEN_RE = re.compile(r"[a-z0-9_.-]+")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "are",
        "was",
        "when",
        "into",
        "onto",
        "not",
        "can",
        "may",
        "will",
        "only",
        "over",
        "than",
    }
)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "section"


def _tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if len(t) > 1 and t not in _STOPWORDS]


def load_sop_chunks(kb_dir: Path | None = None, *, max_chunk_chars: int = 380) -> list[SOPChunk]:
    """Load and section-chunk Markdown files from `simulation/knowledge_base/`."""
    root = kb_dir or DEFAULT_KB_DIR
    if not root.exists():
        return []

    chunks: list[SOPChunk] = []
    for path in sorted(root.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        stem = path.stem
        current_heading = "Overview"
        current_lines: list[str] = []

        def _flush(
            heading: str, lines: list[str], _stem: str = stem, _name: str = path.name
        ) -> None:
            body = " ".join(line.strip() for line in lines if line.strip())
            if not body:
                return
            snippet = body if len(body) <= max_chunk_chars else body[: max_chunk_chars - 3] + "..."
            chunk_id = f"{_stem}#{_slugify(heading)}"
            chunks.append(
                SOPChunk(
                    sop_chunk_id=chunk_id,
                    source_file=_name,
                    heading=heading,
                    content=snippet,
                    score=0.0,
                )
            )

        for line in raw.splitlines():
            if line.startswith("## "):
                _flush(current_heading, current_lines)
                current_heading = line[3:].strip()
                current_lines = []
            elif line.startswith("# "):
                if current_lines:
                    _flush(current_heading, current_lines)
                    current_lines = []
                current_heading = line[2:].strip()
            else:
                current_lines.append(line)
        _flush(current_heading, current_lines)

    return chunks


def retrieve_sop_chunks(
    query: str,
    *,
    top_k: int = 3,
    kb_dir: Path | None = None,
    max_chunk_chars: int = 380,
) -> list[SOPChunk]:
    """Return top-k deterministic BM25-scored SOP chunks for `query`."""
    chunks = load_sop_chunks(kb_dir=kb_dir, max_chunk_chars=max_chunk_chars)
    if not chunks:
        return []

    query_tokens = _tokenize(query)
    if not query_tokens:
        return chunks[:top_k]

    docs_tokens = [_tokenize(f"{c.source_file} {c.heading} {c.content}") for c in chunks]
    num_docs = len(docs_tokens)
    avgdl = sum(len(d) for d in docs_tokens) / max(1, num_docs)
    df: Counter[str] = Counter()
    for doc in docs_tokens:
        for term in set(doc):
            df[term] += 1

    k1 = 1.5
    b = 0.75
    scored: list[SOPChunk] = []
    for chunk, doc in zip(chunks, docs_tokens, strict=True):
        tf = Counter(doc)
        doc_len = len(doc)
        score = 0.0
        for term in query_tokens:
            freq = tf.get(term, 0)
            if freq == 0:
                continue
            idf = math.log(1.0 + (num_docs - df[term] + 0.5) / (df[term] + 0.5))
            denom = freq + k1 * (1.0 - b + b * doc_len / max(1.0, avgdl))
            score += idf * (freq * (k1 + 1.0)) / denom
        scored.append(
            SOPChunk(
                sop_chunk_id=chunk.sop_chunk_id,
                source_file=chunk.source_file,
                heading=chunk.heading,
                content=chunk.content,
                score=round(score, 4),
            )
        )

    scored.sort(key=lambda c: (-c.score, c.sop_chunk_id))
    return scored[:top_k]
