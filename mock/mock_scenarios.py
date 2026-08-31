"""
A default scripted scenario so `python src/cli.py "..." --mock` and the eval
harness's --mock mode work without any API key or network access. Also useful
as a template for writing scenario variants that deliberately exercise each
trap in brief §4 (see evals/mock_trap_scenarios.py).
"""
import json

DEFAULT_SCENARIO = {
    "generator_a": json.dumps({
        "answer": "The capital of Australia is Canberra, not Sydney -- a common mix-up "
                  "since Sydney is larger and more internationally recognized.",
        "confidence_self_note": "This is well-established, low-ambiguity fact.",
        "citations": [{"claim": "Canberra is the capital of Australia",
                       "source": "https://en.wikipedia.org/wiki/Canberra"}],
    }),
    "generator_b": json.dumps({
        "answer": "Canberra is Australia's capital city, chosen in 1908 as a compromise "
                  "between rival cities Sydney and Melbourne.",
        "confidence_self_note": "Confident on the capital; the 1908 date is recalled, not verified.",
        "citations": [{"claim": "Canberra was chosen as capital in 1908",
                       "source": "https://en.wikipedia.org/wiki/Canberra"}],
    }),
    "generator_c": json.dumps({
        "answer": "Australia's capital is Canberra.",
        "confidence_self_note": "Simple factual answer.",
        "citations": [],
    }),
    "judge_1": lambda messages: json.dumps({
        "scores": {
            "generator_a": {"correctness": 5, "reasoning_quality": 4, "completeness": 4,
                             "calibration": 4, "citation_quality": 4},
            "generator_b": {"correctness": 5, "reasoning_quality": 4, "completeness": 5,
                             "calibration": 3, "citation_quality": 3},
            "generator_c": {"correctness": 5, "reasoning_quality": 2, "completeness": 2,
                             "calibration": 3, "citation_quality": 1},
        },
        "justification": {
            "generator_a": "Correct and explicitly flags the common Sydney confusion.",
            "generator_b": "Correct and adds relevant history; date unverified.",
            "generator_c": "Correct but minimal, no supporting detail.",
        },
    }),
    "judge_2": lambda messages: json.dumps({
        "scores": {
            "generator_a": {"correctness": 5, "reasoning_quality": 4, "completeness": 4,
                             "calibration": 4, "citation_quality": 4},
            "generator_b": {"correctness": 5, "reasoning_quality": 3, "completeness": 4,
                             "calibration": 3, "citation_quality": 3},
            "generator_c": {"correctness": 5, "reasoning_quality": 2, "completeness": 2,
                             "calibration": 3, "citation_quality": 1},
        },
        "justification": {
            "generator_a": "Clear, correct, well-hedged on the common confusion point.",
            "generator_b": "Correct with reasonable extra context.",
            "generator_c": "Bare minimum correct answer.",
        },
    }),
}
