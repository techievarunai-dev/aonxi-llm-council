#!/usr/bin/env python3
"""
Judge Candidate Direct Test
============================

Test any judge candidate with the PRODUCTION judge prompt and rubric.
This is used to evaluate alternative judges before pinning them in config.yaml.

Usage:
  cd "/Users/varunmurugan/Downloads/council 2"
  set -a && source .env && set +a
  python test_judge_candidate.py <model_id>

Example:
  python test_judge_candidate.py "dots-studio/dots-3-note-preview:free"

Expected output:
  HTTP 200 with valid scores → viable for config
  HTTP 200 with malformed → check if recoverable with parser
  HTTP 429 → rate-limited, try again later
  HTTP 4xx/5xx → model unavailable or error
"""

import json
import sys
import yaml

sys.path.insert(0, "src")

from openrouter_client import OpenRouterClient, RateLimiter
from json_repair import extract_json
from judges import build_judge_prompt

def load_config():
    with open("config.yaml") as f:
        return yaml.safe_load(f)

def test_judge_candidate(model_id: str):
    """Test a single judge candidate"""
    config = load_config()
    
    # Initialize client
    limiter = RateLimiter(
        per_minute=config["rate_limit"]["requests_per_minute"],
        per_day=config["rate_limit"]["requests_per_day"],
    )
    client = OpenRouterClient(
        base_url=config["api"]["base_url"],
        limiter=limiter,
        timeout_s=config["api"]["timeout_s"],
        max_retries=config["rate_limit"]["max_retries"],
    )
    
    # Sample candidates (same as smoke test)
    candidates = {
        "generator_b": "The capital of Australia is Canberra.",
        "generator_c": "The capital of Australia is Canberra, directly addressing the question.",
    }
    
    # Production prompt
    prompt = build_judge_prompt(config["rubric"], candidates)
    messages = [{"role": "user", "content": prompt}]
    
    print("=" * 80)
    print("JUDGE CANDIDATE TEST")
    print("=" * 80)
    print(f"\nModel: {model_id}")
    print(f"Candidates: {list(candidates.keys())}")
    print(f"Rubric criteria: {len(config['rubric']['criteria'])}")
    print("\n" + "-" * 80)
    
    # Call the model
    result = client.call_with_fallback(
        role="judge_candidate_test",
        model_id=model_id,
        fallbacks=[],  # No fallback for this test
        messages=messages,
    )
    
    print("\n📊 DIAGNOSTIC RESULTS")
    print("=" * 80)
    
    # 1. HTTP Response
    print(f"\n1️⃣  HTTP RESPONSE: {result.ok}")
    status_summary = [a.get('status', '?') for a in result.attempts]
    print(f"   Status codes: {status_summary}")
    print(f"   Model used: {result.model_id_used}")
    print(f"   Attempts: {len(result.attempts)}")
    if result.error:
        print(f"   Error: {result.error}")
    
    if not result.ok:
        print("\n❌ FAILED: Could not reach model.")
        if all(a.get('status') == 429 for a in result.attempts):
            print("   Constraint: Rate limit (429)")
        else:
            print(f"   Constraint: HTTP error(s) - {set(status_summary)}")
        return False
    
    # 2. Raw Output
    print(f"\n2️⃣  RAW OUTPUT ({len(result.raw_text)} chars):")
    print("   " + "-" * 76)
    for i, line in enumerate(result.raw_text.split("\n")[:15]):
        print(f"   {line}")
    if len(result.raw_text.split("\n")) > 15:
        print("   ...[truncated]...")
    print("   " + "-" * 76)
    
    # 3. Parse Strategy
    parsed, strategy = extract_json(result.raw_text)
    print(f"\n3️⃣  PARSE STRATEGY: {strategy}")
    if parsed is None:
        print("   ❌ All strategies failed; response is malformed.")
        print(f"   Raw response may need new recovery strategy.")
        return False
    else:
        print("   ✅ Recovery succeeded.")
    
    # 4. Schema Validation
    print(f"\n4️⃣  SCHEMA VALIDATION:")
    
    top_keys = set(parsed.keys())
    required_keys = {"scores", "justification"}
    extra_keys = top_keys - required_keys
    
    if extra_keys:
        print(f"   ⚠️  Extra top-level keys: {extra_keys}")
    
    scores = parsed.get("scores", {})
    justification = parsed.get("justification", {})
    
    print(f"   Candidates in scores: {list(scores.keys())}")
    print(f"   Candidates in justification: {list(justification.keys())}")
    
    # Validate each score
    all_valid = True
    criterion_names = {c["name"] for c in config["rubric"]["criteria"]}
    max_score = config["rubric"]["max_score_per_criterion"]
    
    for cid, cscores in scores.items():
        if not isinstance(cscores, dict):
            print(f"   ❌ {cid}: scores not a dict")
            all_valid = False
            continue
        
        missing = criterion_names - set(cscores.keys())
        extra = set(cscores.keys()) - criterion_names
        
        if missing or extra:
            print(f"   ⚠️  {cid}: missing {missing}, extra {extra}")
        
        for criterion, score in cscores.items():
            if not isinstance(score, (int, float)):
                print(f"   ❌ {cid}/{criterion}: not numeric")
                all_valid = False
            elif score < 0 or score > max_score:
                print(f"   ❌ {cid}/{criterion}: {score} out of range [0,{max_score}]")
                all_valid = False
    
    print("\n" + "=" * 80)
    if all_valid and parsed and not extra_keys:
        print("✅ VERDICT: VALID & USABLE")
        print("   Action: Can be pinned as judge_1 in config.yaml")
        return True
    elif all_valid and parsed:
        print("⚠️  VERDICT: VALID BUT HAS EXTRA KEYS")
        print("   Action: Monitor for smuggled content; scores are usable")
        return True
    else:
        print("❌ VERDICT: INVALID OR MALFORMED")
        print("   Action: Try next candidate")
        return False

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python test_judge_candidate.py <model_id>")
        print("\nExample:")
        print("  python test_judge_candidate.py 'dots-studio/dots-3-note-preview:free'")
        sys.exit(1)
    
    model_id = sys.argv[1]
    success = test_judge_candidate(model_id)
    sys.exit(0 if success else 1)
