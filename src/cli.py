from __future__ import annotations

import argparse
import json
import sys
import os

from dotenv import load_dotenv
load_dotenv()

sys.path.insert(0, os.path.dirname(__file__))

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "mock"))

from orchestrator import Orchestrator


def main():
    parser = argparse.ArgumentParser(description="Run the LLM Council on a single question.")
    parser.add_argument("question", type=str, help="The question to put to the council.")
    parser.add_argument("--config", default=os.path.join(os.path.dirname(__file__), "..", "config.yaml"))
    parser.add_argument("--audit-path", default=os.path.join(os.path.dirname(__file__), "..", "audit", "audit_log.jsonl"))
    parser.add_argument("--mock", action="store_true",
                         help="Use the scripted offline mock client instead of real OpenRouter calls "
                              "(no network / no API key required).")
    args = parser.parse_args()

    client = None
    if args.mock:
        from mock_client import MockOpenRouterClient
        from mock_scenarios import DEFAULT_SCENARIO
        client = MockOpenRouterClient(DEFAULT_SCENARIO)

    orch = Orchestrator(args.config, audit_path=args.audit_path, client=client)
    decision = orch.run(args.question)
    print(json.dumps(decision, indent=2))


if __name__ == "__main__":
    main()
