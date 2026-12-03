---
name: sprintforge-recovery
description: Diagnose missing access, failed SprintForge prerequisites, class server failures, USB integrity problems, or interrupted updates while preserving local work and evidence.
---

# Recover a teammate workflow

The 2026-10-26 box-day procedure this skill used to carry is history: `docs/archive/2026-fall/README.md`. For the class server today, start with `docs/handbook/admin-guide.md` (status, logs, restart limits, backups) and `docs/handbook/deployment.md` (verify and roll back a release); known problems and their workarounds are in `docs/handbook/known-issues.md`.

Rules that still hold: never format or force-write the stick. Never delete reports, old releases or recovery journals. Do not bypass hashes or compatibility refusals. No sudo unless the server administrator agrees. Use invented student data only. Do not commit secrets or raw evidence. Do not stop other teams' services. Keep tests, USB integrity, installation and acceptance separate.

## USB installer failure playbook (fresh install or offline recovery)

For a failure of the USB stick installer, the most detailed symptom map is still the dated guide [BOX-UPDATE-2026-10-26.md](../../../docs/team/BOX-UPDATE-2026-10-26.md) (history: its release numbers and dates are from 26 October). Read it from **Command fallback and setup path** through **Bring the evidence back**. It maps each symptom to meaning, exact commands and evidence: blocked launcher, closed setup, TLS, owner steps, foreign ports, GPU use, self-test, missing shortcuts, browser fallback, professor sign-in, empty exams/avatars, room move, offline use, microphone permission and both USB save routes.

Before retrying, identify the failed stage and read the saved error. Do not repeatedly run Start against an occupied port or busy GPU. The guide's reset-failed command applies only after the cause is fixed. Capture failure text before changing anything.

## Other recovery paths

Read `AGENTS.md` and `docs/team/STATUS.md`. Identify the failed stage before changing anything: access, setup, source tests, intake, feedback publication, package preparation, USB apply, or Ubuntu runtime.

- **No repository or shell access:** help the teammate authenticate locally or give copyable commands and inspect their results. Do not treat unavailable access as a successful setup.
- **Dirty repository:** preserve it and use a separate clone. Do not reset, clean, stash without agreement, or overwrite another branch.
- **Missing prerequisite:** use `py -3.12 tools/team.py doctor` and `setup`. Fix the named prerequisite without installing unrelated GPU/model components.
- **Uncertain issue publication:** use the feedback helper again with its receipt/stable-ID handling. Check the returned issue URL before creating another issue.
- **Hash mismatch or unknown USB image:** stop payload reuse. Preserve reports and identify the mismatched file or unsupported version. Do not rewrite the manifest to make it match.
- **Interrupted apply:** run `py -3.12 tools/team.py recover --stick PATH` to inspect the journal. After reviewing the target, `recover --stick PATH --confirm-stick PATH` performs restoration. Then run `verify --stick PATH`. Do not install from a stick with an unresolved update journal.
- **Failure on the class server:** read `sprintforge status`, `sprintforge doctor` and the logs named in `docs/handbook/admin-guide.md` over SSH; roll back with `sprintforge rollback` as `docs/handbook/deployment.md` describes. On a stick install, use **Save logs to USB** or the documented collector, then intake on Windows. Read the actual failed step and diagnostics before recommending a retry.

The 2026-10-19 TLS failure (a certificate common name over 64 characters) is history; the archived notes record how it was fixed. Every install or update still needs its own final result and a check on the real server. Do not equate successful local TLS tests with field recovery.

Do not format a drive, delete reports, stop unrelated services, expose a credential, or bypass a compatibility check as a recovery shortcut. Report the exact error, stage reached, evidence path, safe next action, and what remains unverified.
