# Grading and analytics: the two definitions and every on-screen label

Written 2026-11-11 for release 2026.11.10-5. Line numbers are for that release.

## The two definitions

These are the team's definitions, in the words of the Trello card "Grading/ analytics defined in writing" (read on
2026-11-10). The faculty client and the course server administrator asked every team for them on 24 September.

- **Grading** is the letter or number that goes into Canvas. Only the professor sets it.
- **Analytics** is what the system suggests, such as a level of attainment and a confidence. It is never a grade.

What the system measures (word counts, speaking speed, pauses) is treated as analytics too: it is a count, never a
grade. The card's third rule is "Every screen label follows the two definitions." The table below is that check.

## What follows from the definitions

- No screen shows a grade or asks for one, and nothing in the application writes one. The database schema does
  have a place for a professor's grade, from the team's ERD: the Grade column of Evaluation_T
  (`db/migrations/001_init.sql` line 205, with the comment "The grade is entered by the instructor"). No code reads
  or writes that table in release 2026.11.10-5.
- The examiner never tells a student whether an answer was good. While it prepares its next line the student reads
  "Thanks. One moment.", not "Got it."
- Anything the system suggests to the professor is labelled as a suggestion, sits behind a closed disclosure, and
  says who grades.
- The number shown beside "how the examiner chose the next step" is how sure the model was about the kind of reply
  (an answer, a request to repeat, a skip). It is about routing the conversation, never about the quality of the
  answer.

## Every label a person reads, and where it is

| Screen | The label | Which definition | File and line |
|---|---|---|---|
| Student intro | "Your professor can review your transcripts and play your answer recordings. Your professor makes the final grading decision." | Grading | `upstream/web/src/sprintforge/StudentView.vue` line 61 |
| Every page, footer | "Nothing is graded automatically; the professor grades." | Grading | `upstream/web/src/sprintforge/SprintForgeShell.vue` line 64 |
| Professor, transcript | "Optional: suggested coverage of your expected points" (a closed disclosure under each answer) | Analytics | `upstream/web/src/sprintforge/TranscriptView.vue` line 19 |
| Professor, coverage panel heading | "Suggested coverage of your expected points (not a grade)" | Analytics | `upstream/web/src/sprintforge/AttainmentReview.vue` line 3 |
| Professor, coverage panel, first line | "This is a suggestion only. Review the transcript and recording. You do all grading, outside SprintForge." | Grading | `upstream/web/src/sprintforge/AttainmentReview.vue` line 4 |
| Professor, coverage panel, second line | "How sure the examiner was when it chose each follow-up is shown in the transcript when you turn on the routing view. That number is not a confidence in this suggestion." | Analytics | `upstream/web/src/sprintforge/AttainmentReview.vue` line 5 |
| Professor, coverage levels | "Expected points found in the transcript", "Some expected points found in the transcript", "No expected point found in the transcript", "Needs your review" | Analytics | `upstream/web/src/sprintforge/AttainmentReview.vue` line 33 |
| Professor, coverage of each point | "Found in the transcript", "Not found in the transcript", "Conflicts with the point", "Unclear" | Analytics | `upstream/web/src/sprintforge/AttainmentReview.vue` line 34 |
| Professor, transcript toggle | "Show how the examiner chose the next step (routing only, never a judgment of the answer)" | Analytics | `upstream/web/src/sprintforge/TranscriptView.vue` line 11 |
| Professor, routing line under a turn | "Next step: treated the reply as an answer attempt ..." and the other six phrasings | Analytics | `upstream/web/src/sprintforge/TranscriptView.vue` line 51 (the LABELS table) |
| Exam report, chips on an answer | "Filler sounds: ..." and "Phrases such as maybe or I think: ..." | Analytics (counts only) | `controller/session_report.py` lines 509 and 511 |
| Exam report, facts list | "Filler sounds, counted", "Phrases such as maybe or I think, counted", "Speaking speed" (shown only for an answer of 5 seconds or more) | Analytics (counts only) | `controller/session_report.py` lines 233, 642, 644 and 645 |

## What keeps it that way

- `controller/test_no_grade_words.py` reads the visible part of every page under
  `upstream/web/src/sprintforge/` and fails when a line says "grade" or "score" without also saying who grades or
  that it is not a grade. Two existing lines are allowed by name, each with its reason (a score of course material
  for question drafting, and the Canvas "gradebook" export a class list can be made from).
- `controller/session_report.py` has assert_no_grade (line 405), which refuses to hand out a report that carries
  a grade-like field (the list is GRADE_KEYS, line 62). `controller/test_session_report.py` runs it.
- `upstream/web/src/sprintforge/profRules.test.js` checks the coverage and routing wording above.

## The saved transcript uses the same words

The Markdown transcript that is saved beside each exam prints a generated suggestion with the same words as the
screen, for example "Suggested coverage of the expected points (not a grade): No expected point found in the
transcript." The words are COVERAGE and POINT_WORDS in `controller/attainment.py`, and `controller/test_attainment.py`
fails when the screen and the transcript differ. They say what was found in the transcript: a point can be "not
found" because the speech was transcribed badly, so the wording is not a statement about the answer.
