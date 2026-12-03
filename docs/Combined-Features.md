# Combined local feature version

Historical integration snapshot verified November 5, 2026.

The integration combined the Sprint 2 CPU profile, hands-free answers with transcript visibility, exam reporting, and the SQLite schema. The team integration already adapts backgrounds, student check-in, timing, answer redo, consent, saved recordings, and advisory attainment.

## Try the combined app

Run `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-SprintForge.ps1 -Lite` from this checkout. Use separate browser tabs for the roles:

- Professor: http://127.0.0.1:38111/?mode=live#/professor
- Student: http://127.0.0.1:38111/?mode=live#/student

The role is fixed when a page loads. Live mode uses the running local services; Demo uses sample fixtures.

- Setup > Question delivery > Additional settings: answer time limit, redos, transcript visibility, and hold-to-talk/hands-free answers.
- Setup > Exam background: background presets, None, and soft focus.
- Avatars & backgrounds: uploaded backgrounds and avatar management.
- Sessions > course > exam > student > session: Open exam report. The report describes answers and evidence; it never assigns a grade.
- Setup > Student check-in: class-list checks and session duration.

The SQLite schema initializes on gateway startup. Existing exam records continue using their existing JSON storage; this is not a data migration. Existing external Windows answer recordings were copied to this installation's new path-derived recording folder and verified. The original files were retained.

## Validation

- Frontend production build passed.
- `tools/team.py test`: 444 Python cases, 12 skipped (432 passed); 45 JavaScript tests passed.
- Extended `controller/tests` discovery: 329 cases, 14 skipped (315 passed). These overlap baseline tests and are not additional unique coverage.
- Live gateway health: TTS and ASR ready, Piper voice, faster-whisper, browser audio transport.
- Professor Setup opened in Live mode and showed backgrounds, transcript toggle, timing, redo, and hands-free controls.
- Full spoken exam, real microphone, actual audio playback, and real-use report review still require hands-on verification. Platform-specific skipped tests are not passes.

Local test output is ignored under `runtime/combined-baseline.log` and `runtime/combined-controller.log`.

## Receive future teammate updates

Stop the app and preserve local edits before changing versions. Test the updated checkout before restarting.

The class team shared this integration for review and hands-on testing.
