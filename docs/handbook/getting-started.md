# Getting started

Owner: TO ASSIGN

Written 2026-11-24 for the team that takes SprintForge over. Read this page first, then follow the links. Labels:
**from source** (read in the code), **laptop only** (run on a laptop), **seen on server** (a person saw it on the
Room 2011 class server), **inferred**.

## 1. What SprintForge is

SprintForge is the JMU CIS 484 capstone oral-exam and interview prototype. A professor prepares a question bank and
exam settings in the browser. A student opens the exam page on a laptop, and an on-screen examiner (a talking
avatar, by default "Professor Duke") asks each question out loud. The student answers by voice or by typing. The
examiner can rephrase a question, bring the student back to it, or ask one or two follow-ups (one by default;
`max_follow_ups` in the exam settings). Everything runs on one server in Room 2011 with no internet: speech
recognition (faster-whisper), the language model (Llama 3.2 3B in Ollama), the voice (Kokoro) and the avatar
(MuseTalk). Every answer is saved for the professor.

**The professor keeps the final academic judgment.** The model only chooses the next step of the conversation; the
software never grades a student (from source: `controller/interview.py`, `ROUTER_NOTE`).

How it fits together, with diagrams: [architecture.md](architecture.md).

## 2. Two rules before you touch anything

1. **Route, then load only what you need.** [CONTEXT.md](../../CONTEXT.md) at the repository root is a task router:
   find your row, open that file, stop when you have enough. Each main folder has its own `CONTEXT.md`.
2. **Follow the guardrails in [AGENTS.md](../../AGENTS.md)**, for people and AI assistants alike:
   - invented student data only (names like "Test Student", JAC numbers like 000000001), never a real record,
     recording, class list or screenshot of one, and never a secret, token or password in git;
   - no grading: nothing in the app may present a grade or score as the professor's decision;
   - keep evidence apart: a passing test, a built package, an install on the server and a feature a person accepted
     are different things. Say which one you have.

## 3. Repository map

| Path | What is there |
|---|---|
| `controller/` | The Python application: the edge, the gateway, the exam engine, the database code, the server's `sprintforge` command. One flat folder; see [controller/CONTEXT.md](../../controller/CONTEXT.md) for the module map |
| `upstream/web/src/sprintforge/` | The Vue student and professor pages (the rest of `upstream/web` is the vendored Linly-Talker page) |
| `upstream/src/` | The vendored lip-sync backend (Kedreamix Linly-Talker-Stream, Apache-2.0) plus SprintForge's additions: clip playback, session limits |
| `config/` | Sample question banks, avatars, backgrounds, courses, model registry and the class server's settings (`*.box.json`) |
| `db/` | SQLite migrations (`db/migrations/`), the sample seed and the database runbook |
| `deploy/` | `deploy/ubuntu/`: the release builder, installer, systemd units and contract. `deploy/project/`: the three grader files |
| `tools/` | `tools/team.py` (contributor helper), `tools/icm_check.py` (docs routing check), the Rust laptop tools `sfopen` and `kitlint`, and the benchmark tools |
| `tests/` | Tests for the helper and the checkers (`test_team*.py`) |
| `docs/` | This handbook (`docs/handbook/`), the architecture notes, process records per sprint, and dated history |

## 4. Set up a laptop for development

You need Git, Python 3.12 or newer, and Node.js with npm. No GPU, no model files
and no AI key are needed to run the tests.

Make a small test environment from the repository root (from source: `tools/team.py`, `TEST_SETUP`):

```
py -3.12 -m venv .venv-team
.venv-team\Scripts\python.exe -m pip install -r requirements-test.txt
```

On macOS or Linux use `python3 -m venv .venv-team` and `.venv-team/bin/python`. `requirements-test.txt` holds four
small packages (aiohttp, cryptography, numpy, Pillow); it installs no models.

Then install the page's packages once:

```
cd upstream/web
npm ci --ignore-scripts --no-audit --no-fund
```

## 5. Run the tests

From the repository root, with the test environment's Python:

```
python tools/team.py test
python -B -m unittest discover -s controller -p "test_*.py"
python -B -m unittest discover -s controller/tests -p "test_*.py"
python -B tools/icm_check.py
```

And in `upstream/web`:

```
npm test
```

`python tools/team.py test` runs the helper, builder, intake and TLS suites, the fast controller suite and every
page test. `npm test` runs every `*.test.js` page test plus the launcher test (the script is added to
`upstream/web/package.json` by the Sprint 4 CI change; before that, `tools/team.py test` runs the same files). The
exact commands CI runs, and what the review bot checks, are in [ci-and-review.md](ci-and-review.md) and
[CONTRIBUTING.md](../../CONTRIBUTING.md).

What these tests do not cover: the GPU, MuseTalk, a real microphone, Ollama, and the server itself. A green run is
laptop evidence only.

## 6. Which script is for what

The root folder holds scripts for three different machines. They are easy to confuse.

| Script or command | Runs on | What it is |
|---|---|---|
| `Start-SprintForge.ps1`, `Stop-SprintForge.ps1` | a Windows laptop | Starts the laptop development copy: gateway 38100, backend 38110, page 38111. `-Lite` uses the CPU profile (`config/sources-cpu.json`) |
| `setup-windows.ps1` | a Windows laptop with an NVIDIA GPU | One-time setup of the full laptop copy |
| `setup-cpu.ps1` | a Windows laptop without a GPU | One-time setup of the CPU profile (Piper voice, no avatar backend) |
| `doctor.py`, `doctor.ps1` | a laptop | Read-only check of what the laptop copy needs |
| `setup-linux.sh`, `start-linux.sh`, `stop-linux.sh` | nowhere tested | **UNTESTED legacy** (the first lines of `setup-linux.sh` say so). Do not use them for the server |
| `Team-Setup.cmd`, `Team-Setup.ps1` | a Windows laptop | Opens the guided menu of `tools/team.py` |
| `./start.sh`, `./stop.sh` in `~/project` | the class server | What graders run (`deploy/project/`) |
| `sprintforge` (`controller/sfctl.py`) | the class server | The operator command: start, stop, status, logs, doctor, selftest, rollback, backup and the professor account commands. See [admin-guide.md](admin-guide.md) |

Three different "doctor" commands exist (from source):

| Command | Checks |
|---|---|
| `python doctor.py` | the laptop development copy: Python, ports, Ollama, model files (add `--hash` for model checksums) |
| `python tools/team.py doctor` | your contributor setup: tools, Git identity and access, disk, an optional USB stick |
| `sprintforge doctor` (on the server) | the running station: PASS or FAIL per check |

## 7. See the page without any models

Demo mode answers calls from generated browser fixtures. Use the [text-only quickstart](../../README.md#quickstart)
for a fresh checkout. It creates a sample session and runs without speech or language models. Demo mode is unavailable
on the class server, whose build uses Live.

The full local stack with voice and avatar needs Ollama and the model files (see `doctor.py`). The class server is
where the real system runs; [deployment.md](deployment.md) explains how a release gets there.

## 8. Start here in 15 minutes

1. Read sections 1 and 2 above (3 minutes).
2. Skim the turn diagram in [architecture.md](architecture.md#3-one-turn-from-the-students-last-word-to-the-next-question) (3 minutes).
3. Make the test environment and run `python -B -m unittest discover -s controller -p "test_*.py"` (5 minutes).
4. Open [known-issues.md](known-issues.md) and [roadmap.md](roadmap.md) to see what is open (4 minutes).

Then pick a [how-to guide](README.md#how-to-guides) and read [CONTRIBUTING.md](../../CONTRIBUTING.md) before your
first branch.

## 9. Learn the codebase in one afternoon: follow one turn

Follow one spoken answer from the student's microphone to the examiner's next line, through five places. Open each
file and search for the function named; do not read the big files whole.

1. **`upstream/web/src/sprintforge/StudentView.vue`** (the student page, about 1,700 lines). Search for
   `afterSpeech`: it waits until the examiner stops talking. Then `listenHandsFree`: it calls `voice.listen()` and
   sends the recording with `api.answerAudio`. Then `send`: it shows the reply and calls `afterSpeech` again. The
   test that covers it is `studentFlow.test.js`.
2. **`upstream/web/src/sprintforge/voiceTurn.js`** (short). `VOICE_DEFAULTS` holds the timing (2 s of silence ends
   a turn). `createSpeechGate` is a pure function from loudness levels to "start" and "end", tested in
   `voiceTurn.test.js` without a browser. `createVoiceTurn` wraps the microphone and MediaRecorder.
3. **`controller/gateway.py`** (the API). In `Handler.do_POST`, find the `/interview/answer_audio` branch: it checks
   the session and consent, calls `transcribe`, and hands the text to the engine. Then look at `speak_backend` and
   `play_clip`: how a sentence becomes a pre-rendered clip or live speech. Note `Handler.parse_request` (the internal
   secret) and `principal` (who is asking).
4. **`controller/interview.py`** (the exam engine). `InterviewEngine.answer` takes the lock, appends the student's
   turn, then calls `_route` (rules, then the model), `_act` (rephrase, redirect, follow-up or `_next`) and `_save`
   (JSON first, then the database mirror). `_say` speaks each line sentence by sentence. The constants at the top
   are everything the examiner says.
5. **The avatar pipeline** in `upstream/src/`: `upstream/src/server/routes/clip.py` (a clip request),
   `upstream/src/avatars/clips.py` (clip files), `upstream/src/tts/engines/gateway.py` (live speech: it calls the
   gateway's `/tts` for each sentence), then `upstream/src/avatars/musetalk/avatar.py` (lip sync on the GPU) and
   `upstream/src/avatars/base.py`, `process_frames` (frames to WebRTC).

Afterwards, answer these to check yourself: where does a typed answer enter instead? (`interview_post`,
`/interview/answer`.) What makes the examiner say "Okay." first? (`_act` and `play_filler`.) What is written to disk,
and in what order? (`_save`.)

## 10. Where to go next

- The handbook index: [README.md](README.md)
- Deploy a release: [deployment.md](deployment.md). Run the server day to day: [admin-guide.md](admin-guide.md)
- Every database column: [data-dictionary.md](data-dictionary.md)
- Make a turn faster: [latency.md](latency.md)
- Pull requests, CI and the review bot: [ci-and-review.md](ci-and-review.md)
