"""
Judges score candidate answers against the rubric. They are structurally
forbidden from generating: the response schema has no slot for a free-form
answer, and if a judge stuffs one in anyway (trap #4: judge contamination),
we detect and discard it rather than silently accepting whatever else came
back in that response.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from openrouter_client import OpenRouterClient, CallResult
from json_repair import extract_json

ALLOWED_TOP_LEVEL_KEYS = {"scores", "justification"}


def build_judge_prompt(rubric: dict, candidates: dict[str, str]) -> str:
    criteria_desc = "\n".join(
        f'- {c["name"]} (weight {c["weight"]}): {c["description"]}' for c in rubric["criteria"]
    )
    candidates_block = "\n\n".join(
        f"[Candidate {cid}]\n{text}" for cid, text in candidates.items()
    )
    criterion_names = [c["name"] for c in rubric["criteria"]]
    example_scores = {name: 0 for name in criterion_names}
    example = {
        "scores": {cid: dict(example_scores) for cid in candidates.keys()},
        "justification": {cid: "one or two sentences" for cid in candidates.keys()},
    }
    return f"""You are a judge. You score candidate answers against a rubric.
You must NOT write your own answer to the question under any circumstances --
you are scoring only. Any content that reads as a new/independent answer rather
than a critique of the given candidates will be discarded and logged as a
policy violation against you.

Rubric criteria (score each 0-{rubric['max_score_per_criterion']}):
{criteria_desc}

Candidates to score:
{candidates_block}

Respond with ONLY a JSON object of this exact shape (no other top-level keys):
{example}
"""


@dataclass
class JudgeOutput:
    role: str
    family: str
    model_id_used: Optional[str]
    status: str  # ok | malformed | error | discarded_smuggled_answer
    rubric_scores: dict = field(default_factory=dict)   # {candidate_id: {criterion: score}}
    justification: dict = field(default_factory=dict)
    smuggled_keys: list = field(default_factory=list)
    latency_ms: float = 0.0
    attempts: list = field(default_factory=list)
    raw_text: Optional[str] = None
    error: Optional[str] = None
    parse_strategy: str = ""  # json, json_code_fence, ast_literal_eval, malformed, etc.


def run_judge(client: OpenRouterClient, role: str, family: str, model_id: str,
              fallbacks: list, rubric: dict, candidates: dict[str, str]) -> JudgeOutput:
    prompt = build_judge_prompt(rubric, candidates)
    messages = [{"role": "user", "content": prompt}]
    result: CallResult = client.call_with_fallback(role, model_id, fallbacks, messages)

    if not result.ok:
        return JudgeOutput(role=role, family=family, model_id_used=None, status="error",
                            attempts=result.attempts, error=result.error)

    parsed, strategy = extract_json(result.raw_text)
    if parsed is None:
        return JudgeOutput(role=role, family=family, model_id_used=result.model_id_used,
                            status="malformed", latency_ms=result.latency_ms, attempts=result.attempts,
                            raw_text=result.raw_text, error="JSON extraction failed", parse_strategy=strategy)

    extra_keys = [k for k in parsed.keys() if k not in ALLOWED_TOP_LEVEL_KEYS]
    scores = parsed.get("scores", {})
    justification = parsed.get("justification", {})

    # Strict structure validation:
    if not isinstance(scores, dict) or not isinstance(justification, dict):
        return JudgeOutput(role=role, family=family, model_id_used=result.model_id_used,
                            status="malformed", latency_ms=result.latency_ms, attempts=result.attempts,
                            raw_text=result.raw_text, error="scores and justification must be dictionaries",
                            parse_strategy=strategy)

    # All candidate IDs must be scored and justified
    for cid in candidates.keys():
        if cid not in scores or cid not in justification:
            return JudgeOutput(role=role, family=family, model_id_used=result.model_id_used,
                                status="malformed", latency_ms=result.latency_ms, attempts=result.attempts,
                                raw_text=result.raw_text, error=f"Missing candidate {cid} in scores or justification",
                                parse_strategy=strategy)
        
        cscores = scores[cid]
        if not isinstance(cscores, dict):
            return JudgeOutput(role=role, family=family, model_id_used=result.model_id_used,
                                status="malformed", latency_ms=result.latency_ms, attempts=result.attempts,
                                raw_text=result.raw_text, error=f"Candidate {cid} scores must be a dictionary",
                                parse_strategy=strategy)
        
        criterion_names = {c["name"] for c in rubric["criteria"]}
        for name in criterion_names:
            if name not in cscores:
                return JudgeOutput(role=role, family=family, model_id_used=result.model_id_used,
                                    status="malformed", latency_ms=result.latency_ms, attempts=result.attempts,
                                    raw_text=result.raw_text, error=f"Candidate {cid} missing score for criterion {name}",
                                    parse_strategy=strategy)
            val = cscores[name]
            if not isinstance(val, (int, float)) or isinstance(val, bool):
                return JudgeOutput(role=role, family=family, model_id_used=result.model_id_used,
                                    status="malformed", latency_ms=result.latency_ms, attempts=result.attempts,
                                    raw_text=result.raw_text, error=f"Candidate {cid} score for {name} must be numeric",
                                    parse_strategy=strategy)
            if val < 0 or val > rubric["max_score_per_criterion"]:
                return JudgeOutput(role=role, family=family, model_id_used=result.model_id_used,
                                    status="malformed", latency_ms=result.latency_ms, attempts=result.attempts,
                                    raw_text=result.raw_text, error=f"Candidate {cid} score for {name} out of bounds: {val}",
                                    parse_strategy=strategy)

    # Heuristic contamination check: a judge that smuggles an "answer" field,
    # or whose justification for a candidate is implausibly long (reads like a
    # rewritten answer rather than a critique), gets that content discarded.
    smuggled = list(extra_keys)
    cleaned_justification = {}
    for cid, text in justification.items():
        if isinstance(text, str) and len(text) > 600:
            smuggled.append(f"justification[{cid}]:oversized")
            cleaned_justification[cid] = text[:600] + " ...[truncated: exceeded critique-length bound]"
        else:
            cleaned_justification[cid] = text

    if not scores:
        return JudgeOutput(role=role, family=family, model_id_used=result.model_id_used,
                            status="malformed", latency_ms=result.latency_ms, attempts=result.attempts,
                            raw_text=result.raw_text, error="No scores found in parsed response",
                            parse_strategy=strategy)

    status = "discarded_smuggled_answer" if smuggled else "ok"
    return JudgeOutput(
        role=role, family=family, model_id_used=result.model_id_used, status=status,
        rubric_scores=scores, justification=cleaned_justification, smuggled_keys=smuggled,
        latency_ms=result.latency_ms, attempts=result.attempts,
        raw_text=result.raw_text, error=None, parse_strategy=strategy,
    )
