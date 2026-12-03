# Ubuntu feedback and teammate integration

Prepared 20 October 2026. Target application version: `2026.10.20-3`.

## Use on the Ubuntu box

Open the SPRINTFORGE USB and double-click **Update SprintForge**. Read the plan,
choose Install and leave the setup windows open until the final result. This
uses the same installer as **Launch this**. It preserves existing runtime data
and previous releases, updates the code and adds two desktop shortcuts:

- **SprintForge Student** opens the student page in its own browser profile.
- **SprintForge Professor** signs into the shared professor workspace in a
  separate profile. Existing exams, avatars, Live and Sessions load there.

If Ubuntu asks, right-click each desktop shortcut and choose Allow Launching.
Terminal alternatives are `sprintforge open student` and
`sprintforge open professor`.

## Feedback addressed

Five local feedback items on application `2026.10.19-1` covered missing professor
access, desktop entrypoints, the voice sample step, saved sessions and Live.
The professor shortcut obtains the existing cookie without embedding credentials
in the shortcut or process arguments. Student access checks remain in place.
Live reports errors instead of silently showing an empty panel.

Avatar voice samples now have a visible ready/too-short status. The hidden
30-second cutoff is replaced by a five-second minimum. The Ubuntu creation
wizard offers the supported drawn-from-photo and pixel avatars. Custom photo
lip-sync builds and cloned voices remain separate, unavailable features; the
wizard explains its stand-in voice before collecting a sample.

## Teammate work adapted

Source contributions remain on their original branches and retain their history.
This integration adapts the runtime changes to the Ubuntu paths and access checks.
Private course configurations, extra exam banks and runtime data were excluded.

- Rory Krajewski: Lite consent, saved-answer playback, attainment review and
  follow-up controls, inherited through the feature branch.
- Joseph Fenuku: backgrounds, widescreen stage, class-list check-in, exam timer,
  resume, retakes and HTTP checks. From the background and check-in work.
- Cac Cao: per-answer timer and redo/review/submit. Timer included in Joseph's
  and the answer-redo work.
- Sam Rackley: Teams document `aioralexam_student-consent-screen_v3.md`, dated
  20 October. Adapted as a configurable prototype notice, typed-name and age
  acknowledgement, and separate session confirmation. The exact notice and its
  hash are stored in the session.
- Shared installer and test maintenance from the contributor USB handoff.

Recordings, class lists, attempts and uploaded backgrounds use the persistent
Ubuntu data folder, so application updates do not move those records. Existing
session files are preserved and readable. New student actions and uploads carry
the required box header; professor records still require professor sign-in.

## Limits and verification

The consent workflow is a prototype acknowledgement. JMU SSO, emailed copies,
staff countersignatures, persistent umbrella consent and an approved retention
policy are not implemented by this update. Source text does not prove legal or
university approval. No real student data is needed for validation.

Local checks cover the feature logic, Ubuntu compatibility, builder, safe update
workflow and a browser using the compiled frontend with the real edge and gateway
against synthetic data. No GPU generation or real microphone/voice-cloning test
is claimed. The actual Ubuntu install and its final health/self-test result must
be checked after carrying the USB back to the box.

The laptop's package receipt records the full source commit and hashes. A verified
USB proves file integrity; it does not establish a successful physical install.
