# Box review findings: 26 October 2026

## Current disposition for release 2026.10.26-2

SPRINTFORGE now carries **2026.10.26-2**, built from the October class integration. **Joseph Fenuku is today's sole box operator at 11:30; Pat is absent.** Follow the complete [box guide and failure playbook](BOX-UPDATE-2026-10-26.md).

The local `rcfix-2026-10-26/SUMMARY.md` records fixes for items 1, 2, 3, 5, 6, 7 and 8, with local regression checks. Its original uncommitted/no-package status predates the new commit and package; the current receipt pins the release above. Item 4, rollback reconciliation, remains documented-only. These fixes and documentation do not establish physical-box acceptance or a new council verdict.

| Finding | Status in release -2 | Today's action and remaining check |
|---|---|---|
| L2 / item 1: role shortcuts could replace an active Student exam. | **Fixed.** Separate role brokers, locks, profiles and windows. Reopening a role focuses it without navigation. | Open Student and Professor separately. Alt+Tab only between recordings; leaving Student during capture cancels that capture. Verify focus and exam retention on the actual box. |
| Items 7 and 8: role navigation and startup choice. | **Fixed/added.** No in-app role switch. Main SprintForge icon and `sprintforge app` open the chooser before startup; direct role shortcuts skip it. Setup completion opens the chooser. | Pick Student or Professor. Open both as separate windows. Verify the chooser, direct shortcuts and each window's locked role. |
| F1 / item 2: failed Submit or reconnect stranded a reviewed draft. | **Fixed.** Retain the draft until acknowledgement, restore review after reconnect, and reconcile a repeated submission without a duplicate answer. | Keep the same window open; retry Submit or use Redo after review returns. Drafts remain memory-backed, without persistence across reload, closure or gateway restart. Capture any regression. |
| L1 / item 3: shortcuts hid startup waits and errors. | **Fixed.** GTK startup progress streams output and leaves errors visible; a visible terminal is the fallback. | Use Allow Launching if Ubuntu requests it. Keep setup and fallback terminals open. Verify actual browser/desktop behavior; the last probe found Firefox Snap and no Chromium. |
| O1 / item 5: self-test depended on saved exam settings. | **Fixed.** Isolated sample oral exam, three visible questions, Professor Duke, check-in Off and private local route. Saved setup/banks are unchanged; active exams block self-test. | For code 6, read the failure, confirm version, save evidence and resolve its cause before resume. Do not change professor settings to make the isolated fixture pass. Test roster behavior separately. |
| U1 / item 4: rollback leaves newer setup state and shortcuts; later setup can KEEP the old app selection. | **Documented-only.** Reconciliation code is unchanged. | Follow the guide's exact long-command rollback/return procedure. Record the return folder and verify app/current, the actual app status line and live gateway/backend working directories. Rollback does not restore env, units, installer, shortcuts or data. |
| S1 / item 6: setup and Start used different locks. | **Fixed.** Startup takes setup's lock; only verified setup descendants may run its checks. | Keep one operator and no concurrent launches until the final result. Other accounts' ports/GPU still require coordination. The old rollback release does not gain this fix. |
| F2: Sessions and Avatars can look empty after an API failure. | **Open.** | Reopen Professor and reload the tab before creating replacements. A blank list does not prove deletion. |
| F3: Live can select an abandoned older exam. | **Open.** | Find completed tests in Sessions by invented identity and time. |
| F4: unsaved bank edits disappear on navigation. | **Open.** | Save before changing exam or tab. A Save/Discard/Cancel guard remains future work. |
| Network changes and late DHCP can require restart or leave local-only mode. | **Field checks remain.** | Finish the exam first. Use `sprintforge airgap off` or Start after network returns. After a room move, Stop/Start and use fresh links and CA instructions. Network policy belongs to the server administrator or IT. |

## Historical council verdict for release 2026.10.26-1

The council reviewed **2026.10.26-1**, source **cdaf0f32689e04169bc76c22ad1ce9f14588ceb6**, and returned **NO-GO for the promised teammate-only click-through handoff**. It reported 38 matching overlay hashes and 202 archived files matching source, with no physical-stick write or box test. Normal installation was not shown to fail unconditionally. Its confirmed launch, draft recovery and rollback defects drove the fixes and remaining procedure above; do not apply that old defect list as the current status of release -2.

The council found the direct 2026.10.19-1 to 2026.10.26-1 upgrade compatible, without a 10/20 intermediary. The new -2 package uses the supported existing-stick overlay path. Standard saved data is preserved by design; that does not prove recovery of historically missing records. See [PUBLICATION.md](PUBLICATION.md) for the current receipt and recorded checks.

Voice cloning remains a placeholder. Use Professor Duke or supported drawn/pixel options. Test consent, roster match/mismatch, attempts, both timers, Redo, reconnect/Submit retry, saved-answer playback, advisory attainment, backgrounds, avatars, Live and Sessions with invented data. Actual Firefox Snap/Chromium/WebKit focus, microphone permissions and audible media remain box checks.

Do not change rooms or air-gap mode during an exam. Fast user switching can leave this team's services running. Explicitly stop when finished. Never kill another team's process. Exporting evidence does not free local disk space.

Source locations for future inspection:

- `controller/app_window.py`, `controller/app_launcher.py` and `deploy/ubuntu/sfsetup/desktop.py`: separate role windows, chooser and visible startup.
- `SprintForgeShell.vue` and `StudentView.vue` under `upstream/web/src/sprintforge/`, plus `controller/interview.py`: locked roles and draft recovery.
- `controller/selftest.py`, `controller/interview.py`, `controller/gateway.py` and `controller/edge.py`: isolated self-test and private route.
- `controller/sfctl.py` and `deploy/ubuntu/sfsetup/flow.py`: remaining rollback/KEEP reconciliation.
- `controller/station_runtime.py` and setup flow: coordinated setup/start locking.
- `SessionsTab.vue`, `AvatarsTab.vue`, `LiveTab.vue` and `BanksTab.vue`: remaining display/save issues.

For a later fix, use a feature branch, focused checks and `tools/team.py test`, then a review. Package a reviewed commit with a new unused version. Never change the existing package or manifest by hand.
