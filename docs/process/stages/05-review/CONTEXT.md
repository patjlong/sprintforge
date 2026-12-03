# Stage 05: Review

Show the sprint to the professor and PO with evidence, and record who built what.

## Inputs

- The plan: `../01-plan/output/sprint-<n>-plan.md`.
- The integration and deploy receipts from stages 03 and 04.
- [MANUAL-TEST-CHECKLIST.md](../../../testing/MANUAL-TEST-CHECKLIST.md).
- [references/demo-script-template.md](references/demo-script-template.md).

## Process

1. Build the evidence table: one row per Trello card with owner, branch or PR, key commits, test file
   and demo step.
2. Write the demo script from the template; rehearse it once on the deployed build.
3. Separate "done" (merged) from "verified" (shown working on the server).
4. Generate contributions from `git log` and `gh pr list` (read only); mark anything unknown as a
   placeholder for the owner to confirm.
5. After the review, record professor feedback.

## Checkpoints

- Contributions stay Draft until Pat confirms attribution and teammates confirm their areas.
- Sprint goal and dates stay Draft until Brendan (PO) confirms them.

## Audit

- Every evidence row links a PR or commit and names a test or says "no test".
- Nothing is called verified without a server or demo observation.

## Outputs

- `output/sprint-<n>-review.md`: goal, dates, evidence table, demo script, done vs verified,
  carried over, professor feedback.
- `output/sprint-<n>-contributions.md`: one row per person, with how it was generated.
