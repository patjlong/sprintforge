# SprintForge routing

Find your row, open that file, load only what it names, stop when you have enough.
Guardrails for every contributor and AI assistant: [AGENTS.md](AGENTS.md). Branches and PRs:
[CONTRIBUTING.md](CONTRIBUTING.md).

## Tasks

| Task | Go to | Then load only |
|---|---|---|
| Handover, onboarding, "where is everything" | [docs/handbook/README.md](docs/handbook/README.md) | the one page it names |
| First-time contributor laptop | [getting-started.md](docs/handbook/getting-started.md) | [sprintforge-setup skill](.agents/skills/sprintforge-setup/SKILL.md) |
| Student or professor UI | [upstream/CONTEXT.md](upstream/CONTEXT.md) "SprintForge UI" | the one file under `upstream/web/src/sprintforge/` |
| Exam flow, professor exam report, gateway, HTTP API, sfctl | [controller/CONTEXT.md](controller/CONTEXT.md) | the named module and its `test_*.py` |
| Avatar, ASR, TTS, LLM backend | [upstream/CONTEXT.md](upstream/CONTEXT.md) "Backend" | [CONTRACT.md](deploy/ubuntu/CONTRACT.md) section 6 |
| Database schema or migration | [db/README.md](db/README.md) | [DATABASE-PLAN.md](docs/database/DATABASE-PLAN.md) |
| What a table or column means | [data-dictionary.md](docs/handbook/data-dictionary.md) | |
| Question banks, courses, avatars, model registry | [config/CONTEXT.md](config/CONTEXT.md) | |
| Deploy a release to the Room 2011 server | [deployment.md](docs/handbook/deployment.md) | [deploy/CONTEXT.md](deploy/CONTEXT.md) for the code |
| Run or look after the server (accounts, backups, logs) | [admin-guide.md](docs/handbook/admin-guide.md) | [CONTRACT.md](deploy/ubuntu/CONTRACT.md) section 10 |
| Grader flow on the class server | [deploy/CONTEXT.md](deploy/CONTEXT.md) | [room-2011-server.md](docs/process/stages/04-deploy/references/room-2011-server.md) |
| USB stick: fresh install or offline recovery, USB feedback intake | [sprintforge-usb](.agents/skills/sprintforge-usb/SKILL.md) or [sprintforge-feedback](.agents/skills/sprintforge-feedback/SKILL.md) skill | [CONTRACT.md](deploy/ubuntu/CONTRACT.md) section 10 (commands) |
| Something failed | [sprintforge-recovery skill](.agents/skills/sprintforge-recovery/SKILL.md) | |
| Turn latency, benchmarks | [latency.md](docs/handbook/latency.md) | [benchmarks/README.md](benchmarks/README.md) |
| Known issues, roadmap and cost to finish | [known-issues.md](docs/handbook/known-issues.md) | [roadmap.md](docs/handbook/roadmap.md) |
| Architecture or where data lives | [architecture.md](docs/handbook/architecture.md) | [docs/architecture/](docs/architecture/) |
| PR review gate and CI | [ci-and-review.md](docs/handbook/ci-and-review.md) | |
| Review a change with several AI agents | [sprintforge-council-review skill](.agents/skills/sprintforge-council-review/SKILL.md) | |
| Plan, integrate, demo or retro a sprint | [docs/process/CONTEXT.md](docs/process/CONTEXT.md) | |
| Branch, commit, pull, push, PR | [CONTRIBUTING.md](CONTRIBUTING.md) | |
| Review the project (professor) | [docs/handbook/README.md](docs/handbook/README.md) | [REVIEW.md](REVIEW.md) (the Sprint 3 record) |
| Which doc is current | [docs/CONTEXT.md](docs/CONTEXT.md) | |

## Tests

- The fast suites and checkers: the commands in [CONTRIBUTING.md](CONTRIBUTING.md) "Tests" (the same
  ones CI runs).
- Helper suite: `python tools/team.py test`
- Before a docs PR: `python -B tools/agent_check.py` and `python -B tools/icm_check.py`.

## Reference (Layer 3)

| Need | File | Section |
|---|---|---|
| Team state and evidence (it carries its own "Updated" line) | [docs/team/STATUS.md](docs/team/STATUS.md) | top |
| Ports | [deploy/ubuntu/CONTRACT.md](deploy/ubuntu/CONTRACT.md) | "Class server update" and 3 only (the file is current despite its Sprint 2 title; do not read it whole) |
| sfctl commands | [deploy/ubuntu/CONTRACT.md](deploy/ubuntu/CONTRACT.md) | 10 |
| Stick manifest | [deploy/ubuntu/CONTRACT.md](deploy/ubuntu/CONTRACT.md) | 10c |
| Dist build | [deploy/ubuntu/CONTRACT.md](deploy/ubuntu/CONTRACT.md) | 10d |
| Box facts | [deploy/ubuntu/CONTRACT.md](deploy/ubuntu/CONTRACT.md) | 10e |
| Licenses | [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) | |
| Manual tests | [docs/testing/MANUAL-TEST-CHECKLIST.md](docs/testing/MANUAL-TEST-CHECKLIST.md) | |
| Dated guides from fall 2026 (history) | [docs/archive/2026-fall/README.md](docs/archive/2026-fall/README.md) | |

## Do not load unless the task names it

- `upstream/README_zh.md`, `upstream/FAQ.md`
- `docs/team/LEGACY-WINDOWS-RUNTIME.md`
- `docs/team/*2026-10-2*` and `docs/archive/` (dated box-day files and history)
- the `deploy/ubuntu/stick/` ELF launchers (3 binaries of 834,896 B each)
- `config/backgrounds/*.jpg`, `docs/brand/*.png`
- `upstream/src/avatars/ernerf/`, `upstream/src/avatars/musetalk/whisper/`

Room 2011 server vs the box: CONTRACT.md "Class server update" says the box is now the shared class
server in Room 2011; [deploy/CONTEXT.md](deploy/CONTEXT.md) routes both.

If no row fits, ask the PO (Brendan) or open an issue; do not guess.
