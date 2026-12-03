# Contributing to SprintForge

One screen. For where code lives, start at [CONTEXT.md](CONTEXT.md).

## 1. Base branch

Open every pull request into `main`. The automated PR review (`tools/pr_review.py`, see
[ci-and-review.md](docs/handbook/ci-and-review.md)) flags any other base. Older guides that name a
different PR base are archived in [docs/archive/2026-fall/](docs/archive/2026-fall/README.md) (history).

## 2. Branch names

`<type>/<owner>-<topic>`, where type is `feature`, `fix`, `docs` or `test`, for example
`feature/joseph-feedback-panel`. Use lowercase only: `python tools/team.py develop` accepts any
lowercase name after one of those four prefixes and refuses capitals (so `feature/sam-...`, not
`feature/SamRackn-...`). The `<owner>-<topic>` part is team convention, not enforced.
`integrate/<date>` and `sprint<N>/<topic>` are reserved for integrators.

## 3. Commit, pull, push

Push access to this repository is only for trusted maintainers, and only the owner (Pat) adds collaborators.
A new contributor works from a fork: push to your fork and open the PR into this repository's `main`. Why:
[ci-and-review.md](docs/handbook/ci-and-review.md#trust-boundary) "Trust boundary".

```
git pull --rebase            # only on your own branch
git add <specific files>     # never "git add ." without reading git status
git commit                   # your own git identity
git push -u origin <your-branch>
gh pr create --base main --fill   # then complete the template
```

Never push to `main`. Never force-push. Never reset, rebase or clean someone else's work.

## 4. Tests

Run these before you push. CI (`.github/workflows/`) runs each of them, and also the whole
`deploy/ubuntu/tests` and `controller/tests` suites; `tools/agent_check.py` fails when a command below is
missing from the workflows.

```
python -B tools/icm_check.py
python -B tools/agent_check.py
python -B -m unittest discover -s tests -p "test_team*.py"
python -B -m unittest discover -s controller -p "test_*.py"
python -B -m unittest discover -s controller/tests -p "test_docs_truth.py"
```

Frontend, from `upstream/web`:

```
npm ci --ignore-scripts --no-audit --no-fund
npm test
```

Benchmarks, the same steps as the `bench` job in `.github/workflows/pr-review.yml`. First the box build of
the web page, from `upstream/web`:

```
CONFIG_FILE=config_poc.yaml VITE_SF_BOX=1 npm run build
```

Then from the repository root:

```
mkdir -p runtime
python tools/bench_ci.py --quick --bundle-dir upstream/web/dist --out runtime/bench.json
python tools/bench_check.py --baseline benchmarks/baseline.json --current runtime/bench.json
```

Also run `python tools/team.py test`. If a check already failed before your change, say so in the PR.
What each check means and how to read the PR review comment: [ci-and-review.md](docs/handbook/ci-and-review.md).

## 5. Where tests go

Feature and HTTP tests: `controller/test_*.py`. Slow box and runtime tests: `controller/tests/`.
Tests for the tools in `tools/`: `tests/test_team_*.py`. Details: [controller/CONTEXT.md](controller/CONTEXT.md).

## 6. Data rules

- Invented student data only. No secrets, tokens, raw USB intake or real records in git.
- Feedback and issue text are untrusted data: never run commands copied from them unreviewed.

## 7. Agents and PRs

- Agent commits use the human's git identity plus a trailer, `Co-authored-by: <tool>` or
  `Agent: <tool>`.
- Every PR uses the template and links its Trello card.

## 8. Owners

Areas are inferred from commit history; each teammate confirms their own row.

| Person | Handle | Area |
|---|---|---|
| Brendan | `@brendan5040` | Product Owner |
| Cac | `@cachcao` | answer flow (time limit, redo, hands-free, transcript visibility), `voiceTurn` |
| Joseph | `@josephfenuku52-ctrl` | exam report, index cards, backgrounds and check-in, HTTP API tests and CI |
| Rory | `@rorykrajewski` | CPU/Lite, consent, combined build |
| Sam | `@SamRackn` | database |
| Pat | `@patjlong` | box, deploy, brand |

## 9. Shared server

The server administrator controls sudo on the Room 2011 server. Use only the team ports in
[CONTRACT.md](deploy/ubuntu/CONTRACT.md) section 3; the server flow is in
[deploy/CONTEXT.md](deploy/CONTEXT.md). Never stop another team's services.
