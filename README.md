# SprintForge

A local AI avatar that leads spoken practice interviews and oral exams. Built as a team capstone for James Madison University's CIS 484 in Fall 2026.

This is a fresh-history portfolio copy of the team's private class repository, shared with teammates credited by name.

The avatar streaming layer in `upstream/` is a modified fork of [Linly-Talker-Stream](https://github.com/Kedreamix/Linly-Talker-Stream) (Apache 2.0). Our work is mainly in `controller/`, `deploy/`, `tools/` and `upstream/web/src/sprintforge/`.

## What it does

- Lets a faculty client write question banks and set up an oral exam or practice interview.
- Asks questions aloud and accepts hold-to-talk audio or typed answers. The examiner can rephrase or ask a follow-up.
- Gives the faculty client a transcript and answer recordings to review. After the exam, the local model can suggest a level of attainment for a rubric item.
- Offers a scripted demo with synthetic data. The model-free quickstart uses text prompts.

## Why I built it

I wanted to see whether a student could practice explaining an answer out loud with AI running on a machine we controlled. An oral exam made us decide what the model could handle and where the faculty client needed to stay in charge.

## How I build with AI

I combine Gemini through Antigravity, Grok (the CLI and Grok Bot), Codex, Claude Code, local Qwen and Inkling 2 Mini models, and open source tools. I choose tools for each task, keep ownership of the design and controls, and check changes against the code and tests.

- **Claude Code** helped build the Windows launcher with one-time faculty sign-in tickets and the SQLite backfill for exam attempts and transcripts. The class history also credits Claude on Sam Rackley's initial SQLite schema and database plan.
- **Codex** helped integrate index cards with hands-free exams and persist consented transcripts. It also reviewed answer submission and retry behavior.
- **Ollama** ran Llama 3.2 locally for answer routing and follow-up questions. We benchmarked Qwen2.5 against it on a laptop CPU.

Codex packaged this portfolio copy for independent review by Claude and a second model family before publishing.

## Team and my role

I was the Scrum Master. I built the one-click Windows contributor launcher and the repository-local agent skills for setup, development, feedback review, and recovery. The contributor checks run with no GPU or AI API key. I also added the Windows role launcher with one-time faculty sign-in tickets and integrated consented transcript persistence into the SQLite storage flow.

- **Brendan** (`@brendan5040`), Product Owner.
- **Cac Cao** (`@cachcao`), voice turn handling, redo and transcript visibility.
- **Joseph Fenuku** (`@josephfenuku52-ctrl`), exam reporting, question index cards and HTTP API tests.
- **Rory Krajewski** (`@rorykrajewski`), CPU profile, consent flow and integration.
- **Sam Rackley** (`@SamRackn`), SQLite schema and migration tests.

The teammate areas match the owners table in the [contributor guide](CONTRIBUTING.md) (section 8), which was inferred from commit history.

## Architecture

```mermaid
flowchart LR
    S[Student in Vue] -->|Voice or text| G[Python gateway and exam engine]
    G -->|Audio| A[Local faster-whisper]
    A -->|Transcript| G
    G <-->|Follow-up routing and optional attainment suggestion| O[Ollama on the same host]
    G -->|Question to speak| T[Local voice and avatar]
    T -->|WebRTC| S
    G -->|Answers and session records| D[Local files and SQLite]
    D --> F[Faculty review in Vue]
```

| Component | Responsibility |
| --- | --- |
| Vue and Vite | Student and faculty views, consent, recording controls and browser-only demo |
| Python gateway and exam engine | Session checks, question order, answer capture and local service calls |
| Ollama, faster-whisper, Kokoro and MuseTalk | Local language inference, speech recognition, speech synthesis and avatar animation in the lab profile |
| Local files and SQLite | Session records and consented, class-list-checked exam attempts |

## How it works

- **Consent.** The student reviews the recording notice and acknowledges it, then confirms consent for the specific exam session. The prototype records the acknowledgements locally. Use synthetic student details and answers.
- **Turn-taking.** Hold-to-talk makes recording a deliberate action. The faculty client can configure hands-free capture or allow typed answers. The engine uses written questions and rules first, with optional local model assistance.
- **Academic judgment.** The faculty client reads answers and can review optional post-exam attainment suggestions. They make the final grading decision outside SprintForge.
- **Faculty sign-in.** On the class server, faculty sign in with a one-time ticket that expires after 60 seconds and is burned on first use (`controller/prof_ticket.py`). The Windows launcher (Rust, `tools/sfopen`) checks the server's certificate before it hands the ticket to a browser, and never puts the ticket in a URL, a log or a command line (`tools/sfopen/tests/no_leak.rs`).
- **Data stays on the server.** Speech recognition, the language model and the voice run on the same host. The class server profile turns off web search and retrieval (`config/sources.box.json`), and on that profile the internal services refuse requests that lack a shared secret header (`X-SF-Internal`).

## Quickstart

In a fresh checkout, the text-only demo needs Python 3.12, Node.js 22 and npm. Run these commands in Windows PowerShell from the repository root.

```powershell
python -m venv .venv-team
.\.venv-team\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv-team\Scripts\python.exe -B controller/build_demo_fixtures.py --text-only --persona duke-dog --synthetic-sessions 1 --out upstream/web/public/demo
Set-Location upstream/web
npm.cmd ci --ignore-scripts --no-audit --no-fund
$env:CONFIG_FILE = 'config_poc.yaml'
npm.cmd run dev -- --strictPort
```

Open the [student demo](http://127.0.0.1:38111/?mode=demo#/student) or [faculty demo](http://127.0.0.1:38111/?mode=demo#/professor). This demo uses scripted text, one invented session and a generated mascot. It runs without Ollama, speech models or a GPU. Try a typed answer. See the [student demo screenshot](docs/portfolio-demo.png). For contributor setup and the full local stack, see [Getting started](docs/handbook/getting-started.md).

## Tests

From the repository root, use the CPU-only Python environment from the quickstart.

```powershell
.\.venv-team\Scripts\python.exe -B -m unittest discover -s controller -p 'test_*.py'
```

With Rust and Cargo installed, run these from the repository root.

```powershell
$env:CARGO_TARGET_DIR = Join-Path $env:TEMP 'sprintforge-cargo-target'
cargo test --locked --manifest-path tools/kitlint/Cargo.toml
cargo test --locked --manifest-path tools/sfopen/Cargo.toml
```

From `upstream/web` after `npm.cmd ci`, run `npm.cmd test`. The portfolio check on Windows in `.venv-team` ran 336 controller tests with 332 passing and four skipped (one POSIX-only and three for an optional PDF library; 335 pass when `pypdf` is installed). The Rust suites passed 26 tests for `kitlint` and 35 for `sfopen`. All 235 frontend tests passed. The Vite lab profile also built successfully. See [CONTRIBUTING.md](CONTRIBUTING.md) for the installer checks and full CI commands. The portfolio helper supports local feedback previews. Issue publishing was part of the private class workflow.

## Project status and limitations

Classroom prototype with a documented lab-server trial. It has no production deployment. The browser demo and automated tests use synthetic material. The live stack needs separately downloaded model files and local services. The lab avatar profile also needs a compatible GPU. The consent wording is a prototype, and generated follow-ups can still use unintended evaluative phrasing. See the [deployment record](docs/handbook/deployment.md) and [known issues](docs/handbook/known-issues.md).

## Repository layout

```text
.
|-- .agents/
|   `-- skills/
|-- .github/
|   `-- workflows/
|-- benchmarks/
|   `-- server/
|-- config/
|-- controller/
|   `-- tests/
|-- db/
|   |-- migrations/
|   `-- seed/
|-- deploy/
|   |-- project/
|   `-- ubuntu/
|-- docs/
|   `-- handbook/
|-- tests/
|-- third_party/
|-- tools/
|-- upstream/
|   |-- src/
|   `-- web/
`-- Team-Setup.cmd
```

## License and credits

Copyright (c) 2026 the SprintForge team. All rights reserved; see [LICENSE](LICENSE). The code is shared for review as a portfolio and course record, and no license to reuse the team's code is granted. The `upstream/` folder is a modified copy of Linly-Talker-Stream by Kedreamix and keeps its Apache 2.0 license and notice. Other vendored code keeps its own license. Because the Wav2Lip project limits use to personal, research and non-commercial purposes, treat this prototype as non-commercial. See [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) for every component.

[Reflection](REFLECTION.md) | [Handbook](docs/handbook/README.md) | [Third-party notices](THIRD-PARTY-NOTICES.md)
