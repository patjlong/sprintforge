# How to change what the examiner says

Owner: TO ASSIGN

Written 2026-11-24 from the source. Read all of it before you change one word: wording changes look small and are
not, because fixed lines are pre-rendered video clips.

## Where the words come from

| What is said | Where it is set |
|---|---|
| Opening, closing, questions, written follow-ups, probe hints | the question bank JSON (`config/question-banks/` samples; on the server, the professor's saved banks) |
| Transitions ("Thanks. Next question." and two more) | `TRANSITIONS` in `controller/interview.py` |
| Redirect, skip, rephrase and redo pieces | `FIXED_LINES` and the `*_LINE` constants in `controller/interview.py` |
| End lines | `EARLY_END_LINE`, `TIME_UP_LINE`, `CLOSING_FALLBACK` in `controller/interview.py` |
| Model-written follow-ups and rephrases | the prompts `FOLLOW_UP_SYSTEM` and `REPHRASE_SYSTEM` in `controller/interview.py`; the text comes from the model |
| The "Okay." before a model-written follow-up | the clip `filler-okay`, `FILLER_LINE` in `controller/sf_paths.py` |

`bank_sentences` in `controller/interview.py` lists every fixed sentence a bank can produce. The gateway prewarms
their audio and one clip is rendered per sentence from the same list.

## Why a wording change needs a GPU

A clip's id is a hash of the engine, voice, model and the exact text ([CONTRACT.md](../../../deploy/ubuntu/CONTRACT.md)
section 7; `sf_paths.clip_id`). Change one word and the new text has no clip. The gateway then falls back to live
speech (`speak_backend`: Kokoro on the CPU plus live lip sync), which is slower and looks different from the
pre-rendered Professor Duke. So every new or changed fixed line needs a new clip render on a GPU machine before it
reaches students. The clip renderer is **not in this repository**; ask the previous team for it, and record where it
lives (this is a known gap, see [known-issues.md](../known-issues.md)). Model-written lines are never clips.

## Steps

1. **Change the text** in the bank or the constant. Keep lines short, neutral and free of praise or judgment: the
   examiner never says "great", "correct" or anything that sounds like a grade. No em or en dashes in spoken text
   (`_clean_question` replaces them in model output).
2. **Update the tests that pin the strings.** `controller/tests/test_persona_and_speech.py` pins the exact transition
   strings, the skip prefix, the filler and script mode. `controller/test_no_grade_words.py` checks wording. Search
   the tests for the old sentence and update each one on purpose.
3. **Run the tests:**

   ```
   python -B -m unittest discover -s controller -p "test_*.py"
   python -B -m unittest discover -s controller/tests -p "test_*.py"
   ```

4. **Render the clips** for every new sentence on a GPU machine, in the persona's voice folder, and check them by
   watching and listening.
5. **Deploy** the release with the new clips ([deployment.md](../deployment.md)).
6. **Check on the server.** Run a short exam with invented answers, then read the gateway's `session-log.jsonl`
   (location in [latency.md](../latency.md), section 3). Every fixed line should log `clip_played` with its clip id.
   A `clip_fallback` line (with the clip id and an HTTP status) means the backend refused the clip, and that line was
   spoken live. A `tts` event during a turn that should have played only clips means a sentence had no clip at all
   (the `tts` event records the length of the text, not the text).

## Changing the model's prompts

Changing `FOLLOW_UP_SYSTEM`, `REPHRASE_SYSTEM` or the routing prompt (`ROUTE_TASK`, `ROUTE_EXAMPLES`) changes
behaviour, not just wording. Run the routing evaluation on a laptop with Ollama (`controller/router_eval.py`, 24
invented cases, pass bar 19; see `benchmarks/README.md`) and read a sample of follow-ups yourself before and after.

## Warnings

- `controller/interview.py` is **release-pinned**: tick the box in the PR template.
- A wording change in a professor's own bank on the server needs clips too; the professor can edit the bank, but
  the new lines play live until clips exist.
- Do not change the default wording, timing or voices as a side effect of another change.

## PR checklist

- [ ] Every changed sentence listed in the PR description, old and new.
- [ ] Pinned-string tests updated deliberately; both controller suites pass.
- [ ] Clips rendered for every new fixed sentence (or the PR says they are missing and the line will play live).
- [ ] After deploy: `clip_played`, not `clip_fallback`, for each changed line (or the PR says not yet checked).
- [ ] Release-pinned box ticked.
