"""
Citation verification (brief hard rule #4: citations must be verifiable, never
silently presented as fact).

Two checks, both cheap and dependency-light:
  1. Reachability: does the URL resolve with a non-error HTTP status?
  2. Plausibility: do enough of the claim's distinctive words actually appear
     in the fetched page text? This is NOT semantic fact-checking -- it is a
     "did this URL plausibly contain something related to the claim" filter.
     Documented honestly as a heuristic, not a truth oracle.

Failure modes are explicit statuses, never silently dropped:
  verified   -> reachable AND plausible term overlap found
  unverified -> reachable but plausibility check inconclusive/failed, OR
                verification itself errored out (timeout, DNS, etc.)
  failed     -> URL unreachable (4xx/5xx) or clearly malformed
"""
from __future__ import annotations

import re
import requests

_STOPWORDS = {
    "the", "a", "an", "of", "in", "on", "at", "to", "for", "and", "or", "is",
    "are", "was", "were", "be", "by", "with", "as", "that", "this", "it",
    "from", "which", "has", "have", "had",
}


def _distinctive_words(claim: str, min_len: int = 4, top_n: int = 8) -> list[str]:
    words = re.findall(r"[A-Za-z0-9]+", claim.lower())
    candidates = [w for w in words if len(w) >= min_len and w not in _STOPWORDS]
    # de-dupe, preserve order
    seen = set()
    out = []
    for w in candidates:
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out[:top_n]


def verify_citation(claim: str, source: str, timeout_s: int = 8) -> dict:
    if not source or not re.match(r"^https?://", source.strip(), re.IGNORECASE):
        return {"claim": claim, "source": source, "status": "failed",
                "detail": "not a valid http(s) URL"}

    try:
        resp = requests.get(source, timeout=timeout_s, headers={"User-Agent": "llm-council-verifier/1.0"})
    except requests.RequestException as e:
        return {"claim": claim, "source": source, "status": "unverified",
                "detail": f"fetch error: {e.__class__.__name__}"}

    if resp.status_code >= 400:
        return {"claim": claim, "source": source, "status": "failed",
                "detail": f"HTTP {resp.status_code}"}

    page_text = (resp.text or "").lower()
    words = _distinctive_words(claim)
    if not words:
        return {"claim": claim, "source": source, "status": "unverified",
                "detail": "claim had no distinctive terms to check"}

    hits = sum(1 for w in words if w in page_text)
    overlap_ratio = hits / len(words)
    if overlap_ratio >= 0.5:
        return {"claim": claim, "source": source, "status": "verified",
                "detail": f"{hits}/{len(words)} distinctive terms found at source"}
    return {"claim": claim, "source": source, "status": "unverified",
            "detail": f"only {hits}/{len(words)} distinctive terms found at source"}
