#!/usr/bin/env python3
"""Verify every configured OpenRouter model ID against /api/v1/models.
No API key is required for the public model catalog endpoint.
"""
import sys
from pathlib import Path
import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
config = yaml.safe_load((ROOT / "config.yaml").read_text())
configured = []
for section in ("generators", "judges"):
    for item in config[section]:
        configured.append((section, item["role"], item["model_id"], False))
        configured.extend((section, item["role"], x, True) for x in item.get("fallbacks", []))

r = requests.get("https://openrouter.ai/api/v1/models", timeout=20)
r.raise_for_status()
ids = {m["id"] for m in r.json()["data"]}
failed = False
for section, role, model_id, fallback in configured:
    ok = model_id in ids
    print(f"{"FOUND" if ok else "MISSING":7} {section}/{role}: {model_id}{" [fallback]" if fallback else ""}")
    failed |= not ok
sys.exit(1 if failed else 0)
