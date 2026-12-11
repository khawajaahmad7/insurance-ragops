"""Add source refs (document/page/section) and expected behaviour to the QA set.

The sample corpus is Markdown, so page numbers are 1; sections are the nearest
Markdown heading.  The script matches each reference context to the section with
the highest token overlap.  Run once after editing the dataset.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evaluation" / "dataset" / "qa.jsonl"
CORPUS = ROOT / "data" / "sample"

TOKEN_RE = re.compile(r"[a-z0-9]+")
HEADING_RE = re.compile(
    r"^(\d+(\.\d+)*[\.\)]?\s+\S|(section|article|clause|part|schedule|appendix|"
    r"exclusion|exclusions|coverage|coverages|definition|definitions)\b)",
    re.IGNORECASE,
)


def tokens(text: str) -> set[str]:
    return set(TOKEN_RE.findall(text.lower()))


def is_heading(line: str) -> bool:
    stripped = line.strip().lstrip("#").strip()
    if not (2 <= len(stripped) <= 90):
        return False
    if stripped.endswith((".", ",", ";")):
        return False
    if HEADING_RE.match(stripped):
        return True
    return stripped.isupper() or (stripped.istitle() and len(stripped.split()) <= 10)


def parse_sections(path: Path) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    current = "General"
    buffer: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        if is_heading(line):
            if "".join(buffer).strip():
                sections.append((current, "".join(buffer)))
            current = line.strip().lstrip("#").strip()[:100]
            buffer = [line]
        else:
            buffer.append(line)
    if "".join(buffer).strip():
        sections.append((current, "".join(buffer)))
    return sections


def best_section(contexts: list[str], sections: list[tuple[str, str]]) -> str:
    context_tokens = tokens(" ".join(contexts))
    if not context_tokens:
        return "General"
    best_name, best_score = "General", 0.0
    for name, text in sections:
        section_tokens = tokens(text)
        if not section_tokens:
            continue
        score = len(context_tokens & section_tokens) / len(context_tokens)
        if score > best_score:
            best_name, best_score = name, score
    return best_name if best_score >= 0.15 else "General"


def main() -> int:
    documents = {
        path.name: parse_sections(path) for path in sorted(CORPUS.glob("*.md"))
    }
    rows = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    for row in rows:
        source_refs = []
        for document in row.get("source_docs", []):
            sections = documents.get(document)
            if not sections:
                continue
            source_refs.append(
                {
                    "document": document,
                    "page": 1,
                    "section": best_section(row.get("reference_contexts", []), sections),
                }
            )
        row["source_refs"] = source_refs
        row["expected_behavior"] = "abstain" if row.get("expected_abstain") else "answer"
    DATASET.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    print(f"enriched {len(rows)} questions with source_refs/expected_behavior")
    for row in rows[:3] + rows[-2:]:
        print(row["id"], row["expected_behavior"], row.get("source_refs"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
