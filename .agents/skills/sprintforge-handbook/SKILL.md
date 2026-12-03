---
name: sprintforge-handbook
description: Route SprintForge deployment, server administration, data dictionary, latency measurement, known issues, roadmap and PR review questions to the right handbook page, and keep the evidence labels straight when answering or editing them.
---

# Use the SprintForge handbook

The handbook in `docs/handbook/` is the handover set for the next team. Start at its index, `docs/handbook/README.md`, and load only the page the task needs.

| Task | Page | Also load |
|---|---|---|
| Set up a laptop, run the tests, find your way around | `docs/handbook/getting-started.md` | `CONTRIBUTING.md` "Tests" |
| How the parts fit, the turn sequence, the session states, the tables | `docs/handbook/architecture.md` | `controller/CONTEXT.md` for the module map |
| Deploy a release to the Room 2011 server, verify it, roll it back | `docs/handbook/deployment.md` | `deploy/CONTEXT.md` for the code it calls |
| Fresh server or disaster recovery from the USB stick | `docs/handbook/deployment.md`, its recovery section | `.agents/skills/sprintforge-usb/SKILL.md` |
| Professor accounts, backups, logs, restarts, what an operator must know | `docs/handbook/admin-guide.md` | `deploy/ubuntu/CONTRACT.md` section 10 |
| What a table or column means, who writes it, how long it is kept | `docs/handbook/data-dictionary.md` | `db/README.md` for migrations |
| Why a turn is slow, which stage to attack first | `docs/handbook/latency.md` | `benchmarks/README.md` |
| A known problem and its workaround | `docs/handbook/known-issues.md` | the `file:line` evidence it cites |
| What is left to build and what it costs | `docs/handbook/roadmap.md` | `docs/handbook/known-issues.md` |
| The CI checks and the automated PR review comment | `docs/handbook/ci-and-review.md` | `.github/review-rules.yml` |
| A worked example of a common change | `docs/handbook/how-to/` (one guide per change) | the tests it names |

## Rules when you answer from the handbook

- Keep the evidence label of every claim you repeat: from source (with the file), seen on the server (with the date and source), server self-test only, laptop only, or inferred. Never upgrade a label: a laptop test is not a server result, and a self-test is not a person in the room.
- Quote no host credentials, keys or tokens, even if a page or a personal tool mentions where they live. The Courier Pi and the release kit are personal tooling outside this repository; the deployment guide says what is and is not handed over.
- Invented student data only (JAC numbers like 000000001). No grades: the professor keeps the final academic judgment.
- A section owner reads "Owner: TO ASSIGN" until a teammate puts their own name there. Do not fill in an owner for someone else.

## Rules when you edit the handbook

- Write without em or en dashes; use colons, commas or parentheses.
- Every backticked path must exist (`controller/tests/test_docs_truth.py`), and every relative link must resolve (`python -B tools/icm_check.py`).
- A new page goes into the index `docs/handbook/README.md`, or `python -B tools/agent_check.py` fails (rule R5).
- After a migration, update `docs/handbook/data-dictionary.md` and run `python tools/data_dictionary.py --check docs/handbook/data-dictionary.md`.
- A new latency number carries the machine, the date, the git revision and a laptop, runner or server label.
