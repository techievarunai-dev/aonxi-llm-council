"""
Thin, rate-limited OpenRouter client.

Handles the two constraints that actually shape this project (see brief §1):
  - ~20 req/min, ~200 req/day free-tier ceiling -> sliding-window limiter + backoff
  - volatile free catalog -> per-role fallback chain, tried in order

Deliberately synchronous and boring. A 5-call-per-question council does not need
an async event loop; it needs to not get 429'd, and to fail loudly and specifically
when a model is gone.
"""
from __future__ import annotations

import os
import time
import json
import collections
from dataclasses import dataclass, field
from typing import Optional

import requests
from dotenv import load_dotenv

load_dotenv()



class RateLimiter:
    """Sliding-window limiter for requests-per-minute and requests-per-day."""

    def __init__(self, per_minute: int, per_day: int):
        self.per_minute = per_minute
        self.per_day = per_day
        self._minute_hits: collections.deque = collections.deque()
        self._day_hits: collections.deque = collections.deque()

    def _prune(self, now: float) -> None:
        while self._minute_hits and now - self._minute_hits[0] > 60:
            self._minute_hits.popleft()
        while self._day_hits and now - self._day_hits[0] > 86400:
            self._day_hits.popleft()

    def acquire(self) -> None:
        while True:
            now = time.time()
            self._prune(now)
            if len(self._day_hits) >= self.per_day:
                raise RuntimeError(
                    f"Daily request budget exhausted ({self.per_day}/day). "
                    "Refusing to call the API further this run."
                )
            if len(self._minute_hits) < self.per_minute:
                self._minute_hits.append(now)
                self._day_hits.append(now)
                return
            sleep_for = 60 - (now - self._minute_hits[0]) + 0.05
            time.sleep(max(sleep_for, 0.05))


@dataclass
class CallResult:
    ok: bool
    model_id_used: Optional[str] = None
    raw_text: Optional[str] = None
    latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    error: Optional[str] = None
    attempts: list = field(default_factory=list)  # audit trail of tried model IDs / errors


class OpenRouterClient:
    def __init__(self, base_url: str, limiter: RateLimiter, timeout_s: int = 60,
                 max_retries: int = 4, backoff_base_s: float = 2.0):
        self.base_url = base_url.rstrip("/")
        self.limiter = limiter
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.backoff_base_s = backoff_base_s
        self.api_key = os.environ.get("OPENROUTER_API_KEY", "")

    def _post_once(self, model_id: str, messages: list, temperature: float) -> requests.Response:
        self.limiter.acquire()
        return requests.post(
            f"{self.base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={"model": model_id, "messages": messages, "temperature": temperature},
            timeout=self.timeout_s,
        )

    def call_with_fallback(self, role: str, model_id: str, fallbacks: list,
                            messages: list, temperature: float = 0.2) -> CallResult:
        """Try model_id, then each fallback in order. Retries within a model on 429
        with exponential backoff; moves to the next fallback on 404/410 (delisted)
        or after exhausting retries on persistent 5xx."""
        import random
        candidates = [model_id] + list(fallbacks)
        attempts = []
        for candidate in candidates:
            for attempt in range(self.max_retries):
                t0 = time.time()
                try:
                    resp = self._post_once(candidate, messages, temperature)
                except requests.RequestException as e:
                    attempts.append({"model_id": candidate, "attempt": attempt, "error": str(e)})
                    backoff = min(self.backoff_base_s * (2 ** attempt), 30.0)
                    sleep_s = backoff * (0.5 + random.random())
                    time.sleep(sleep_s)
                    continue
                latency_ms = (time.time() - t0) * 1000

                if resp.status_code == 200:
                    data = resp.json()
                    if "choices" in data and len(data["choices"]) > 0:
                        text = data["choices"][0]["message"]["content"]
                        usage = data.get("usage", {})
                        attempts.append({"model_id": candidate, "attempt": attempt, "status": 200})
                        return CallResult(
                            ok=True,
                            model_id_used=candidate,
                            raw_text=text,
                            latency_ms=latency_ms,
                            prompt_tokens=usage.get("prompt_tokens", 0),
                            completion_tokens=usage.get("completion_tokens", 0),
                            attempts=attempts,
                        )
                    else:
                        err_msg = data.get("error", {}).get("message") or "missing choices in 200 response"
                        attempts.append({"model_id": candidate, "attempt": attempt, "status": 200, "error": err_msg})
                        backoff = min(self.backoff_base_s * (2 ** attempt), 30.0)
                        sleep_s = backoff * (0.5 + random.random())
                        time.sleep(sleep_s)
                        continue

                if resp.status_code == 429:
                    retry_after_str = resp.headers.get("Retry-After")
                    retry_after = None
                    if retry_after_str:
                        try:
                            retry_after = float(retry_after_str)
                        except ValueError:
                            pass
                    
                    if retry_after is not None:
                        sleep_s = min(retry_after, 60.0)
                        attempts.append({"model_id": candidate, "attempt": attempt, "status": 429, "retry_after": retry_after_str})
                    else:
                        backoff = min(self.backoff_base_s * (2 ** attempt), 30.0)
                        sleep_s = backoff * (0.5 + random.random())
                        attempts.append({"model_id": candidate, "attempt": attempt, "status": 429})
                    
                    time.sleep(sleep_s)
                    continue

                if resp.status_code in (404, 410):
                    # Model delisted/gone -- don't waste retries, jump to next fallback.
                    attempts.append({"model_id": candidate, "attempt": attempt, "status": resp.status_code,
                                      "note": "delisted, moving to fallback"})
                    break

                # Other error (5xx etc): retry this candidate a bit, then fall through.
                backoff = min(self.backoff_base_s * (2 ** attempt), 30.0)
                sleep_s = backoff * (0.5 + random.random())
                attempts.append({"model_id": candidate, "attempt": attempt, "status": resp.status_code,
                                  "body": resp.text[:300]})
                time.sleep(sleep_s)

        return CallResult(ok=False, error="all candidates exhausted", attempts=attempts)
