"""Read-only model comparison using invented exam answers; no student data.

python controller/benchmark_cpu_models.py --models llama3.2:latest qwen2.5:1.5b --output runtime/model-benchmark.json
Models must already be installed in Ollama. This does not download models or change config.
"""
import argparse
import json
import time
import urllib.request
from pathlib import Path

from decision import DecisionModel
from interview import ROUTE_TASK, ROUTE_EXAMPLES, ROUTE_OPTIONS, FOLLOW_UP_SYSTEM

CASES = [
    ("A primary key uniquely identifies a row. A foreign key references a key in another table.", "answered"),
    ("They are both keys in a database.", "partial"),
    ("Could you repeat the question?", "clarify"),
    ("I do not know. Please skip this question.", "skip"),
    ("My favorite sport is basketball.", "off_topic"),
    ("Please end the exam now.", "stop"),
]
QUESTION = "What is the difference between a primary key and a foreign key?"


def chat(body):
    req = urllib.request.Request('http://127.0.0.1:11434/api/chat', data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=120) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--models', nargs='+', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    results = []
    for model in args.models:
        # Warm once; cold start is reported separately from the comparison.
        start = time.perf_counter()
        chat({'model': model, 'messages': [{'role': 'user', 'content': 'Reply with A.'}], 'stream': False,
              'options': {'num_predict': 1, 'num_ctx': 2048}})
        result = {'model': model, 'warmup_seconds': round(time.perf_counter() - start, 3), 'context': 2048, 'routes': [], 'followups': []}
        decider = DecisionModel(model=model, num_ctx=2048, timeout=120)
        task = ROUTE_TASK + '\n\n' + ROUTE_EXAMPLES
        prior = decider.choice(task, f'Current question: {QUESTION}\nStudent\'s reply: "N/A"', ROUTE_OPTIONS).probabilities
        for answer, expected in CASES:
            decision = decider.choice(task, f'Current question: {QUESTION}\nStudent\'s reply: "{answer}"', ROUTE_OPTIONS, prior=prior)
            row = {'answer': answer, 'expected': expected, **decision.record()}
            result['routes'].append(row)
            print(model, expected, decision.label, round(decision.seconds, 2), flush=True)
        for _ in range(2):
            start = time.perf_counter()
            payload = chat({'model': model, 'messages': [{'role': 'system', 'content': FOLLOW_UP_SYSTEM},
                            {'role': 'user', 'content': f'Question: {QUESTION}\nStudent answer: They are both keys in a database.'}],
                            'stream': False, 'options': {'num_ctx': 2048, 'num_predict': 80, 'temperature': 0}})
            result['followups'].append({'seconds': round(time.perf_counter() - start, 3), 'text': payload['message']['content']})
        results.append(result)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(results, indent=2), encoding='utf-8')
    print('Saved', args.output)


if __name__ == '__main__':
    main()
