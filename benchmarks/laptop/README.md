# Manual CPU-laptop results

Owner: TO ASSIGN

These numbers need Ollama, Kokoro, Piper or Whisper on the machine, so they never run in CI. Each block says which
laptop, when, and how to run it again. None of them is a server measurement. Every answer, sentence and question in
these runs is invented.

## October 13, 2026: Sprint 2 CPU laptop audit (laptop reference)

Copied from [docs/CPU-Laptop-Audit.md](../../docs/CPU-Laptop-Audit.md) (lines 37 to 53), measured on October 13, 2026
on a contributor laptop: Intel Core i7-1360P (12 cores, 16 logical processors), about 32 GB of memory, Intel Iris Xe
graphics and no NVIDIA GPU. The audit itself says the app was running at the same time and earlier benchmark runs
overlapped, so these describe that workload, not an idle machine. They are not measurements of the current tree.

Speech generation and transcription, on a 33-word invented database explanation:

| Test | Measured times |
|---|---|
| Kokoro, 4 CPU threads, two warm samples | 19.823 s and 37.624 s to generate 14.144 s of audio |
| Piper Lessac, two samples | 0.990 s and 0.689 s to generate about 11 s of audio |
| Whisper base.en, beam 5, two runs on the Kokoro sample | 3.870 s and 3.632 s |
| Whisper base.en, beam 1, two runs on the same sample | 3.106 s and 3.183 s |

Both Whisper settings returned the complete expected transcript of that one synthetic sample. That does not show
equal accuracy for real speech.

Router and follow-up model calls (letter and logprob router with its examples and prior, 2,048-token context, six
invented answers and two follow-ups per model):

| Model | Median router call | Two follow-up calls | Quality note from the audit |
|---|---|---|---|
| Llama 3.2 3B | 2.47 s | 3.078 s, 1.329 s | Abstained on the thin answer, so the app's safe partial-answer fallback applies |
| Qwen2.5 1.5B | 1.18 s | 1.438 s, 0.646 s | Confidently called "They are both keys in a database" complete rather than partial |

Six cases are not enough to approve a model; the audit says so too.

How to rerun (from the SprintForge folder, with the CPU profile set up by `setup-cpu.ps1`):

```
python controller/benchmark_cpu_speech.py --assets-root . --output runtime/speech-benchmark.json
python controller/benchmark_cpu_models.py --models llama3.2:latest qwen2.5:1.5b --output runtime/model-benchmark.json
```

Both need the models already installed (Kokoro in `models/kokoro/`, the Whisper cache, and the Ollama tags); neither
downloads anything. Copy the result into a new dated section here, with the machine, and label it laptop.

## Router eval (24 invented cases)

```
python controller/router_eval.py --require 19 --json
```

**Not run** for this baseline (2026-11-24). Ollama is installed on the implementer's laptop, but its server was not
running, and this package did not start a model server while other packages were being built on the same machine.
The bar for switching the live model is 19 of 24 top choices right. When someone runs it, paste the JSON here under a
dated heading with the model tag, the machine, and whether the prior was on.

## A two-question smoke exam

```
python controller/smoke_cpu_exam.py --url http://127.0.0.1:38200 --output runtime/cpu-smoke-results.json
```

Start a separate test gateway on port 38200 first (never the installed app). The audit's run of this script measured
question speech at 1.490 s and 0.569 s and answer submission at 1.238 s and 1.415 s (laptop, October 13, 2026). Both
answers asked to skip, so those numbers do not include a model-written follow-up.
