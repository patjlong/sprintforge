# docs/ routing

Which document to trust. Load a "current" file for your task; load dated or historical files only when
the task names them.

## Current

| File | Status | Use for |
|---|---|---|
| [handbook/README.md](handbook/README.md) | current (the handover handbook) | getting started, architecture, deployment, administration, data dictionary, latency, known issues, roadmap, CI and review |
| [team/STATUS.md](team/STATUS.md) | current; Updated 2026-11-24 | what was deployed, how it was checked, known limits |
| [team/WORKFLOW.md](team/WORKFLOW.md) | commands current; its opening box-day paragraph and PR base are history | `tools/team.py` commands |
| [database/DATABASE-PLAN.md](database/DATABASE-PLAN.md) | current | schema decisions, data feature rules |
| [testing/MANUAL-TEST-CHECKLIST.md](testing/MANUAL-TEST-CHECKLIST.md) | current | manual and demo checks |
| [Combined-Features.md](Combined-Features.md) | current | the combined Sprint 2 and team feature build |
| [architecture/](architecture/) | current; the handbook's architecture page links it | components and where data lives |
| [process/](process/CONTEXT.md) | current | sprint stages: plan, build, integrate, deploy, review, retro |

For branches and the PR base, [CONTRIBUTING.md](../CONTRIBUTING.md) section 1 wins over any other file.
The Sprint 3 record is [REVIEW.md](../REVIEW.md).

## Setup prompt (one)

The current setup guide for a person or an AI assistant is
[handbook/getting-started.md](handbook/getting-started.md). Decision 2026-11-24, for Pat to confirm in
the Sprint 4 handover PR: the three older prompts below are historical and are not maintained.

| File | Status | Use for |
|---|---|---|
| `TEAMMATE-SETUP-PROMPT.md` | historical | the fall 2026 Windows teammate setup prompt |
| `TEAMMATE_AI_LITE_SETUP.md` | historical | the fall 2026 Lite (CPU) profile setup prompt |
| `team/ASSISTANT-PROMPT-2026-10-26.txt` | dated (history) | the 2026-10-26 box-day prompt |

## Dated or historical (do not load by default)

| File | Status | Use for |
|---|---|---|
| [archive/2026-fall/](archive/2026-fall/README.md) | history | the old START-HERE and the 2026-10-26 AGENTS.md section |
| `team/BOX-UPDATE-2026-10-26.md`, `team/BOX-UPDATE-2026-10-26.html` | dated | the 2026-10-26 box update only |
| `team/BOX-REVIEW-2026-10-26.md` | dated | the council review of that release |
| `team/USB-UPDATE-2026-10-20.md` | dated | the 2026-10-20 USB update |
| `team/PUBLICATION.md` | dated (2026-10-26 receipt) | the box-day package receipt and its limits |
| `team/LEGACY-WINDOWS-RUNTIME.md` | historical | the old Windows runtime |
| `team/SOURCE-MIGRATION.md` | historical | the 2026-10-20 source migration and privacy review |
| `CPU-Laptop-Audit.md` | historical | Rory's 2026-10-13 CPU laptop measurements (the handbook latency page cites them, labelled laptop) |
| `sprint3-goal-evidence.md`, `demo-script-sprint3.md` | dated (Sprint 3) | the Sprint 3 review and demo |

## Other folders

- `brand/`: logo images. Do not load unless the task is branding.
- `diagrams/`: the database ERD image (`sprintforge_erd.png`).

New dated files go under `process/stages/<stage>/output/`, not loose in `docs/`. Retired guides go
under `archive/<term>/` with a line in its README.
