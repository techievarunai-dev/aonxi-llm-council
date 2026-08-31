"""
Combines rubric scores into a winner + earned confidence.

Nothing here reads a model's self-reported confidence (banned by brief §2.3
hard rule #3). Every confidence signal is computed from cross-checkable
structure: how much the judges agreed with each other, how far ahead the
winner was, how much the generators independently converged, and whether
citations actually verified.
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Optional

from judges import JudgeOutput
from generators import GeneratorOutput


def weighted_candidate_score(rubric: dict, scores: dict) -> Optional[float]:
    """scores: {criterion_name: raw_score_0_to_max}. Returns weighted 0..max_score."""
    if not scores:
        return None
    total = 0.0
    for criterion in rubric["criteria"]:
        name = criterion["name"]
        if name not in scores:
            return None  # incomplete rubric response -> don't trust a partial score
        total += criterion["weight"] * scores[name]
    return total  # already on the 0..max_score_per_criterion scale since weights sum to 1


def per_judge_candidate_totals(rubric: dict, judge_outputs: list[JudgeOutput]) -> dict:
    """Returns {judge_role: {candidate_id: weighted_total_or_None}}."""
    out = {}
    for j in judge_outputs:
        if j.status != "ok":
            continue
        out[j.role] = {
            cid: weighted_candidate_score(rubric, cscores)
            for cid, cscores in j.rubric_scores.items()
        }
    return out


def aggregate_scores(candidate_ids: list[str], per_judge_totals: dict) -> dict:
    """Average each candidate's weighted total across usable judges.
    Returns {candidate_id: averaged_total_or_None}."""
    result = {}
    for cid in candidate_ids:
        vals = [totals[cid] for totals in per_judge_totals.values()
                if totals.get(cid) is not None]
        result[cid] = (sum(vals) / len(vals)) if vals else None
    return result


def pick_winner(aggregated: dict, tie_margin_threshold: float, max_score: float) -> dict:
    """Returns {'winner': cid_or_None, 'runner_up': cid_or_None, 'is_tie': bool,
    'raw_margin': float, 'normalized_margin': float}."""
    usable = {cid: v for cid, v in aggregated.items() if v is not None}
    if len(usable) == 0:
        return {"winner": None, "runner_up": None, "is_tie": False,
                "raw_margin": 0.0, "normalized_margin": 0.0}
    ranked = sorted(usable.items(), key=lambda kv: kv[1], reverse=True)
    winner_id, winner_score = ranked[0]
    if len(ranked) == 1:
        return {"winner": winner_id, "runner_up": None, "is_tie": False,
                "raw_margin": winner_score, "normalized_margin": winner_score / max_score}
    runner_id, runner_score = ranked[1]
    raw_margin = winner_score - runner_score
    normalized_margin = raw_margin / max_score
    is_tie = normalized_margin < tie_margin_threshold
    return {"winner": winner_id, "runner_up": runner_id, "is_tie": is_tie,
            "raw_margin": raw_margin, "normalized_margin": normalized_margin}


def inter_judge_agreement(rubric: dict, judge_outputs: list[JudgeOutput],
                           candidate_ids: list[str]) -> float:
    """Average pairwise Pearson correlation between judges' flattened
    (candidate x criterion) score vectors, mapped from [-1,1] to [0,1].
    Returns 0.0 (documented, not fabricated) if fewer than 2 judges are usable."""
    usable = [j for j in judge_outputs if j.status == "ok"]
    if len(usable) < 2:
        return 0.0

    criterion_names = [c["name"] for c in rubric["criteria"]]
    vectors = []
    for j in usable:
        vec = []
        for cid in candidate_ids:
            cscores = j.rubric_scores.get(cid, {})
            for name in criterion_names:
                vec.append(cscores.get(name, 0))
        vectors.append(vec)

    correlations = []
    for i in range(len(vectors)):
        for k in range(i + 1, len(vectors)):
            r = _pearson(vectors[i], vectors[k])
            if r is not None:
                correlations.append(r)
    if not correlations:
        return 0.0
    avg_r = sum(correlations) / len(correlations)
    return max(0.0, min(1.0, (avg_r + 1) / 2))


def _pearson(a: list, b: list) -> Optional[float]:
    n = len(a)
    if n == 0 or n != len(b):
        return None
    mean_a, mean_b = sum(a) / n, sum(b) / n
    cov = sum((x - mean_a) * (y - mean_b) for x, y in zip(a, b))
    var_a = sum((x - mean_a) ** 2 for x in a)
    var_b = sum((y - mean_b) ** 2 for y in b)
    if var_a == 0 or var_b == 0:
        return None  # constant vector (e.g. judge gave every candidate the same score) -> undefined
    return cov / math.sqrt(var_a * var_b)


def agent_agreement(generator_outputs: list[GeneratorOutput]) -> float:
    """Average pairwise cosine similarity (bag-of-words TF vectors, no external
    embedding call -- this stays inside the free-tier budget) across usable
    generator answers. Returns 0.0 if fewer than 2 usable answers exist."""
    usable = [g for g in generator_outputs if g.status == "ok" and g.answer]
    if len(usable) < 2:
        return 0.0
    sims = []
    for i in range(len(usable)):
        for k in range(i + 1, len(usable)):
            sims.append(_cosine_bow(usable[i].answer, usable[k].answer))
    return sum(sims) / len(sims) if sims else 0.0


def _tokenize(text: str) -> Counter:
    import re
    words = re.findall(r"[a-z0-9]+", text.lower())
    return Counter(words)


def _cosine_bow(a: str, b: str) -> float:
    ca, cb = _tokenize(a), _tokenize(b)
    if not ca or not cb:
        return 0.0
    shared = set(ca) & set(cb)
    dot = sum(ca[w] * cb[w] for w in shared)
    norm_a = math.sqrt(sum(v * v for v in ca.values()))
    norm_b = math.sqrt(sum(v * v for v in cb.values()))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def resolve_tie(candidate_ids: list[str], pick: dict, generator_outputs: list[GeneratorOutput],
                 citation_results_by_candidate: dict) -> dict:
    """Applies config.tie_break.policy: agent_agreement_then_citation_cleanliness_then_no_decision.
    Returns an updated pick dict; sets winner=None (no_decision signal) if unresolved."""
    if not pick["is_tie"]:
        return pick

    tied_ids = [pick["winner"], pick["runner_up"]]
    usable_answers = {g.role: g.answer for g in generator_outputs if g.status == "ok" and g.answer}

    # Rule 1: which tied candidate has higher average text-similarity to the
    # OTHER generators' answers (i.e. independently converged-upon), using the
    # candidate's own text against every generator answer that isn't itself.
    convergence = {}
    id_to_text = {cid: text for cid, text in usable_answers.items() if cid in tied_ids}
    for cid in tied_ids:
        if cid not in id_to_text:
            continue
        others = [t for oid, t in usable_answers.items() if oid != cid]
        if not others:
            convergence[cid] = 0.0
            continue
        convergence[cid] = sum(_cosine_bow(id_to_text[cid], o) for o in others) / len(others)

    if len(convergence) == 2 and abs(convergence[tied_ids[0]] - convergence[tied_ids[1]]) > 1e-6:
        winner = max(convergence, key=convergence.get)
        runner = tied_ids[0] if winner == tied_ids[1] else tied_ids[1]
        return {**pick, "winner": winner, "runner_up": runner, "is_tie": False,
                "tie_break_rule": "agent_agreement"}

    # Rule 2: prefer the candidate with zero unverified/failed citations.
    cleanliness = {}
    for cid in tied_ids:
        results = citation_results_by_candidate.get(cid, [])
        bad = sum(1 for r in results if r["status"] != "verified")
        cleanliness[cid] = bad
    if len(cleanliness) == 2 and cleanliness[tied_ids[0]] != cleanliness[tied_ids[1]]:
        winner = min(cleanliness, key=cleanliness.get)
        runner = tied_ids[0] if winner == tied_ids[1] else tied_ids[1]
        return {**pick, "winner": winner, "runner_up": runner, "is_tie": False,
                "tie_break_rule": "citation_cleanliness"}

    # Rule 3: genuinely unresolved -> no_decision. Never a silent coin-flip.
    return {**pick, "winner": None, "runner_up": None, "is_tie": True,
            "tie_break_rule": "unresolved_no_decision"}


def compute_confidence(weights: dict, signals: dict) -> float:
    score = sum(weights[k] * signals[k] for k in weights)
    return max(0.0, min(1.0, score))
