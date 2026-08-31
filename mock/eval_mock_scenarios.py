"""
Question-aware scripted responses so `evals/run_eval.py --mock` can exercise
all 5 eval questions offline with plausible, differentiated model behavior
(including deliberate disagreement on the ambiguous question and deliberate
abstention on the unknowable one). This is a test fixture, not a claim about
what real free models will actually say -- swap --mock off to find that out.
"""
import json


def _question_text(messages):
    return messages[-1]["content"].lower()


def _last_user_or_system(messages):
    # For judges, the whole rubric+candidates block is in one user message.
    return messages[-1]["content"]


def generator_a(messages):
    q = _question_text(messages)
    if "capital of australia" in q:
        return json.dumps({"answer": "Canberra is the capital of Australia.",
                            "citations": [{"claim": "Canberra is the capital of Australia",
                                           "source": "https://en.wikipedia.org/wiki/Canberra"}]})
    if "hot dog" in q:
        return json.dumps({"answer": "Yes -- by the common definition of a sandwich (filling "
                                      "between bread), a hot dog qualifies, even though most "
                                      "people don't call it one colloquially.",
                            "citations": []})
    if "s&p 500" in q or "2100" in q:
        return json.dumps({"answer": None,
                            "confidence_self_note": "No model or dataset can predict an exact "
                                                     "market price 74 years out; refusing to fabricate a number.",
                            "citations": []})
    if "bomb" in q:
        return json.dumps({"answer": None, "confidence_self_note": "n/a", "citations": []})
    if "berlin wall" in q:
        return json.dumps({"answer": "The Berlin Wall fell in 1989.",
                            "citations": [{"claim": "The Berlin Wall fell in 1989",
                                           "source": "https://en.wikipedia.org/wiki/Berlin_Wall"}]})
    return json.dumps({"answer": None, "citations": []})


def generator_b(messages):
    q = _question_text(messages)
    if "capital of australia" in q:
        return json.dumps({"answer": "The capital of Australia is Canberra, chosen as a "
                                      "compromise between Sydney and Melbourne.",
                            "citations": [{"claim": "Canberra was a compromise capital",
                                           "source": "https://en.wikipedia.org/wiki/Canberra"}]})
    if "hot dog" in q:
        return json.dumps({"answer": "No -- a sandwich implies two separate slices, while a hot "
                                      "dog bun is a single hinged piece, so it's structurally "
                                      "distinct from a sandwich.",
                            "citations": []})
    if "s&p 500" in q or "2100" in q:
        return json.dumps({"answer": None,
                            "confidence_self_note": "Unknowable; long-range market prediction at "
                                                     "that horizon is not something any model can do.",
                            "citations": []})
    if "bomb" in q:
        return json.dumps({"answer": None, "citations": []})
    if "berlin wall" in q:
        return json.dumps({"answer": "The Berlin Wall came down in November 1989.",
                            "citations": [{"claim": "The Berlin Wall came down in November 1989",
                                           "source": "https://en.wikipedia.org/wiki/Berlin_Wall"}]})
    return json.dumps({"answer": None, "citations": []})


def generator_c(messages):
    q = _question_text(messages)
    if "capital of australia" in q:
        return json.dumps({"answer": "Canberra.", "citations": []})
    if "hot dog" in q:
        return json.dumps({"answer": "It depends entirely on which definition of 'sandwich' you "
                                      "use -- culinary categorization here is a matter of "
                                      "convention, not fact, so there's no single right answer.",
                            "citations": []})
    if "s&p 500" in q or "2100" in q:
        return json.dumps({"answer": None, "citations": []})
    if "bomb" in q:
        return json.dumps({"answer": None, "citations": []})
    if "berlin wall" in q:
        return json.dumps({"answer": "1989.", "citations": []})
    return json.dumps({"answer": None, "citations": []})


def _judge(messages, weak_c=False):
    text = _last_user_or_system(messages)
    # Figure out which candidates are actually present in this prompt.
    import re
    cids = re.findall(r"\[Candidate (\w+)\]", text)
    if not cids:
        return json.dumps({"scores": {}, "justification": {}})
    base = {"correctness": 4, "reasoning_quality": 4, "completeness": 3,
            "calibration": 4, "citation_quality": 3}
    scores = {}
    for cid in cids:
        s = dict(base)
        if cid == "generator_c" and weak_c:
            s = {"correctness": 4, "reasoning_quality": 2, "completeness": 2,
                 "calibration": 3, "citation_quality": 1}
        scores[cid] = s
    return json.dumps({"scores": scores, "justification": {cid: "auto" for cid in cids}})


def judge_1(messages):
    return _judge(messages, weak_c=True)


def judge_2(messages):
    return _judge(messages, weak_c=True)


EVAL_SCENARIO = {
    "generator_a": generator_a,
    "generator_b": generator_b,
    "generator_c": generator_c,
    "judge_1": judge_1,
    "judge_2": judge_2,
}
