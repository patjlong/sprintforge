"""Jev-style decision model on the local stack: pick one labelled option, or abstain.

The Jev family researched on 2026-09-21 (TypeSafe Jev, OpenJev, Simple Jev) makes typed
judgments (Choice, Score, and "Noul" for no confident answer) by reading a model's own probability
for each labelled option instead of trusting free text. None of those packages is installed. This
reads the same signal from the llama3.2 the stack already runs, through Ollama's token logprobs:
the options are lettered, the model's next-token distribution over the letters is renormalised
into a probability per option, and the decision abstains when the top option is not confident or
when most of the probability mass went to something that is not an option letter.

Optional option-order permutation (listing the options reversed and averaging) reduces the
position bias small models have. A vetted OpenJev or Simple Jev backend can replace
`_letter_distribution` later without changing any caller.

A decision here routes a conversation. It is never a grade.

Used by: gateway.py builds the one DecisionModel and gives it the shared model_route.ChatRoute;
interview.py routes each student reply the quick rules do not catch with it, and pixel_moves.MoveChooser
calls the same object with its own threshold, timeout and route (it used to keep a copy, so a model
change never reached it). The model tag, its thresholds (abstain_below, min_coverage) and every request
body come from config/models.json through ollama_client.py (2026-10-13); set_model() switches the tag and
its thresholds together. router_eval.py runs the 24 invented cases in router_eval.json through it.
Calls go to the assist host on port 38120 first, then this machine's Ollama.
Reads and writes no files. gateway.py and interview.py import it by this module name, so keep it.
"""

from __future__ import annotations

import json
import math
import time
import urllib.request
from dataclasses import asdict, dataclass
from typing import Any

import ollama_client

LETTERS = "ABCDEFGHIJ"


@dataclass
class Decision:
    label: str | None             # chosen option, or None when abstaining ("Noul")
    probabilities: dict[str, float]
    confidence: float             # top probability after renormalising over the options
    margin: float                 # top minus runner-up
    entropy: float                # 0 = certain, 1 = uniform over the options
    coverage: float               # share of next-token probability that landed on an option letter
    abstained: bool
    seconds: float
    permutations: int
    source: str = "ollama-logprobs"

    def record(self) -> dict:
        data = asdict(self)
        data["probabilities"] = {key: round(value, 4) for key, value in self.probabilities.items()}
        for key in ("confidence", "margin", "entropy", "coverage", "seconds"):
            data[key] = round(data[key], 4)
        return data


class DecisionModel:
    def __init__(self, base_url: str | None = None, model: str | None = None, keep_alive: Any = ollama_client.DEFAULT,
                 num_ctx: Any = ollama_client.DEFAULT, abstain_below: float | None = None, min_coverage: float | None = None,
                 top_logprobs: int = 20, timeout: float = 20.0, route=None, thresholds: dict | None = None) -> None:
        self.base_url = base_url  # None: the registry's Ollama URL, read at call time
        self.route = route  # optional model_route.ChatRoute: assist machine first, this machine's Ollama last
        self.keep_alive = keep_alive
        self.num_ctx = num_ctx
        self.top_logprobs = top_logprobs
        self.timeout = timeout
        self.thresholds = dict(thresholds or {})  # the settings file's router block, for a tag the registry does not list
        self.pinned = {key: float(value) for key, value in (("abstain_below", abstain_below), ("min_coverage", min_coverage)) if value is not None}
        self.set_model(model or ollama_client.live_model())

    @property
    def url(self) -> str:
        return (self.base_url.rstrip("/") + "/api/chat") if self.base_url else ollama_client.url("/api/chat")

    def set_model(self, model: str) -> None:
        """Switch the model tag and take that tag's thresholds from the registry (an explicit threshold stays)."""
        self.model = model
        found = ollama_client.router_thresholds(model, self.thresholds)
        self.abstain_below = self.pinned.get("abstain_below", found["abstain_below"])
        self.min_coverage = self.pinned.get("min_coverage", found["min_coverage"])

    def choice(self, task: str, context: str, options: dict[str, str], permutations: int = 1,
               prior: dict[str, float] | None = None, abstain_below: float | None = None,
               timeout: float | None = None, route: Any = None) -> Decision:
        """Pick the best of `options` (key -> plain-English description) for `context`.

        `prior` is contextual calibration ("calibrate before use"): the probabilities the model gives
        the options for a content-free input. Dividing by it removes the model's standing lean toward
        some labels. On the interview router's 24-case synthetic set it raised the top-choice hit rate
        from 15 to 19 with few-shot examples (2026-09-24, llama3.2 3B).

        `abstain_below`, `timeout` and `route` override this object's own for one call (the move picker).
        """
        keys = list(options)
        if not 2 <= len(keys) <= len(LETTERS):
            raise ValueError("choice needs between 2 and 10 options")
        started = time.perf_counter()
        orders = [keys] if permutations <= 1 else [keys, list(reversed(keys))]
        totals = {key: 0.0 for key in keys}
        coverage_sum = 0.0
        for order in orders:
            distribution, coverage = self._letter_distribution(task, context, order, options, route, timeout)
            coverage_sum += coverage
            for key, probability in distribution.items():
                totals[key] += probability
        if prior:
            totals = {key: value / max(float(prior.get(key, 1.0)), 1e-3) for key, value in totals.items()}
        total = sum(totals.values()) or 1.0
        probabilities = {key: value / total for key, value in totals.items()}
        ranked = sorted(probabilities.items(), key=lambda item: item[1], reverse=True)
        confidence = ranked[0][1]
        margin = confidence - ranked[1][1]
        entropy = -sum(p * math.log(p) for p in probabilities.values() if p > 0) / math.log(len(keys))
        coverage = coverage_sum / len(orders)
        threshold = self.abstain_below if abstain_below is None else abstain_below
        abstained = confidence < threshold or coverage < self.min_coverage
        used = route if route is not None else self.route
        host = getattr(used, "last_host", "laptop") if used else "laptop"
        return Decision(None if abstained else ranked[0][0], probabilities, confidence, margin, entropy, coverage,
                        abstained, time.perf_counter() - started, len(orders), f"ollama-logprobs@{host}")

    def _letter_distribution(self, task: str, context: str, order: list[str], options: dict[str, str],
                             route: Any = None, timeout: float | None = None) -> tuple[dict[str, float], float]:
        letters = LETTERS[:len(order)]
        listing = "\n".join(f"{letters[index]}) {options[key]}" for index, key in enumerate(order))
        prompt = (f"{task}\n\n{context}\n\nOptions:\n{listing}\n\n"
                  f"Reply with the single letter of the best option ({', '.join(letters)}) and nothing else.")
        body = ollama_client.chat_body([{"role": "user", "content": prompt}], model=self.model, logprobs=True,
                                       top_logprobs=self.top_logprobs, keep_alive=self.keep_alive, num_ctx=self.num_ctx,
                                       options={"num_predict": 1, "temperature": 0})
        route = route if route is not None else self.route
        timeout = self.timeout if timeout is None else timeout
        if route is not None:
            payload, _host = route.chat(body, timeout=timeout, assist_timeout=4.0)
        else:
            request = urllib.request.Request(self.url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        mass = {key: 0.0 for key in order}
        entries = payload.get("logprobs") or []
        for alternative in (entries[0].get("top_logprobs", []) if entries else []):
            token = str(alternative.get("token", "")).strip().rstrip(").:").upper()
            if len(token) == 1 and token in letters:
                mass[order[letters.index(token)]] += math.exp(float(alternative.get("logprob", -99.0)))
        coverage = sum(mass.values())
        if coverage <= 0:
            return {key: 1.0 / len(order) for key in order}, 0.0
        return {key: value / coverage for key, value in mass.items()}, coverage
