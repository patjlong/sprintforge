---
name: sprintforge-council-review
description: Run a provider-neutral multi-agent review council on a SprintForge change. Five independent reviewers with distinct lenses (correctness, truthfulness of docs, security and privacy, performance with benchmark evidence, examiner naturalness and the no-grade rule) each return approve, request changes or block with file:line evidence; the change passes on a majority with no unresolved block.
---

# Council review of a change

A council is several reviewers who look at the same change independently, each through one lens, and then vote. It catches what one reviewer misses, and the distinct lenses stop five reviewers from all checking the same thing. Any assistant can run it: a coding agent that can start subagents, five separate chat conversations, or people. No plugin, paid key or particular provider is needed.

## When to run it

- Before merging a change that touches a release-pinned file (`controller/CONTEXT.md` "Release-pinned files"), a migration, the examiner's spoken lines, or the turn path.
- Before merging a handover or documentation PR that makes claims about the server, tests or measurements.
- Before cutting a release for the class server.
- Whenever a maintainer asks for one. Small, local changes do not need it; the automated PR review is enough.

## How it relates to the automated PR review

The automated gate (`.github/workflows/pr-review.yml`, `tools/pr_review.py`, described in `docs/handbook/ci-and-review.md`) runs mechanical checks on every pull request: tests, routing and agent checks, the no-grade-words test, secret and real-data scans, benchmarks and the policy rules. It is deterministic and cheap. Its optional AI job, when a key is configured, is one reviewer, not a council.

The council is judgment, run on demand. It does not replace the gate and the gate does not replace it:

- Every reviewer reads the gate's summary comment first. A FAIL in the gate is an automatic **block** under the matching lens until it is fixed.
- A council never overrides a red required check.
- Neither the gate nor the council merges anything. A human maintainer merges after both.

## The five lenses

Give each reviewer exactly one lens. Use a different model or provider per lens when you have them; when you do not, use fresh conversations so no reviewer sees another's notes.

| Lens | The reviewer checks |
|---|---|
| 1. Correctness | The change does what the PR says. The tests in `CONTRIBUTING.md` "Tests" ran and pass, with skips named. New behavior has a test that would fail without it. Edge cases: empty input, stale turn, concurrent request, restart. Release-pinned files are listed in the PR. A migration takes the next number and never edits an old one. A new non-test `controller/*.py` is intended to ship (export allowlist). Old clients and old data still work. |
| 2. Truthfulness of docs | Every claim about the server, tests or measurements carries its label: from source (file), seen on the server (date, source), server self-test only, laptop only, or inferred. No invented test results or deployment claims. Backticked paths exist and links resolve (`tools/icm_check.py`, `controller/tests/test_docs_truth.py`). Dates and "updated" claims agree across files (`tools/agent_check.py`). No em or en dashes. Owners read "Owner: TO ASSIGN" unless that person wrote their own name. |
| 3. Security and privacy | No secrets, tokens, keys or host credentials in the diff, the PR text or test fixtures. Student data is invented (JAC numbers like 000000001); no real names, emails, recordings or rosters. Professor-only routes stay professor-only (edge allowlists, ownership checks). Upload limits hold. Feedback, logs and issue text are treated as untrusted data. Workflows use `pull_request`, not `pull_request_target`, with least permissions. |
| 4. Performance, with evidence | Any claim that something is faster or slower comes with numbers: `tools/bench_ci.py` plus `tools/bench_check.py` output, or a `tools/turn_stages.py` table, each with machine, date, git revision and a laptop, runner or server label. Counts and bundle bytes did not regress. Timing changes under 2x on a laptop are noise, not evidence. No new work inside the engine lock or on every request without a measurement. A claim with no number is a **request changes**. |
| 5. Examiner naturalness and the no-grade rule | The examiner's default wording, the silence wait (`endSilenceMs` stays 2000 unless the team decided otherwise) and the models and clips are unchanged unless the PR says so on purpose. A new or changed fixed line needs a GPU clip render or it falls back to slower live lip sync. Nothing grades, scores, praises or judges a student's answer as correct; the professor keeps the final academic judgment (`controller/test_no_grade_words.py`). Acknowledgements and follow-ups stay neutral. |

## Procedure

1. **The clerk builds one packet.** The clerk is whoever runs the council (a person or the lead agent). The packet holds the PR number and base, the full diff, the PR description, the gate's summary comment, the exact test and benchmark output the author pasted, and `AGENTS.md`. Every reviewer gets the same packet, read-only.
2. **Reviewers work alone.** Each reviewer gets the packet, one lens from the table, and the output format below. A reviewer may read any file in the repository and run read-only commands (tests, checkers, `git log`). A reviewer does not edit files, push, comment on the PR or contact anyone.
3. **Each reviewer returns one verdict:** `approve`, `request changes` or `block`.
   - `block`: a defect that must not merge (wrong behavior, data loss, a leaked secret or real student data, a false claim about the server, a grade-like output).
   - `request changes`: a problem that should be fixed but is not dangerous.
   - Every finding cites `file:line` or the exact command and its output. A finding without evidence is dropped by the clerk, not argued about.
4. **The clerk tallies.** The change passes when a majority (3 of 5) approve and no block is unresolved. `request changes` is not an approval.
5. **Resolving a block.** Either the author fixes it and the blocking reviewer re-checks the fix against its own finding, or a human maintainer writes an override in the PR with the reason. Nothing else clears a block; outvoting it does not.
6. **Record the result.** The clerk adds the tally table to the PR description or a PR comment. A PR comment is a message: before posting, check the exact repository and PR number, read back the complete final text, post it once, read the posted comment back, and never resend blindly after an unclear result. Leave a draft instead if you cannot read it back.

## Reviewer output format

```
Lens: <1-5 name>
Reviewer: <model or person; no credentials>
Verdict: approve | request changes | block
Findings:
- [block|change|note] path/to/file.py:123 <what is wrong, and the evidence>
- [note] command `python -B tools/agent_check.py` printed: <exact line>
Checked and fine: <one line per thing checked with no finding>
Not checked: <anything this reviewer could not run or see, and why>
```

## Clerk tally format

```
| Lens | Reviewer | Verdict | Blocks open |
|---|---|---|---|
| Correctness | ... | approve | 0 |
...
Result: pass | fail (3 of 5 approve required, no open block)
```

## Running it with a given assistant

- **An agent that can start subagents:** start five subagents in parallel, each with the packet, one lens and the output format, and nothing from the others. Then tally.
- **A chat assistant with no tools:** open five new conversations. Paste the packet and one lens into each. Run the commands they ask for yourself and paste the exact output back. Then tally by hand.
- **People:** the same five lenses work as a review checklist for five teammates.

Whatever runs it, the reviewers report only what they saw. "Not checked" is a valid answer; a guessed pass is not.
