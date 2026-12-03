# SprintForge: reviewer guide

For course staff and anyone reviewing the project. Each section links to one file; nothing is copied.

> This file is the Sprint 3 record (written 2026-11-09, history). Its CI and "not yet" lines
> describe that date. For the current state and the handover docs, start at the
> [handbook](docs/handbook/README.md); the current PR base and test commands are in
> [CONTRIBUTING.md](CONTRIBUTING.md).

## 1. Run it on the Room 2011 server

From a laptop on the lab Wi-Fi (an address on the lab network), log in to the team account. Not yet run
on the server; full flow, failures and open questions for the server administrator in
[room-2011-server.md](docs/process/stages/04-deploy/references/room-2011-server.md).

- Start `cd ~/project && ./start.sh` (or `sh start.sh`); stop `./stop.sh`. Stay logged in between.
- URL: the "Student view" line `start.sh` prints; the professor URL is on the terminal only.
- Ports: [CONTRACT.md](deploy/ubuntu/CONTRACT.md) section 3. Health: `/gw/health` on that host,
  and `~/.local/bin/sprintforge status`. Logs: `~/project/logs/run.txt`, `sprintforge logs edge`.

## 2. Sprint 3 at a glance

This is the dated Sprint 3 record (written 2026-11-09); for Sprint 3, use this file.
On that date `docs/team/STATUS.md` still opened with its 2026-10-26 text (history; it now carries its own Updated line).

| Item | Value |
|---|---|
| Scope | Sprint 3 server integration |
| Demo tag | `<not created yet; Pat's call>` |
| Integration receipt | [sprint-3-integration.md](docs/process/stages/03-integrate/output/sprint-3-integration.md) |
| Review date | 2026-11-12 |

What Sprint 3 delivered (owners from git; each row is in the
[evidence table](docs/process/stages/05-review/output/sprint-3-review.md#evidence-table)):

- Professor exam report and index cards exam mode: Joseph
- Transcript visibility setting and hands-free answers: Cac
- SQLite database and database plan: Sam, AI-assisted (`Co-Authored-By: Claude Opus 5.5`)
- Combined feature build: Rory
- Courier brand assets, class server ports and `~/project` scripts: Pat, AI-assisted (`Co-Authored-By: Claude Opus 5.5`)
- SQLite saves, course edits and enrolled transcripts: Pat, AI-assisted (`Co-Authored-By: Codex`)

The AI-assisted labels come only from commit trailers. Joseph's, Cac's and Rory's Sprint 3 commits
carry none.

## 3. Sprint 3 evidence

[sprint-3-review.md](docs/process/stages/05-review/output/sprint-3-review.md) (Draft): evidence table,
demo script, done vs verified.

## 4. Who built what

[sprint-3-contributions.md](docs/process/stages/05-review/output/sprint-3-contributions.md) (Draft,
generated from git and GitHub history; Pat confirms before it is final).

## 5. Architecture and data

- [Component overview](docs/architecture/overview.md) (diagram)
- [Where data lives](docs/architecture/data-storage.md)
- Database schema: [db/README.md](db/README.md)

## 6. CI status, stated honestly

- `team-checks` (Teammate handoff checks) is red. Three pull request runs on 2026-11-05
  fail the quota message regex, the Windows `RUNNER~1` short path and port 11535 in use: runner
  environment, not product code. Two of the runs also fail
  `test_gateway_internal` `test_laptop_serves_everything_without_a_header`; its cause has not been
  investigated. Both PRs are based on the older 2026-10-26 integration branch, so the cause may lie
  in that base rather than in the PR change.
- `fast-checks`: `<not yet run; result recorded here after its first pull request run>`.

## 7. Known limits and not verified

- Nothing in Sprint 3 is verified on the Room 2011 server yet; see "Done vs verified" in the review.
- On 2026-11-09, `AGENTS.md`, `START-HERE.md` and `docs/team/STATUS.md` still described 2026-10-26
  state (history). Sprint 4 rewrote them; the old text is in `docs/archive/2026-fall/`.
- `db/README.md` "Status" is stale (see [data-storage.md](docs/architecture/data-storage.md)).
- Sprint goal, dates and attribution are Draft until Brendan and Pat confirm them.

## 8. The 10-minute path

1. This file.
2. [sprint-3-review.md](docs/process/stages/05-review/output/sprint-3-review.md).
3. [sprint-3-contributions.md](docs/process/stages/05-review/output/sprint-3-contributions.md).
4. The [Sprint 3 integration receipt](docs/process/stages/03-integrate/output/sprint-3-integration.md).

Agents and contributors: start at [CONTEXT.md](CONTEXT.md) and [CONTRIBUTING.md](CONTRIBUTING.md).
