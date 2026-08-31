import os
import sys
import tempfile
import yaml
import pytest
from unittest.mock import MagicMock

sys.path.insert(0, "src")

from audit_log import AuditLog, verify_chain
from citations import verify_citation
from json_repair import extract_json
from judges import run_judge, JudgeOutput
from aggregator import resolve_tie, pick_winner, aggregate_scores, per_judge_candidate_totals
from orchestrator import Orchestrator

def test_audit_hash_chain():
    """Verify that tampering with any audit record breaks the hash chain."""
    with tempfile.TemporaryDirectory() as tmpdir:
        log_path = os.path.join(tmpdir, "test_audit.jsonl")
        audit = AuditLog(log_path)
        
        # Add a couple of events
        h1 = audit.append("test_event_1", {"data": "foo"})
        h2 = audit.append("test_event_2", {"data": "bar"})
        
        # Verify chain is valid initially
        ok, bad_line, reason = verify_chain(log_path)
        assert ok
        assert bad_line is None
        
        # Read the lines
        with open(log_path, "r") as f:
            lines = f.readlines()
            
        # Tamper with content (line 0)
        tampered_lines = list(lines)
        import json
        record = json.loads(tampered_lines[0])
        record["payload"]["data"] = "tampered"
        tampered_lines[0] = json.dumps(record) + "\n"
        
        with open(log_path, "w") as f:
            f.writelines(tampered_lines)
            
        ok, bad_line, reason = verify_chain(log_path)
        assert not ok
        assert bad_line == 0
        assert "mismatch" in reason

def test_audit_deletion_detection():
    """Verify that deleting a record breaks the hash chain."""
    with tempfile.TemporaryDirectory() as tmpdir:
        log_path = os.path.join(tmpdir, "test_audit.jsonl")
        audit = AuditLog(log_path)
        
        audit.append("event_1", {"data": "1"})
        audit.append("event_2", {"data": "2"})
        audit.append("event_3", {"data": "3"})
        
        # Read lines and delete index 1
        with open(log_path, "r") as f:
            lines = f.readlines()
            
        del lines[1]
        
        with open(log_path, "w") as f:
            f.writelines(lines)
            
        ok, bad_line, reason = verify_chain(log_path)
        assert not ok
        assert bad_line == 1
        assert "link broken" in reason

def test_citation_verification_logic(monkeypatch):
    """Test citation reachability and plausibility check."""
    # Test invalid URL format
    res = verify_citation("Claim text", "not-a-url")
    assert res["status"] == "failed"
    
    # Test mock HTTP status codes
    class MockResponse:
        def __init__(self, text, status_code):
            self.text = text
            self.status_code = status_code
            
    def mock_get(url, timeout, headers=None):
        if "google" in url:
            return MockResponse("This page discusses artificial intelligence and machine learning topics.", 200)
        elif "broken" in url:
            return MockResponse("", 404)
        raise Exception("Connection failed")
        
    import requests
    monkeypatch.setattr(requests, "get", mock_get)
    
    # Successful term overlap (verified)
    # Distinctive words in claim: "artificial", "intelligence", "machine", "learning" -> overlap 100%
    res = verify_citation("Artificial intelligence and machine learning", "https://google.com")
    assert res["status"] == "verified"
    
    # Inconclusive term overlap (unverified)
    # Distinctive words: "australia", "canberra", "capital" -> 0 matches in "artificial intelligence..."
    res = verify_citation("Australia Canberra capital", "https://google.com")
    assert res["status"] == "unverified"
    assert "only 0" in res["detail"]
    
    # HTTP 404
    res = verify_citation("Some claim", "https://broken.com")
    assert res["status"] == "failed"
    assert "404" in res["detail"]

def test_judge_schema_strict_validation():
    """Verify that run_judge strictly validates response structures and rejects malformed ones."""
    # Setup mock client
    mock_client = MagicMock()
    rubric = {
        "criteria": [
            {"name": "correctness", "weight": 0.5, "description": "desc"},
            {"name": "completeness", "weight": 0.5, "description": "desc"}
        ],
        "max_score_per_criterion": 5
    }
    candidates = {
        "generator_a": "Answer A",
        "generator_b": "Answer B"
    }
    
    class MockResult:
        def __init__(self, text, ok=True):
            self.raw_text = text
            self.ok = ok
            self.model_id_used = "mock-judge"
            self.latency_ms = 10.0
            self.attempts = []
            self.error = None
            
    # Case 1: Valid structure
    valid_text = '{"scores": {"generator_a": {"correctness": 5, "completeness": 4}, "generator_b": {"correctness": 3, "completeness": 5}}, "justification": {"generator_a": "good", "generator_b": "ok"}}'
    mock_client.call_with_fallback.return_value = MockResult(valid_text)
    out = run_judge(mock_client, "judge_1", "family", "model", [], rubric, candidates)
    assert out.status == "ok"
    
    # Case 2: Missing candidate in scores
    invalid_text_1 = '{"scores": {"generator_a": {"correctness": 5, "completeness": 4}}, "justification": {"generator_a": "good", "generator_b": "ok"}}'
    mock_client.call_with_fallback.return_value = MockResult(invalid_text_1)
    out = run_judge(mock_client, "judge_1", "family", "model", [], rubric, candidates)
    assert out.status == "malformed"
    assert "Missing candidate" in out.error
    
    # Case 3: Score out of bounds (6 > max 5)
    invalid_text_2 = '{"scores": {"generator_a": {"correctness": 6, "completeness": 4}, "generator_b": {"correctness": 3, "completeness": 5}}, "justification": {"generator_a": "good", "generator_b": "ok"}}'
    mock_client.call_with_fallback.return_value = MockResult(invalid_text_2)
    out = run_judge(mock_client, "judge_1", "family", "model", [], rubric, candidates)
    assert out.status == "malformed"
    assert "out of bounds" in out.error
    
    # Case 4: Non-numeric score
    invalid_text_3 = '{"scores": {"generator_a": {"correctness": "high", "completeness": 4}, "generator_b": {"correctness": 3, "completeness": 5}}, "justification": {"generator_a": "good", "generator_b": "ok"}}'
    mock_client.call_with_fallback.return_value = MockResult(invalid_text_3)
    out = run_judge(mock_client, "judge_1", "family", "model", [], rubric, candidates)
    assert out.status == "malformed"
    assert "must be numeric" in out.error

def test_tie_breaking_policy():
    """Verify the tie breaking policy handles ties deterministically."""
    # Setup candidate outputs
    class MockGeneratorOutput:
        def __init__(self, role, answer, status="ok"):
            self.role = role
            self.answer = answer
            self.status = status
            self.citations = []
            
    generators = [
        MockGeneratorOutput("generator_a", "The capital of Australia is Canberra."),
        MockGeneratorOutput("generator_b", "The capital is Canberra, Australia."),
        MockGeneratorOutput("generator_c", "Canberra is the capital.")
    ]
    
    pick = {
        "winner": "generator_a",
        "runner_up": "generator_b",
        "is_tie": True,
        "normalized_margin": 0.02
    }
    
    # Citation results: generator_a has all verified, generator_b has unverified
    citations = {
        "generator_a": [{"status": "verified"}],
        "generator_b": [{"status": "unverified"}]
    }
    
    # Tie resolution
    res = resolve_tie(["generator_a", "generator_b"], pick, generators, citations)
    assert not res["is_tie"]
    assert res["winner"] == "generator_b"
    assert res["tie_break_rule"] == "agent_agreement"
    
    # If agent agreement is a tie, citation cleanliness resolves it
    # Setup generators with distinct answers so agent similarity is identical
    generators_distinct = [
        MockGeneratorOutput("generator_a", "Canberra"),
        MockGeneratorOutput("generator_b", "Sydney"),
        MockGeneratorOutput("generator_c", "Melbourne")
    ]
    res_citation = resolve_tie(["generator_a", "generator_b"], pick, generators_distinct, citations)
    assert not res_citation["is_tie"]
    assert res_citation["winner"] == "generator_a"
    assert res_citation["tie_break_rule"] == "citation_cleanliness"

def test_config_validity():
    """Verify config.yaml contains valid `:free` model IDs and correct families."""
    with open("config.yaml") as f:
        config = yaml.safe_load(f)
        
    assert "generators" in config
    assert "judges" in config
    
    for g in config["generators"]:
        assert g["model_id"].endswith(":free")
        assert len(g["family"]) > 0
        for f in g.get("fallbacks", []):
            assert f.endswith(":free")
            
    for j in config["judges"]:
        assert j["model_id"].endswith(":free")
        assert len(j["family"]) > 0
        for f in j.get("fallbacks", []):
            assert f.endswith(":free")
