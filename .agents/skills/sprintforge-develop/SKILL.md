---
name: sprintforge-develop
description: Implement a bounded SprintForge fix or feature on a contribution branch with linked feedback, source edits, tests, the repository checkers, and a reviewable pull request into main.
---

# Develop a fix or feature

Use the local portfolio checkout.

1. Read the issue or request and state observable acceptance behavior. Inspect existing code and tests before choosing an implementation. `CONTEXT.md` names the one area to load; the handbook how-to guides (`docs/handbook/how-to/`) show the files and tests for common changes.
2. Check `git status --short --branch` and the current commit. Preserve dirty work. Start from an up-to-date `main` and run `py -3.12 tools/team.py develop --branch feature/NAME` with a meaningful unused name.
3. Edit Python application source in `controller/`, Vue source in `upstream/web/src/sprintforge/`, or installer source in `deploy/ubuntu/` as appropriate. Do not edit generated frontend assets. A new non-test `controller/*.py` ships to the server; put tooling in `tools/` instead. Edits to the release-pinned files listed in `controller/CONTEXT.md` must be named in the PR.
4. Run focused checks for the behavior, the commands in `CONTRIBUTING.md` "Tests", and `.\.venv-team\Scripts\python.exe tools/team.py test`. Prepare that environment from `requirements-test.txt` as `docs/handbook/getting-started.md` describes. Keep failed and skipped checks visible. Do not add superficial tests that merely repeat an implementation.
5. For a docs change also run `python -B tools/agent_check.py` and `python -B tools/icm_check.py`. For a migration run `python tools/data_dictionary.py --check docs/handbook/data-dictionary.md`. For a change on the turn path, the database layer or the web build, run the benchmark pair in `CONTRIBUTING.md`.
6. Review `git diff --check`, changed filenames, and the full intended diff. Stage specific files; keep runtime data, raw feedback, model weights, and credentials out of Git.
7. Use the teammate's own Git identity. For authorized commit/push/PR work, complete it and return the real links. If authorization is missing, prepare the concrete reviewed diff and PR text first.

Target every PR at `main` (`CONTRIBUTING.md` section 1). Push only the teammate's feature branch, never main. The PR uses the template: the problem, resulting behavior, issue or card link, exact tests with results, release-pinned files, and what still needs checking on the class server. The automated PR review comment (`docs/handbook/ci-and-review.md`) and, for larger changes, a council review (`.agents/skills/sprintforge-council-review/SKILL.md`) come before a human merges. A PR or passing test is not feature acceptance.

Dependency and model-config changes need payload compatibility work. Use the deployment guide (`docs/handbook/deployment.md`) for a server release and the USB skill only for a fresh install or offline recovery; do not bypass a package refusal or claim every feature can ship as an app-only overlay.
