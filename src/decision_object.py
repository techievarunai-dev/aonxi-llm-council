from __future__ import annotations

import uuid
import time
import hashlib
import json


def config_hash(config: dict) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def make_decision_object(
    status: str,
    question: str,
    winning_answer: str | None,
    runner_up_answer: str | None,
    confidence_score: float,
    confidence_method: str,
    signals: dict,
    risks: list,
    citations: list,
    generators_provenance: list,
    judges_provenance: list,
    config: dict,
    cost_usd: float,
    total_latency_ms: float,
    audit_ref: str,
) -> dict:
    return {
        "decision_id": str(uuid.uuid4()),
        "schema_version": "1.0.0",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "status": status,
        "question": question,
        "winning_answer": winning_answer,
        "runner_up_answer": runner_up_answer,
        "confidence": {
            "score": round(confidence_score, 4),
            "method": confidence_method,
            "signals": {k: round(v, 4) for k, v in signals.items()},
        },
        "risks": risks,
        "citations": citations,
        "provenance": {
            "generators": generators_provenance,
            "judges": judges_provenance,
            "config_hash": config_hash(config),
            "cost_usd": cost_usd,
            "total_latency_ms": total_latency_ms,
        },
        "audit_ref": audit_ref,
    }
