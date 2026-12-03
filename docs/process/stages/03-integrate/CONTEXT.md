# Stage 03: Integrate

Combine the sprint's branches into the integration branch and record exactly what was merged and tested.

## Inputs

- The open PR list: `gh pr list --state open` (read only).
- The integration branch for the sprint. See the historical [Sprint 3 review](../../../../REVIEW.md) for an example integration.
- The standups: `../02-build/output/sprint-<n>-standups.md`.

## Process

1. List the branches and PRs to integrate, with their head commits.
2. Merge them one at a time into the integration branch; resolve conflicts there, never on a
   teammate's branch.
3. Run the fast suites and the full suites after each merge that touches code.
4. Record anything you could not run and why.

## Checkpoints

- Only an integrator works on `integrate/<date>` or `sprint<N>/<topic>` branches.

## Audit

- Every merged branch is listed with its commit SHA.
- Every test command is written exactly, with pass, fail and skip counts.

## Outputs

- `output/sprint-<n>-integration.md`: branches, SHAs, conflicts and how they were resolved, test
  commands and results, and what was not run.
