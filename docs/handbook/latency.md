# Latency: measure a turn, then make it faster

Owner: TO ASSIGN

Written 2026-11-24. The professor's method, which this page follows: **break one turn into its stages, time each
stage, and work on the two biggest first.** Also: anything the examiner says that does not depend on the student's
answer can be recorded in advance.

Labels on every number: **laptop CPU** (measured on a teammate's laptop, no GPU), **server** (measured on the Room
2011 class server, with date and release), **inferred** (worked out from code or settings, never measured). The
only server numbers today are self-test rows (frame rate and offer to first frame, section 2); no turn stage was
measured on the server yet.

## 1. The stages of one hands-free turn

A turn starts when the examiner finishes speaking and ends when the student sees and hears the next line. The stage
numbers match the sequence diagram in [architecture.md](architecture.md#3-one-turn-from-the-students-last-word-to-the-next-question).
Settings are the class server's, read from source on 2026-11-24.

| # | Stage | Where in the code | Current setting (from source) | Logged today? |
|---|---|---|---|---|
| 1 | Mic hand-back: the page waits until the examiner is quiet | `upstream/web/src/sprintforge/StudentView.vue`, `afterSpeech` | polls the backend's `/is_speaking` every `TURN_POLL_MS` = 150 ms, opens the turn after `TURN_QUIET_MS` = 500 ms of quiet | no |
| 2 | Silence wait: the page decides the student has finished | `upstream/web/src/sprintforge/voiceTurn.js`, `VOICE_DEFAULTS`, `createSpeechGate` | `calibrateMs` 250, `startMs` 150, **`endSilenceMs` 2000**; the microphone is opened again on every turn | no (a fixed 2000 ms by design) |
| 3 | Upload | `upstream/web/src/sprintforge/api.js`, `answerAudio`; `controller/edge.py`, `proxy` | the whole recording in one POST; the edge reads the whole body before forwarding | no |
| 4 | Speech to text | `controller/gateway.py`, `transcribe`; `controller/asr_engines.py` | faster-whisper `base.en`, int8, on the CPU, beam 5, word timestamps on, no VAD (`config/sources.box.json`, `asr`) | yes: `asr` event (seconds, audio_seconds, rtf) |
| 5 | Backend check | `controller/interview.py`, `_check_backend`; `controller/gateway.py`, `check_backend` | GET `/health` with a 1.5 s timeout; on failure one retry after 0.5 s with a 3 s timeout | only on a retry: `backend_probe_retry` |
| 6 | Route decision | `controller/interview.py`, `_route` and `_prior`; `controller/decision.py`; `controller/model_route.py` | regex `QUICK_RULES` first; otherwise one token with logprobs from `llama3.2:latest` (`config/models.json`) at temperature 0, through the local Ollama on 11535 | the decision's own seconds are saved in the session's `decisions` |
| 7 | Act and voice | `controller/interview.py`, `_act`, `_say`, `_follow_up`; `controller/gateway.py`, `speak_backend`, `play_clip`, `play_filler`, `generate`, `synthesize` | a bank line plays its pre-rendered clip; a model-written follow-up plays the "Okay." filler clip, then waits for up to 60 tokens (not streamed), then Kokoro speaks it on 4 CPU threads (`config/sources.box.json`, `tts`). Kokoro is the voice in governor profile P2, the profile the server self-tests report (`benchmarks/server/history.jsonl`); profiles P0 and P1 switch the live voice to Qwen3-TTS (`sf-tts`), and P3 is script mode with no language model (`controller/governor.py`, `PROFILES`) | yes: `clip_played` (ms of the HTTP call only), `clip_fallback`, `generate` (ms), `tts` (seconds; it names no session or turn, so `turn_stages.py` leaves it out and counts it) |
| 7b | Save | `controller/interview.py`, `_save` | session JSON, then the SQLite mirror, then the Markdown transcript, all inside the engine lock | no |
| 8a | Avatar | `upstream/config/config_box.yaml`; `upstream/src/avatars/musetalk/avatar.py` | MuseTalk, `batch_size` 8, video 450 x 450 at 25 fps, audio in 20 ms chunks | only the backend's own fps line |
| 8b | Video to the browser | `upstream/src/server/routes/webrtc.py` | WebRTC, H264 preferred | no |

A typed answer skips stages 2 to 4. In hold-to-answer mode the student ends the turn by releasing the button, so
stage 2 is zero. On a CPU-only laptop the page plays the examiner's WAV itself (`directSpeech.js`) and stage 1 waits
for the audio's `ended` event instead of polling.

## 2. What was measured, and where

Every per-stage number below is a laptop number. All of them come from `docs/CPU-Laptop-Audit.md`, measured on
2026-10-13 on one teammate's laptop (Intel Core i7-1360P, no NVIDIA GPU) while the app was also running. They are
not server numbers.

| Measurement | Result | Label |
|---|---|---|
| Kokoro, 4 CPU threads, two warm samples, 14.1 s of speech | 19.8 s and 37.6 s to synthesize | laptop CPU |
| Piper Lessac, two samples, about 11 s of speech | 0.99 s and 0.69 s | laptop CPU |
| faster-whisper base.en, beam 5, 14.1 s of audio | 3.87 s and 3.63 s | laptop CPU |
| faster-whisper base.en, beam 1, same audio | 3.11 s and 3.18 s (same transcript, one sample only) | laptop CPU |
| Llama 3.2 3B route call, median of six | 2.47 s | laptop CPU |
| Llama 3.2 3B follow-up, two calls | 3.08 s and 1.33 s | laptop CPU |

Server self-test runs exist, and none of them is a turn time. [benchmarks/server/README.md](../../benchmarks/server/README.md)
is the reference baseline: 15 Courier field-test runs from 2026-11-08 to 2026-11-11 in
`benchmarks/server/history.jsonl`, each measuring the avatar video rate and the time from the WebRTC offer to the
first video frame while the server ran a scripted exam with typed answers. The eight passing runs since
2026-11-10 21:27 show 24.98 to 25.00 fps and 0.50 to 0.53 s from offer to first frame, and every one of them that
logs a profile reports P2 (MuseTalk, Kokoro, `llama3.2:latest`) (server self-test, nobody watched or listened;
latest: release 2026.11.11-4, job 86e26e54, 2026-11-11). That is
connection setup, not answer latency. `tools/server_bench.py` imports new runs into that file. **No turn stage was
measured on the server yet**; the per-stage rows on this page stay "not measured on the server".

**The two biggest stages are INFERRED, not measured:**

1. For a turn that moves to the next bank question (no text-to-speech, because bank lines are clips): the fixed
   2000 ms silence wait plus speech to text. On the laptop, beam 5 took about 0.27 times the answer's length, so it
   grows with long answers.
2. For a turn with a model-written follow-up or rephrase: Kokoro synthesis of new text on the CPU (slower than real
   time on the laptop), plus the `generate` call, plus stages 2, 4 and 6.

The route call should be much faster on the server's GPU than the laptop's 2.47 s (inferred). The avatar adds
buffering of roughly half a second to a second, from the batch size and look-ahead (inferred).

## 3. How to get the real breakdown

Run an exam, then read the gateway's event log with the turn breakdown tool.

1. On the server, start SprintForge and run a short exam with **invented answers only** (for example JAC
   000000001). Use hands-free mode, and answer some questions fully (next question) and some thinly (to get a
   model-written follow-up).
2. Find the log. The gateway writes `session-log.jsonl` in its run folder, which on the server is
   `~/sprintforge/data/gateway-runs/<UTC start time>/` (from source: the `--session-dir` argument in
   `deploy/ubuntu/systemd/sf-gateway.service`). A new folder starts with each gateway start. The log holds event
   names and timings, not answer text.
3. Copy that one file to your laptop (scp), then run:

   ```
   python tools/turn_stages.py session-log.jsonl
   ```

   `tools/turn_stages.py` ties the events to their session and turn, ranks **only completed spoken turns** (a
   spoken answer with outcome `answered`), and prints a median per stage over those turns, then the line
   "Two biggest stages: X, Y". Typed answers, drafts, errors, nothing-heard and timed-out turns are listed in a
   separate table and counted, not ranked. From the Sprint 4 handover PR on, the gateway logs `answer_kind`,
   `submission_id`, and the outcomes `replayed` and `stale_turn` on `turn_timing`, so stale uploads and replays are
   their own rows. `replayed` covers a retry answered from the saved result, and also a retried upload answered
   from its held draft (its `asr_ms` can be above 0) and a timed-out retry of an answer that was already saved
   (from source: `answer_audio` in `controller/gateway.py`). In logs from older releases a stale upload is an `error` row, and a retry of a lost reply is
   **inferred** to be a replay: either
   its `asr_ms` and `engine_ms` are 0 (it came after the save), or it repeats an `answered` turn number in the same
   session and did not get the `interview_turn` (it came while the first upload was running). An inferred replay is
   listed as `replayed`, not ranked; a retry that fits neither pattern would still be ranked. The remaining gateway fields
   (`submission_id` on the other events of a turn) are an open item in [benchmarks/README.md](../../benchmarks/README.md). A `tts` event that
   names no session and turn is left out and counted, so the Act column holds no Kokoro time until the gateway
   tags those events. Add `--format json` for machine-readable output. The tool and its invented sample logs
   (`benchmarks/fixtures/`) are described in [benchmarks/README.md](../../benchmarks/README.md).
4. Per-turn timing events (`turn_timing` with `bytes`, `asr_ms`, `engine_ms`, `total_ms`, `outcome`, and
   `interview_turn` with `lock_wait_ms`, `check_ms`, `route_ms`, `act_ms`, `save_ms`) are added by the Sprint 4
   timing change in `controller/gateway.py` and `controller/interview.py`. A typed answer writes `turn_timing` with
   `bytes` 0; the tool counts it as typed. Logs from releases before that change have no turn numbers; the tool
   then groups events between consecutive `interview_turn` lines, which is less exact. In hold-to-answer mode on an
   exam that allows redos, the page uploads a draft for review first, and the Submit that saves it has no
   `turn_timing`, so those turns show up as `draft` and `untimed` rows and are not ranked. Hands-free answers are
   never held for review (`StudentView.vue`, `reviewRecording`), which is one more reason to measure in hands-free
   mode.
5. What the server log cannot show: stage 1, stage 2 (a configured constant, reported as "config, not measured"),
   stage 3 on the browser side, and stages 8a and 8b. For those, time a recording of the screen, or add browser
   timing marks (planned in [roadmap.md](roadmap.md)).

The server's self-test also reports `turn_latency_s`: seconds from a typed answer's POST to the first loud audio
frame (`controller/selftest.py`). It is the closest end-to-end number today, for typed answers only.
`tools/server_bench.py` keeps its median, maximum and count (`turn_latency_s_median`, `turn_latency_s_max`,
`turn_latency_n`) when a self-test run is imported; none of the server rows recorded so far has them.

## 4. Results from the server (fill this in)

Copy one row per run. Never paste answer text or real student data here.

| Date | Release | Profile (governor) | Turns | 1 hand-back | 2 silence | 3+4 upload and STT | 5 check | 6 route | 7 act and voice | 7b save | Total (server side) | Two biggest | Who ran it |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| | | | | not logged | 2000 (config) | | | | | | | | |

Rules for a row: name the release (`sprintforge status` prints it), the governor profile (P0 to P3, in
`governor.json`), how many turns, and whether answers were short or long. Server measurements live in
`benchmarks/server/`: save the `turn_stages.py` Markdown output as
`benchmarks/server/turn-stages/<YYYY-MM-DD>-<release>.md` so anyone can check the numbers, and add the self-test
run for the same release with `tools/server_bench.py`, as described under "Add a run" in
[benchmarks/server/README.md](../../benchmarks/server/README.md). The self-test JSON names no release, so give it:

```
python tools/server_bench.py import --selftest PATH --date YYYY-MM-DDTHH:MM --release <release> --note "what changed"
```

Without `--release` the import stops and writes nothing. A self-test that could not run keeps its reason, and the
summary shows it as "could not run: ...".

## 5. What is already prerecorded

The professor's second idea is already in place for every fixed line (from source):

- `bank_sentences` in `controller/interview.py` lists every sentence a bank can make the examiner say: the opening,
  the closing, every usable question, written follow-ups, the transitions ("Thanks. Next question." and two more),
  the early-end line and the index card lines. The gateway synthesizes them ahead of time (`prewarm_bank`), and one
  clip is rendered per sentence.
- `FIXED_LINES` in `controller/interview.py` adds the redirect, skip, rephrase and redo pieces.
- The filler clip `filler-okay` ("Okay.") plays while the model writes a follow-up (`play_filler`).

A clip is a folder of audio plus lip-synced frames, named by a hash of the engine, voice, model and exact text
([CONTRACT.md](../../deploy/ubuntu/CONTRACT.md) section 7). **Change one word and the hash changes**, so the line no
longer has a clip: it is spoken live with Kokoro and drawn live, which is slower and looks different. A new or
changed fixed line therefore needs a new clip render on a GPU machine before it is deployed. The clip renderer is
not in this repository; only the reader (`upstream/src/avatars/clips.py`) and the packager step
(`deploy/ubuntu/build_usb.py`, `clips`) are. See
[change-what-the-examiner-says.md](how-to/change-what-the-examiner-says.md).

Lines that cannot be prerecorded: model-written follow-ups and rephrases, because they depend on the answer.

## 6. Improving it

Measure first, change one thing, measure again with the same invented answers. On the server, compare against the
baseline in [benchmarks/server/README.md](../../benchmarks/server/README.md). Tools for the laptop side:

- `tools/endpoint_replay.mjs` replays synthetic speech-and-pause traces through the speech gate and counts false
  cut-offs for different `endSilenceMs` values. Run it before anyone proposes a shorter silence wait: cutting a
  student off mid-thought is worse than a slow turn.
- `benchmarks/README.md` lists the laptop benchmarks and the CI regression check. Those numbers only guard
  against regressions; they are not server performance.

Ideas that need server measurements first are deferred, with reasons, in [roadmap.md](roadmap.md): a shorter or
adaptive silence wait, an acknowledgement clip played as soon as the audio arrives, ASR beam 1 and VAD, a faster
voice for live lines, MuseTalk batch size, clip preloading, and splitting the engine lock. Until then the defaults
stay as they are: `endSilenceMs` 2000, beam 5, Kokoro (in profile P2), batch size 8.

## 7. Speech-only filter and quiet speech (laptop, synthetic speech)

Why it is here: the speech-only filter (`controller/asr_engines.py`, used only for a hands-free upload the speech
gate never heard, KI-43 in [known-issues.md](known-issues.md)) decides whether a quiet answer is kept, and its level
step adds a little time to those uploads. Codex council re-vote 3 ("quiet-speech", 2026-11-24) found that a
synthesized sentence at RMS 0.0001 came back empty through the filter.

Measured on a laptop CPU, 2026-11-24: faster-whisper 1.2.1, base.en, int8, beam 5, word timestamps on (the box
settings). Speech is synthetic (a Windows SAPI voice reading invented text: one 7.4 s sentence, and the short
answers "Yes.", "You." and "I don't know."), placed at 3 s in a 30 s clip. "RMS" for speech is over the samples above
0.001 of the original voice, scaled to the level shown. Not checked with a real microphone, a real student or on the
server. Columns: **unfiltered** is `vad_filter=False` (how an upload the gate heard is transcribed);
**speech-only before** is the filter as it was (Silero VAD on, a segment with `no_speech_prob` above 0.6 dropped);
**speech-only now** first raises the level (`vad_level`: the 99.9th percentile of the absolute sample value scaled
to 0.5, gain at most 1000, never down, digital silence left alone), then the same filter.

| Clip (30 s) | unfiltered | speech-only before | speech-only now |
|---|---|---|---|
| digital zeros | "You" | "" | "" |
| white noise RMS 1e-5 | "You" | "" | "" |
| white noise RMS 1e-4 | "You" | "" | "" |
| white noise RMS 1e-3 | "" | "" | "" |
| 60 Hz hum with harmonics, RMS 1e-3 | "" | "" | "" |
| 60 Hz hum with harmonics, RMS 0.01 | "" | "" | "" |
| brown noise RMS 1e-3 | not run | "" | "" |
| digital zeros with one click (0.5) | not run | "" | "" |
| sentence at RMS 1e-4, in zeros | full sentence | "" | full sentence (peak-normalized run) |
| sentence at RMS 1e-4, in noise RMS 1e-5 | full sentence | "" | full sentence |
| sentence at RMS 1e-4 plus one click (0.5) | not run | "" | full sentence |
| sentence at RMS 1e-3, in zeros | full sentence | full sentence plus a made-up "You" | full sentence (peak-normalized run) |
| sentence at RMS 1e-3, in noise RMS 1e-5 | full sentence | full sentence | full sentence |
| sentence at RMS 0.015, in noise RMS 1e-5 | cut off after "so a lookup" | full sentence | full sentence |
| sentence at RMS 0.05, in noise RMS 1e-5 | cut off after "so a lookup" | full sentence | full sentence |
| "Yes." / "I don't know." at RMS 1e-4, in noise RMS 1e-5 | not run | "" / "" | "Yes." / "I don't know." |
| "Yes." / "You" / "I don't know." at RMS 1e-3, in noise RMS 1e-5 | not run | all three | all three (peak-normalized run) |

"Full sentence" means every word of the invented sentence was there; Whisper's wording of one phrase ("a lookup
halves the search") varied between runs ("helps", "has", "have"), with and without the level step. Rows marked
"(peak-normalized run)" come from an earlier pass with plain peak normalization (peak to 0.5, gain at most 1000)
that was not repeated with the shipped step. The click rows show why the shipped step uses the 99.9th percentile
instead: plain peak normalization left the sentence plus a click empty. Every other "now" cell is
the shipped step. The level step itself took about 9 ms for a 60 s clip on the laptop (numpy percentile and scale).

What this does not show: room noise, a real microphone, a whisper, speech under louder noise, or Parakeet (which
always runs its own VAD and has no level step). A clip that the filter still empties is not lost: the safety net in
KI-43 keeps the recording and marks it for the professor. Scripts: kept outside the repository (laptop scratch), not
model-dependent unit tests; the unit tests use stub recognizers (`controller/tests/test_quiet_speech.py`).
