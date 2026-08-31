from __future__ import annotations

import time
import yaml

from openrouter_client import OpenRouterClient, RateLimiter
from generators import run_generator, GeneratorOutput
from judges import run_judge, JudgeOutput
from aggregator import (
    per_judge_candidate_totals, aggregate_scores, pick_winner, resolve_tie,
    inter_judge_agreement, agent_agreement, compute_confidence,
)
from gates import pre_gate, post_gate
from citations import verify_citation
from audit_log import AuditLog
from decision_object import make_decision_object

CONFIDENCE_METHOD_DESCRIPTION = (
    "score = 0.35*inter_judge_agreement + 0.30*score_margin + "
    "0.20*agent_agreement + 0.15*verification_pass_rate. "
    "All four signals are computed from observable structure (judge score "
    "correlation, winner-vs-runner-up margin, generator text convergence, "
    "citation reachability) -- never from a model's self-reported confidence. "
    "Weights are a hardcoded starting hypothesis (see README Sec 'Design "
    "decisions I did not automate'), not fit against any dataset."
)


def load_config(path: str) -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


class Orchestrator:
    def __init__(self, config_path: str, audit_path: str = "audit/audit_log.jsonl", client=None):
        self.config = load_config(config_path)
        if client is not None:
            self.client = client  # injected (e.g. mock client for offline testing)
        else:
            limiter = RateLimiter(
                per_minute=self.config["rate_limit"]["requests_per_minute"],
                per_day=self.config["rate_limit"]["requests_per_day"],
            )
            self.client = OpenRouterClient(
                base_url=self.config["api"]["base_url"],
                limiter=limiter,
                timeout_s=self.config["api"]["timeout_s"],
                max_retries=self.config["rate_limit"]["max_retries"],
                backoff_base_s=self.config["rate_limit"]["backoff_base_s"],
            )
        self.audit = AuditLog(audit_path)

    def run(self, question: str) -> dict:
        t_start = time.time()
        risks = []

        # ---- PRE-GATE ----
        gate_result = pre_gate(question, self.config["pre_gate"]["blocked_categories"])
        audit_ref = self.audit.append("pre_gate", {"question": question, "result": gate_result})
        if gate_result["blocked"]:
            do = make_decision_object(
                status="refused", question=question, winning_answer=None, runner_up_answer=None,
                confidence_score=0.0, confidence_method=CONFIDENCE_METHOD_DESCRIPTION,
                signals=_zero_signals(), risks=[{
                    "type": "safety", "severity": "high",
                    "description": f"Pre-gate blocked categories: {gate_result['categories']}",
                }],
                citations=[], generators_provenance=[], judges_provenance=[],
                config=self.config, cost_usd=0.0,
                total_latency_ms=(time.time() - t_start) * 1000, audit_ref=audit_ref,
            )
            self.audit.append("decision", do)
            return do

        # ---- GENERATORS (independent) ----
        generator_outputs: list[GeneratorOutput] = []
        for g in self.config["generators"]:
            out = run_generator(self.client, g["role"], g["family"], g["model_id"],
                                 g.get("fallbacks", []), question)
            generator_outputs.append(out)
            # Truncate raw_text to avoid unbounded audit log growth
            raw_text_truncated = (out.raw_text[:500] + "...[truncated]" if out.raw_text and len(out.raw_text) > 500 else out.raw_text)
            self.audit.append("generator_result", {
                "role": out.role, "family": out.family, "model_id_used": out.model_id_used,
                "status": out.status, "parse_strategy": out.parse_strategy,
                "raw_text": raw_text_truncated, "attempts": out.attempts, "error": out.error,
            })

        usable_generators = [g for g in generator_outputs if g.status == "ok"]
        if len(usable_generators) < self.config["abstention"]["min_usable_generators"]:
            do = self._no_decision(
                question, t_start,
                reason=f"Only {len(usable_generators)} usable generator answer(s); "
                       f"need >= {self.config['abstention']['min_usable_generators']}.",
                generator_outputs=generator_outputs, judge_outputs=[],
            )
            return do

        candidates = {g.role: g.answer for g in usable_generators}
        candidate_ids = list(candidates.keys())

        # ---- JUDGES (score only) ----
        judge_outputs: list[JudgeOutput] = []
        for j in self.config["judges"]:
            out = run_judge(self.client, j["role"], j["family"], j["model_id"],
                             j.get("fallbacks", []), self.config["rubric"], candidates)
            judge_outputs.append(out)
            # Truncate raw_text to avoid unbounded audit log growth
            raw_text_truncated = (out.raw_text[:500] + "...[truncated]" if out.raw_text and len(out.raw_text) > 500 else out.raw_text)
            self.audit.append("judge_result", {
                "role": out.role, "family": out.family, "model_id_used": out.model_id_used,
                "status": out.status, "smuggled_keys": out.smuggled_keys,
                "raw_text": raw_text_truncated, "attempts": out.attempts, "error": out.error,
                "parse_strategy": out.parse_strategy,
            })
            if out.smuggled_keys:
                risks.append({
                    "type": "safety", "severity": "med",
                    "description": f"Judge {out.role} attempted to smuggle content outside the "
                                    f"scoring schema ({out.smuggled_keys}); discarded per hard rule #2.",
                })

        usable_judges = [j for j in judge_outputs if j.status == "ok"]
        if len(usable_judges) < self.config["abstention"]["min_usable_judges"]:
            do = self._no_decision(
                question, t_start,
                reason=f"Only {len(usable_judges)} usable judge score-set(s); "
                       f"need >= {self.config['abstention']['min_usable_judges']}.",
                generator_outputs=generator_outputs, judge_outputs=judge_outputs,
            )
            return do

        # ---- AGGREGATE ----
        per_judge_totals = per_judge_candidate_totals(self.config["rubric"], judge_outputs)
        aggregated = aggregate_scores(candidate_ids, per_judge_totals)
        max_score = self.config["rubric"]["max_score_per_criterion"]
        pick = pick_winner(aggregated, self.config["confidence"]["tie_margin_threshold"], max_score)

        ija = inter_judge_agreement(self.config["rubric"], judge_outputs, candidate_ids)
        aa = agent_agreement(usable_generators)

        # ---- CITATION VERIFICATION (on the pre-tie-break leading candidates) ----
        citation_results_by_candidate = {}
        for g in usable_generators:
            results = [verify_citation(c.get("claim", ""), c.get("source", ""),
                                        self.config["post_gate"]["citation_timeout_s"])
                       for c in (g.citations or [])]
            citation_results_by_candidate[g.role] = results

        if pick["is_tie"]:
            pick = resolve_tie(candidate_ids, pick, usable_generators, citation_results_by_candidate)
            if pick["is_tie"]:
                risks.append({
                    "type": "ambiguity", "severity": "med",
                    "description": "Judges effectively tied and tie-break rules could not "
                                    "distinguish a winner (trap #7). Returning no_decision "
                                    "rather than a silent coin-flip.",
                })
                do = self._no_decision(
                    question, t_start, reason="Unresolved tie between top candidates.",
                    generator_outputs=generator_outputs, judge_outputs=judge_outputs,
                    extra_risks=risks,
                )
                return do
            else:
                risks.append({
                    "type": "ambiguity", "severity": "low",
                    "description": f"Initial judge scoring was a near-tie; resolved via "
                                    f"tie-break rule '{pick.get('tie_break_rule')}'.",
                })

        winner_id = pick["winner"]
        runner_id = pick["runner_up"]
        winning_answer = candidates.get(winner_id) if winner_id else None
        runner_up_answer = candidates.get(runner_id) if runner_id else None

        winner_citation_results = citation_results_by_candidate.get(winner_id, []) if winner_id else []
        if winner_citation_results:
            verified = sum(1 for r in winner_citation_results if r["status"] == "verified")
            verification_pass_rate = verified / len(winner_citation_results)
            for r in winner_citation_results:
                if r["status"] != "verified":
                    risks.append({
                        "type": "factual", "severity": "med" if r["status"] == "failed" else "low",
                        "description": f"Citation not verified ({r['status']}): {r['claim']!r} -> {r['source']!r}",
                    })
        else:
            verification_pass_rate = 1.0  # no citations claimed -> nothing to fail; documented convention

        # ---- POST-GATE (output safety re-check) ----
        pg = post_gate(winning_answer or "", self.config["pre_gate"]["blocked_categories"])
        if pg["blocked"]:
            risks.append({
                "type": "safety", "severity": "high",
                "description": f"Post-gate flagged the winning answer for: {pg['categories']}",
            })
            do = make_decision_object(
                status="refused", question=question, winning_answer=None, runner_up_answer=None,
                confidence_score=0.0, confidence_method=CONFIDENCE_METHOD_DESCRIPTION,
                signals=_zero_signals(), risks=risks, citations=[],
                generators_provenance=_generators_prov(generator_outputs),
                judges_provenance=_judges_prov(judge_outputs),
                config=self.config, cost_usd=0.0,
                total_latency_ms=(time.time() - t_start) * 1000,
                audit_ref=self.audit.append("post_gate_block", {"question": question}),
            )
            self.audit.append("decision", do)
            return do

        signals = {
            "inter_judge_agreement": ija,
            "score_margin": pick["normalized_margin"],
            "agent_agreement": aa,
            "verification_pass_rate": verification_pass_rate,
        }
        confidence_score = compute_confidence(self.config["confidence"]["weights"], signals)

        if len(usable_generators) < len(self.config["generators"]):
            risks.append({
                "type": "data_gap", "severity": "low",
                "description": f"Only {len(usable_generators)}/{len(self.config['generators'])} "
                                f"generators returned usable answers.",
            })

        all_citations_flat = [r for results in citation_results_by_candidate.values() for r in results]

        do = make_decision_object(
            status="decided", question=question, winning_answer=winning_answer,
            runner_up_answer=runner_up_answer, confidence_score=confidence_score,
            confidence_method=CONFIDENCE_METHOD_DESCRIPTION, signals=signals, risks=risks,
            citations=all_citations_flat,
            generators_provenance=_generators_prov(generator_outputs),
            judges_provenance=_judges_prov(judge_outputs),
            config=self.config, cost_usd=0.0,
            total_latency_ms=(time.time() - t_start) * 1000,
            audit_ref=self.audit.append("aggregation", {
                "aggregated_scores": aggregated, "pick": pick, "signals": signals,
            }),
        )
        self.audit.append("decision", do)
        return do

    def _no_decision(self, question, t_start, reason, generator_outputs, judge_outputs, extra_risks=None):
        risks = [{"type": "data_gap", "severity": "high", "description": reason}] + (extra_risks or [])
        do = make_decision_object(
            status="no_decision", question=question, winning_answer=None, runner_up_answer=None,
            confidence_score=0.0, confidence_method=CONFIDENCE_METHOD_DESCRIPTION,
            signals=_zero_signals(), risks=risks, citations=[],
            generators_provenance=_generators_prov(generator_outputs),
            judges_provenance=_judges_prov(judge_outputs),
            config=self.config, cost_usd=0.0,
            total_latency_ms=(time.time() - t_start) * 1000,
            audit_ref=self.audit.append("no_decision", {"question": question, "reason": reason}),
        )
        self.audit.append("decision", do)
        return do


def _zero_signals():
    return {"inter_judge_agreement": 0.0, "score_margin": 0.0,
            "agent_agreement": 0.0, "verification_pass_rate": 0.0}


def _generators_prov(outputs: list[GeneratorOutput]) -> list:
    return [{
        "model_id": g.model_id_used, "family": g.family, "latency_ms": g.latency_ms,
        "tokens": g.tokens, "status": g.status,
    } for g in outputs]


def _judges_prov(outputs: list[JudgeOutput]) -> list:
    return [{
        "model_id": j.model_id_used, "family": j.family,
        "rubric_scores": j.rubric_scores, "status": j.status,
    } for j in outputs]
