# Stage 01: Plan

Turn the sprint's Trello list into a written plan the PO approves.

## Inputs

- The Trello sprint list (board URL: to be supplied by Brendan, PO).
- The previous sprint's retro: `../06-retro/output/sprint-<n-1>-retro.md` (none exists before Sprint 4).
- [DATABASE-PLAN.md](../../../database/DATABASE-PLAN.md) section 5, for data work.
- [docs/team/STATUS.md](../../../team/STATUS.md) for known limits carried in.

## Process

1. Copy the sprint goal from Trello in one sentence.
2. For each story: owner (GitHub handle in a code span), acceptance criteria someone else can check,
   and the code area it touches (link its `CONTEXT.md`).
3. Mark stories carried over from the previous sprint.
4. List what is out of scope.

## Checkpoints

- Brendan (PO) approves the plan before build starts. Record who approved and when in the output.

## Audit

- Every story has an owner and at least one checkable acceptance criterion.
- Every story links its Trello card.

## Outputs

- `output/sprint-<n>-plan.md`: goal, stories, owner, acceptance, out of scope, approval line.
