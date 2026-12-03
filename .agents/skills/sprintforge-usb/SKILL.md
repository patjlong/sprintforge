---
name: sprintforge-usb
description: Fresh install or offline recovery with a USB stick. Prepare, apply, and verify a compatible SprintForge code update on an existing USB payload while preserving reports and previous releases. Not the normal way a release reaches the class server.
---

# USB stick: fresh install and offline recovery

Use this skill only for a fresh install of the server from a stick or an offline recovery. A normal release reaches the Room 2011 server over SSH: follow `docs/handbook/deployment.md` (its "fresh server / disaster recovery" section says when the stick is needed). The 2026-10-26 box-day procedure this skill used to carry is history: `docs/archive/2026-fall/README.md`, with the dated operator guide in `docs/team/BOX-UPDATE-2026-10-26.md`.

The paths in this skill are relative to the repository root.

Rules that still hold: never format or force-write the stick. Never delete reports, old releases or recovery journals. Do not bypass hashes or compatibility refusals. No sudo unless the server administrator agrees. Use invented student data only. Do not commit secrets or raw evidence. Do not stop other teams' services. Keep tests, USB integrity, installation and acceptance separate.

## Prepare a compatible stick update

Read `docs/team/WORKFLOW.md` (its commands only: its opening box-day paragraph and its PR section, the `gh pr create --base` line and the base-branch paragraph, are history; the PR base is `CONTRIBUTING.md` section 1), `docs/team/STATUS.md`, and the relevant `deploy/ubuntu/CONTRACT.md` sections. Use the deterministic helper from the repository root.

1. Confirm the teammate's actual SPRINTFORGE drive and inspect its manifest. Run `py -3.12 tools/team.py verify --stick PATH`; any hash mismatch blocks reuse.
2. Require a clean committed reviewed source revision, installed frontend dependencies, a new release version, and a new local package folder outside Git and the stick.
3. Run `package --revision FULL_COMMIT --stick PATH --out NEW_EXTERNAL_FOLDER --version YYYY.MM.DD-N`. This prepares an overlay locally and builds the frontend from source. Read its receipt before proceeding.
4. Dependency or model configuration changes may be incompatible with the existing wheels and weights. A refusal requires the full payload build path. Never change fingerprints or manifests to bypass the check.
5. Show the exact target and package. Within existing authorization, run `apply --stick PATH --package FOLDER --confirm-stick PATH`. Preserve reports, previous app releases, and recovery evidence. Never format the drive.
6. Run `verify --stick PATH`. Have the teammate eject and reinsert through the desktop, then verify again. Do not programmatically eject the drive.
7. On the Ubuntu box, the operator opens the stick and double-clicks **Launch this**, reads the plan, and checks the actual final health/self-test outcome. Bring new reports back through intake.

If apply is interrupted, use the recovery skill before attempting installation. Do not delete journals, old payloads, or reports to make a check pass.

Return source commit, package version, validation outcomes, and whether the real box was actually tested. A verified stick is evidence of file integrity, not proof of deployment success.
