# Start here: SprintForge box update and teammate setup

> The dated 2026-10-26 guide content follows; its branch and PR steps are superseded by [CONTRIBUTING.md](../../../CONTRIBUTING.md). Routing lives in [CONTEXT.md](../../../CONTEXT.md) and [REVIEW.md](../../../REVIEW.md).

Updated 26 October 2026. Joseph Fenuku is today's sole box operator at 11:30; Pat is absent. This guide also supports Brendan, Sam, Rory and Cac.

**Updating the class Ubuntu box today? Start with [BOX-UPDATE-2026-10-26.md](../../team/BOX-UPDATE-2026-10-26.md).** It has the short steps, failure playbook, evidence intake and safe fix workflow. Print [the self-contained HTML guide](../../team/BOX-UPDATE-2026-10-26.html) on US Letter. Give your AI assistant [this copy-paste prompt](../../team/ASSISTANT-PROMPT-2026-10-26.txt).

Today's package is **2026.10.26-2** from the October class integration. The box last reportedly runs **2026.10.19-1**. Check both on arrival. Read [PUBLICATION.md](../../team/PUBLICATION.md) and [STATUS.md](../../team/STATUS.md) for the source pin and evidence limits. No source, stick or box update is implied by this documentation change.

**Release -2 refresh:** role isolation, draft recovery, visible GTK startup progress, isolated self-test and setup/start exclusion are fixed with recorded local checks. The main **SprintForge** icon opens a chooser: pick **Student** or **Professor**. Direct role shortcuts skip it. Open both as separate windows; no window can switch roles in-app. Alt+Tab only between recordings. Keep setup's terminal open and follow the remaining rollback, network and failure playbook. The council's earlier -1 verdict and still-open items are in [BOX-REVIEW-2026-10-26.md](../../team/BOX-REVIEW-2026-10-26.md). Box acceptance remains unverified.

This is a historical class handoff. Start from the local portfolio checkout for current setup.

The helper prepares your Windows computer to read feedback, work on features, and update an existing SPRINTFORGE stick. It does not install the Ubuntu application on Windows. You do not need a GPU, WSL, model weights, or a paid AI API for this workflow.

## 1. Get access and a working folder

Install Git, Python 3.12 or newer, and Node.js 20 or newer with npm if missing. Use their official installers:

- [Git for Windows](https://git-scm.com/downloads/win)
- [Python for Windows](https://www.python.org/downloads/windows/)
- [Node.js](https://nodejs.org/en/download)

Open a new PowerShell window. Use a short local path outside a cloud-sync folder. The following assumes `C:\Projects` exists and the destination does not:

```powershell
# Run from the portfolio repository root.
Get-Content .\docs\team\PUBLICATION.md
git status --short --branch
```

Keep the branch's latest documentation. The package was built from the commit below; later documentation commits may follow it. Verify that the source pin is present:

```powershell
git rev-parse HEAD
```

Already have the repository? Do not overwrite it or discard changes. Run `git status --short --branch` first. If it is dirty, leave it intact and clone into a different folder. This also keeps another teammate's branch safe.

## 2. Check and prepare your computer

Double-click **Team-Setup.cmd** for the guided menu, or run:

```powershell
py -3.12 tools/team.py doctor
py -3.12 tools/team.py setup
```

`setup` explains what is needed. Once prerequisites are available:

```powershell
py -3.12 tools/team.py setup --install
py -3.12 -m venv .venv-team
.\.venv-team\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv-team\Scripts\python.exe tools/team.py test
```

`setup --install` installs the frontend dependencies with `npm ci --ignore-scripts`. It refuses tracked edits rather than changing a dirty workspace. It does not download models or start the application. If you only have a newer Python, replace `py -3.12` with the command that runs that interpreter.

The separate `.venv-team` provides the pinned test dependencies, including the certificate and HTTP libraries used by the baseline. A missing library must fail the check rather than produce a misleading pass. The guided launcher prefers this local environment once it exists.

Check your local commit identity.

```powershell
git config user.name
git config user.email
```

Set the name and email for this repository if needed. Use an email associated with your own GitHub account; a GitHub noreply address is fine. Do not paste tokens into chat. Do not rewrite old commits to fix attribution.

## 3. Bring feedback back from the Ubuntu box

On the box, use **Save to USB** before removing the stick. If setup failed, use the stick's **Save logs to USB** launcher. Eject the stick through the desktop and plug it into Windows.

Find the drive labelled **SPRINTFORGE** in File Explorer. Enter its actual root below:

```powershell
$stick = Read-Host 'SPRINTFORGE drive root, including the trailing slash'
py -3.12 tools/team.py doctor --stick $stick
py -3.12 tools/team.py verify --stick $stick
py -3.12 tools/team.py intake --stick $stick
```

The intake prints its output folder. It preserves originals and writes a verified local copy, an HTML report, and a fix list outside Git. It also writes an intake receipt on the stick. It does not upload anything.

```powershell
$intake = Read-Host 'Paste the intake folder printed by the helper'
py -3.12 tools/team.py feedback-preview --intake $intake
```

The generated JSON copies only safe IDs, hashes, versions, and categories. Its `summary`, `reproduction`, `expected`, and `observed` fields start blank. Read the private report and fill those fields with anonymous technical descriptions. Raw screenshots, exam text, logs, and intake archives stay local.

If the intake contains only setup diagnostics, zero feedback previews is expected. Use the fix list to prepare an anonymous technical issue manually; do not invent a feedback ID or upload the raw diagnostic bundle.

Render and review the local preview.

```powershell
$preview = Read-Host 'Preview file'
py -3.12 tools/team.py feedback-preview --preview $preview
```

If sensitive information is present, correct the JSON and render again. Keep the local preview and its SHA-256 together.

The class helper recorded issue URLs and reconciled uncertain retries. The portfolio helper keeps sanitized previews local.

## 4. Work on a fix or feature

```powershell
py -3.12 tools/team.py develop --branch feature/joseph-short-description
```

Use your own name and a meaningful branch name. Give your assistant the issue, acceptance criteria, and [AGENTS.md](../../../AGENTS.md). Editable UI source is in `upstream/web/src/sprintforge/`; Python application code is in `controller/`; the USB installer is in `deploy/ubuntu/`.

Run `.\.venv-team\Scripts\python.exe tools/team.py test` and the focused tests for your change. Review the diff. Commit only the files intended for that feature under your own identity. Push your feature branch and open a pull request when ready. See [the working guide](../../team/WORKFLOW.md) for the exact review and packaging flow.

## 5. Put reviewed code on the existing stick

Use a clean, committed, reviewed source revision. Keep the existing stick: it carries the large payload omitted from GitHub. Choose a new version and a new local package directory outside this repository.

```powershell
$revision = git rev-parse HEAD
$version = Read-Host 'New release version, for example YYYY.MM.DD-N'
$package = Read-Host 'New local package folder outside the repository and USB'
py -3.12 tools/team.py package --revision $revision --stick $stick --out $package --version $version
```

Read the package result and confirm the destination in File Explorer before applying:

```powershell
py -3.12 tools/team.py apply --stick $stick --package $package --confirm-stick $stick
py -3.12 tools/team.py verify --stick $stick
```

The update preserves previous app archives and reports. It does not format the drive. A dependency or model change may require a full payload rebuild; do not bypass a compatibility refusal.

Eject through Windows, reinsert, and run verification again before taking it to the box. On Ubuntu, log in to the team profile, open the stick, and double-click **Launch this**. Read the install plan and check the final health and self-test results. Bring any new reports back through intake.

**If interrupted:** stop using the stick for installation and run `py -3.12 tools/team.py recover --stick $stick`. That inspects the journal and explains recovery. To restore after reviewing the target, run `py -3.12 tools/team.py recover --stick $stick --confirm-stick $stick`, then verify. Never remove a journal or manifest to force an update.

## Use your own AI assistant

Copy the complete prompt in [ASSISTANT-PROMPT-2026-10-26.txt](../../team/ASSISTANT-PROMPT-2026-10-26.txt). It works as instructions for a local coding assistant or as a step-by-step guide in a chat that cannot access your computer.

Current verification limits are in [STATUS.md](../../team/STATUS.md). A prepared stick is ready for an installation attempt, not proof that the real Ubuntu box runs successfully.
