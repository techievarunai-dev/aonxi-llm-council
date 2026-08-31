"""
Offline stand-in for OpenRouterClient, used by tests and by anyone whose
network can't reach openrouter.ai (e.g. a locked-down CI sandbox). It
implements the same call_with_fallback(...) -> CallResult interface, so
Orchestrator doesn't know the difference.

Behavior is scripted per role via `scenario`, a dict of role -> canned raw
text (or a callable(messages) -> raw text, for cases that need to react to
the prompt, e.g. echoing back candidate IDs for judges). This lets the eval
harness exercise every trap in §4 deterministically, without spending a
single real API call.
"""
from __future__ import annotations

import time
from openrouter_client import CallResult


class MockOpenRouterClient:
    def __init__(self, scenario: dict):
        self.scenario = scenario
        self.call_log = []

    def call_with_fallback(self, role: str, model_id: str, fallbacks: list,
                            messages: list, temperature: float = 0.2) -> CallResult:
        self.call_log.append({"role": role, "model_id": model_id, "messages": messages})
        entry = self.scenario.get(role)
        if entry is None:
            return CallResult(ok=False, error=f"mock: no scripted response for role {role}")
        if callable(entry):
            raw = entry(messages)
        else:
            raw = entry
        if raw is None:
            return CallResult(ok=False, error=f"mock: role {role} scripted as hard failure")
        return CallResult(ok=True, model_id_used=f"mock:{model_id}", raw_text=raw,
                           latency_ms=5.0, prompt_tokens=10, completion_tokens=10)
