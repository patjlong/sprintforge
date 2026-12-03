# Stage 02: Build

Each owner builds their stories on their own branch and logs progress in one shared standup file.

## Inputs

- The approved plan: `../01-plan/output/sprint-<n>-plan.md`.
- The area router for the code you touch, from the root [CONTEXT.md](../../../../CONTEXT.md).
- [sprintforge-develop skill](../../../../.agents/skills/sprintforge-develop/SKILL.md).
- Branch and PR rules: [CONTRIBUTING.md](../../../../CONTRIBUTING.md).

## Process

1. Create your branch as CONTRIBUTING.md describes; one story per branch where possible.
2. Write the test with the change. Run the fast suites before you push.
3. Open a PR using the template; link the Trello card.
4. Append one standup entry per working day, using
   [references/standup-template.md](references/standup-template.md).

## Checkpoints

- None inside the stage. A PR or a passing test is not acceptance; acceptance happens in 05 Review.

## Audit

- Every "done" line in the standups cites a PR number or commit SHA.
- Entries are appended, never edited after the day they were written.

## Outputs

- `output/sprint-<n>-standups.md`: append-only, newest entry at the bottom.
