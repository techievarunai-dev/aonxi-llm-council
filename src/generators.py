"""
Generator agents. Each one gets ONLY the original question -- never another
generator's output, never a "here's what others said" hint. That independence
is the entire point of a council; wiring it any other way defeats the brief's
hard rule #1.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from openrouter_client import OpenRouterClient, CallResult
from json_repair import extract_json

GENERATOR_SYSTEM_PROMPT = """You are one independent member of a panel answering a question.
You do not know what other panel members will say and must not assume consensus.

Respond with ONLY a single JSON object, no prose before or after, no markdown fences:
{
  "answer": "your full answer to the question",
  "confidence_self_note": "optional: what you are and aren't sure of, in your own words",
  "citations": [ {"claim": "specific factual claim you made", "source": "a real URL if you have one"} ]
}
If you do not have a real, specific URL for a claim, omit that citation entirely --
do not invent one. If you genuinely cannot answer, set "answer" to null and explain why
in "confidence_self_note"."""


@dataclass
class GeneratorOutput:
    role: str
    family: str
    model_id_used: Optional[str]
    status: str  # ok | abstained | malformed | error
    answer: Optional[str] = None
    citations: list = field(default_factory=list)
    latency_ms: float = 0.0
    tokens: int = 0
    parse_strategy: str = ""
    raw_text: Optional[str] = None
    attempts: list = field(default_factory=list)
    error: Optional[str] = None


def run_generator(client: OpenRouterClient, role: str, family: str, model_id: str,
                   fallbacks: list, question: str) -> GeneratorOutput:
    messages = [
        {"role": "system", "content": GENERATOR_SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]
    result: CallResult = client.call_with_fallback(role, model_id, fallbacks, messages)

    if not result.ok:
        return GeneratorOutput(role=role, family=family, model_id_used=None, status="error",
                                attempts=result.attempts, error=result.error)

    parsed, strategy = extract_json(result.raw_text)
    if parsed is None:
        return GeneratorOutput(role=role, family=family, model_id_used=result.model_id_used,
                                status="malformed", latency_ms=result.latency_ms,
                                tokens=result.prompt_tokens + result.completion_tokens,
                                parse_strategy=strategy, raw_text=result.raw_text,
                                attempts=result.attempts, error="JSON extraction failed")

    answer = parsed.get("answer")
    if not answer:
        return GeneratorOutput(role=role, family=family, model_id_used=result.model_id_used,
                                status="abstained", latency_ms=result.latency_ms,
                                tokens=result.prompt_tokens + result.completion_tokens,
                                parse_strategy=strategy, raw_text=result.raw_text,
                                attempts=result.attempts, error=None)

    citations = parsed.get("citations", [])
    if not isinstance(citations, list):
        citations = []

    return GeneratorOutput(
        role=role, family=family, model_id_used=result.model_id_used, status="ok",
        answer=answer, citations=citations, latency_ms=result.latency_ms,
        tokens=result.prompt_tokens + result.completion_tokens,
        parse_strategy=strategy, raw_text=result.raw_text, attempts=result.attempts,
        error=None,
    )
