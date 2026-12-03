# Team working guide

Updated 2026-10-26. Run commands from the repository root with Python 3.12 or newer. On Windows the examples use `py -3.12`.

Joseph Fenuku is today's sole box operator at 11:30; Pat is absent. For today's Ubuntu update, read [BOX-UPDATE-2026-10-26.md](BOX-UPDATE-2026-10-26.md) first. Release 2026.10.26-2 was packaged from the October class integration. The box last reportedly runs 2026.10.19-1; verify it on arrival. Read [PUBLICATION.md](PUBLICATION.md) and [STATUS.md](STATUS.md) for evidence limits.

Baseline tests need the pinned dependencies in `requirements-test.txt`. Prepare a local environment once:

```powershell
py -3.12 -m venv .venv-team
.\.venv-team\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv-team\Scripts\python.exe tools/team.py test
```

The helper itself uses the standard library; the baseline exercises certificate/HTTP code that needs these additional packages. Missing test prerequisites must not count as successful validation. The guided Windows launcher prefers `.venv-team` once present.

## Repository roles

The private class repository was the original home for the source, feedback and installer. This portfolio checkout contains the reviewed source snapshot.

The existing teammate Lite and feature branches retain their history. The initial handoff brought the Ubuntu installer and its editable source into the private class repository. The later 20 October feedback update adapts selected teammate features into Ubuntu; its exact scope is in [USB-UPDATE-2026-10-20.md](USB-UPDATE-2026-10-20.md).

## Helper command reference

| Command after `py -3.12 tools/team.py` | Purpose |
|---|---|
| No arguments | Open the guided menu |
| `doctor [--stick PATH]` | Inspect prerequisites, repository, and optional USB |
| `setup` | Explain prerequisite installation and next steps |
| `setup --install` | Install frontend dependencies using `npm ci --ignore-scripts`; refuse tracked edits |
| `intake --stick PATH [--out EXTERNAL_FOLDER]` | Copy and verify reports; create a local report and fix list |
| `feedback-preview --intake INTAKE_FOLDER` | Prepare sanitized feedback for review |
| `feedback-preview --preview FILE` | Render the sanitized preview and its digest locally |
| `develop --branch NAME` | Start a contribution branch without discarding local work |
| `test` | Run the baseline checks and report outcomes |
| `package --revision COMMIT --stick PATH --out NEW_EXTERNAL_FOLDER --version YYYY.MM.DD-N` | Prepare an update from committed source and verified existing payload |
| `apply --stick PATH --package FOLDER --confirm-stick PATH` | Apply the prepared update to the explicitly confirmed drive |
| `verify --stick PATH` | Hash-check the installed stick image |
| `recover [--stick PATH]` | Explain recovery and inspect the optional stick journal |
| `recover --stick PATH --confirm-stick PATH` | Restore through the supported recovery flow on the confirmed drive |

Run the command's `--help` for the current options. Exit `0` is success, `1` is a failed check or subprocess, and `2` is a refused operation or invalid input. Treat unavailable prerequisites and skipped tests as incomplete checks.

The helper stores local workflow state outside Git, under the user's `.sprintforge` workspace area by default. Intake outputs and update packages must remain outside the repository. Keep the file paths printed by each command.

## Feedback to a reviewed fix

1. Collect from the box, verify the stick, and intake locally. Retain raw originals and their readback hashes.
2. Read the HTML report and `FIX-LIST.md`. Record the feedback ID, app version, observed problem, reproduction steps, and what successful behavior would look like.
3. Generate the sanitized JSON preview. It copies IDs, hashes, versions, and categories, leaving `summary`, `reproduction`, `expected`, and `observed` blank. Fill those fields with anonymous technical descriptions, then run `feedback-preview --preview FILE` to review the exact body and digest. Do not append raw logs, exam material, screenshots, or report archives to issues.
4. Keep the sanitized preview and its digest with the local intake.
5. Create a feature branch. Link the issue in the pull request and report the exact verification performed.

The preview helper processes explicit tester feedback items. An intake containing only setup/crash diagnostics can correctly produce zero previews. Summarize those failures as a local technical note after reviewing the content. Do not fabricate a tester-feedback ID or attach the raw report folder.

## Contribution commands

Choose your branch name and stage only intended files:

```powershell
py -3.12 tools/team.py develop --branch feature/your-name-short-description
.\.venv-team\Scripts\python.exe tools/team.py test
git status --short
git diff --check
git diff
```

After reviewing, replace the example paths and text:

```powershell
git add path/to/changed-file path/to/its-test
git diff --cached --stat
git diff --cached
git commit -m "Describe the concrete change"
```

For this historical work package, fixes targeted the October class integration.

A useful PR says what changed, links the feedback, states the acceptance behavior, and lists tests actually run. Keep remaining box checks visible.

## Existing-stick update contract

The package command requires clean committed source at the specified revision, frontend dependencies, and a supported existing USB image. It builds the frontend from source and reuses only compatible, verified payloads already on the stick.

This route is for compatible code updates. A change to dependency requirements or model configuration can be refused because the existing wheels or weights no longer satisfy it. Do not edit a compatibility fingerprint to bypass that refusal. A full rebuild needs the corresponding payload preparation and its tests.

The initial supported legacy image is `2026.10.19-1` with manifest SHA-256 `f8a8138828fe61ee07972dcf6e40c13171712892bac9b18023fc9a0f92ea1ef1`. Older or different sticks need a reviewed compatible full rebuild; their version label alone is insufficient. Later compatible images carry the update fingerprint.

Native launcher C changes also require the full rebuild path and verification of the resulting Linux executables. The existing-stick route is not a C compiler and cannot make a changed `sprintforge-setup.c` effective by copying its source.

`package` prepares a local overlay; it does not write to the stick. `apply` backs up the affected setup/root files, keeps previous app archives and reports, and journals the transition. On interruption, inspect with `recover --stick PATH`, then restore with `recover --stick PATH --confirm-stick PATH` before installation. Verify after apply and after eject/reinsert. Never format the drive or change its label to satisfy a check.

For direct troubleshooting, the underlying commands are:

```powershell
py -3.12 deploy/ubuntu/team_update.py verify --stick $stick
py -3.12 tools/team.py recover --stick $stick
```

## Runtime versus contributor setup

The teammate helper does not install the full Windows GPU application. Full local runtime setup is a separate task with large dependencies and model downloads. The earlier instructions are preserved in [LEGACY-WINDOWS-RUNTIME.md](LEGACY-WINDOWS-RUNTIME.md); their dated results must be rechecked on a new computer.

The USB's `setup.sh` and **Launch this** are for Ubuntu. Do not run them on Windows or install the Ubuntu services into WSL as part of ordinary onboarding.

## Completion receipt

End a work session with the source commit, branch/PR or issue URLs, test outcomes, package version and verification receipt, and any unresolved errors. State separately whether the actual Ubuntu box was tested. Preserve raw evidence locally without putting it into the Git history.
