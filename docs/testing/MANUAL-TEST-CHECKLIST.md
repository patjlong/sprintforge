# SprintForge manual test checklist

Run this before every demo and after any big merge. It covers what the automated tests cannot:
the real browser, microphone, voice, avatar, and the laptop itself.

**How to use it:** one person who did not write the change runs it. Mark each line Pass or Fail.
For every Fail, add a card to the board with: steps to reproduce, what you expected, what happened,
and a screenshot. Use invented student names and numbers only (FERPA).

Tester: ______  Date: ______  Laptop: ______  Commit (`git log -1 --oneline`): ______

## 0. Automated checks first
| # | Check | Pass/Fail |
|---|-------|-----------|
| 0.1 | `py -3.12 tools/team.py test` ends with every suite OK (2026-11-09: `run-tests.ps1` was not carried into the integrated tree) | |
| 0.2 | GitHub shows a green check on the latest commit (Actions tab) | |

## 1. Install and start (clean laptop)

Note, 2026-11-09: `INSTALL.cmd` and the Windows desktop buttons from the Oct 19 Lite branch were not carried into
the integrated tree; Windows contributors use `Team-Setup.cmd`. Rows 1.1 to 1.4 describe that Lite install and are
kept for the team to repoint. Row 1.3's course **Test** / exam **test exam** came from
`config/team-setup/interview-config.json` in Joseph's historical background and check-in work, which only the Lite
installer used. That preset is not in the integrated tree, so nothing seeds it now; Joseph can repoint row 1.3 to the
sample exam or restore the preset. For the class server, run the grader sequence in
[deploy/project/README.md](../../deploy/project/README.md) from a laptop on the lab Wi-Fi instead.

| # | Step | Expected | Pass/Fail |
|---|------|----------|-----------|
| 1.1 | Unzip to a short folder outside OneDrive, run INSTALL.cmd | Finishes with no red errors; two desktop buttons appear | |
| 1.2 | Double-click **Restart SprintForge** | Student page opens within about 30 seconds | |
| 1.3 | Open http://127.0.0.1:38111/#/professor | Professor page loads, Setup shows course **Test**, exam **test exam** | |
| 1.4 | Click **Stop SprintForge**, then Restart again | Stops cleanly, restarts, earlier sessions still listed | |

## 2. Offline (hard requirement: the exam path has no network)
| # | Step | Expected | Pass/Fail |
|---|------|----------|-----------|
| 2.1 | Turn off wifi and unplug ethernet, then Restart SprintForge | Starts normally | |
| 2.2 | Take a full exam (section 3) while offline | Questions, voice, transcript all work | |
| 2.3 | In PowerShell during the exam: `netstat -an \| findstr ESTABLISHED` | Only 127.0.0.1 connections | |

## 3. Student check-in and exam
| # | Step | Expected | Pass/Fail |
|---|------|----------|-----------|
| 3.1 | Check in as **Test Student**, JAC **123456789** | Accepted, consent screen shows | |
| 3.2 | Check in with a wrong JAC, then a wrong last name | Same generic message both times (does not say which field) | |
| 3.3 | Enter wrong details 5 times in a row | "Too many tries" lockout, even with correct details next | |
| 3.4 | Try to start without ticking both consent steps | Start is refused | |
| 3.5 | Start the exam | Avatar says the opening and the first question, voice plays | |
| 3.6 | Answer out loud for about 20 seconds | Transcript appears and roughly matches what you said | |
| 3.7 | Say "can you repeat that" | Question is repeated or rephrased | |
| 3.8 | Say "I don't know" | Moves on politely | |
| 3.9 | Talk about something unrelated | Brought back to the question once | |
| 3.10 | Finish all questions | Closing line, page shows the exam is done | |
| 3.11 | Check in again as the same student | "Already taken" (1 attempt allowed) | |
| 3.12 | Background is **Exam room** and the stage is wide 16:9 | Looks right, no stretched images | |

## 4. Break it on purpose
| # | Step | Expected | Pass/Fail |
|---|------|----------|-----------|
| 4.1 | Block the microphone in the browser, then start | Clear message telling the student to allow the mic | |
| 4.2 | Stay silent for 2 minutes after a question | Nothing crashes; turn is handed back ("didn't catch that") | |
| 4.3 | Give a very long answer (5+ minutes) | Saved and transcribed, no error | |
| 4.4 | Refresh the page mid-exam, check in again | Resumes the same session with "Welcome back" (not a new attempt) | |
| 4.5 | Close the browser mid-exam, wait, reopen and check in | Resumes; time keeps counting from the first start | |
| 4.6 | Click **Stop SprintForge** mid-exam, Restart, check in | Resumes the session; earlier answers are kept | |
| 4.7 | Stop Ollama (`taskkill /im ollama.exe /f`), keep answering | Exam continues with fallback lines; no 500 error on screen | |
| 4.8 | Double-click every button quickly (Start, Submit, End) | No duplicate sessions or duplicate answers | |
| 4.9 | Open the student page in two tabs and check in on both | Only one session is created | |
| 4.10 | Set time allowed to 1 minute in Setup and wait it out | Time-up line, answer is kept, attempt counts | |
| 4.11 | Two laptops/browsers take the exam at the same time as different students | Two separate sessions, no mixed transcripts | |

## 5. Professor page
| # | Step | Expected | Pass/Fail |
|---|------|----------|-----------|
| 5.1 | Open Sessions | Every exam from today is listed with the student's name | |
| 5.2 | Open a session | Every question, answer transcript and recording plays back | |
| 5.3 | Export a session | Markdown file downloads and is readable | |
| 5.4 | Allow a retake for a student | That student can check in once more | |
| 5.5 | Upload `config/sample-class-list.csv` as the class list | Imports; bad rows are listed with a reason | |
| 5.6 | Upload a background photo from a phone (HEIC or JPG) | Appears upright and can be chosen | |
| 5.7 | Add, edit and hide a question in Question banks, then start an exam | Changes show up; hidden questions are never asked | |
| 5.8 | Turn check-in **off** in Setup | Anyone can practise without a class list | |
| 5.9 | Confirm nothing on the page **grades** the student | The professor grades; the system only records and transcribes | |

## 6. Data rules
| # | Check | Expected | Pass/Fail |
|---|-------|----------|-----------|
| 6.1 | `git status` after a test exam | No files under `runtime/` or `sessions/` show up | |
| 6.2 | Search the repo for real student names or 9-digit JACs other than the sample | None found | |
| 6.3 | Delete a test session from the professor page | Its recording and transcript are gone from `runtime/` | |

## Results
Passed ___ / ___  Failed: ______  Cards created: ______
