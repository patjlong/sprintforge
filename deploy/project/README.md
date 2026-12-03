# SprintForge (CIS 484 team SprintForge)

The room IP shown here is a documentation example. Use the address supplied by your lab administrator.

SprintForge is an AI oral-exam prototype. A professor sets up an exam in the browser. A student opens the exam page on a laptop, and an on-screen examiner (a talking avatar) asks the questions out loud. The student answers by voice, and the examiner may ask one follow-up. Speech recognition, the language model, the voice and the avatar all run on this server. Nothing goes to the internet. Every answer is saved as a transcript for the professor, who does all of the grading.

It is a web application served over HTTPS on our team range, 8600-8699.

## Run it

Log in to the team account (for example `ssh sprintforge@192.0.2.254`), then:

```sh
cd ~/project
./start.sh
```

`./start.sh` brings up every SprintForge service and waits until they answer. The first start can take a few minutes while the models load. When it finishes it prints:

- the **student address**: `https://192.0.2.254:8600/?mode=live#/student`
- how to sign in as the **professor**. A professor picks **Professor** on the chooser page (`https://192.0.2.254:8600/?mode=live`) and signs in with a professor username and password (see `docs/professor-accounts.md` in the repository). The team adds accounts with `~/.local/bin/sprintforge prof-add USERNAME --name "Display name"`. The test account **Duke** is **on** by default (the project owner's decision of 2026-11-11). Its password is public (it is in `docs/professor-accounts.md`) and the lab network is shared with other teams, so use Duke with invented data only. While it is on, `./start.sh` and `sprintforge status` print `Test professor account Duke is ON. Turn it off before real student data: sprintforge prof-disable Duke`. **Before any real student data, run `~/.local/bin/sprintforge prof-disable Duke`.** `~/.local/bin/sprintforge prof-enable Duke` turns it on again; while it is off, `./start.sh` prints `Test account Duke is off. For a demo run: sprintforge prof-enable Duke`. A server database where release 2026.11.10-6 switched Duke off keeps it off until someone runs prof-enable. `~/.local/bin/sprintforge prof-list` shows whether it is enabled or disabled. The laptop should trust the room certificate (`sfopen room trust`) before anyone types a password on it.
- **Create account.** A professor can also make their own account: on the start page click the small **Professor sign in** link at the bottom, then **New here? Create account** under the sign-in form (username, password, password again). The new account is signed in at once and starts empty; it sees no other account's courses, exams, class lists or sessions. To turn this off, add the line `SF_WEB_SIGNUP=0` to `~/sprintforge/env` and run `./stop.sh`, then `./start.sh`; the link disappears. One network address can make 5 accounts an hour and the server holds 50 in all. `~/.local/bin/sprintforge prof-list` marks these accounts `created on the web page`, and `~/.local/bin/sprintforge prof-disable USERNAME` ends one.
- the team's own (operator) sign-in. No professor password or link is printed. Instead, run `~/.local/bin/sprintforge prof-ticket` in this SSH login. It prints a one-time ticket that works once, for 60 seconds. On the laptop, open `https://192.0.2.254:8600/prof/ticket`, paste the ticket and press **Sign in**. From Pat's laptop, the **SprintForge Professor (Room 2011)** shortcut does all of this in one click, and it first checks that the laptop is talking to the real server (see `docs/launcher.md` in the repository). The paste form has no such check, so if that browser shows a certificate warning for the professor page, prefer the shortcut or the server's own desktop.

Running `./start.sh` again while SprintForge is up is safe. It keeps the running station, and professors stay signed in. A start after `./stop.sh` signs every professor browser out, so sign in again with a new ticket.

**Keep this login open while exams run.** SprintForge runs as this team account's own services, and they stop when the account's last login ends.

## Run an exam

Use a laptop on one of the two lab Wi-Fi networks (VPN off). Do not use the server's own browser.

1. Open `https://192.0.2.254:8600/?mode=live#/student` in Chrome, Edge or Firefox.
2. The browser shows **one certificate warning**, because the certificate is self-signed. Choose Advanced, then continue to the site.
3. Read and accept the consent screen, then start the exam.
4. When the browser asks, **allow the microphone**. Headphones work best, because hands-free mode listens for speech by loudness.
5. Answer each question out loud. Press **I'm done** when you finish an answer, or wait for the pause to be detected. **Type instead** is there if a microphone is not available.
6. After the last question the examiner says goodbye and the session is saved.

The exam that opens is the one the professor last saved. Out of the box it is **Sample oral exam: systems analysis and design** (invented questions).

To see the result as the professor, pick **Professor** on the chooser and sign in with a professor account (for testing, the Duke test account, which is on by default; if `sprintforge prof-list` shows it disabled, run `~/.local/bin/sprintforge prof-enable Duke`). A professor account sees only its own courses, exams and sessions; records from before accounts existed belong to Duke. The team's one-time ticket (`sprintforge prof-ticket`, then `https://192.0.2.254:8600/prof/ticket`) or the Professor shortcut from `docs/launcher.md` signs in as the operator, which sees everything. The **Sessions** tab lists the finished exams with their transcripts. **Live** shows an exam in progress, and **Setup** picks the exam, the avatar and the timing.

## Stop it

```sh
cd ~/project
./stop.sh
```

`./stop.sh` stops every SprintForge service and frees our share of the GPU. Please run it when you are done, because the GPU is shared with other teams.

## Demo exams

For a quick look, or a recording, the course **Demo exams (easy questions)** holds nine ready-made exams. Every question is very easy and has one obvious answer ("What color is a frog?", "What is 2 times 3?"), so anybody can answer out loud in a second. All of it is invented.

| Exam (as listed in Setup) | Mode | What its settings show | Questions |
|---|---|---|---|
| Regular oral exam: hold to answer, a follow-up only when an answer is vague | Oral exam | 5 questions in order, hold to talk, 1 redo | 6 |
| Interview: hands-free, follow-ups from the question bank | Interview | 4 questions, hands-free, a follow-up only where the question bank sets one up, soft-focus background | 5 |
| Index cards: full table of 25 cards, answer 3, one follow-up on each | Index cards | a full 5 by 5 table, the student flips 3 cards | 25 |
| Oral exam: hands-free, one follow-up per question, random order | Oral exam | 4 questions in random order, 2 redos | 5 |
| Oral exam: hold to answer, no follow-ups, no redos | Oral exam | 5 questions, no session time limit, the Guest examiner on the plain stage | 5 |
| Timed oral exam: 30 seconds per answer, 5 minute session | Oral exam | 4 questions in random order, the pixel Duke Dog | 5 |
| Oral exam: 3 redos allowed, transcript shown to the student | Oral exam | 3 questions, up to 2 follow-ups when an answer is vague, the Duke Dog | 4 |
| 30 second exam: 2 questions, no follow-ups (a quick take on camera) | Oral exam | the shortest run: a greeting, two questions, goodbye | 2 |
| Oral exam: class list check-in, 2 attempts per student | Oral exam | 3 questions, 1 minute per answer, students checked against the class list | 4 |

To run one:

1. Sign in as the professor and open **Setup**.
2. Under **Course** pick **Demo exams (easy questions)**, and under **Exam** pick one.
3. A box under the exam says "This exam comes with its own settings". Press **Use these settings**. The form below fills in: mode, questions, follow-ups, answer style, time limits, redos, transcript, check-in, examiner and background.
4. Press **Save setup**. Until then nothing has changed for students.
5. Open the student address and start the exam.

Things to know:

- **Settings are not stored per exam.** The server keeps one saved setup. An exam's name alone changes nothing: picking an exam without pressing Use these settings keeps whatever settings were saved last. Only these demo exams carry settings; a professor cannot add them to an exam from the app.
- **Who sees the course.** The Duke test account and the team's operator sign-in. It has no owner, like the other samples (`docs/professor-accounts.md` in the repository), so another professor account does not see it.
- **The class list exam** needs a student on the class list. This release gives the demo course the invented sample class list, so for example first name `Jordan`, last name `Lee`, number `555000111` gets in, twice. In Sessions, **Allow one more attempt** gives a student one more.
- **Three exams pick another examiner than Professor Duke** (the Guest examiner, the pixel Duke Dog and the Duke Dog). To keep Professor Duke, choose him under "Choose an examiner" after step 3.
- **Typing an answer** is not a setting: **Type instead** is on the student page in every exam.
- **Where they come from.** The first start of this release adds the course, its question banks and the class list to the server's data folder when they are not there. It never changes or removes a course, exam, question bank or class list that is there, and never puts back one that was removed. To turn it off, put `SF_DEMO_EXAMS=off` in the service environment file and restart.

## Ports

| What | Where | Who can reach it |
|---|---|---|
| Web app (HTTPS) | `192.0.2.254:8600` | the lab network: this is our only published port |
| On-box page (HTTP) | `127.0.0.1:8699` | this server only |
| Live video and audio (WebRTC, UDP) | `8601-8698` | laptops in an exam |
| Internal services | `127.0.0.1` only (38100, 38110, 38130, 11535) | this server only |

## If start.sh fails

- The output is saved in `~/project/logs/run.txt` (the previous run in `logs/run.prev.txt`).
- `~/.local/bin/sprintforge status` shows each service. `~/.local/bin/sprintforge logs edge` (or `gateway`, `backend`) shows its log.
- If it says **FAILED: SprintForge started for this box only**, the station came up but laptops cannot reach it (LAN TLS did not verify, or the server had no LAN address). It exits with code 3 and prints no student address. Run `~/.local/bin/sprintforge fix`, then `./start.sh` again.
- If the professor sign-in page says the ticket was already used or has expired, run `~/.local/bin/sprintforge prof-ticket` again and paste the new ticket within 60 seconds. `~/.local/bin/sprintforge prof-revoke` signs every professor browser out at once.
- If the sign-in form says **Too many sign-in attempts**, wait the seconds it shows. If it says **Professor sign-in is unavailable**, the account database could not be opened: run `~/.local/bin/sprintforge doctor` and check `sprintforge logs edge`. A forgotten password: `~/.local/bin/sprintforge prof-passwd USERNAME`. `sprintforge prof-list` shows the accounts.
- SprintForge itself is installed in `~/sprintforge`. `~/project` holds only these three files and the logs.
