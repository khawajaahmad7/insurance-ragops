"""Lightweight intent expansion for short or slightly misspelled queries."""

from __future__ import annotations

import re
from difflib import get_close_matches

DOMAINS = ["travel", "motor", "home", "insurance", "policy", "claim", "claims"]

TEMPLATES = {
    "travel": (
        "Summarize the travel insurance coverage, exclusions, eligibility "
        "and claim procedures."
    ),
    "motor": (
        "Summarize the motor insurance coverage, exclusions, eligibility "
        "and claim procedures."
    ),
    "home": (
        "Summarize the home insurance coverage, exclusions, eligibility "
        "and claim procedures."
    ),
    "insurance": (
        "Summarize the indexed motor, home and travel insurance coverage, "
        "exclusions, eligibility and claim procedures."
    ),
    "policy": (
        "Summarize the indexed motor, home and travel insurance coverage, "
        "exclusions, eligibility and claim procedures."
    ),
    "claim": (
        "Summarize the motor, home and travel insurance claim procedures "
        "and required documents."
    ),
    "claims": (
        "Summarize the motor, home and travel insurance claim procedures "
        "and required documents."
    ),
}


def expand_short_query(question: str) -> str:
    """Expand a one/two-word policy-domain query, including small typos.

    Examples: "ravel" -> travel coverage summary; "motor claims" -> motor
    summary; "insurance" -> all-policy summary. Longer, specific questions are
    returned unchanged so the normal grounding/abstention behaviour applies.
    """
    tokens = re.findall(r"[a-z]+", (question or "").lower())
    if not tokens or len(tokens) > 2:
        return question
    for token in tokens:
        match = get_close_matches(token, DOMAINS, n=1, cutoff=0.75)
        if match:
            return TEMPLATES[match[0]]
    return question
