# Sprint 3 Review demo script (Thursday 2026-11-12)

Written 2026-11-11 for release 2026.11.10-5. Ten minutes, one story, told from a laptop on the lab Wi-Fi through
the browser. The presenters present; teammates in their seats answer the questions.

Use invented names only. Never type a real student's name or card number, not even your own.

## Run of show

| Time | Who | What is on screen | What to say |
|---|---|---|---|
| 0:00 to 0:30 | Presenter 1 | The Sprint 3 goal card on Trello | The goal in one sentence, then the verdict: met, partly met or not met. The honest wording is in `docs/sprint3-goal-evidence.md`, "One sentence for the review". |
| 0:30 to 1:15 | Presenter 1 | The chooser at `https://192.0.2.254:8600/` | "This is the class server, with no internet. One address for everyone." Pick **Professor**. |
| 1:15 to 2:00 | Presenter 1 | Professor sign-in, then Professor View | Sign in. Point at "Signed in as" and say each professor sees only their own courses and exams. |
| 2:00 to 3:00 | Presenter 1 | Setup tab | Pick the course and the exam. Point at the question count beside the exam name. Show the answer style set to "Hands-free, like a video call" and Student check-in set to "Against the class list". Press Save setup. |
| 3:00 to 5:30 | Presenter 2 | A second browser window: the chooser, then **Student** | Fill in an invented student from the sample class list, open the recording information, tick the boxes, sign, Continue, confirm, Start. Answer two questions out loud, hands-free. Let the room hear one follow-up. Then End exam, and show that it asks first. |
| during the exam | Presenter 1 | Professor View on the first window | Point at the banner "NAME started EXAM." and press Open Live. Leave Live on screen while Presenter 2 answers. |
| 5:30 to 6:30 | Presenter 1 | Sessions tab, then the exam report | Open the finished exam: transcript, play one recording, open the report. Say: "These are counts and the transcript. There is no grade anywhere. The professor grades, outside SprintForge." |
| 6:30 to 8:00 | Presenter 2 | The Trello board | Sprint 3 cards: what moved to Done, what did not, who owned what. Then the Sprint 4 track. |
| 8:00 to 10:00 | Seated teammates | The app stays on screen | Questions. The presenters do not answer; a teammate in the room does. Agree beforehand who takes database, server, avatar and consent questions. |

## Before you walk in (preconditions)

Do these on the server release Pat keeps on the morning of 11 November, and again on the 12th before class.

1. **The server is started and someone stays logged in.** `deploy/project/README.md`: the services stop when the
   team account's last login ends.
2. **Which account signs in.** Use the professor test account described in `docs/professor-accounts.md`. Type it,
   do not paste it into a slide or a chat. After any restart of the server, sign in again: a restart signs
   every professor out.
3. **The exam has real questions.** In Setup the exam must not say "(no questions yet)". A new exam starts with one
   placeholder question that is never asked, so an exam with only that one will not start.
4. **Class list check-in.** If the check-in is set to the class list, the course needs a class list first. For the
   demo, upload the invented sample roster `config/sample-class-list.csv` in Setup with "Upload class list (CSV)",
   and have Presenter 2 type one of its rows exactly (first name, last name and the nine-digit number). A name that is not on the list is refused
   with a message at the bottom of the card.
5. **Consent boxes.** The student must open the recording information before the consent box unlocks, then tick it,
   type a full name, tick "I am 18 or older", press Continue, tick the confirmation and press Start. The list under
   Continue says what is still missing.
6. **Microphone.** Hands-free needs the browser's microphone permission on Presenter 2's laptop. Allow it once
   before class on the same browser. Headphones or a headset keep the examiner's voice out of the microphone
   (`deploy/project/README.md`, "Run an exam"). If the microphone fails, press **Type instead**.
7. **Screen size.** On a 1366 by 768 window the first question (the welcome plus question 1, about 355 characters)
   pushes the answer controls below the bottom edge; this was measured on a laptop on 11 November. Use the
   browser's full screen and, if the projector allows it, 1920 by 1080.
8. **Two windows, two roles.** Professor in one window, Student in another. Do not refresh the student window in the
   middle of the exam: the browser will ask before leaving, and the exam clock keeps running.
9. **One rehearsal from a clean start**, with a stopwatch, the day before: start the server, run the whole table
   above, stop. If any step takes longer than its slot, cut the step, not the Trello board.
10. **No exam left open from a rehearsal.** A student window that was closed in the middle of an exam leaves that
    exam open on the server. Before the demo, open the Sessions tab and press **End exam** on every session that
    says "in progress" or "left open". The Live tab shows the exam running now, else the newest session.

## Demo exams (for the recordings)

Release with the demo exams: the course **Demo exams (easy questions)** has nine ready-made exams whose questions
anybody can answer in a second ("What color is a frog?", "What is 2 times 3?"). Use them for the videos, so nobody
has to think about systems analysis on camera. The full table is in `deploy/project/README.md`, "Demo exams".

How to switch to one, every time:

1. Professor window: **Setup**, Course **Demo exams (easy questions)**, then the exam.
2. Press **Use these settings** in the box under the exam. The form fills in.
3. Press **Save setup**.
4. Student window: reload the student page, then start.

The settings are not stored per exam. The server keeps one saved setup, and Use these settings only copies the
exam's settings into the form. If you pick an exam and skip step 2, the exam runs with whatever was saved last.

| For a take that shows | Pick this exam | What happens |
|---|---|---|
| The regular exam | Regular oral exam: hold to answer, a follow-up only when an answer is vague | 5 questions in order. Hold the button or the space bar while you answer. |
| The interview | Interview: hands-free, follow-ups from the question bank | 4 questions, just talk. The first question ("What color is the sky on a clear day?") has a written follow-up. |
| Index cards (flashcards) | Index cards: full table of 25 cards, answer 3, one follow-up on each | 25 cards face down. Flip any 3. Each has a short written follow-up. |
| A follow-up after every answer | Oral exam: hands-free, one follow-up per question, random order | 4 questions, a follow-up on each. "What color is a banana?" always comes first. |
| No follow-ups at all | Oral exam: hold to answer, no follow-ups, no redos | 5 questions straight through, with the Guest examiner. |
| The answer clock | Timed oral exam: 30 seconds per answer, 5 minute session | Let one answer run out to show the clock. Pixel Duke Dog. |
| Redo and "what was heard" | Oral exam: 3 redos allowed, transcript shown to the student | Record an answer, read what was heard, press Redo, answer again. Duke Dog. |
| The whole product in half a minute | 30 second exam: 2 questions, no follow-ups (a quick take on camera) | "What color is grass?", "What is 2 times 2?", goodbye. |
| Student check-in | Oral exam: class list check-in, 2 attempts per student | Type a row of the sample class list, for example Jordan, Lee, 555000111. A name that is not on the list is refused. A third try by the same student is refused too. |

Before you record:

- **Sign-in.** The demo course belongs to the professor test account (and the team's operator sign-in sees it).
  Another professor account does not list it.
- **Rehearse each exam once on the server.** The exams were run from start to goodbye in the automated tests, with
  no language model and no voice. Nobody has run them on the class server yet. With the model on, a one-word answer
  may or may not get a follow-up in the two exams that ask one "only when an answer is vague".
- **Examiner.** Three exams choose another examiner than Professor Duke (see the table). If one of them does not
  look right on the server, choose Professor Duke under "Choose an examiner" after step 2, then Save setup.
- **First run of an exam can start slower.** The demo questions are new, so no examiner clip was made for them
  ahead of time (`deploy/ubuntu/CONTRACT.md`, section 7): the examiner speaks them with live lip sync, as it does a
  follow-up. Saving the setup and opening the student page prepares the voice for the exam's lines.
- **Class list exam.** Each invented student gets 2 attempts. For another take with the same name, press
  **Allow one more attempt** on that student's session in Sessions, or use another row of the sample class list.
- **Typing instead of talking** is not a setting. **Type instead** is on the student page in every exam.

## If something goes wrong on stage

| What you see | What to do |
|---|---|
| "This exam could not be loaded." with Try again | Check the laptop is on the lab Wi-Fi with the VPN off, then press Try again. |
| "Your sign-in ended. Sign in again." | The server was restarted. Sign in again with the same account: the page you were on comes back with what you had typed. |
| The examiner is silent for more than a few seconds | In a hands-free exam the screen shows three moving dots beside "Microphone off" and the label "Thinking" on the examiner's picture. Say that the examiner is preparing its next step, and wait. Do not answer again. (The longer waiting sentence is on screen only in a hold-to-answer exam; hands-free reads it to screen readers.) |
| "The connection to the examiner was lost." | Press **Reconnect and repeat the question**. Answers so far are saved. |
| The exam ended by accident | Start over with a different invented student from the sample roster. |

## What not to claim

- Do not say PostgreSQL or Docker. The database is SQLite and the services run directly on the server
  (`docs/sprint3-goal-evidence.md`).
- Do not say the system grades, scores or evaluates. It suggests and counts (`docs/grading-and-analytics.md`).
- Do not say exam answers are stored in the database unless the release on the server has been checked for it.
