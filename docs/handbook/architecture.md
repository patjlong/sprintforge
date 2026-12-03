# How SprintForge works

Owner: TO ASSIGN

Written 2026-11-24 for the Sprint 4 handover, from the Sprint 4 handover source. Every diagram
below was drawn by reading the code, not by watching the running system. Labels used on this page:

- **from source**: read in the named file and function.
- **seen on server**: a person saw it on the Room 2011 class server (with the date and the record it comes from).
- **self-test only**: the server's own self-test measured it; nobody watched or listened.
- **inferred**: worked out from the code or the configuration, never measured.

Six diagrams: the component map, one turn, the deployment, the session states, the database, the web page.
GitHub draws Mermaid blocks itself; in VS Code use a Mermaid preview extension.

## 1. The big picture

A professor builds an exam (a question bank plus settings). A student opens the exam page on a laptop. An on-screen
examiner (a talking avatar) asks each question out loud, the student answers by voice, and the examiner may ask a
follow-up. Speech recognition, the language model, the voice and the avatar all run on one server, with no internet.
Every answer is saved for the professor, who does all the grading. The software never assigns a grade
(`controller/interview.py`, `ROUTER_NOTE`).

Four processes do the work (from source):

| Process | File | Listens on | Job |
|---|---|---|---|
| Edge | `controller/edge.py` | HTTPS 8600 on the LAN, HTTP 127.0.0.1:8699 for the on-box kiosk (box profile) | Serves the built web page, checks every request, signs professors in, forwards the rest |
| Gateway | `controller/gateway.py` | 127.0.0.1:38100 | The application API. Runs the exam engine (`controller/interview.py`), speech recognition and the Kokoro voice |
| Lip-sync backend | `upstream/src/server/app.py` | 127.0.0.1:38110 | Draws the talking avatar (MuseTalk on the class server) and streams audio and video to the browser over WebRTC |
| Ollama | external program, unit `deploy/ubuntu/systemd/sf-ollama.service` | 127.0.0.1:11535 | Runs the Llama 3.2 3B model that routes answers and writes follow-ups |

Port numbers come from `controller/station_ports.py` and `config/models.box.json`. Laptops use other ports
(8443, 8444 and UDP 50000-50199); see [CONTRACT.md](../../deploy/ubuntu/CONTRACT.md) section 3.

## 2. Component map

On the class server every request from a browser goes through `edge.dispatch` in `controller/edge.py`. Student routes are on short
allowlists (`STUDENT_GW_GET`, `STUDENT_GW_POST`, `STUDENT_BACKEND_POST` near the top of `edge.py`); every other
`/gw/*` route needs a professor cookie. The gateway then checks ownership: a record that belongs to another
professor answers 404 (`controller/ownership.py`, `NotYours`).

```mermaid
flowchart LR
    B["Browser: Vue page<br/>upstream/web/src/sprintforge"] -->|"HTTPS 8600, or kiosk 127.0.0.1:8699"| E["edge.dispatch<br/>controller/edge.py"]
    E -->|"NEVER set: /human, /asr, /play_clip ..."| X404["404"]
    E -->|"/prof/login, /prof/signup, /prof/ticket"| AUTH["controller/prof_accounts.py<br/>controller/prof_ticket.py"]
    AUTH --> DB[("SQLite mirror<br/>controller/db.py, controller/store.py")]
    E -->|"/offer, /is_speaking, /interrupt_talk"| BE["Lip-sync backend<br/>upstream/src/server/app.py :38110"]
    E -->|"student allowlist, or a professor cookie"| GW["Gateway Handler<br/>controller/gateway.py :38100"]
    E -->|"no cookie on a professor route"| R401["401 or 403"]
    GW -->|"internal secret, then ownership"| OWN["controller/ownership.py"]
    OWN --> ENG["InterviewEngine<br/>controller/interview.py<br/>one engine-wide lock"]
    OWN --> CAT["Catalog, reports<br/>controller/catalog.py<br/>controller/session_report.py"]
    ENG -->|"route and follow-ups"| MR["ChatRoute<br/>controller/model_route.py<br/>controller/decision.py"]
    MR --> OLL["Ollama llama3.2 :11535"]
    ENG -->|"speak: /play_clip or /human echo"| BE
    BE -->|"POST /tts per sentence"| GW
    GW -->|"in process"| VOICE["faster-whisper ASR<br/>controller/asr_engines.py<br/>Kokoro TTS in gateway.py"]
    ENG -->|"_save, atomic write"| JSON[("sessions/*.json<br/>source of truth")]
    ENG -->|"store.save_attempt"| DB
    CAT -->|"store.sync_courses"| DB
    SF["sprintforge command<br/>controller/sfctl.py"] -->|"start, arm"| GOV["controller/governor.py<br/>writes governor.json"]
    GOV -.->|"read at session start"| ENG
```

**The JSON files are the record; SQLite is a mirror** (from source). `InterviewEngine._save` writes the session JSON
atomically first, then calls `store.save_attempt` to copy a consented, class-list-checked attempt into
`Session_T` and `SessionTurn_T`, and swallows any database error with an `attempt_database_sync_pending` log line, so
a database problem never fails a student's turn. `sprintforge db-backfill` copies the files again. `_save` also
writes a Markdown transcript next to the JSON. Details of every table are in the
[data dictionary](data-dictionary.md).

**One lock for the whole engine** (from source, `InterviewEngine.__init__`, `self.lock = threading.RLock()`).
`answer()` holds it across the backend health check, the route decision, the spoken reply and the save. Two students
answering at the same moment wait for each other. The class server runs one media session at a time
(`upstream/config/config_box.yaml`, `max_session: 1`), so this has not mattered yet; it is a known constraint, listed
in [known-issues.md](known-issues.md) and planned in [roadmap.md](roadmap.md).

## 3. One turn, from the student's last word to the next question

This is the professor's latency question in picture form. [latency.md](latency.md) gives each stage's settings
and how to time it. The stage numbers here match that page.

```mermaid
sequenceDiagram
    participant B as Browser (StudentView.vue, voiceTurn.js)
    participant E as edge.py
    participant G as gateway.py and interview.py
    participant O as Ollama llama3.2
    participant K as Kokoro in gateway.py
    participant BK as Backend (MuseTalk, clips)
    Note over B: Stage 1: afterSpeech polls /is_speaking every 150 ms, waits 500 ms of quiet
    B->>BK: POST /is_speaking (repeated)
    Note over B: Stage 2: voiceTurn.js listen, 250 ms calibration, then 2000 ms of silence ends the turn
    B->>E: Stage 3: POST /gw/interview/answer_audio (the whole recording)
    E->>G: proxy, body buffered
    Note over G: Stage 4: Gateway.transcribe, PyAV decode, faster-whisper base.en beam 5 on CPU
    G->>BK: Stage 5: GET /health (check_backend)
    alt QUICK_RULES regex matches (stop, clarify, skip)
        G->>G: Stage 6: label by rule
    else model route
        G->>O: Stage 6: one token with logprobs (decision.py)
        O-->>G: letter probabilities
    end
    alt next question (a fixed bank line)
        G->>BK: Stage 7: POST /play_clip (transition, then question)
    else model-written follow-up
        G->>BK: Stage 7: POST /play_clip filler-okay
        G->>O: generate, up to 60 tokens, not streamed
        G->>BK: POST /human echo, one per sentence
        BK->>K: POST /tts, one per sentence
        K-->>BK: 24 kHz WAV, cached by text
    end
    G-->>B: JSON state (caption, transcript)
    Note over BK: Stage 8: MuseTalk batch 8, blend frames, crossfade
    BK-->>B: Stage 8: H264 video and audio over WebRTC
```

Read from source: `StudentView.vue` (`afterSpeech`, `listenHandsFree`), `voiceTurn.js` (`VOICE_DEFAULTS`,
`createSpeechGate`), `api.js` (`answerAudio`), `gateway.py` (`do_POST` answer_audio branch, `transcribe`,
`check_backend`, `speak_backend`, `play_clip`, `play_filler`, `generate`, `synthesize`), `interview.py` (`answer`,
`_route`, `_act`, `_say`, `_next`, `_follow_up`), `decision.py` and `upstream/src/tts/engines/gateway.py`.

A typed answer skips stages 2 to 4: it goes to `POST /gw/interview/answer` with the text. A hold-to-answer turn skips
the silence wait: the student presses and releases.

## 4. Deployment topology

The official route for the next team is plain SSH from a laptop on the lab Wi-Fi. The full procedure (provisional:
not rehearsed on the server), and what is still done by hand, is in [deployment.md](deployment.md); day-to-day
operation is in [admin-guide.md](admin-guide.md).

```mermaid
flowchart TD
    subgraph LAPTOP["Developer laptop (Windows)"]
        SRC["git release branch"] --> EXP["deploy/ubuntu/build_usb.py export<br/>allowlist + scrub, deterministic tar"]
        EXP --> DIST["deploy/ubuntu/build_dist.py<br/>Vite build with VITE_SF_BOX=1"]
        DIST --> TAR["sprintforge release tar"]
        TAR -.-> KIT["release kit: first-run.py, field-probe.py<br/>NOT IN GIT, not handed over"]
    end
    TAR -->|"official: scp and ssh on the lab Wi-Fi (provisional)"| BOX
    KIT -.->|"Courier Pi: personal tooling, not in git, not handed over"| BOX
    subgraph BOX["Room 2011 class server, team account, SF_HOME = ~/sprintforge"]
        CUR["app/#lt;version#gt; plus the app/current symlink (rollback flips it)"] --> TGT["sprintforge.target (systemctl --user)"]
        TGT --> U1["sf-ollama :11535"]
        TGT --> U2["sf-backend :38110"]
        TGT --> U3["sf-gateway :38100"]
        TGT --> U4["sf-edge :8600 HTTPS, kiosk :8699"]
        U5["sf-tts :38130, flagged, off unless the governor picks Qwen3-TTS"]
        GRADER["grader: ~/project/start.sh"] --> CLI["sprintforge start<br/>controller/sfctl.py"]
        CLI --> TGT
    end
    U4 -->|"HTTPS 8600, WebRTC media on UDP 8601-8698"| BR["Student and professor browsers on the lab Wi-Fi"]
```

From source: the unit files in `deploy/ubuntu/systemd/` (the target wants the first four units; `sf-tts.service`
says it is a flagged upgrade that `sfctl` starts only when the governor picks a Qwen3-TTS profile), the grader
scripts in `deploy/project/`, and the port table in `controller/station_ports.py`. The release kit and the Courier
are not in this repository (AGENTS.md, "Current state"); they are described only in Pat's personal tooling, in
`docs/team/STATUS.md`, and, for the self-test results the Courier carries back, in
[benchmarks/server/README.md](../../benchmarks/server/README.md). That is the biggest handover gap, tracked in [known-issues.md](known-issues.md).

## 5. Session states

Read from code on 2026-11-24 (`interview.py`: `_start_new`, `answer`, `time_up`, `_time_up`, `_close`,
`_auto_close`, `flip`, `_next_card`, `draft`, `redo`, `submit_draft`, `_voice_redo`, `end`). A session file has
only two `status` values, `active` and `done`; the other states below are conditions inside an active session.
The reason a session ended is saved in `ended.reason`.

```mermaid
stateDiagram-v2
    [*] --> Asking: _start_new (status active)
    [*] --> Choosing: _start_new, index cards mode
    Choosing --> Asking: flip a card
    Asking --> Listening: examiner finished speaking
    Listening --> Review: hold-to-answer recording held as a draft
    Review --> Listening: redo (counts toward redos_allowed)
    Review --> Routing: submit_draft
    Listening --> Routing: answer or answer_audio
    Routing --> Asking: rephrase, redirect or follow-up
    Routing --> Asking: next question
    Routing --> Choosing: card finished, more cards left
    Routing --> Undo: hands-free "can I redo that one?"
    Undo --> Listening: step back to before the last answer
    Listening --> Asking: per-answer time limit ran out (time_up)
    Routing --> Done: all questions asked or all cards done (_close)
    Routing --> Done: the student asked to stop
    Routing --> Done: exam time over (_time_up, TIME_UP_LINE)
    Listening --> Done: End pressed by the student or the professor (end)
    Asking --> Done: exam closed or idle too long (_auto_close, nothing spoken)
    Done --> [*]
```

Notes, all from source:

- **Redo** has two forms. With hold-to-answer, the recording is held in memory as a draft (`draft`), and the student
  can play it back for up to `REVIEW_SECONDS` (30 s) and either submit it or record again (`redo`). Drafts live only
  in the gateway's memory, never on disk. In hands-free mode the student says "can I redo that one?"
  (`REDO_PATTERN`); `_voice_redo` marks the last answer withdrawn, marks what the examiner said after it as undone,
  and restores the counters saved by `_undo_point`.
- **Time up** is not a status. A per-answer limit runs `time_up`, which keeps whatever was said and moves on. The
  whole exam's limit runs `_time_up`, which speaks `TIME_UP_LINE` and sets `done`.
- **Auto close** (`_auto_close`, called by `sweep` and `_load`) ends an attempt whose exam has closed or that was
  idle longer than the exam's `idle_close_minutes`, without speaking.
- **Stale turns**: a typed answer that names an old turn is refused (`StaleTurn`, `STALE_TURN`).

## 6. Database summary

The database has 22 tables from `db/migrations/001_init.sql` to `004_professor_accounts.sql` (schema version 4).
Eleven are **LIVE**: the application writes them (`controller/store.py`, `controller/prof_accounts.py`). The other
eleven are **PLANNED**: only the sample seed `db/seed/sample.sql` fills them (ExamDocument_T, QuestionEssential_T,
Recording_T, Clip_T, Transcript_T, SessionQuestion_T, ModelAnswer_T, FollowUp_T, Interaction_T, Response_T,
Evaluation_T). The diagram shows the LIVE tables only, with their keys. Every column, with meaning and an invented
example, is in the [data dictionary](data-dictionary.md).

```mermaid
erDiagram
    Person_T ||--o| Instructor_T : "is a"
    Person_T ||--o| Student_T : "is a"
    Course_T ||--o{ Section_T : "offered as"
    Instructor_T ||--o{ Section_T : "teaches"
    Section_T ||--o{ Enrollment_T : "has"
    Student_T ||--o{ Enrollment_T : "enrolled in"
    Section_T ||--o{ Exam_T : "gives"
    Exam_T ||--o{ Session_T : "attempted in"
    Student_T ||--o{ Session_T : "takes"
    Session_T ||--o{ SessionTurn_T : "transcript"
    Instructor_T |o--o{ ProfessorAccount_T : "optional link"
    Person_T {
        int PersonID PK
        text FirstName
        text LastName
        text Email
        text PersonType
    }
    Instructor_T {
        int InstructorID PK
    }
    Student_T {
        int StudentID PK
        text AppStudentKey
    }
    Course_T {
        int CourseID PK
        text CourseTitle
        text AppCourseKey
    }
    Section_T {
        int SectionID PK
        int CourseID FK
        int InstructorID FK
    }
    Enrollment_T {
        int SectionID PK
        int StudentID PK
    }
    Exam_T {
        int ExamID PK
        int SectionID FK
        text ExamTitle
        text AppExamKey
    }
    Session_T {
        int SessionID PK
        int ExamID FK
        int StudentID FK
        text SessionStatus
        text SessionCode
        text ConsentRecord
    }
    SessionTurn_T {
        int SessionID PK
        int TurnNumber PK
        text Speaker
        text TurnKind
        text TurnText
        int Superseded
    }
    ProfessorAccount_T {
        int AccountID PK
        text Username
        text PasswordHash
        int InstructorID FK
    }
    ProfessorAccountMeta_T {
        text MetaKey PK
        text MetaValue
    }
```

Only attempts made with class list check-in and both consent boxes ticked reach `Session_T` (from source,
`store.save_attempt`; see `db/README.md`, Status). Everything else lives only in the JSON files under the data
folder. The view `ProfessorAttemptTranscript` (migration 003) joins the transcript tables; nothing in the app reads
it yet.

## 7. The web page

One Vue 3 page built with Vite, no router library and no store library (from source). `upstream/web/src/main.js` mounts
`SprintForgeShell.vue` for every address except `#/brainstorm`, a personal developer console that box builds leave
out. `roleChoice.js` maps the address to a role: no hash opens the chooser, `#/student` the student page and
`#/professor` the professor console; `#/professor/<tab>` opens one tab (`profRules.js`, `tabFromHash`). The window
keeps its role for its whole life.

```mermaid
flowchart TD
    MAIN["src/main.js"] -->|"hash /brainstorm, laptop only"| APP["App.vue brainstorm console"]
    MAIN -->|"every other address"| SHELL["SprintForgeShell.vue"]
    SHELL -->|"no hash"| RC["RoleChooser.vue"]
    SHELL -->|"hash /student"| SV["StudentView.vue"]
    SHELL -->|"hash /professor, box: sign-in first"| PSI["ProfessorSignIn.vue, ProfessorSignUp.vue"]
    PSI --> PV["ProfessorView.vue"]
    PV --> TABS["SetupTab, BanksTab, AvatarsTab, LiveTab, SessionsTab"]
    SV --> VT["voiceTurn.js: mic and speech gate"]
    SV --> DS["directSpeech.js: examiner WAV, CPU laptop profile"]
    SV --> UAL["useAvatarLink.js: WebRTC"]
    SV & PV & SHELL --> API["api.js"]
    API -->|"Demo mode"| DEMO["demo/demoApi.js, fixtures in the browser"]
    API -->|"Live: /gw/*"| GW["Gateway via the edge"]
    UAL -->|"/offer, /is_speaking, /interrupt_talk"| BE["Lip-sync backend via the edge"]
    PSI -->|"/__sf/prof/status, /prof/login"| EDGE["Edge sign-in routes"]
```

The page talks to three places (from source): the gateway through `api.js` (every POST carries the
`X-SprintForge: 1` header the edge requires), the lip-sync backend through `useAvatarLink.js`, and the edge's own
professor sign-in routes through `roleChoice.js` and `signUp.js`. On the class server the page is always Live
(`mode.js`); Demo mode answers from fixtures in the browser and is for laptops and the professor's preview.

## Where to go next

- Follow one turn through the code: [getting-started.md](getting-started.md), "Learn the codebase in one afternoon".
- Make a change: the [how-to guides](README.md#how-to-guides).
- The older one-diagram overview, kept for its legend: [docs/architecture/overview.md](../architecture/overview.md).
