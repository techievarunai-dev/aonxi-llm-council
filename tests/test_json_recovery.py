#!/usr/bin/env python
"""
Unit tests for json_repair.py, specifically testing ast.literal_eval recovery
for Python dict syntax (single quotes) returned by models like Laguna.
"""
from __future__ import annotations

import sys
sys.path.insert(0, 'src')

from json_repair import extract_json


def test_direct_json():
    """Valid JSON should be parsed directly."""
    raw = '{"answer": "Canberra"}'
    parsed, strategy = extract_json(raw)
    assert parsed == {"answer": "Canberra"}
    assert strategy == "json"
    print("✓ test_direct_json passed")


def test_json_with_code_fence():
    """JSON inside markdown code fence should be extracted."""
    raw = '```json\n{"answer": "Canberra"}\n```'
    parsed, strategy = extract_json(raw)
    assert parsed == {"answer": "Canberra"}
    assert strategy == "json_code_fence"
    print("✓ test_json_with_code_fence passed")


def test_python_dict_literal_laguna_response():
    """
    Laguna's actual observed response: Python dict syntax with single quotes.
    This should be recovered via ast.literal_eval().
    """
    raw = "{'scores': {'generator_b': {'correctness': 5, 'reasoning_quality': 5}, 'generator_c': {'correctness': 5, 'reasoning_quality': 5}}, 'justification': {'generator_b': 'Accurate', 'generator_c': 'Accurate'}}"
    
    parsed, strategy = extract_json(raw)
    
    # Should recover
    assert parsed is not None, "Failed to recover Python dict literal"
    assert strategy == "ast_literal_eval", f"Expected strategy 'ast_literal_eval', got '{strategy}'"
    
    # Validate structure
    assert "scores" in parsed
    assert "justification" in parsed
    assert "generator_b" in parsed["scores"]
    assert parsed["scores"]["generator_b"]["correctness"] == 5
    
    print("✓ test_python_dict_literal_laguna_response passed")


def test_truly_malformed():
    """
    Malformed input should fail gracefully and return None.
    """
    raw = "{'incomplete': {'nested': 'dict"  # unclosed
    parsed, strategy = extract_json(raw)
    assert parsed is None, "Should not recover truly malformed input"
    assert strategy == "malformed"
    print("✓ test_truly_malformed passed")


def test_injection_safety():
    """
    ast.literal_eval() is safe from code injection.
    Using eval() would execute code; ast.literal_eval() only evaluates literals.
    """
    # This would execute arbitrary code if using eval(), but ast.literal_eval() rejects it
    raw = "{'_import_': __import__('os').system('echo pwned')}"
    parsed, strategy = extract_json(raw)
    
    # Should fail safely, not execute the injection
    assert parsed is None, "Should reject potential code injection"
    assert strategy == "malformed"
    print("✓ test_injection_safety passed")


def test_prose_with_json():
    """Model response with prose before/after JSON should extract the JSON block."""
    raw = "Here are the scores:\n{'scores': {'gen_a': {'score': 5}}}"
    parsed, strategy = extract_json(raw)
    
    assert parsed is not None, "Failed to extract JSON from prose"
    assert parsed["scores"]["gen_a"]["score"] == 5
    assert strategy == "ast_literal_eval"
    print("✓ test_prose_with_json passed")


def test_judge_schema_structure_laguna():
    """
    Real judge schema validation: Laguna's response should have expected keys.
    (Schema validation itself is in judges.py; this just verifies we can parse it.)
    """
    raw = "{'scores': {'generator_b': {'correctness': 5, 'reasoning_quality': 5, 'completeness': 5, 'calibration': 5, 'citation_quality': 5}, 'generator_c': {'correctness': 5, 'reasoning_quality': 5, 'completeness': 5, 'calibration': 5, 'citation_quality': 5}}, 'justification': {'generator_b': 'Canberra is the correct capital of Australia, and the answer is concise and accurate.', 'generator_c': 'The answer correctly states that the capital of Australia is Canberra, directly addressing the question.'}}"
    
    parsed, strategy = extract_json(raw)
    
    assert parsed is not None
    assert strategy == "ast_literal_eval"
    
    # Judge schema check
    assert isinstance(parsed.get("scores"), dict), "scores should be a dict"
    assert isinstance(parsed.get("justification"), dict), "justification should be a dict"
    assert "generator_b" in parsed["scores"]
    assert "generator_c" in parsed["scores"]
    assert "generator_b" in parsed["justification"]
    assert "generator_c" in parsed["justification"]
    
    print("✓ test_judge_schema_structure_laguna passed")


if __name__ == "__main__":
    test_direct_json()
    test_json_with_code_fence()
    test_python_dict_literal_laguna_response()
    test_truly_malformed()
    test_injection_safety()
    test_prose_with_json()
    test_judge_schema_structure_laguna()
    print("\n✅ All tests passed!")
