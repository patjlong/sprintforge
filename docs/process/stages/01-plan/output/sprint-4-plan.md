# Sprint 4 plan: handover

Updated 2026-11-24. Status: Draft, waiting for PO approval (see the last section).

Stage 01 output for Sprint 4 ([stage rules](../CONTEXT.md)). Every card below has an owner field. It
reads "Owner: TO ASSIGN" until the teammate who takes the card writes their own name there; nobody
fills in a name for someone else.

## Goal

Hand SprintForge over to next year's team with the Canvas Handover Package, due 2026-12-08: a
deployment guide, a data dictionary, an administrator guide, a known-issues register, and a roadmap
with the cost to finish, each section marked with its owner. (The Trello wording of the goal is TO
CONFIRM by the PO; the Trello board URL is still to be supplied, as [docs/process/CONTEXT.md](../../../CONTEXT.md) says.)

## Cards: the Canvas Handover Package

Each card's draft lands through the Sprint 4 handover pull request into `main`. A card is done when
that work is reviewed and merged, and its acceptance check below passes on `main`.

### 1. Deployment guide

- Owner: TO ASSIGN. Trello card: TO LINK.
- Page: [docs/handbook/deployment.md](../../../../handbook/deployment.md). Code area: [deploy/CONTEXT.md](../../../../../deploy/CONTEXT.md).
- Acceptance: a teammate who has never deployed can follow the SSH path from a laptop build to
  `sprintforge status` and `sprintforge rollback`, using only commands that exist in the repository.
  Steps that live outside git (the release kit, the Courier Pi) are marked as such, not guessed.
  Every server claim carries "seen on server", "server self-test only" or "laptop only" with a date.

### 2. Data dictionary

- Owner: TO ASSIGN. Trello card: TO LINK.
- Page: [docs/handbook/data-dictionary.md](../../../../handbook/data-dictionary.md). Code area: [controller/CONTEXT.md](../../../../../controller/CONTEXT.md), [db/README.md](../../../../../db/README.md).
- Acceptance: `python tools/data_dictionary.py --check docs/handbook/data-dictionary.md` exits 0, so
  every table and column in the migrated schema has a row and the page names nothing that does not
  exist. Each table says LIVE or PLANNED and who writes it. Examples use invented data only.

### 3. Administrator guide

- Owner: TO ASSIGN. Trello card: TO LINK.
- Page: [docs/handbook/admin-guide.md](../../../../handbook/admin-guide.md). Code area: [deploy/CONTEXT.md](../../../../../deploy/CONTEXT.md).
- Acceptance: every `sprintforge` subcommand in `controller/sfctl.py` has a row (checked by hand
  against `python controller/sfctl.py --help`). Professor accounts, backups and what they do not
  cover, logs, and restart limits are described from source. Rows that need Pat or the server administrator (such as
  the keys authorized on the team account) stay TO CONFIRM.

### 4. Known-issues register

- Owner: TO ASSIGN. Trello card: TO LINK.
- Page: [docs/handbook/known-issues.md](../../../../handbook/known-issues.md).
- Acceptance: each row has an ID, area, symptom, impact, workaround, `file:line` evidence, status
  (verified or inferred), severity and a roadmap link. Items fixed during Sprint 4 say so.

### 5. Roadmap and cost to finish

- Owner: TO ASSIGN. Trello card: TO LINK.
- Page: [docs/handbook/roadmap.md](../../../../handbook/roadmap.md).
- Acceptance: every deferred item has why it was deferred, the measurement needed first, effort in
  person-weeks, dependencies, risk and cost. It says plainly that there is no money spend (everything
  runs locally), so cost is people's time plus any GPU or server time.

## Supporting cards

### 6. Handbook core: index, getting started, architecture, latency, how-to guides

- Owner: TO ASSIGN. Trello card: TO LINK.
- Pages: [handbook index](../../../../handbook/README.md), [getting-started.md](../../../../handbook/getting-started.md), [architecture.md](../../../../handbook/architecture.md), [latency.md](../../../../handbook/latency.md), the `docs/handbook/how-to/` guides.
- Acceptance: `python -B tools/agent_check.py` passes (every handbook page is in the index, and the
  index is linked from README.md and CONTEXT.md); every Mermaid diagram renders on GitHub.

### 7. CI and the automated PR review

- Owner: TO ASSIGN. Trello card: TO LINK.
- Page: [docs/handbook/ci-and-review.md](../../../../handbook/ci-and-review.md).
- Acceptance: the commands in [CONTRIBUTING.md](../../../../../CONTRIBUTING.md) "Tests" are the CI
  commands (`tools/agent_check.py` rule R6). The page says that branch protection and required checks
  are set by a repository admin, not by a PR.

### 8. Benchmark baselines

- Owner: TO ASSIGN. Trello card: TO LINK.
- Page: [benchmarks/README.md](../../../../../benchmarks/README.md).
- Acceptance: every committed number carries machine, date, git revision and a laptop, runner or
  server label. The "two biggest stages" stay labelled inferred until `tools/turn_stages.py` runs on a
  real server session log.

### 9. AI-agent instructions and consistency checks

- Owner: TO ASSIGN. Trello card: TO LINK.
- Files: [AGENTS.md](../../../../../AGENTS.md), [CONTEXT.md](../../../../../CONTEXT.md), the skills under `.agents/skills/`, `tools/agent_check.py`.
- Acceptance: `python -B tools/agent_check.py` and `python -B tools/icm_check.py` pass on `main`; no
  entry file contradicts another on dates, the PR base branch or CI state; the 2026-10-26 text is in
  [docs/archive/2026-fall/](../../../../archive/2026-fall/README.md).

### 10. Questions only people can answer

- Owner: TO ASSIGN. Trello card: TO LINK.
- Written answers from the server administrator on the open server questions (linger, handing in an image, the UDP
  range) in [room-2011-server.md](../../04-deploy/references/room-2011-server.md), and a recorded
  decision on the Courier Pi (removed, or approved and documented).
- Acceptance: each answer is recorded with its date and who gave it, or the known-issues register
  still lists it as open on 2026-12-08.

## Carried over from Sprint 3

- The TO FILL rows of [docs/handover-plan.md](../../../../handover-plan.md) (cards 1 and 3).
- The entry-file rewrite that [REVIEW.md](../../../../../REVIEW.md) section 7 promised for Sprint 4 (card 9).

## Out of scope for Sprint 4

The changes deferred by the handover plan: lowering the silence wait, a pre-rendered acknowledgement,
ASR and TTS tuning, clip preloading, splitting the engine lock, the other performance work in
release-pinned files, examiner wording and mode-specific prompts, frontend lazy loading, moving the
release kit into git, and the code cleanup. Each is a row in the
[roadmap](../../../../handbook/roadmap.md) with the measurement it needs first.

## Approval

- PO approval (Brendan): not yet recorded. Date: TO FILL.
- Each card's owner line: TO ASSIGN until that teammate writes their own name.
