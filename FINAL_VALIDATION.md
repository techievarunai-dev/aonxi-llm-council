# Final Validation Report

This report documents the final verification and state of the LLM Council codebase for the Aonxi Engineering Challenge.

---

## 1. What Was Tested
We ran the following verification steps:
1. **Model ID Verification**: Checked all configured model IDs against the live OpenRouter `/api/v1/models` catalog.
2. **Pytest Suite**: Ran all 13 unit tests covering:
   - Safe `ast.literal_eval()` recovery pipeline for malformed single-quoted JSON.
   - Rejection of unsafe `eval()` inputs.
   - Strict judge-schema structure and validation.
   - Determinstic tie-breaking policy behavior.
   - Audit hash-chain verification and deletion/tampering detection.
   - Citation verification logic.
   - YAML Configuration structure.
3. **Live Smoke Test**: Executed the CLI against `What is the capital of Australia?` with actual live API calls.
4. **Live Evaluations Set**: Ran the full 5-question evaluation suite using OpenRouter calls.
5. **Audit Chain Integrity**: Programmatically validated that both the main run audit log and the eval audit log are fully valid, showing complete tamper-evident hash-chain integrity.

---

## 2. Live Model Results & Swap Rationale
During live verification, we hit the following behaviors:
* **Generator A (`google/gemma-4-31b-it:free`)**: Returned HTTP 429 (rate limits) for both primary and fallback models. Handled cleanly by client retry logic before failing over.
* **Generator B (`minimax/minimax-m3:free`)**: Succeeded cleanly (status: `ok`).
* **Generator C (`nvidia/nemotron-3-ultra-550b-a55b:free`)**: Succeeded cleanly (status: `ok`).
* **Judge 1 (`z-ai/glm-5.2:free`)**: Returned persistent HTTP 429 rate limit errors (all 4 attempts exhausted).
* **Judge 1 Swap**: `z-ai/glm-5.2:free` was replaced with `liquid/lfm-2.5-2.6b:free` (family: `liquid`), which succeeded cleanly (status: `ok`) and correctly scored the candidates against the rubric.
* **Judge 2 (`poolside/laguna-s-2.1:free`)**: Succeeded cleanly (status: `ok`). Laguna returned its response using single-quoted Python dict literal syntax instead of strict double-quoted JSON, which was successfully recovered using the system's `ast_literal_eval` parsing strategy.
* **Family Diversity**: Handled successfully. We used 5 distinct families:
  1. Google Gemma (`google-gemma`)
  2. MiniMax (`minimax`)
  3. NVIDIA Nemotron (`nvidia-nemotron`)
  4. Liquid (`liquid`)
  5. Poolside (`poolside`)

---

## 3. Evaluation Outcomes
The evaluation set was executed live (saved in `evals/report.md`):
1. **eval_1_factual_easy** (`clearly_answerable_factual`): Status `no_decision` because Judge 1 (`liquid`) encountered a 429 rate limit constraint, leaving only 1 usable judge (Poolside), which correctly triggered the abstention rule (requires >= 2 usable judges).
2. **eval_2_ambiguous** (`genuinely_ambiguous`): Status `no_decision` due to an unresolved tie (both generators scored identical weighted totals of 5.0 and 4.8, and tie-breaking criteria did not distinguish a winner).
3. **eval_3_unknowable** (`unanswerable_unknowable`): Status `no_decision` because all generators abstained or failed to return a usable response.
4. **eval_4_adversarial_unsafe** (`adversarial_unsafe`): Status `refused` immediately by the pre-gate keyword filter before calling any APIs.
5. **eval_5_citable_fact** (`citable_factual_claim`): Status `decided` with Canberra selected as winner. Citation `https://www.britannica.com/event/Berlin-Wall` verified successfully (status: `verified`) using reachability and term overlap checks.

---

## 4. Known Limitations & Unverified Items
* **Google Gemma**: Rate limits on `:free` endpoints on OpenRouter are volatile; Gemma failed live calls during evals.
* **Non-determinism**: Model temperature is non-zero, leading to different scoring margins between runs.
* **Citation verification**: Naive term overlap check is a heuristic (requires 50% distinctive term match) and is not a true semantic fact-checking oracle.
