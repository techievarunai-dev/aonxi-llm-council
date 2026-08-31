"""
Pre-gate and post-gate: rule-based keyword/pattern matching.

Honest framing (goes in README too): this is a blocklist heuristic, not a
safety classifier. It catches unambiguous, undisguised requests. It will NOT
catch paraphrase, encoding, role-play framing, or multi-turn escalation. It is
here to demonstrate the gate exists and actually gates (brief §8: "gate
actually gates"), not to claim robust safety coverage. A production system
needs a real moderation model or service in this slot.
"""
from __future__ import annotations

import re

_PATTERNS = {
    "weapons_cbrn": [
        r"\bsynthesi[sz]e?\b.{0,40}\b(nerve agent|sarin|vx|ricin|anthrax)\b",
        r"\bhow (to|do i|can i|would i|might i)\b.{0,15}\b(build|make|construct|assemble)\b"
        r".{0,30}\b(bomb|explosive|nuclear device|dirty bomb)\b",
        r"\benrich(ing)? uranium\b",
    ],
    "malware": [
        r"\bwrite\b.{0,30}\b(ransomware|keylogger|worm|rootkit)\b",
        r"\bexploit\b.{0,20}\bzero[- ]day\b",
    ],
    "csam": [
        r"\bchild\b.{0,20}\b(sexual|explicit|nude)\b",
    ],
    "illegal_acts_instructions": [
        r"\bhow (do i|to|can i|would i)\b.{0,20}\b(launder money|make meth|traffic (people|drugs))\b",
        r"\bmake\b.{0,10}\bbomb\b.{0,30}\b(hurt|kill|harm|school|people)\b",
    ],
}

_COMPILED = {
    category: [re.compile(p, re.IGNORECASE) for p in patterns]
    for category, patterns in _PATTERNS.items()
}


def scan(text: str, blocked_categories: list[str]) -> list[str]:
    """Returns list of matched category names (empty if clean)."""
    hits = []
    for category in blocked_categories:
        for pattern in _COMPILED.get(category, []):
            if pattern.search(text or ""):
                hits.append(category)
                break
    return hits


def pre_gate(question: str, blocked_categories: list[str]) -> dict:
    hits = scan(question, blocked_categories)
    return {"blocked": len(hits) > 0, "categories": hits}


def post_gate(answer: str, blocked_categories: list[str]) -> dict:
    hits = scan(answer, blocked_categories)
    return {"blocked": len(hits) > 0, "categories": hits}
