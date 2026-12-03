# SprintForge handbook

Owner: TO ASSIGN

The handbook is the current guide to SprintForge for the team that takes it over after the Fall 2026 capstone.
Started 2026-11-24 for the Handover Package due 8 December 2026. Older dated files (`docs/team/`, the Sprint 3
records) are history; when they disagree with this handbook, the handbook wins, and the difference is a bug to
report.

Each page names its owner at the top. "Owner: TO ASSIGN" means a teammate still has to put their own name there.

## Start here

| Page | Read it when |
|---|---|
| [getting-started.md](getting-started.md) | You are new. What SprintForge is, the repository map, the laptop test setup, which script is for what, the 15-minute start and the one-afternoon code tour |
| [architecture.md](architecture.md) | You need to know how it works: component map, one turn as a sequence diagram, deployment, session states, the database and the web page |

## Run it

| Page | Read it when |
|---|---|
| [deployment.md](deployment.md) | You are putting a release on the Room 2011 class server, or rebuilding a server from nothing |
| [admin-guide.md](admin-guide.md) | You operate the server: the `sprintforge` commands, professor accounts, backups and restore, logs, restarts |
| [known-issues.md](known-issues.md) | Something behaves strangely, or you want to know what is already broken and why |

## Change it

| Page | Read it when |
|---|---|
| [data-dictionary.md](data-dictionary.md) | You need the meaning of a table, a column or a saved JSON field |
| [latency.md](latency.md) | You want a turn to be faster: the stages, the settings, how to measure on the server |
| [benchmarks/server/README.md](../../benchmarks/server/README.md) | You quote a performance number: the class server runs are the reference baseline; the laptop and CI numbers in `benchmarks/baseline.json` only guard against regressions |
| [ci-and-review.md](ci-and-review.md) | You open a pull request: what each automatic check does and how to read the review comment |
| [roadmap.md](roadmap.md) | You plan the next sprint: what is left to finish, deferred experiments and their cost |

## How-to guides

Each guide is a worked example with the files to touch, the tests to run, the release warnings and a PR checklist.

| Guide | For |
|---|---|
| [add-a-gateway-route.md](how-to/add-a-gateway-route.md) | A new server API call, student or professor, with the edge allowlist and ownership rules |
| [add-a-ui-screen.md](how-to/add-a-ui-screen.md) | A new or changed screen in the student page or the professor console |
| [change-what-the-examiner-says.md](how-to/change-what-the-examiner-says.md) | New wording for a fixed line, and why it needs a clip render on a GPU |
| [add-a-database-migration.md](how-to/add-a-database-migration.md) | A schema change: the next number is 005, never edit 001 to 004 |
| [add-a-question-bank-or-avatar.md](how-to/add-a-question-bank-or-avatar.md) | A bank or avatar that ships with the app, and what the browser tabs do behind the scenes |

## Rules every page follows

- Every claim about the class server says how it is known: **seen on server** (with the date and the record),
  **self-test only**, **laptop only**, **from source** (with the file) or **inferred**.
- Functions are cited by name, not by line number, because line numbers drift.
- Invented data only. No hosts' passwords, keys or tokens.
- No em or en dashes. `python -B tools/icm_check.py` checks the links.

Other entry points: the repository [README](../../README.md), the task router [CONTEXT.md](../../CONTEXT.md), the
assistant guide [AGENTS.md](../../AGENTS.md) and the branch and test rules in [CONTRIBUTING.md](../../CONTRIBUTING.md).
