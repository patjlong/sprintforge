---
name: sprintforge-setup
description: Prepare a Windows teammate computer for SprintForge source work, feedback intake, and USB stick work using the repository helper and the handbook getting-started page.
---

# Windows teammate setup

Read `docs/handbook/getting-started.md` and `CONTRIBUTING.md` from the repository root. Use the local portfolio checkout and start from `main`. The 2026-10-26 setup text this skill used to carry is history: `docs/archive/2026-fall/README.md`.

1. Determine whether you can access the private repository, local filesystem, shell, and USB. With no shell, guide a few PowerShell commands at a time and inspect user-run output. With no repository access, help the teammate authenticate or read the guide they supply. Never invent an unread command.
2. Inspect existing folders and `git status --short --branch`. Preserve dirty work; use a separate clone when needed. Use a short local path outside cloud sync.
3. Run `py -3.12 tools/team.py doctor`, then `setup`. Supply official prerequisite instructions for missing Git, Python 3.12+, or Node/npm. A newer installed Python can replace the launcher version.
4. Run `setup --install` for frontend dependencies with `npm ci --ignore-scripts`. Create `.venv-team` using `py -3.12 -m venv .venv-team`, install `requirements-test.txt` through that environment's Python, then run `.\.venv-team\Scripts\python.exe tools/team.py test` and the commands in `CONTRIBUTING.md` "Tests". Missing certificate/HTTP test libraries must fail clearly. Setup refuses tracked edits; preserve them instead of discarding them. This workflow does not need GPU drivers, WSL, model downloads, a paid API, or a background agent.
5. Check the contributor's local Git identity. Do not request pasted credentials or rewrite attribution history.

For the menu, use `Team-Setup.cmd`. Use `tools/team.py --help` for exact command behavior. If a prerequisite fails, fix that prerequisite or report the block; do not install the full GPU runtime as a workaround.

Return the local folder, exact commit, prerequisite results, test results including skips, and remaining work. Do not claim a class server installation based on Windows checks.
