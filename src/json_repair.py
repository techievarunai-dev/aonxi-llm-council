"""
Free models wrap JSON in prose, markdown fences, truncate it, or hallucinate
extra fields. This module tries increasingly aggressive strategies to recover
a valid object, and is explicit about which strategy worked (for audit) or
that all of them failed (for the abstention path). It never invents field
values -- it only extracts/repairs syntax.
"""
from __future__ import annotations

import ast
import json
import re
from typing import Optional, Tuple


def extract_json(raw_text: str) -> Tuple[Optional[dict], str]:
    """Returns (parsed_dict_or_None, strategy_used_or_'failed').
    
    Strategies in order of preference:
    1. direct       - raw JSON parse
    2. fence_stripped - JSON inside ```json...``` fences
    3. balanced_brace_extract - first {...} block found
    4. truncation_repair - repair truncated/unterminated JSON
    5. ast_literal_eval - parse Python dict literal (e.g., single-quoted keys)
    """
    if raw_text is None:
        return None, "failed:empty"

    # 1. Direct parse.
    try:
        return json.loads(raw_text), "json"
    except json.JSONDecodeError:
        pass

    # 2. Strip markdown code fences (```json ... ``` or ``` ... ```).
    fence_match = re.search(r"```(?:json)?\s*(.*?)```", raw_text, re.DOTALL)
    if fence_match:
        candidate = fence_match.group(1).strip()
        try:
            return json.loads(candidate), "json_code_fence"
        except json.JSONDecodeError:
            pass

    # 3. Find the first {...} balanced-brace block by scanning.
    block = _first_balanced_braces(raw_text)
    if block:
        try:
            return json.loads(block), "balanced_brace_extract"
        except json.JSONDecodeError:
            pass

    # 4. Truncation repair: close unterminated strings/braces conservatively.
    if block:
        repaired = _attempt_truncation_repair(block)
        if repaired:
            try:
                return json.loads(repaired), "truncation_repair"
            except json.JSONDecodeError:
                pass

    # 5. ast.literal_eval() fallback: handles Python dict literal syntax
    #    (e.g., {'key': value} with single quotes instead of JSON double quotes)
    if block:
        try:
            parsed = ast.literal_eval(block)
            if isinstance(parsed, dict):
                return parsed, "ast_literal_eval"
        except (ValueError, SyntaxError):
            # ast.literal_eval failed; this is expected for truly malformed responses
            pass

    return None, "malformed"


def _first_balanced_braces(text: str) -> Optional[str]:
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_string = False
    string_char = None
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == string_char:
                in_string = False
                string_char = None
        else:
            if ch in ('"', "'"):
                in_string = True
                string_char = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start:i + 1]
    return None  # never closed -> caller may attempt truncation repair on raw tail


def _attempt_truncation_repair(block: str) -> Optional[str]:
    """Very conservative: close an unterminated string, then pad missing
    closing brackets/braces based on open/close counts. Refuses to guess
    at missing *values* -- only closes syntax."""
    s = block
    # If odd number of unescaped quotes, the last string never closed.
    quote_count = len(re.findall(r'(?<!\\)"', s))
    if quote_count % 2 == 1:
        s += '"'
    open_braces = s.count("{") - s.count("}")
    open_brackets = s.count("[") - s.count("]")
    s += "]" * max(open_brackets, 0)
    s += "}" * max(open_braces, 0)
    return s
