"""Prompt construction, citation parsing and abstention detection (pure)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from common.chunking import count_tokens

PROMPT_VERSION = "ragops-v2"
ABSTAIN_TOKEN = "INSUFFICIENT_CONTEXT"
ABSTAIN_ANSWER = (
    "I can only answer questions about the indexed insurance policy documents "
    "(coverage, exclusions, eligibility and claims), and I could not find enough "
    "information in those documents to answer this question."
)

SYSTEM_PROMPT = """You are a careful insurance policy assistant.
Answer the user's question using ONLY the numbered context excerpts provided.

Rules:
1. If the context does not contain enough information to answer, reply with exactly \
INSUFFICIENT_CONTEXT and nothing else.
2. Cite every factual claim with the bracketed number of the excerpt it came from, \
for example [1] or [2][3]. Use only numbers that appear in the context.
3. Never use outside knowledge. Never invent coverage, limits, exclusions, prices or \
procedures. Quote numbers and policy wording exactly as written.
4. If the question asks for a general definition (for example "what is insurance?") \
or is otherwise unrelated to the indexed insurance policy documents, reply with \
exactly INSUFFICIENT_CONTEXT.
5. If the question has multiple parts and only some are supported by the context, \
answer the supported parts and explicitly state which parts the documents do not \
cover. Use INSUFFICIENT_CONTEXT only when none of the question can be answered.
6. If the question is short or ambiguous but the context clearly covers the topic, \
answer the relevant conditions and state the scope/assumption (for example, which \
policy type the conditions apply to).
7. Be concise (at most 6 sentences) and directly answer the question.
"""

_CITATION_RE = re.compile(r"[\[【](\d+(?:\s*,\s*\d+)*)[\]】]")
_ABSTAIN_PHRASES = (
    "insufficient_context",
    "insufficient context",
    "not contain enough information",
    "does not contain enough information",
    "not enough information",
    "cannot answer this question",
    "cannot be answered",
    "unable to answer",
    "no relevant information",
)


@dataclass
class ContextBlock:
    index: int
    title: str
    page: int | None
    section: str
    source: str
    text: str


def build_context_blocks(chunks: list) -> list[ContextBlock]:
    blocks: list[ContextBlock] = []
    for chunk in chunks:
        text = (getattr(chunk, "text", "") or "").strip()
        if not text:
            continue
        blocks.append(
            ContextBlock(
                index=len(blocks) + 1,
                title=getattr(chunk, "title", "") or "Untitled",
                page=getattr(chunk, "page", None),
                section=getattr(chunk, "section", "") or "General",
                source=getattr(chunk, "source", "") or "",
                text=text,
            )
        )
    return blocks


def format_context(blocks: list[ContextBlock]) -> str:
    parts = []
    for block in blocks:
        page = f"Page {block.page}" if block.page is not None else "Page unknown"
        parts.append(
            f"[{block.index}] {block.title} | {page} | Section: {block.section}\n{block.text}"
        )
    return "\n\n".join(parts)


def build_messages(query: str, blocks: list[ContextBlock]) -> tuple[str, str]:
    user = (
        f"Context excerpts:\n\n{format_context(blocks)}\n\n"
        f"Question: {query.strip()}\n\n"
        "Answer using only the context above. Cite excerpts like [1]. "
        f"If the answer is not present, output exactly {ABSTAIN_TOKEN}."
    )
    return SYSTEM_PROMPT, user


def parse_citation_indices(answer: str, max_index: int) -> list[int]:
    found: list[int] = []
    for match in _CITATION_RE.finditer(answer):
        for piece in match.group(1).split(","):
            piece = piece.strip()
            if not piece.isdigit():
                continue
            value = int(piece)
            if 1 <= value <= max_index and value not in found:
                found.append(value)
    return sorted(found)


def is_abstention(answer: str) -> bool:
    text = (answer or "").strip()
    if not text:
        return True
    if ABSTAIN_TOKEN.lower() in text.lower():
        return True
    lowered = text.lower()
    has_citation = bool(_CITATION_RE.search(text))
    return (
        len(text) <= 400
        and not has_citation
        and any(phrase in lowered for phrase in _ABSTAIN_PHRASES)
    )


def clean_answer(answer: str) -> str:
    text = (answer or "").strip()
    text = text.replace(ABSTAIN_TOKEN, "").strip()
    return text


def estimate_tokens(*texts: str) -> int:
    return sum(count_tokens(t) for t in texts if t)
