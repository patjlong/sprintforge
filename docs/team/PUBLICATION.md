# Publication and package receipt

Updated 2026-10-26 for release -2. This receipt separates the runtime source pin from later documentation.

- Release source: October class integration
- Packaged source revision: `92a01ac44e5d9e55f9ab26fe40796aa06bc36fa6`
- Release on SPRINTFORGE: **2026.10.26-2**, per the operator handoff
- Package manifest build time: **2026-10-26T13:30:35.107115+00:00**
- Local package: staged release directory
- Package receipt: `update.json`
- Receipt SHA-256, checked during this refresh: `dd0792bdb241957f7efde1d18bb9c70037af3cbfd7565bfe1262e8bec409d326`
- App archive: `payload/app/sprintforge-2026.10.26-2.tar`
- App archive SHA-256 recorded in the receipt: `700dd00e27a258b339ee89eb2001bffe3e52400b9782e4874e06ae9e03e2e8f1`

The local package receipt and overlay manifest agree on the release and full source revision. This refresh read them and hashed the receipt; it did not rehash the app archive or independently verify the physical stick. The stick's new release is reported by the handoff. No box install, push or message publication occurred in this docs task.

The package receipt refers to the October class integration. Later documentation revisions did not change the packaged runtime.

## Recorded fix validation and field boundary

The local `rcfix-2026-10-26/SUMMARY.md` records the following checks for the fixes now packaged from the October class integration. That summary originally described uncommitted source; the new commit and package supersede that source/package status, without creating box evidence. Test totals overlap and must not be added together.

| Recorded check | Result |
|---|---|
| `py -3.12 -B tools/team.py test` | Exit 0: 404 Python passed, 2 skipped; 29 Node passed. |
| Windows controller suite | Exit 0: 317 passed, 11 skipped. |
| WSL Ubuntu setup suite | Exit 0: 400 passed, 5 skipped. |
| WSL native-window and station checks | All 28 passed, including POSIX pipes and cross-process locks. |
| GTK under WSL/Xvfb | All 3 passed with simulated startup workers; chooser/progress/error screenshots reviewed. |
| Frontend build | Exit 0, 62 modules compiled to the external report folder. |

The table records the original rcfix source/local checks. The fresh baseline for this documentation refresh is recorded below. GTK simulations do not prove the box's desktop integration. Earlier permission/dependency failures and skipped cases remain documented in the rcfix summary.

**Joseph Fenuku is today's sole box operator at 11:30; Pat is absent.** The last reported installed box version is **2026.10.19-1**. Joseph must check the actual app version, final setup result, doctor/self-test and an invented exam. See [BOX-UPDATE-2026-10-26.md](BOX-UPDATE-2026-10-26.md) and [STATUS.md](STATUS.md).

## Council disposition for release -2

The council rejected the earlier release -1 click-through handoff. Role isolation, draft recovery, visible startup, self-test isolation and setup/start exclusion are fixed with recorded local checks. The startup chooser and locked roles are also included. Rollback reconciliation remains documented-only; list-load errors, abandoned Live records and unsaved bank navigation remain open. See [BOX-REVIEW-2026-10-26.md](BOX-REVIEW-2026-10-26.md) and the complete playbook. No new council verdict or real-box acceptance is claimed.

## Documentation refresh scope

This historical refresh began from a clean October integration checkout. It updates only the requested documentation and appends three lines to the existing teamkit summary. Source, tests, package and stick are untouched; no commit is made. The HTML is regenerated from the Markdown guide. Documentation checks cover release references, remaining workarounds, prompt length, links, dash characters, HTML parity, changed paths and whitespace.

Current refresh checks passed: `py -3.12 -B tools/team.py test` exited 0 with 404 Python passed, 2 skipped and 29 Node passed on the October class integration. The log is `%TEMP%/sprintforge-doc-refresh-baseline-20261026.txt`. The assistant prompt is 385 words. Markdown/HTML content parity, local links, no em/en dashes, permitted changed paths and `git diff --check` passed. The regenerated HTML was print-rendered to 10 US Letter pages, checked for body/footer text bounds and visually reviewed. An old forced page break was removed after it left one instruction alone on a page. No physical-box validation was performed.

## Earlier documentation checks for release -1

The earlier docs task edited only the permitted documentation paths. Separate source and test edits appeared during the final check and were left untouched. The baseline below ran before those concurrent edits appeared; it does not validate them. That guide revision described the previous packaged release, not the concurrent uncommitted repair. The baseline command, `py -3.12 -B tools/team.py test`, exited 0: 399 Python cases passed, 2 skipped, and 23 browser cases passed. An earlier sandbox run failed on temporary-folder permissions and worker creation; it was not counted as passing. The successful log is in the operator's temporary folder as `sprintforge-teamkit-baseline-20261026.txt`.

That earlier 395-word prompt was below the limit. Its HTML matched that Markdown revision and was visually checked on 10 US Letter pages, with no text outside content bounds and body contrast at least 14.4:1. Those layout results describe the earlier guide, not this regenerated edition.

## Earlier receipt, preserved as a dated limit

The 20 October receipt in this checkout still had pending source, verification and publication fields. Those placeholders did not establish publication. The concrete package source pin above supersedes them for today's update. No new remote publication or message receipt is claimed here.
