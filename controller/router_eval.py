"""Run the interview router's 24 invented cases (router_eval.json) against a local model and score it.

    python controller/router_eval.py [--model TAG] [--no-prior] [--permutations 2] [--require 19] [--json]

Each case goes through the same prompt, options and calibration the live router uses
(interview.ROUTE_TASK, ROUTE_EXAMPLES and ROUTE_OPTIONS, decision.DecisionModel, a per-question prior
measured with a content-free reply), straight to this machine's Ollama (config/models.json through
ollama_client.py; SF_OLLAMA_URL and SF_PROFILE apply as they do for the gateway). It prints the
model's top choice for every case, the top-choice accuracy, the accuracy once abstains count as
misses, and hits per label. The plan's bar for switching the live model is 19 of 24.

Exit codes: 0 done (or --require met), 1 below --require, 2 Ollama is not running or the model is missing.
Added 2026-10-13. Manual tool: nothing starts or imports it. Reads router_eval.json; writes nothing.
The cases are invented: no student, course or exam content.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ollama_client  # noqa: E402
from decision import DecisionModel  # noqa: E402
from interview import QUICK_RULES, ROUTE_EXAMPLES, ROUTE_OPTIONS, ROUTE_TASK  # noqa: E402

CASES = Path(__file__).resolve().parent / "router_eval.json"
PASS_BAR = 19


def rule_label(reply: str) -> str | None:
    """The quick rule that would catch this reply before the model sees it (interview._route), if any."""
    lowered = reply.lower()
    for pattern, label, longest in QUICK_RULES:
        if len(lowered.split()) <= longest and re.search(pattern, lowered):
            return label
    return None


def load_cases(path: Path = CASES) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data["cases"]
    unknown = sorted({case["gold"] for case in cases} - set(ROUTE_OPTIONS))
    if unknown:
        raise SystemExit(f"router_eval.json uses labels the router does not have: {', '.join(unknown)}")
    return cases


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", help="model tag (default: live_model in config/models.json)")
    parser.add_argument("--no-prior", action="store_true", help="skip the per-question calibration prior")
    parser.add_argument("--permutations", type=int, default=1, help="2 also asks with the options reversed")
    parser.add_argument("--require", type=int, help="exit 1 when fewer top choices than this are right")
    parser.add_argument("--json", action="store_true", help="print the results as JSON")
    args = parser.parse_args()

    cases = load_cases()
    model = args.model or ollama_client.live_model()
    if not ollama_client.is_up():
        print(f"Ollama is not running at {ollama_client.base_url()}. Start it and run again.", file=sys.stderr)
        return 2
    try:
        tags = {item.get("name") for item in ollama_client.get("/api/tags", 5).get("models", [])}
    except Exception:
        tags = set()
    if tags and model not in tags:
        print(f"The model {model} is not installed in this Ollama. Installed: {', '.join(sorted(t for t in tags if t))}", file=sys.stderr)
        return 2

    decider = DecisionModel(model=model, timeout=60.0)
    task = ROUTE_TASK + "\n\n" + ROUTE_EXAMPLES
    priors: dict[str, dict[str, float]] = {}
    rows = []
    for case in cases:
        prior = None
        if not args.no_prior:
            if case["question"] not in priors:
                probe = decider.choice(task, f"Current question: {case['question']}\nStudent's reply: \"N/A\"", ROUTE_OPTIONS)
                priors[case["question"]] = probe.probabilities
            prior = priors[case["question"]]
        context = f"Current question: {case['question']}\nStudent's reply: \"{case['reply'][:1200]}\""
        decision = decider.choice(task, context, ROUTE_OPTIONS, permutations=args.permutations, prior=prior)
        top = max(decision.probabilities.items(), key=lambda item: item[1])[0]
        rows.append({"id": case["id"], "gold": case["gold"], "top": top, "label": decision.label,
                     "confidence": round(decision.confidence, 3), "coverage": round(decision.coverage, 3),
                     "abstained": decision.abstained, "rule": rule_label(case["reply"]), "ok": top == case["gold"]})

    top_hits = sum(row["ok"] for row in rows)
    decided_hits = sum(row["label"] == row["gold"] for row in rows)
    per_label = {label: {"cases": 0, "top_hits": 0} for label in ROUTE_OPTIONS}
    for row in rows:
        per_label[row["gold"]]["cases"] += 1
        per_label[row["gold"]]["top_hits"] += int(row["ok"])
    summary = {"model": model, "url": ollama_client.base_url(), "prior": not args.no_prior, "permutations": args.permutations,
               "abstain_below": decider.abstain_below, "min_coverage": decider.min_coverage, "cases": len(rows),
               "top_choice_hits": top_hits, "decided_hits": decided_hits, "abstained": sum(row["abstained"] for row in rows),
               "rule_caught": sum(1 for row in rows if row["rule"]), "per_label": per_label, "pass_bar": PASS_BAR, "rows": rows}
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"Router eval: {model} at {summary['url']} (prior {'on' if summary['prior'] else 'off'}, "
              f"permutations {args.permutations}, abstain below {decider.abstain_below}, min coverage {decider.min_coverage})")
        for row in rows:
            mark = "ok  " if row["ok"] else "MISS"
            note = " abstained" if row["abstained"] else ""
            print(f"  {mark} {row['id']:3s} gold {row['gold']:9s} top {row['top']:9s} conf {row['confidence']:.2f}{note}")
        print("Per label (top choice):")
        for label, counts in per_label.items():
            print(f"  {label:9s} {counts['top_hits']}/{counts['cases']}")
        print(f"Top-choice accuracy: {top_hits}/{len(rows)} ({100 * top_hits / len(rows):.0f}%). Pass bar for a new live model: {PASS_BAR}/24.")
        print(f"Decided accuracy (abstains count as misses): {decided_hits}/{len(rows)}; abstained {summary['abstained']}.")
        if summary["rule_caught"]:
            print(f"Note: the quick rules would catch {summary['rule_caught']} of these replies before the model.")
    if args.require is not None and top_hits < args.require:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
