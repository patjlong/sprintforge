# Source migration and privacy review

Updated 2026-10-20.

This handoff brings the current editable application, frontend, Ubuntu installer, and relevant tests into the canonical prototype repository. It preserves existing Git history and teammate branches. It does not merge every feature from those branches.

## Included

- Application and frontend source needed to develop and build the shared prototype.
- Installer, diagnostics, manifest/build tooling, and the existing-stick update workflow.
- Synthetic sample interview and oral-exam banks and the previously shared course configuration.
- Provider-neutral contributor instructions and five repository-local skills.
- Applicable upstream licenses and notices.

## Excluded from the shared handoff

- Additional locally created course/exam banks that were not established as synthetic shareable fixtures.
- Private configuration, credentials, keys, local environment files, unrelated notes, and local session history.
- Raw USB feedback, screenshots, student/exam records, and intake archives.
- The large model weights, wheels, and runtime payload already carried on the installer stick.

The private-source review found additional exam banks in the proposed import. They were removed from the isolated handoff before publication, and the previously shared course configuration was restored. The original local source and older staged snapshot were preserved.

This source review is separate from feedback export review. A clean source scan does not make a screenshot or arbitrary runtime log safe to publish.

A second review found the same class of extra course-derived content in the legacy demo's JSON fixtures. The old manifest's no-captured-sessions marker was too narrow to prove fixture privacy. The correction regenerates JSON from the two approved invented sample banks, uses current source avatar assets, and reuses voice clips only when their current text and voice settings match. Independent output validation on 2026-10-20 passed for both a build from the legacy baseline and a subsequent build from that new output: 53 files per generation, exactly the two approved banks, empty sessions, no extra material/draft/session/export files, and all `/demo/` asset references present. The finding is resolved. The original baseline remains preserved, and its old JSON is not copied into the updated demo.

## Verification boundary

The update workflow can be tested against a local copy of the USB image. That verifies the file operation and recovery behavior of that copy. Physical-stick write/readback and the actual Ubuntu installation still require their own receipts.

Exact published source and current test results are recorded in [PUBLICATION.md](PUBLICATION.md). Field status is recorded in [STATUS.md](STATUS.md).
