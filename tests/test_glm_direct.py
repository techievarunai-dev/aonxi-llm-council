#!/usr/bin/env python3
"""
Direct GLM Judge Test
=====================

Tests GLM-5.2:free with the PRODUCTION judge prompt and rubric structure.
This is run AFTER the rate limit has recovered to determine:
  1. HTTP response code
  2. Raw output format (what did GLM actually return?)
  3. Parse strategy required (if any)
  4. Valid judge score schema?

Usage:
  cd "/Users/varunmurugan/Downloads/council 2"
  set -a && source .env && set +a
  python test_glm_direct.py

Expected output:
  HTTP 200 with valid scores → proceed to full smoke test
  HTTP 200 with malformed → extend parser
  HTTP 429 → document availability constraint
"""

import json
import sys
import yaml

# Add src to path for imports
sys.path.insert(0, "src")

from openrouter_client import OpenRouterClient, RateLimiter
from json_repair import extract_json
from judges import build_judge_prompt

def load_config():
    """Load config.yaml"""
    with open("config.yaml") as f:
        return yaml.safe_load(f)

def test_glm_direct():
    """Test GLM with production prompt"""
    config = load_config()
    
    # Initialize client with rate limiter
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
    
    # Sample candidates from the successful generators in the last smoke test
    candidates = {
        "generator_b": "The capital of Australia is Canberra.",
        "generator_c": "The capital of Australia is Canberra, directly addressing the question.",
    }
    
    # Build the exact production prompt
    prompt = build_judge_prompt(config["rubric"], candidates)
    messages = [{"role": "user", "content": prompt}]
    
    # Get GLM judge config
    glm_config = next((j for j in config["judges"] if j["family"] == "z-ai-glm"), None)
    
    print("=" * 80)
    print("DIRECT GLM JUDGE TEST (Production Prompt)")
    print("=" * 80)
    print(f"\nModel: {glm_config['model_id']}")
    print(f"Fallbacks: {glm_config.get('fallbacks', [])}")
    print(f"\nCandidates: {list(candidates.keys())}")
    print(f"Rubric: {len(config['rubric']['criteria'])} criteria")
    print("\n" + "-" * 80)
    
    # Call GLM
    result = client.call_with_fallback(
        role="judge_1_direct_test",
        model_id=glm_config["model_id"],
        fallbacks=glm_config.get("fallbacks", []),
        messages=messages,
    )
    
    print("\n📊 DIAGNOSTIC RESULTS")
    print("=" * 80)
    
    # 1. HTTP Response
    print(f"\n1️⃣  HTTP RESPONSE: {result.ok}")
    print(f"   Status codes: {json.dumps([a['status'] for a in result.attempts], indent=6)}")
    print(f"   Model used: {result.model_id_used}")
    print(f"   Error: {result.error}")
    
    if not result.ok:
        print("\n❌ FAILED: Could not reach GLM. Constraint: Rate limit or availability issue.")
        return False
    
    # 2. Raw Output
    print(f"\n2️⃣  RAW OUTPUT ({len(result.raw_text)} chars):")
    print("   " + "-" * 76)
    for line in result.raw_text.split("\n")[:20]:  # Show first 20 lines
        print(f"   {line}")
    if len(result.raw_text.split("\n")) > 20:
        print("   ...[truncated]...")
    print("   " + "-" * 76)
    
    # 3. Parse Strategy
    parsed, strategy = extract_json(result.raw_text)
    print(f"\n3️⃣  PARSE STRATEGY: {strategy}")
    if parsed is None:
        print("   ❌ All strategies failed; response is malformed.")
        return False
    else:
        print("   ✅ Recovery succeeded.")
    
    # 4. Schema Validation
    print(f"\n4️⃣  SCHEMA VALIDATION:")
    
    # Check required top-level keys
    top_keys = set(parsed.keys())
    required_keys = {"scores", "justification"}
    extra_keys = top_keys - required_keys
    
    if extra_keys:
        print(f"   ⚠️  Extra top-level keys (smuggled answer detection): {extra_keys}")
    
    scores = parsed.get("scores", {})
    justification = parsed.get("justification", {})
    
    print(f"   Scores candidates: {list(scores.keys())}")
    print(f"   Justification candidates: {list(justification.keys())}")
    
    # Validate each score object
    all_valid = True
    criterion_names = {c["name"] for c in config["rubric"]["criteria"]}
    max_score = config["rubric"]["max_score_per_criterion"]
    
    for cid, cscores in scores.items():
        print(f"\n   [{cid}]")
        if not isinstance(cscores, dict):
            print(f"     ❌ Scores not a dict: {type(cscores)}")
            all_valid = False
            continue
        
        score_keys = set(cscores.keys())
        missing = criterion_names - score_keys
        extra = score_keys - criterion_names
        
        if missing:
            print(f"     ❌ Missing criteria: {missing}")
            all_valid = False
        if extra:
            print(f"     ⚠️  Extra criteria: {extra}")
        
        for criterion, score in cscores.items():
            if not isinstance(score, (int, float)):
                print(f"     ❌ {criterion}: not a number ({type(score).__name__})")
                all_valid = False
            elif score < 0 or score > max_score:
                print(f"     ❌ {criterion}: {score} out of range [0, {max_score}]")
                all_valid = False
            else:
                print(f"     ✅ {criterion}: {score}")
    
    print("\n" + "=" * 80)
    if all_valid and parsed and top_keys == required_keys:
        print("✅ VERDICT: VALID JUDGE SCORE-SET")
        print("   Action: Proceed to full smoke test with both judges.")
        return True
    elif all_valid and parsed:
        print("⚠️  VERDICT: VALID SCORES BUT SCHEMA ISSUES")
        print(f"   Extra keys detected: {extra_keys}")
        print("   Action: Scores usable; monitor for smuggled content.")
        return True
    else:
        print("❌ VERDICT: MALFORMED OR INVALID SCHEMA")
        print("   Action: Extend parser or evaluate GLM replacement.")
        return False

if __name__ == "__main__":
    success = test_glm_direct()
    sys.exit(0 if success else 1)
