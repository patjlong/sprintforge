# Standup entry template

Append one block per person per working day to `output/sprint-<n>-standups.md`. Do not edit earlier
blocks; add a correction line in a later block instead.

```
### <YYYY-MM-DD> <name> (`<github-handle>`)

- Done: <what finished> (PR #<n> or commit <sha>)
- Next: <what you will do next>
- Blocked: <what blocks you, and who can unblock it> or "nothing"
- PR or SHA: <link or short sha for today's work>
```

Rules:

- "Done" must cite a PR number or a commit SHA. Work without either is "in progress", not done.
- Write handles in code spans so GitHub does not notify anyone.
- No student data, secrets or private paths in standups.
