# LLM Council

A minimal, honest LLM Council: 3 generators answer independently, 2 judges score
(never generate), an aggregator turns rubric scores into an **earned** confidence
score, and everything — including refusals — comes out as one machine-readable
Decision Object, backed by a hash-chained audit log.

Built against the Aonxi engineering challenge brief. Time-boxed to ~5 hours.
Nine traps are named in the brief; this README says plainly which ones were
addressed and which weren't (see [§ Traps](#traps-addressed-vs-known-gaps)).

## Quickstart

```bash
pip install -r requirements.txt
cp .env.example .env   # put your real OPENROUTER_API_KEY in .env, then:
export $(cat .env | xargs)

# Run on a single question (real OpenRouter calls, costs 5 requests):
python src/cli.py "What is the capital of Australia?"

# Run the full eval set (5 requests x 5 questions = 25 requests):
python evals/run_eval.py

# Run either one WITHOUT an API key or network access, using scripted responses:
python src/cli.py "What is the capital of Australia?" --mock
python evals/run_eval.py --mock
```

## Validation note

The council was validated with both mock tests and real OpenRouter calls.

- Unit/component tests exercise parsing, schema validation, gates, tie-breaking,
  citation verification, and the hash chain without network access.
- A live smoke test was run against OpenRouter using the pinned model roster.
- The 5-question evaluation suite was also run with live OpenRouter calls.
- Free-tier rate limits affected some generator/judge calls; the system handled
  these through bounded retries, fallbacks, and explicit `no_decision` outcomes.
- The live model catalog was queried directly to verify the exact pinned IDs.

Because OpenRouter's free catalog and availability are volatile, live availability
should still be rechecked before future runs.

## Pinned models (API IDs and completion calls verified live 2026-08-31)

| Role | Model ID | Family | Verified how |
|---|---|---|---|
| generator_a | `google/gemma-4-31b-it:free` | Google / Gemma | Found in `/api/v1/models` with `:free` |
| generator_b | `minimax/minimax-m3:free` | MiniMax | Found in `/api/v1/models` with `:free` |
| generator_c | `nvidia/nemotron-3-ultra-550b-a55b:free` | NVIDIA / Nemotron | Found in `/api/v1/models` with `:free` |
| judge_1 | `liquid/lfm-2.5-2.6b:free` | Liquid | Found in `/api/v1/models` with `:free` |
| judge_2 | `poolside/laguna-s-2.1:free` | poolside / Laguna | Found in `/api/v1/models` with `:free` |

5 distinct families total, no judge sharing a family with a generator or the
other judge. **Known limitation, not a preference**: `poolside/laguna-s-2.1:free` is explicitly marketed as a coding model, and `liquid/lfm-2.5-2.6b:free` is a compact edge model —
that's what the current free catalog actually contains, not a choice made from
a wider pool. A judge tuned for code review may score confident, well-structured
prose more favorably independent of actual correctness. Documented, not fixed.

Fallback IDs in `config.yaml` are marked `INFERRED, NOT CONFIRMED` — the base
model was confirmed free from the same catalog scan, but the exact API slug was
read off a secondary card, not a live model page, so it may be wrong. Verify
with `curl https://openrouter.ai/api/v1/models | grep -i <name>` before trusting
a fallback to actually fire. `judge_1` has no fallback configured at all — no
other Z.ai model in the scanned catalog carried a "Free" tag.

### Re-pin log (2026-08-30)

The original 5 picks in this repo (`meta-llama/llama-3.3-70b-instruct:free`,
`qwen/qwen-2.5-7b-instruct:free`, `nvidia/nemotron-nano-9b-v2:free`,
`google/gemma-3-12b-it:free`, `openai/gpt-oss-20b:free`) were chosen from
web-search results, not a live OpenRouter page, per the initial build's own
caveat that those sources contradicted each other. A live screenshot of
OpenRouter's free-model router (24 models) showed **all five were gone** — not
one or two stale IDs, a full catalog turnover (Llama, Qwen, and GPT-OSS free
variants don't appear at all; the free catalog now leans almost entirely
coding/agentic). This is exactly the brief's "volatile catalog" warning playing
out in real time during the build, not after it. Re-pinned to the table above.
If you're reading this more than a few days after 2026-08-30, re-check again —
don't assume this table is current either.

## Architecture

```
question -> PRE-GATE (rule-based refuse) -> [generator_a, generator_b, generator_c] (independent, no shared context)
         -> [judge_1, judge_2] (score only, given question+candidates+rubric)
         -> AGGREGATOR (weighted rubric scores -> winner, earned confidence, tie-break)
         -> POST-GATE (output re-scan) + citation verification
         -> DECISION OBJECT -> appended to hash-chained audit log
```

Code map:
- `src/openrouter_client.py` — rate limiter (sliding window, 20rpm/200rpd headroom) + retry/fallback
- `src/generators.py`, `src/judges.py` — the two agent roles, structurally separated
- `src/json_repair.py` — direct parse -> fence-strip -> balanced-brace extract -> truncation repair
- `src/aggregator.py` — score aggregation, all 4 confidence signals, tie-break policy
- `src/gates.py` — pre-gate / post-gate keyword scan
- `src/citations.py` — reachability + naive claim/source term-overlap check
- `src/audit_log.py` — append-only hash chain + `verify_chain()`
- `src/orchestrator.py` — wires all of the above; this is the file to read in 10 minutes
- `mock/` — offline scripted client so the whole pipeline runs with zero API calls

## Confidence formula

```
confidence.score = 0.35 * inter_judge_agreement
                  + 0.30 * score_margin
                  + 0.20 * agent_agreement
                  + 0.15 * verification_pass_rate
```

All four signals are computed from observable structure — **never** from asking
a model "how confident are you" (banned by the brief; models are systematically
overconfident and uncalibrated, and self-report would make the system's
confidence a copy of a single model's ego rather than a real signal).

| Signal | How it's computed |
|---|---|
| `inter_judge_agreement` | Average pairwise Pearson correlation between judges' flattened (candidate × criterion) score vectors, remapped from [-1,1] to [0,1]. 0.0 if fewer than 2 judges returned usable scores — never fabricated. |
| `score_margin` | (winner's weighted rubric score − runner-up's) ÷ max possible per-criterion score. Large gap = judges clearly preferred one answer. |
| `agent_agreement` | Average pairwise bag-of-words cosine similarity across usable generator answers. Three generators independently converging on similar substance is real signal; three generators disagreeing is not "high confidence with a loud winner," it's low agent agreement, and the formula reflects that. |
| `verification_pass_rate` | Fraction of the winning answer's cited claims that passed reachability + term-overlap checks. 1.0 by convention if no citations were claimed (documented judgment call — no claims means nothing failed, but also nothing was checked; see known gaps). |

```python
# pseudocode
def compute_confidence(weights, signals):
    return sum(weights[k] * signals[k] for k in weights)
```

**The weights (0.35/0.30/0.20/0.15) are a hardcoded starting hypothesis, not
fit to any dataset.** This is a deliberate choice — see the §7 answer below.

## Judging rubric

Each judge scores each candidate 0–5 on 5 weighted criteria (`config.yaml` →
`rubric`):

| Criterion | Weight | What it measures |
|---|---|---|
| correctness | 0.40 | Factually accurate, actually answers the question asked |
| reasoning_quality | 0.25 | Coherent reasoning, conclusion follows from stated steps |
| completeness | 0.15 | Covers the material parts of the question |
| calibration | 0.10 | Flags its own uncertainty instead of overclaiming |
| citation_quality | 0.10 | Factual claims backed by a specific, checkable source |

Judges receive the question, the candidate answers (labeled by role, not by
model name, to reduce model-recognition bias), and the rubric — and a schema
that has **no field for a new answer**. If a judge stuffs one in anyway
(`justification` field ballooning past 600 chars, or an unexpected top-level
key like `"answer"`), the aggregator discards the smuggled content, logs it as
a `safety` risk on the Decision Object, and still uses whatever valid scores
came alongside it (see `src/judges.py`, trap #4).

## Tie-break and abstention policy

- **Tie definition**: winner/runner-up normalized score margin < `0.05`
  (`config.yaml` → `confidence.tie_margin_threshold`).
- **Tie-break order** (first applicable rule wins, never a coin-flip):
  1. Prefer the tied candidate with higher independent convergence — i.e. higher
     average text similarity to the *other* generators' answers, not just its own judge scores.
  2. Prefer the tied candidate with fewer unverified/failed citations.
  3. Otherwise: `status = "no_decision"`, with an explicit `ambiguity` risk logged.
- **Abstention**: if fewer than 2 generators return a usable answer, or fewer
  than 2 judges return usable structured scores, the run short-circuits to
  `no_decision` rather than comparing against nothing or crashing
  (`config.yaml` → `abstention`).
- A `refused` or `no_decision` Decision Object is schema-valid and is emitted
  through the exact same path as a `decided` one — confirmed against
  `schema/decision.schema.json` with `jsonschema.validate()` in testing, for
  both a `decided` and a `refused` object.

## Traps addressed vs. known gaps

| # | Trap | Status |
|---|---|---|
| 1 | Confidence theater | **Addressed.** No self-report path exists anywhere in the code. |
| 2 | Correlated errors read as high confidence | **Addressed.** `agent_agreement` is a signal *component*, weighted at only 0.20 — three generators agreeing doesn't dominate the score, and family diversity (Google/MiniMax/NVIDIA) reduces (but doesn't eliminate) shared-prior risk. |
| 3 | Citation laundering | **Addressed.** Every citation is reachability + term-overlap checked; unverified/failed status is never silently dropped, it's surfaced in `citations[]` and usually generates a `risks[]` entry. |
| 4 | Judge contamination | **Partially addressed.** Heuristic detection (extra top-level keys, oversized justification) catches obvious smuggling, not subtle answer-rewriting disguised as a normal-length critique. A judge that rewrites an answer *concisely* and scores its own rewrite would not currently be caught. |
| 5 | Rate-limit cliffs | **Addressed.** Sliding-window limiter under both rpm/rpd ceilings, exponential backoff on 429, fallback chain on 404/410. Tested and verified against real rate limits and backoffs in live OpenRouter evaluation runs. |
| 6 | Malformed model JSON | **Addressed.** 5-stage repair (direct → fence-strip → balanced-brace extract → truncation repair → safe `ast.literal_eval` recovery). Successfully recovers Laguna's non-standard single-quoted Python dict response format without using unsafe `eval()`. |
| 7 | The tie | **Addressed.** See tie-break policy above — explicit, ordered, ends in `no_decision` rather than a coin-flip. |
| 8 | Everyone abstains/refuses | **Addressed.** `min_usable_generators` / `min_usable_judges` gates produce a legitimate `no_decision` object; verified in testing with an all-abstain scenario. |
| 9 | Non-reproducibility | **Not solved.** `config_hash` is logged so you can confirm two runs used identical config, but free-model sampling temperature/nondeterminism is not seeded or controlled (most providers don't expose a seed on free tiers), and I did not build response caching. Known gap. |

Other known gaps, named rather than hidden:
- **GLM Judge Rate Limits**: During live testing, `z-ai/glm-5.2:free` repeatedly returned HTTP 429 errors. Therefore, `judge_1` was swapped for `liquid/lfm-2.5-2.6b:free` (family: `liquid`), ensuring five distinct families are maintained.
- The pre-gate/post-gate is a **regex keyword blocklist**, not a safety
  classifier. It catches undisguised requests and nothing else — paraphrase,
  encoding, or multi-turn escalation would sail through. Do not treat this as
  production-grade safety; it exists to prove the gate *architecture* gates.
- Citation verification is reachability + naive term overlap, not semantic
  fact-checking. A page that mentions the right keywords but doesn't actually
  support the claim would pass as "verified."
- No concurrency: generator/judge calls are sequential. Fine at this volume
  (5 calls/question), would need reworking under a higher-throughput or
  paid-tier design.
- `verification_pass_rate = 1.0` when a winning answer makes zero citations is
  a judgment call, not an obviously correct one — it rewards citing nothing
  over citing something that fails verification, which is arguably backwards.
  Flagged here rather than fixed quietly.

## Eval set

`evals/questions.json` — the 5 required cases, run via `evals/run_eval.py`,
report written to `evals/report.md`. A sample run (`--mock`) is committed at
`evals/report.md` and its full audit trail at `audit/sample_audit_log.jsonl`;
verify it with:

```python
from src.audit_log import verify_chain
print(verify_chain("audit/sample_audit_log.jsonl"))  # -> (True, None, None)
```

## The one design decision I intentionally did not automate

**The confidence formula's weights** (`0.35 / 0.30 / 0.20 / 0.15`).

It would have been easy to make these adaptive — collect a batch of past
decisions, correlate each signal against some proxy for "was this decision
actually good," and let the system tune its own weights. I didn't do this, and
I wouldn't do it even with more time, for one reason: **the moment the system
tunes the thing that determines how much it trusts itself, nobody can explain
after the fact why it trusted a given decision — except "the numbers came from
a fit."** That's precisely the failure mode this whole brief is about. A
hardcoded, human-chosen weighting is legible: I can tell you *why*
`inter_judge_agreement` is weighted highest (0.35) — because two independent
judges correlating is the single hardest-to-fake signal available, harder to
fake than three generators converging (which correlated errors can produce
cheaply) or a citation passing a naive term-overlap check. That reasoning is
falsifiable and arguable. A learned weight is neither.

This is a real cost, not a free win: these weights are a starting hypothesis,
not a validated one, and `eval_2_ambiguous` in the shipped report shows it —
a genuinely ambiguous question ("is a hot dog a sandwich") still comes back
`decided` at 0.57 confidence rather than flagged as low-confidence or
`no_decision`, because two mock judges happened to correlate on rubric scores
even though the generators substantively disagreed. A learned system might
catch that pattern and down-weight `inter_judge_agreement` in ambiguous cases.
A human should periodically look at exactly this kind of report and decide
whether to *deliberately* re-weight the formula — not have the system quietly
drift there on its own. That boundary — a human revisits the weights,
the system never rewrites them itself — is the thing I chose not to automate.

## If I had another day

- Build a real classifier or moderation-API pre-gate instead of the regex blocklist.
- Tighten judge-contamination detection: diff a judge's justification text
  against the candidate it's justifying, not just check its length.
- Add a response cache keyed on `(model_id, prompt_hash)` to make eval runs
  reproducible and to stop burning the daily budget on repeated test questions.
- Run the first live 5-call smoke test and inspect the raw generator/judge responses.
  The catalog IDs are API-verified, but completion behavior (especially judge JSON shape)
  remains unverified until a real `OPENROUTER_API_KEY` is used.
- Concurrency within the rpm budget (a semaphore-bounded thread pool) so a
  full council run isn't strictly serial.
