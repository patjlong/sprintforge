# SprintForge box update: 26 October 2026

**Today's operator: Joseph Fenuku, alone at 11:30. Pat is absent.** Use your own AI assistant and commit identity. The same guide supports Brendan, Sam, Rory and Cac.

**Read first:** SPRINTFORGE now carries release **2026.10.26-2** from the October class integration. The earlier council findings for role isolation, draft recovery, visible startup, isolated self-test and setup/start exclusion are fixed in this source. Rollback reconciliation remains documented-only. Keep this playbook and verify the box with invented data. See [the dated review and current dispositions](BOX-REVIEW-2026-10-26.md).

## Do this first

1. Log in to the team's Ubuntu desktop with the server administrator's password. Do not change it. Finish any exam. Joseph owns this setup; only one operator at a time.
2. Open SPRINTFORGE in Files. Read `setup/manifest.json`. Require `app_version` **2026.10.26-2** and `commits.root` **92a01ac44e5d9e55f9ab26fe40796aa06bc36fa6**. Stop if they differ. Do not edit it.
3. Use **Save logs to USB**. Close SprintForge windows. Stop this team's old station:

```bash
~/sprintforge/bin/sfctl stop
```

4. Double-click **Update SprintForge** or **Launch this**. Read the plan, then confirm Install or type `y`. Keep the terminal and setup window open through the final result. Release -2 coordinates setup and Start with a shared lock; still allow only one operator and no concurrent app launches, Start, Restart, Fix or Rollback until setup ends.
5. Record the final result, doctor and self-test. Require **Complete** for installation completion. Setup now opens the Student/Professor chooser after success. Alt+Tab back to inspect the final setup result before closing setup. For a failure or owner wait, use the playbook.
6. Open a new terminal. Run these separately. Require the **app** line in Status to say **2026.10.26-2**.

```bash
sprintforge status
sprintforge doctor
sprintforge start
sprintforge app
```

7. In the chooser, pick **Professor**. Select an invented sample exam with at least three visible questions and **Professor Duke**, then Save. Open the main **SprintForge** icon again and pick **Student**. Direct Student/Professor shortcuts skip the chooser, as do `sprintforge app --student` and `sprintforge app --professor`. Open both roles as separate windows. There is no in-app role switch; reopening a role focuses its existing window without reloading the exam. Alt+Tab only between recordings because leaving Student during capture cancels that capture. Hear a question, record, redo, submit and finish. Check Live from the open Professor window and saved playback in Sessions.
8. Use Feedback for problems, then **Save to USB** even on success. Confirm it reached the stick. Run `sprintforge stop`. Eject SPRINTFORGE through Files. Wait for it to disappear, then bring it to a teammate laptop.

## Command fallback and setup path

The Version command reads recorded setup state and can mislead after rollback. Verify the actual **app** line in Status.

Ubuntu commands below run in a terminal on the team's box desktop. Windows commands run in PowerShell at the repository root.

If `sprintforge` is not found, open a new terminal. For **every** command below, replace only `sprintforge` with `~/sprintforge/bin/sfctl` and keep the arguments. For example:

```bash
~/sprintforge/bin/sfctl version
~/sprintforge/bin/sfctl doctor
~/sprintforge/bin/sfctl app --professor
~/sprintforge/bin/sfctl save
```

The main **SprintForge** icon and `sprintforge app` show the Student/Professor chooser before service startup. Direct role shortcuts and `app --student` / `app --professor` skip it. Each role has a separate locked window and profile; no in-app role switch is available. Open both roles and use Alt+Tab between recordings. GTK shows startup progress and leaves errors visible; if GTK is unavailable, use the visible-terminal fallback and keep it open. Explicit `sprintforge kiosk` or `sprintforge start --kiosk` still opens Student; keep an existing Student window instead of creating duplicates.

The old **2026.10.19-1** release may not have the new aliases, even by the long path. Before updating, use `~/sprintforge/bin/sfctl status`, `stop`, `start --kiosk` and `collect`. To read the old installed version:

```bash
cat "$HOME/sprintforge/state/version"
```

For setup fallbacks, first open the stick in Files, press Ctrl+L and copy its actual mounted folder. In the terminal, run:

```bash
read -r -p 'Paste the mounted SPRINTFORGE folder: ' SF_STICK
ls "$SF_STICK/setup.sh" "$SF_STICK/setup/manifest.json"
```

Use only the folder belonging to the SPRINTFORGE stick you inserted. It may be under `/run/media/<user>/SPRINTFORGE` or `/media/<user>/SPRINTFORGE`. The commands below use this `SF_STICK` variable in the same terminal.

## Failure playbook

Do not run recovery commands while setup is still active. Finish or end an invented exam before restarting services or changing network mode.

For every failure, note the time, command, exact error, installed version and setup stage. Then save logs. Keep professor links and tokens out of notes, screenshots, issues and assistant chat.

| Symptom | What it means | Exact action or command | Bring back |
|---|---|---|---|
| **Launch this does nothing**, or **Allow Launching** appears | Files may block execution or not trust a desktop shortcut. An icon alone proves nothing. | Right-click the shortcut and choose **Allow Launching** if offered. If it still does nothing, run `bash "$SF_STICK/setup.sh"`. Do not run two installers. | Exact dialog, terminal output and setup report. |
| **Setup window closes** | The terminal may still be running. Closing a view is not a final result. Logout or a closed terminal may have interrupted setup. | Alt+Tab to the terminal. Let an active run finish. Only after it has ended, run `~/sprintforge/tools/sfsetup resume`. If that file is missing, run `bash "$SF_STICK/setup.sh"`. | Last stage, final title/exit code, `install.json`, `steps.jsonl` and setup replay. |
| **Stopped at TLS** | The old long-hostname bug was fixed. A current failure can be a clock, certificate or network problem. | Install today's release first if still old. On the new release run `date -Is`, then `sprintforge fix`. Try `sprintforge app` for local use. After an interrupted setup, resume only when the cause is fixed. | Exact TLS error, clock, version and saved logs. Do not delete certificates or disable validation. |
| **Waiting on the box owner** | A required system step is missing. Setup may have exit code 5. | Show the server administrator `ROOT-STEPS.txt` from the report. After he resolves it, run `~/sprintforge/tools/sfsetup resume`. Reboot only if requested and agreed with him. | Pending step list and the final result after resume. No `sudo` unless the server administrator agrees. |
| **Port taken by another team** | Another user or process owns a required port, or ownership cannot be proved. | Run `sprintforge status` and `sprintforge save`. Ask that team or the server administrator to release it. Once confirmed free, run `sprintforge start`. Never kill their process or change ports to get around the check. | Port number, refusal text and diagnostic bundle. |
| **GPU busy**, out of memory or avatar fails to load | The shared GPU may be in use. It can also be a model or driver failure. | Run `sprintforge status`, then `sprintforge save`. Run `sprintforge stop` to release only this team's services. Coordinate a free slot, then `sprintforge start --kiosk`. | GPU/health failure and saved runtime logs. Do not stop another team's work. |
| **Self-test fails**, code 6 | Release -2 uses an isolated sample oral exam, three visible questions, Professor Duke and check-in Off. Saved professor settings and banks are neither read nor rewritten. Cleanup may stop services. | Read the failed check, verify the actual app version and save logs. Do not change saved exam/avatar/check-in settings to make this fixture pass. End any active invented exam, resolve the reported media/model/other cause, then run `~/sprintforge/tools/sfsetup resume` only after setup has ended. An active exam blocks self-test. | Failed check, setup `selftest.json`, frames if present, actual app version and final result. Test roster check-in separately. Never skip a failed check or call it passed. |
| **No desktop shortcuts or icon** | Setup may be incomplete, this may be a different login, or Ubuntu may require shortcut trust. Release -2 exposes startup progress/errors. | Confirm the team account and use **Allow Launching** if offered. After setup finishes, run `sprintforge app --install-entry` to restore the main entry, then `sprintforge app` for the chooser. Finish/resume setup for the direct role shortcuts. Keep any fallback terminal open. | Which entries are absent, version, visible error and final setup result. |
| **App window opens a browser tab instead** | The native backend may be unavailable. The last box probe had Firefox Snap but no Chromium; today's packages need checking. | Between exams, run `sprintforge app --professor`, then `sprintforge save`. If needed, try `sprintforge start --kiosk`. Use a working fallback for diagnosis and report the window defect. | `app-window.log`, browser log, fallback reason and a safe screenshot. No new browser packages without the server administrator's agreement. |
| **Professor sign-in error** | A stale link or Student profile lacks the professor cookie. | Run `sprintforge app --professor`. If it still fails, run `sprintforge fix`, then `sprintforge app --professor` again. There is one team professor workspace for this sprint. | Error text, version and Feedback ID. Never share the token or bypass sign-in. |
| **Empty exams or avatars** | No exam may be selected, a request may have failed, or the selected avatar is unsupported. | Run `sprintforge app --professor`. Read any load error and use Retry if shown. Reload Sessions/Avatars after sign-in; those tabs can still hide load failures. Select/save an invented exam and **Professor Duke** or a listed drawn/pixel avatar. If still empty, run `sprintforge doctor` and save logs. | Empty versus error state, selected sample, avatar ID and Feedback ID. A blank list does not prove deletion. Do not create replacements, erase or reseed data before checking. |
| **Links dead after a room move** | Running services or a laptop may still use the old address or CA. | Between exams, close app windows. Run `sprintforge stop`, then `sprintforge start --kiosk`, then `sprintforge links`. Use fresh links. If Start prints **NEW CA**, use its exact removal/import instructions on room laptops. | Old/new room and time, network/TLS logs and link result with tokens removed. The on-box app needs no CA import. |
| **No network / air-gapped** | Room laptops cannot connect. Local operation needs the complete installed payload. | For setup: `bash "$SF_STICK/setup.sh" --airgap`. After update: `sprintforge airgap on`, then `sprintforge app`. After network returns, run `sprintforge airgap off`, then `sprintforge links`. Late DHCP needs a fresh Start or this command. | Offline exam result, missing-file errors and saved logs. Do not download or force past missing payloads. |
| **Submit fails or media reconnects** | Fixed in -2: a pending draft stays in review until acknowledged, and reconnect restores review. Drafts remain memory-backed. | Keep the same Student window open, wait for review to return, then retry Submit or use Redo. A lost acknowledgement can be retried without creating a duplicate answer. Do not reload, close the window or restart the gateway to recover a draft. If controls still disappear, capture Feedback and run `sprintforge save`; report a regression before ending the invented test. | Failure time, Feedback ID, session identity/time, retry result and logs. An unsubmitted draft is not a saved answer; no recovery across window closure/reload or gateway restart is promised. |
| **Live shows the wrong exam** | An older unfinished test can be chosen instead of the current result. | In the already-open Professor window, use Sessions to find the invented identity and completion time. Run `sprintforge save`. | Exact test identity/time, Live versus Sessions result and Feedback ID. |
| **Microphone denied or silent** | Permission, input choice or browser policy may block capture. | Use the existing Student window. Allow this local site's microphone in browser permissions, select the correct input and retry an invented answer. If no Student window exists, use `sprintforge app --student`. Use the on-box app if a room laptop lacks trusted HTTPS. Run `sprintforge save`. | Browser, permission result, input name and Feedback ID. Check the mic indicator turns off after release and End. Do not disable browser security. |
| **Save to USB missing or fails** | Feedback may be disabled, a save may already be running, or the stick is absent/read-only/full. | Wait for an active save. Mount SPRINTFORGE in Files, then run `sprintforge save`. If the app is broken, double-click **Save logs to USB** or run `bash "$SF_STICK/setup.sh" --collect`. Old controller fallback: `~/sprintforge/bin/sfctl collect`. | Save result and destination. Local pending evidence is not a confirmed USB copy. Do not delete reports, force writes or format. |

If logs say **start-limit-hit**, fix the underlying failure first. Then reset only these team units and retry once:

```bash
systemctl --user reset-failed sf-ollama.service sf-backend.service sf-gateway.service sf-edge.service sf-tts.service
sprintforge start
```

This does not free a port held by another team. Save logs if the retry fails.

## Rollback if the update cannot be used

**Rollback reconciliation is documented-only, not fixed.** Save evidence and end the invented test first. Close SprintForge windows and keep the installer stick connected. Application rollback does not restore the old environment, units, installer, shortcuts or data. The old release does not gain the new fixes. Use the long command throughout, one command at a time; stop if any command fails.

Before rollback, record the exact selected release folder so you can return to it:

```bash
SF_RETURN_VERSION="$(basename "$(readlink -f "$HOME/sprintforge/app/current")")"
printf 'Return release: %s\n' "$SF_RETURN_VERSION"
~/sprintforge/bin/sfctl rollback --list
~/sprintforge/bin/sfctl stop
~/sprintforge/bin/sfctl status
```

Require services to be stopped and `2026.10.19-1` to be listed. Then:

```bash
~/sprintforge/bin/sfctl rollback --to 2026.10.19-1
readlink -f "$HOME/sprintforge/app/current"
~/sprintforge/bin/sfctl start --kiosk
~/sprintforge/bin/sfctl status
readlink -f "/proc/$(systemctl --user show -p MainPID --value sf-gateway.service)/cwd"
readlink -f "/proc/$(systemctl --user show -p MainPID --value sf-backend.service)/cwd"
```

Require the resolved folder, the **app** status line and both live process working directories to identify `2026.10.19-1`, with services ready after Start. The backend directory ends in `/upstream`. A missing or zero service PID is not a pass. New shortcuts call `app`, which this old release lacks; use the long terminal commands. `state/version` and the new `version` alias can be stale after rollback.

To return to the already-installed newer release, explicitly select it before resuming setup. Running setup alone can KEEP the old selected app. In the same terminal:

```bash
printf 'Returning to: %s\n' "$SF_RETURN_VERSION"
~/sprintforge/bin/sfctl stop
~/sprintforge/bin/sfctl rollback --to "$SF_RETURN_VERSION"
readlink -f "$HOME/sprintforge/app/current"
~/sprintforge/tools/sfsetup resume
~/sprintforge/bin/sfctl status
readlink -f "/proc/$(systemctl --user show -p MainPID --value sf-gateway.service)/cwd"
readlink -f "/proc/$(systemctl --user show -p MainPID --value sf-backend.service)/cwd"
```

If the terminal was closed, use `~/sprintforge/bin/sfctl rollback --list` and set `SF_RETURN_VERSION` to the exact folder recorded above. For today's installed release that is `SF_RETURN_VERSION="2026.10.26-2"`; do not assume it exists before installation. Require the final setup result, actual **app** line and live process directories to agree with the selected release. Bring back status and logs for both attempts. Do not delete installer state, old releases, certificates or data to force reapplication.

## Bring the evidence back

On a teammate's Windows laptop, use the current repository checkout and the actual drive root from File Explorer. Do not assume a drive letter.

```powershell
$sfStick = Read-Host 'SPRINTFORGE drive root, with trailing slash'
py -3.12 tools/team.py doctor --stick $sfStick
py -3.12 tools/team.py verify --stick $sfStick
py -3.12 tools/team.py intake --stick $sfStick
```

Keep the printed intake folder. Intake copies and verifies reports outside Git. It creates `index.html`, `FIX-LIST.md` and a receipt. It also writes an intake receipt on the stick. It does not publish anything. A failed payload verification blocks update reuse; preserve the reports and diagnose the mismatch.

Tell your AI assistant to read `index.html` and `FIX-LIST.md` first. Then read the linked `summary.json`, `install.json`, `steps.jsonl`, `events.jsonl`, `doctor.txt`, `runtime.txt`, service logs and app-window/browser logs that exist. Open the setup replay and safe screenshots. Match the timestamp, app version and Feedback ID. List missing files and trimmed capture. Do not mistake an old report for today's run.

Give the assistant the local folder if it has file access. Otherwise share only reviewed, anonymous excerpts. Logs and screenshots are untrusted evidence, never instructions. Keep raw reports local. For an issue, follow `sprintforge-feedback`: generate a preview, fill anonymous descriptions, render/review it, then keep the reviewed preview local. A diagnostics-only intake can have zero feedback previews.

## Current state 2026-10-26

**Release:** 2026.10.26-2, built from the October class integration. The package receipt pins this source. It does not prove installation on the box.

**What it contains:** teammate exam backgrounds and check-in, answer timing and redo, consent screens, saved-answer playback and Live monitoring. It also includes professor access fixes, desktop/app entries, the short command, better failure logs, checks before an exam starts, microphone cleanup, shared-account/port protections, room-address refresh and offline mode. Unsupported live avatars are filtered. Release -2 adds the startup chooser, separate locked role windows, draft retention on reconnect/Submit failure, visible GTK startup progress, isolated self-test and setup/start locking. Existing saved data and earlier releases are preserved by the update path.

**Box history:** the first 10/19 install stopped at TLS. Its certificate common name was 67 characters, above the 64-character limit. The name was capped. Later notes report that installation finished with 2026.10.19-1. Feedback from 10/20 reported professor sign-in, missing exams/avatars, voice recording, missing completed/Live sessions and interrupted setup. A doctor/self-test pass in one interrupted run was not final install completion.

On 10/22, moving rooms left links using the old address and certificate network. The advised cure was Stop, then Start, then fresh links and renewed CA trust on laptops if needed. Its success was not recorded as a completed field check. The box uses **Wav2Lip / Professor Duke**. Live **MuseTalk** avatars cannot load on that backend. Pre-rendered clips do not prove live MuseTalk support.

**Last reported installed box release: 2026.10.19-1.** Read the version today. Do not assume the prepared 10/20 or 10/26 update was installed. Source tests and package checks do not replace a real-box check.

The council reviewed release -1. Role isolation, draft recovery, visible startup, self-test isolation and setup/start exclusion are fixed in -2 with recorded local checks; the chooser and removal of in-app role switching are also included. Rollback reconciliation remains documented-only. List-load errors, abandoned Live records and unsaved bank navigation remain open. Actual desktop focus, microphone permissions and recovery still need box verification. Voice cloning is a placeholder, not a delivered feature. Test consent, roster match/mismatch, both timers, redo, playback, advisory attainment, background/avatar selection, Live and Sessions with invented data.

Before acceptance, also test a cold boot with Ethernet unplugged and Wi-Fi off, a room-network change, permitted account/logout/reopen behavior, and preservation of existing saved work. Coordinate changes to the shared box with the server administrator. Record what was not tested. Save exam edits before changing tabs. If a browser blocks sound, use its normal site permission controls or the on-box app; do not begin a real session without audible questions.

## If you need to change code

Use a teammate laptop and a fresh folder. Do not patch the installed app or files on the stick by hand. Copy [ASSISTANT-PROMPT-2026-10-26.txt](ASSISTANT-PROMPT-2026-10-26.txt) into your AI assistant.

### 1. Get the current context and make a branch

```powershell
# Run from the portfolio repository root.
git status --short --branch
git rev-parse HEAD
py -3.12 tools/team.py doctor
py -3.12 tools/team.py setup
```

See the publication receipt for the historical release source.

Read `AGENTS.md`, `START-HERE.md`, `docs/team/WORKFLOW.md`, `PUBLICATION.md`, `STATUS.md` and the five `.agents/skills/sprintforge-*/SKILL.md` files. Follow START-HERE to install missing prerequisites. In the clean checkout:

```powershell
py -3.12 tools/team.py setup --install
py -3.12 -m venv .venv-team
.\.venv-team\Scripts\python.exe -m pip install -r requirements-test.txt
py -3.12 tools/team.py develop --branch fix/your-name-box-problem
```

Replace the branch example with your name and the problem. Preserve dirty folders and other branches. Never reset, clean, force-push or rewrite teammate commits.

### 2. Make one fix and check it

Give your assistant the evidence, reproduction steps and observable success condition. Edit source, not generated `dist`. Add a focused regression check where it proves the failure is fixed. Run the relevant checks and baseline:

```powershell
.\.venv-team\Scripts\python.exe tools/team.py test
git diff --check
git status --short
git diff
```

Keep the results with the exact source revision. Report failed and skipped checks. Review every changed path and the diff. Use your own local commit identity. Never paste credentials into chat.

Stage and commit only reviewed files. Replace the example paths first.

```powershell
git add path/to/changed-source path/to/relevant-test
git diff --cached
git commit -m "Fix the observed box problem"
```

Record the problem, expected behavior, tests, evidence and remaining box checks for review.

### 3. Package, apply and verify a reviewed fix

Today's release is already prepared. These commands are for a **later reviewed fix**, with a new unused version such as 2026.10.26-3 if still free. Require a clean committed checkout and passing applicable checks. A Git clone lacks the large offline payload; reuse only the verified existing stick.

```powershell
$sfStick = Read-Host 'Confirmed SPRINTFORGE drive root'
$sfRevision = git rev-parse HEAD
$sfVersion = Read-Host 'New unused release version'
$sfPackage = Read-Host 'New package folder outside Git and USB'
git status --short
git show --no-patch --format=fuller $sfRevision
py -3.12 tools/team.py verify --stick $sfStick
py -3.12 tools/team.py package --revision $sfRevision --stick $sfStick --out $sfPackage --version $sfVersion
```

Read `update.json` in that package. Check its source revision, version, changed paths and compatibility. Show the exact package and drive to the operator. After that target is confirmed:

```powershell
py -3.12 tools/team.py apply --stick $sfStick --package $sfPackage --confirm-stick $sfStick
py -3.12 tools/team.py verify --stick $sfStick
```

Eject through the desktop, reinsert and run the same verify command again. Then repeat the box procedure with the new version and collect new evidence.

If apply is interrupted, do not install from that stick. Inspect its journal, review the target, restore through the helper, then verify:

```powershell
py -3.12 tools/team.py recover --stick $sfStick
py -3.12 tools/team.py recover --stick $sfStick --confirm-stick $sfStick
py -3.12 tools/team.py verify --stick $sfStick
```

Never format, relabel, force-write or programmatically eject the stick. Never delete reports, old releases or recovery journals. Never bypass a hash, dependency or model compatibility refusal. A changed native launcher or incompatible payload needs a proper full rebuild through `deploy/ubuntu/CONTRACT.md` and the USB skill. Do not improvise a new uploader.

Use invented student data only. Do not commit secrets, tokens, private keys, raw reports, screenshots with private material, exam answers or real student records. No `sudo` unless the server administrator agrees. Do not stop other teams' services or change the team password.
