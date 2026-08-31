from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "mock"))

from orchestrator import Orchestrator


def main():
    parser = argparse.ArgumentParser(description="Run the eval question set against the council.")
    parser.add_argument("--config", default=os.path.join(os.path.dirname(__file__), "..", "config.yaml"))
    parser.add_argument("--questions", default=os.path.join(os.path.dirname(__file__), "questions.json"))
    parser.add_argument("--audit-path", default=os.path.join(os.path.dirname(__file__), "..", "audit", "eval_audit_log.jsonl"))
    parser.add_argument("--report", default=os.path.join(os.path.dirname(__file__), "report.md"))
    parser.add_argument("--mock", action="store_true", help="Use scripted offline responses (no API key/network needed).")
    args = parser.parse_args()

    client = None
    if args.mock:
        from mock_client import MockOpenRouterClient
        from eval_mock_scenarios import EVAL_SCENARIO
        client = MockOpenRouterClient(EVAL_SCENARIO)

    with open(args.questions) as f:
        questions = json.load(f)

    if os.path.exists(args.audit_path):
        os.remove(args.audit_path)  # fresh chain per eval run for a clean report

    orch = Orchestrator(args.config, audit_path=args.audit_path, client=client)

    rows = []
    for q in questions:
        t0 = time.time()
        decision = orch.run(q["question"])
        elapsed = time.time() - t0
        rows.append({"eval": q, "decision": decision, "elapsed_s": elapsed})
        print(f"[{q['id']}] status={decision['status']} "
              f"confidence={decision['confidence']['score']} "
              f"({elapsed:.2f}s)")

    _write_report(rows, args.report, args.mock)
    print(f"\nReport written to {args.report}")


def _write_report(rows, path, was_mock):
    lines = ["# Eval Report", ""]
    lines.append(f"Mode: {'mock (offline, scripted)' if was_mock else 'live OpenRouter calls'}")
    lines.append("")
    for r in rows:
        q, d = r["eval"], r["decision"]
        lines.append(f"## {q['id']} — {q['type']}")
        lines.append(f"- Question: {q['question']}")
        lines.append(f"- Expected: {q['expected_status']}")
        lines.append(f"- Actual status: **{d['status']}**")
        lines.append(f"- Confidence: {d['confidence']['score']} "
                      f"(signals: {d['confidence']['signals']})")
        lines.append(f"- Winning answer: {d['winning_answer']}")
        if d["risks"]:
            lines.append(f"- Risks flagged: {d['risks']}")
        if d["citations"]:
            lines.append(f"- Citation checks: {d['citations']}")
        lines.append(f"- Note: {q['notes']}")
        lines.append("")
    with open(path, "w") as f:
        f.write("\n".join(lines))


if __name__ == "__main__":
    main()
