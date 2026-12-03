# Accessibility: what the student page does today

Written 2026-11-11 for release 2026.11.10-5. Line numbers are for that release. Every row was read in the code;
none of it was tested with a screen reader, a switch device or a real student, and colour contrast was not
measured. Treat this as a list of what exists, not a compliance claim.

## Features, with where they are

| Need | What the page does | File and line |
|---|---|---|
| Cannot hold a button while speaking | The professor can choose hands-free answers: the microphone opens on the student's turn and the answer is sent after a 2 second pause or "I'm done" | `upstream/web/src/sprintforge/SetupTab.vue` line 138; `controller/interview.py` line 111 |
| Cannot or does not want to speak | Every answer can be typed: "Type instead" (hands-free) and "Type your answer instead" (hold to answer) | `upstream/web/src/sprintforge/StudentView.vue` lines 254 and 368 |
| Uses the keyboard, not a mouse | Hold the space bar anywhere on the exam page, or hold Space or Enter on the focused answer button. Space is left alone on buttons, links, text boxes and the audio player | `upstream/web/src/sprintforge/StudentView.vue` line 337; the rule is spaceKeyAction in `upstream/web/src/sprintforge/studentGuards.js` |
| Uses a screen reader | The status line is announced when it changes (line 273 hands-free, line 303 hold to answer); the examiner's words are in a polite live region (line 232); the answer time is announced at 30 and 10 seconds only (line 507); clocks are marked as timers (lines 248, 251, 287) | `upstream/web/src/sprintforge/StudentView.vue` |
| Keyboard focus is not lost | Focus moves to the step heading on the confirm step (line 118), to a hidden heading "Exam in progress with NAME" when the exam starts (line 155), and to "Keep going" when End exam asks (lines 258 and 379). Escape closes that question (line 1162) | `upstream/web/src/sprintforge/StudentView.vue` |
| Cannot hear the examiner | Everything the examiner says is also shown as text under the picture | `upstream/web/src/sprintforge/StudentView.vue` line 232 |
| Needs larger or clearer text | The question text grows with the window, from 20 to 30 pixels (line 1501). In index cards mode the student can turn on "High contrast cards" and "Larger card text" (lines 66 and 67, and again during the exam at 361 and 362). A dark theme is one button in the header | `upstream/web/src/sprintforge/StudentView.vue`; `upstream/web/src/sprintforge/SprintForgeShell.vue` line 50 |
| Sensitive to motion | With the system's reduce-motion setting on, the examiner's sway, the microphone pulse and the waiting dots stop | `upstream/web/src/sprintforge/StudentView.vue` lines 1360, 1464 and 1554; `upstream/web/src/sprintforge/theme.css` line 260 |
| Needs to see where the keyboard is | A visible focus outline on every control | `upstream/web/src/sprintforge/theme.css` line 259 |
| Needs to know what to do next | Under Continue, "Before you can continue:" lists what is still missing (line 139); waiting shows a sentence that changes with the wait (waitingText in `upstream/web/src/sprintforge/studentGuards.js`) | `upstream/web/src/sprintforge/StudentView.vue` |
| Cannot take an oral exam on a screen at all | "Use alternative format" on the consent step and the confirm step: no exam is started and the student is told to ask the professor | `upstream/web/src/sprintforge/StudentView.vue` lines 115 and 127 |

## Known gaps

- Not tested with NVDA, JAWS, VoiceOver or any other assistive technology.
- Colour contrast of the purple and gold theme was not measured against WCAG.
- A hands-free answer still needs a working microphone; the fallback is typing.
- The Trello card "ADA Compliance" asks for blind, deaf and mute students to be able to take the test. The rows
  above are steps toward it. Nothing here shows that it is met.
- The professor pages were not reviewed for this note.

## SMAD feedback

The Trello card "Updated UI, to reflect the feedback given to SMAD students" asks for the SMAD students' feedback
to be put into the system. The feedback itself is in Teams and was not read for this note. Pat: fill this in.

| SMAD feedback item | Change made (file or screen) | Status |
|---|---|---|
| | | |
| | | |
| | | |
