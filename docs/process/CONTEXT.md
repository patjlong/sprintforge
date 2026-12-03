# Sprint process workspace

How the team runs a sprint, one numbered stage at a time. Numbers mean order. Code does not live
here; each stage links to the code areas it needs.

## Stages

| Stage | Folder | Produces |
|---|---|---|
| 01 Plan | [stages/01-plan/](stages/01-plan/CONTEXT.md) | `sprint-<n>-plan.md` |
| 02 Build | [stages/02-build/](stages/02-build/CONTEXT.md) | `sprint-<n>-standups.md` |
| 03 Integrate | [stages/03-integrate/](stages/03-integrate/CONTEXT.md) | `sprint-<n>-integration.md` |
| 04 Deploy | [stages/04-deploy/](stages/04-deploy/CONTEXT.md) | `sprint-<n>-deploy.md` |
| 05 Review | [stages/05-review/](stages/05-review/CONTEXT.md) | `sprint-<n>-review.md`, `sprint-<n>-contributions.md` |
| 06 Retro | [stages/06-retro/](stages/06-retro/CONTEXT.md) | `sprint-<n>-retro.md` (feeds the next 01 Plan) |

Each stage folder has the same shape: `CONTEXT.md` (Inputs, Process, Checkpoints, Audit, Outputs),
`references/` (templates, 200 lines max each) and `output/` (one file per sprint per output type).

## Run rule

Start at the first stage whose `output/` lacks `sprint-<n>-<type>.md` for the current sprint. Finish
that stage's output, pass its checkpoint, then move to the next stage. Do not skip ahead.

Sprint 3 ran before this workspace existed: only its 03 Integrate receipt and its 05 Review outputs
exist. Do not backfill a Sprint 3 plan. Sprint 4 is the
first sprint to run from 01 Plan.

## External evidence

Outputs link to evidence; they do not copy it.

- Trello board: the sprint lists and cards. URL: to be supplied by Brendan (PO).
- GitHub pull requests: `gh pr list --state all` or the repo's Pull requests tab.
- Standups: the append-only `sprint-<n>-standups.md` in 02 Build.

## Folder names

Never name a folder `feedback`, `reports`, `logs`, `sessions`, `runtime`, `field-reports`,
`usb-stage` or `notes` anywhere in this tree. `.gitignore` drops those names (most of them at any depth), so files there
would silently never reach git. `tools/icm_check.py` (added with the fast-checks PR) enforces this.

## Limits

- Every `CONTEXT.md`: 80 lines or fewer.
- Every file in a stage's `references/`: 200 lines or fewer.
- No ports, release numbers or commit SHAs in `CONTEXT.md` files; link their home instead.
