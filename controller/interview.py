"""SprintForge interviewer: question banks, interview sessions, turn routing and the session record.

The avatar opens with a greeting and the first question, then for every student reply a router
decides what happens next: move on, ask one probing follow-up, rephrase, redirect, skip, or close.
Cheap rules catch the obvious cases first ("can you repeat that", "I don't know", "stop the exam");
everything else goes to the Jev-style decision model in decision.py, which abstains when unsure.

Two client requirements shape this file:
- The system never grades. Router decisions choose the next step of the conversation, are labelled
  that way in the record, and no score is ever produced. The professor grades from the transcript.
- Student answers are Tier 1 material (SprintForge DATA-HANDLING.md): sessions are stored only in
  this machine's data folder (sf_paths.py), which is never synced or exported elsewhere.

Started by: gateway.py, which creates one InterviewEngine and gives it the decision model, its own
generate() and speak_backend() (the avatar speaks through the lip sync backend on 127.0.0.1:38110:
a bank line's pre-rendered clip when one exists, POST /human otherwise), the voice setter, the session
log, the catalog, and three optional hooks: the governor's settings at session start, a backend
health check, and the "Okay." filler clip. build_demo_fixtures.py imports its wording and engine
(QUICK_RULES, ROUTER_NOTE, TRANSITIONS, InterviewEngine, sentences) for the scripted demo,
test_materials_md.py runs it against a temporary folder, and router_eval.py reuses the router prompt.
Reads: question banks, the interview config and the interview sessions, and courses and avatars
through catalog.py. Writes: the session record <id>.json plus a matching .md (temp file, then replace),
the interview config and the question banks. In the development folder those are
config/question-banks/, runtime/interview-config.json and runtime/interview-sessions/; with SF_DATA_DIR
set they live in the data folder (sf_paths.py, 2026-10-13).

Script mode (2026-10-13, box contract 10b): when the governor says so at session start, or the
backend fails its health check or reports a CUDA out-of-memory error during the exam (switched at the
next question boundary and recorded in the session), no live model runs: the avatar speaks bank lines
only, quick rules still catch stop, repeat and skip, and every other reply moves on. Answers are still
transcribed. A switch is recorded in the session record; the log never carries student text.

Live sessions (2026-10-14): the engine remembers which sessions it started or touched are still active and
when (has_active_session), so the gateway can leave the CPU alone while an exam runs. A session nobody has
touched for ACTIVE_WINDOW_SECONDS counts as abandoned, not live.
"""

from __future__ import annotations

import json
import hashlib
import random
import re
import secrets
import threading
import time
from contextlib import contextmanager
from storage_capacity import require_space
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

import sf_paths
from decision import DecisionModel
from identity import ALREADY_TAKEN, GENERIC_MISMATCH, Attempts, ClassLists, TryLimiter, mask_jac, normalize_jac
from pixel_moves import MoveChooser
import question_rules  # which bank questions may be asked: not hidden, not blank, not the new-exam placeholder
from question_drafts import question_extras
from recordings import SESSION_ID

ROUTER_NOTE = "Routing decisions choose the next step of the conversation. They are not grades; the professor grades."

ROUTE_TASK = ("You are routing a spoken practice interview. Decide what the student's latest reply means for the "
              "conversation. You are not grading the answer and correctness does not matter here.")
# Few-shot examples on a different question, so they steer the format without leaking any bank.
ROUTE_EXAMPLES = """Examples, for a different question ("What is a primary key?"):
- "It's a column that uniquely identifies each row, like a student ID." -> answered
- "It's the main key, I think." -> partial
- "Sorry, what kind of key did you mean?" -> clarify
- "No clue, we haven't learned databases yet." -> skip
- "Is the cafeteria open late tonight?" -> off_topic
- "Can we end the session here? I have to go." -> stop"""
ROUTE_OPTIONS = {
    "answered": "The student made a real attempt to answer the current question, even if it is short or imperfect.",
    "partial": "The student only touched the question vaguely or gave a very thin answer that a follow-up could draw out.",
    "clarify": "The student asked for the question to be repeated, rephrased or explained.",
    "skip": "The student said they do not know or asked to skip this question.",
    "off_topic": "The reply has nothing to do with the current question.",
    "stop": "The student wants to end the session now.",
}
# (pattern, label, longest reply in words the rule may fire on). Short replies only, so that
# "I'm not sure, but I think the difference is..." is left to the model as a real answer.
QUICK_RULES = [
    (r"\b(stop|end|quit|finish(ed)?|wrap)\b.*\b(exam|interview|session|this|here|it up|now)\b|\b(i'?m|i am) done\b|\bdone for (today|now)\b"
     r"|\b(have|need) to (go|leave)\b|^\s*(stop|quit|end it|that'?s all)\W*$", "stop", 14),
    (r"\b(repeat|say (that|it) again|come again|pardon|didn'?t (catch|hear|understand)|what was the question|rephrase|clarify|"
     r"what do you mean|ask (that|it) (another|a different) way|one more time)\b", "clarify", 14),
    (r"^\W*(i )?(really )?(do not|don'?t) know\b|\bno (idea|clue)\b|\bskip\b|\bpass\b|\bnext (question|one)\b|\bmove (on|to the next)\b"
     r"|\bdrawing a blank\b|\bblanking\b|\b(don'?t|do not|can'?t) remember\b|\bhaven'?t (learned|covered|gotten to)\b", "skip", 14),
]
TRANSITIONS = ["Thanks. Next question.", "Okay, thank you. Here's the next one.", "Got it. Moving on."]
FOLLOW_UP_SYSTEM = ("You are an oral examiner. Ask exactly one short follow-up question, one sentence and under 25 words, "
                    "that asks the student to go deeper on their own answer to the current question. Do not evaluate, grade, "
                    "praise or correct the student. Do not give hints or reveal answers. Reply with the question only.")
REPHRASE_SYSTEM = ("Rephrase the exam question below in simpler words, one or two short sentences. Keep the same meaning. "
                   "Do not add hints, examples of the answer, or anything that gives the answer away. Reply with the question only.")
DEFAULT_CONFIG = {"course_id": "sample-sad", "exam_id": "oral-midterm", "mode": "oral_exam", "questions": 5,
                  "follow_up_policy": None, "max_follow_ups": None, "avatar_id": "shadow",
                  "question_order": "in_order", "time_limit_seconds": None,
                  "background_id": "none", "background_soft": False,
                  # student check-in: "class_list" checks name + JAC card number against the course's class list and
                  # limits attempts per exam; "off" lets anyone start (practice). Time allowed per session in minutes.
                  "identity_check": "off", "session_minutes": 30, "attempts_allowed": 1,
                  # how many times a student may throw away a recorded answer and record it again, per question
                  "redos_allowed": 1,
                  # whether the student sees what was heard (the transcript) during the exam. Off by default at the
                  # client's request: it distracts from the conversation. Students can still listen back and redo.
                  "show_transcript_to_student": False,
                  # how students answer: "hold" (hold the button or the space bar while talking) or "hands_free" (like a
                  # video call: the page listens during the student's turn and sends the answer after a pause)
                  "answer_style": "hold",
                  # auto-close (2026-11-11): an unfinished attempt with no activity for this many minutes is ended
                  # (0: never), and an optional close time (ISO, UTC) after which the exam is no longer open to
                  # students and attempts still in progress are ended. Enforced by sweep() and _load().
                  "idle_close_minutes": 60, "closes_at": None}
IDLE_CLOSE_MAX = 7 * 24 * 60     # a week, in minutes
EXAM_CLOSED = "The exam closed"
EXAM_CLOSED_FOR_STUDENTS = "This exam has closed. Ask your professor if you still need to take it."
ANSWER_STYLES = ("hold", "hands_free")
# Hands-free exams: a student can ask by voice to answer again ("wait, sorry, can I redo that one?"). The examiner
# steps back one turn, even if it already moved on, and the next answer replaces the earlier one. The earlier
# answer is kept, marked withdrawn, so the professor still sees it. Short replies only, so an answer that merely
# mentions "redo" (a database redo log) is not mistaken for a request.
_AGAIN = (r"(redo|re-do|re-?answer|start over|try again|try (that|it|this)( one)? again|answer (that|it|this)( one)? again"
          r"|say (that|it|this) again|do (that|it|this)( one)? (again|over))")
REDO_PATTERN = re.compile(r"\b(can|could|may) i (please )?(" + _AGAIN[1:-1] + r"|have another (try|go|shot))\b"
                          r"|\b(let me|i want to|i'?d like to|i wanna|i need to|i'?d rather) " + _AGAIN + r"\b"
                          r"|^\W*(wait\W+)?(sorry\W+)?(redo|re-do|start over|scratch that|take (that|it) back)\b")
REDO_LONGEST = 16
VOICE_REDO_LINE = "Of course. Go ahead whenever you're ready."
NO_REDO_LINE = "There are no redos left for that one, so your earlier answer stands."
NOTHING_TO_REDO_LINE = "Sure. Go ahead whenever you're ready."
# said once after the opening of a hands-free exam, so the student hears how to redo instead of reading a note
HANDS_FREE_REDO_TIP = "Anytime you'd like another try at an answer, just say, can I redo that one?"
REDO_ALLOWANCE = {1: "You can do that once per question.", 2: "You can do that twice per question.", 3: "You can do that three times per question."}
TIME_UP_LINE = "Time is up for this exam. Thank you. Your professor will review your answers."
RESUME_LINE = "Welcome back. Here is where we left off."
# how long a student has to review a recorded answer before it is submitted as it is (the answer clock is
# paused meanwhile); a redo is refused after this, plus a little grace for a slow connection
REVIEW_SECONDS = 30
REVIEW_GRACE_SECONDS = 5
PRIORITY_RANK = {"high": 0, "normal": 1, "low": 2}
BOX_AVATAR = "prof_duke"   # the default persona on the box profiles (contract section 8); the laptop keeps DEFAULT_CONFIG's
ACTIVE_WINDOW_SECONDS = 900   # an active session with no turn for this long was walked away from
FIXED_LINES = ["Let me bring us back to the question.", "That's okay.", "Sure.",   # spoken pieces of the redirect, skip and rephrase lines
               VOICE_REDO_LINE, NO_REDO_LINE, NOTHING_TO_REDO_LINE,   # and of a hands-free redo
               HANDS_FREE_REDO_TIP, *REDO_ALLOWANCE.values()]
FOLLOW_UP_FALLBACK = "Can you say a bit more about that, with an example?"
# a reply at least this long is a real attempt: when the router abstains under the "when vague" policy it moves on
# instead of asking a follow-up (saves a model call and a live voice line per turn)
ABSTAIN_LONG_WORDS = 40
CLOSING_FALLBACK = "Thank you. That's the end of the session."   # a bank with no closing line
# said when the student ends the exam from the screen before the last question: true to what happened, unlike the
# bank's closing line, which says every question was asked
EARLY_END_LINE = "Okay, we will stop here. Thank you. Your professor will review what you have said so far."
# Index cards mode: up to BOARD_SIZE face-down cards, one per visible bank question. The student flips any card,
# answers it, answers one follow-up on it, then picks the next card, until "questions per session" cards are done.
INDEX_CARDS = "index_cards"
BOARD_SIZE = 25
BOARD_OPENING = "There are {cards} index cards on the table. Pick any card to begin."
PICK_LINE = "Pick your next card."
PICK_AGAIN_LINE = "Pick any card that is still face down."
NOT_FLIPPED = "Pick a card to flip before you answer."
NOT_OPEN = "That exam is not open to students here. Go back and choose your exam from the list."
DEMO_STUDENT = {"first_name": "Demo", "last_name": "Student", "jac_number": "000000000"}
DRAFT_WAITING = "Submit or redo the answer you already recorded first."
DEMO_KEEP = 20                  # demo sessions held in memory at once; the oldest is dropped first
DEMO_ONLY_PROFESSOR = "Only a signed-in professor can open the student view as a demo."
STALE_TURN = "That answer was for an earlier question. The exam has already moved on, so it was not saved again."
STILL_PROCESSING = "Your answer is still being processed. Wait a moment, then send it again."
# an empty recording whose turn moved on while it was transcribed, kept for the professor against the question it was
# recorded for (nothing_heard, Codex council re-vote 4 "unheard-wrong-question"): refused as stale_turn all the same
STALE_UNHEARD_KEPT = ("That recording was for an earlier question and nothing was heard in it. The exam has already "
                      "moved on. The recording was kept for your professor.")
# a hands-free recording the speech gate never heard (gate_unheard) that speech recognition, asked for speech only, also
# heard nothing in: it may be quiet real speech the filter dropped (Codex council re-vote 3, "quiet-speech"), so it is
# kept and marked for the professor, on the time_up turn or in the session's "unheard" list
NO_SPEECH_CHECK = "no speech detected, listen to the recording"


class StaleTurn(ValueError):
    """A typed answer named a turn that is no longer the current one (HTTP 409, code stale_turn)."""


class ClosedNotSaved(ValueError):
    """A spoken answer for a session that is already closed, which could not be added to it (not the turn that was
    open at the close, no submission id, a late answer already added, past LATE_ANSWER_GRACE_SECONDS, or a review
    draft, which is never saved without the student's Submit): HTTP 400 with code exam_closed. Nothing was saved, so
    the page keeps the recording."""


# A spoken answer that reaches the engine after a close by request (End, the professor's End exam, the exam clock, the
# idle or exam-closed close) is still saved when it is for the turn that was open at the close (Codex council re-vote 3
# verifier, 2026-11-24): the edge buffers the whole recording before the gateway sees it, so on slow Wi-Fi End can
# arrive first and close the session with nothing in flight. How long after the close such an answer is still taken:
LATE_ANSWER_GRACE_SECONDS = 600
CLOSED_NOT_SAVED = ("This exam has already ended and that recording could not be added to it, so it was not saved. "
                    "It is kept in this window.")
LATE_NO_ANSWER = "(No answer before the exam ended.)"


class StillProcessing(RuntimeError):
    """A recording heard nothing while another upload of the same submission id is still running (HTTP 500, code
    still_processing): the page treats it as a lost reply and keeps the recording to send again."""


def _ms(since: float) -> int:
    """Whole milliseconds since a time.perf_counter() reading, never negative."""
    return max(0, round((time.perf_counter() - since) * 1000))


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def idle_reason(minutes: int) -> str:
    return f"Closed after {minutes} minute{'' if minutes == 1 else 's'} without activity"


def parse_close_time(value: Any) -> str | None:
    """The "Closes on" setting: None (no close time) or an ISO date and time with its offset, kept in UTC."""
    if value in (None, ""):
        return None
    try:
        when = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("Closes on must be a date and time.") from None
    if when.tzinfo is None:
        raise ValueError("Closes on must say its time zone.")
    return when.astimezone(timezone.utc).isoformat(timespec="seconds")


# Words that judge an answer. The examiner never says them about the student's answer (ROUTER_NOTE): a model's
# follow-up or rephrasing that opens with praise or a verdict ("Great answer! Can you...") loses that opening.
JUDGMENT = re.compile(r"\b(great|good|nice|excellent|correct|incorrect|right|wrong|perfect|well done|exactly|score|grade|impressive)\b",
                      re.IGNORECASE)


# A verdict joined to the question by punctuation ("Correct, can you give an example?", "Great answer - why?"), with
# an optional "but", "and" or "so" after it. Only at the very start, and only when punctuation follows, so "Right now,
# how many tables?" and "Exactly how would it work?" are left alone.
_VERDICT = (r"(?:(?:that'?s|that is|this is|it'?s|it is|you'?re|you are)\s+)?"
            r"(?:(?:absolutely|quite|very|really|totally|exactly|completely|mostly|partly|partially|not)\s+)?"
            r"(?:great|good|nice|excellent|correct|incorrect|right|wrong|perfect|well done|exactly|impressive|spot on|"
            r"yes|no|true|indeed|precisely|absolutely|close|almost|quite)"
            r"(?:\s+(?:answer|job|work|point|thinking|start|explanation|response|try|attempt|reasoning|observation|"
            r"example|thought|catch))?")
LEADING_VERDICT = re.compile(r"^\s*" + _VERDICT + r"\s*(?:[,;:]|\s+-+\s+|-+\s+)\s*(?:(?:but|and|so|then)\b,?\s*)?",
                             re.IGNORECASE)
# A question that judges the student's answer instead of asking about the subject ("Can you explain why that answer
# was wrong?", "Is your answer correct?", "Are you sure that is how a join works?"). A model-written line like this is
# replaced by the neutral fallback. The words must be about the student's answer: "Is that the right tool for this?"
# and "What goes wrong when two writers update the same row?" are not.
_THEIR = r"(?:your|that|this|the|my)\s+(?:previous\s+|last\s+|first\s+|earlier\s+|own\s+)?"
_ANSWER = r"(?:answer|response|reply|explanation|reasoning|solution|attempt|statement|guess)s?"
_VERDICT_WORD = (r"(?:wrong|incorrect|right|correct|mistaken|flawed|inaccurate|accurate|off|true|false|good|great|perfect|"
                 r"complete|incomplete|partial|vague|unclear|weak|solid|misguided|confused)")
JUDGES_ANSWER = re.compile("|".join([
    r"\b" + _THEIR + _ANSWER + r"\b[^?]{0,40}?\b(?:was|is|were|are|seems?|sounds?|looks?|went|goes|go|being)\b[^?]{0,15}?\b" + _VERDICT_WORD + r"\b",
    r"\b(?:is|was|are|were|isn'?t|wasn'?t)\s+(?:your|that|this)\s+" + _ANSWER + r"\s+(?:really\s+|actually\s+|fully\s+)?" + _VERDICT_WORD + r"\b",
    r"\b(?:is|was|isn'?t|wasn'?t)\s+(?:that|it|this)\s+(?:really\s+|actually\s+|entirely\s+|completely\s+)?(?:correct|right|wrong|incorrect|accurate|true)\s*\?",
    r"\b(?:wrong|incorrect|mistaken|inaccurate|flawed|right|correct|good|great)\s+(?:with|in|about)\s+(?:your|that|this)\s+" + _ANSWER + r"\b",
    r"\byou(?:'re| are| were)\s+(?:absolutely\s+|completely\s+|partly\s+|not\s+|quite\s+)?(?:wrong|right|correct|incorrect|mistaken)\b",
    r"\byou(?:'ve| have)?\s+(?:got|gotten)\b[^?,]{0,25}?\b(?:wrong|right|correct|incorrect|mistaken)\b",
    r"\b(?:where|what)\s+(?:did\s+)?you\s+(?:go|went|get|got)\s+(?:wrong|right)\b",
    r"\bare\s+you\s+(?:sure|certain)\b",
    r"\byour\s+(?:mistakes?|errors?)\b|\b(?:mistakes?|errors?)\s+(?:that\s+)?you(?:'ve)?\s+(?:made|make)\b",
    r"\b(?:correct|fix|improve|revise)\s+(?:your|that|this)\s+(?:" + _ANSWER + r"|mistakes?|errors?)\b",
    # "Can you explain why that isn't quite right?", "Do you see the flaw in your reasoning?", "Would you like to
    # reconsider your answer?", "What did you miss in the second step?"
    r"\b(?:that|this)\s+(?:isn'?t|is\s+not|wasn'?t|was\s+not)\s+(?:quite\s+|entirely\s+|completely\s+|fully\s+|really\s+)?"
    r"(?:right|correct|accurate|true|complete|it)\b",
    r"\b(?:flaws?|mistakes?|errors?|gaps?|holes?|weakness(?:es)?)\s+(?:in|with|of)\s+" + _THEIR
    + r"(?:" + _ANSWER + r"|logic|thinking|argument)\b",
    r"\b(?:reconsider|rethink|revisit|re-?examine|double-?check|recheck|change)\s+" + _THEIR + r"(?:" + _ANSWER
    + r"|logic|thinking|argument|position)\b",
    r"(?<!\bif )(?<!\bwhen )(?<!\bonce )\byou(?:'ve|\s+have)?\s+(?:missed|overlooked|forgot(?:ten)?|left\s+out|skipped)\b"
    r"|\bdid\s+you\s+(?:miss|overlook|forget|leave\s+out|skip)\b",
    r"\b(?:your|that|this)\s+misconceptions?\b",
]), re.IGNORECASE)

# A lead-in that praises or grades before the question clause ("That's a great point, how would it scale?", "Spot on!
# What would change?", "You're on the right track, how ...?"). A model-written line keeps only the question clause
# after it. "right" used for something else ("Right now", "a right join") is not praise, and a lead-in that opens
# with a preposition or "if" and does not speak to the student ("For a good index, how ...?", "With almost a million
# rows, how ...?") is context, not praise, so it stays.
LEAD_IN_PRAISE = re.compile(
    r"\b(?:great|good|nice|excellent|correct|incorrect|wrong|perfect|well\s+done|exactly|impressive|spot\s+on|nailed|"
    r"solid|brilliant|fantastic|awesome|wonderful|terrific|outstanding|superb|lovely|insightful|thoughtful|"
    r"on\s+(?:the\s+)?(?:right\s+|wrong\s+)?track|sounds?\s+(?:right|good|correct|reasonable)|makes?\s+sense|"
    r"fair\s+enough|almost\s+(?:there|right|correct)|not\s+quite|incomplete|partially|partly|mistaken|flawed|"
    r"i\s+agree|agreed|indeed|precisely|absolutely|"
    r"(?:interesting|valid|strong|fair|reasonable)\s+(?:point|answer|idea|thought|start)|"
    r"(?:so|very|pretty|quite|that'?s|you'?re)\s+close|close$|^\s*(?:very\s+|really\s+)?interesting$|thanks?|thank\s+you|"
    r"appreciate|your\s+(?:own\s+)?" + _ANSWER + r"\b[^,;:.!?]{0,30}?\b(?:was|is|seems|sounds|looks|felt|feels)\b|"
    r"right(?!\s+(?:now|away|after|before|then|to|of|side|hand|angle|join|outer|table|child|subtree|shift|click)))\b",
    re.IGNORECASE)
_CONTEXT_LEAD_IN = re.compile(r"^\s*(?:for|in|with|if|when|whenever|on|at|as|during|after|before|given|under|without|"
                              r"inside|within|across|between|from|once|unless|while)\b", re.IGNORECASE)
_TO_STUDENT = re.compile(r"\byou(?:r|'re|'ve)?\b", re.IGNORECASE)
_ASKS = r"(?:what|how|why|when|where|which|who|whom|whose|can|could|would|will|do|does|did|is|are|was|were|should)"
_CLAUSE_BREAK = re.compile(r"(?:[,;:.!]|\s*-+)\s+(?:(?:but|and|so|then|now)\b,?\s+)?(?=" + _ASKS + r"\b)",
                           re.IGNORECASE)


def drop_praise_lead_in(text: str) -> str:
    """Keep only the question clause of a line whose lead-in praises or grades ("That's a great point, how would it
    scale?" is asked as "How would it scale?"). The cut is at the first break before a question word whose lead-in
    praises, so "Good point, how would you handle it, and what about deletes?" keeps both of its questions. A
    neutral lead-in ("Right now, how ...?", "Tell me about the index. Why add it?") is left alone."""
    text = (text or "").strip()
    for _ in range(3):                           # "Thanks, that makes sense. Which ...?" may need more than one cut
        for brk in _CLAUSE_BREAK.finditer(text):
            lead = text[:brk.start()]
            if not LEAD_IN_PRAISE.search(lead):
                continue
            if _CONTEXT_LEAD_IN.match(lead) and not _TO_STUDENT.search(lead):
                continue
            rest = text[brk.end():].strip()
            text = rest[:1].upper() + rest[1:]
            break
        else:
            break
    return text


def strip_judgment(text: str) -> str:
    """Drop the leading sentences that judge (a JUDGMENT word) and are not questions, then a verdict joined to the
    first kept sentence by punctuation ("Correct, can you give an example?" is asked as "Can you give an example?").
    A sentence ending in "?" is never dropped whole ("Is that the right approach?" stays), and nothing after the
    first kept sentence is touched. A question that judges the answer itself is judges_answer's to catch."""
    parts = [part for part in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if part]
    while parts and not parts[0].endswith("?") and JUDGMENT.search(parts[0]):
        parts.pop(0)
    if parts:
        first = parts[0]
        for _ in range(3):                       # "Yes, exactly, what would ...?" has two verdicts in a row
            rest = LEADING_VERDICT.sub("", first, count=1)
            if rest == first or not rest.strip():
                break
            first = rest
        parts[0] = first[:1].upper() + first[1:]
    return " ".join(parts)


def judges_answer(text: str) -> bool:
    """True when a model-written line judges the student's answer ("Why was your explanation incorrect?")."""
    return bool(JUDGES_ANSWER.search(text or ""))


def follow_up_kind(question: dict[str, Any], policy: str | None = None) -> str:
    """The one place that reads a question's follow-up fields: "written" (its written follow-up is spoken, as a
    pre-rendered clip, also in script mode), "generated" (the model writes one from the answer and the probe hints;
    never in script mode) or "none". policy is the exam's follow_up_policy.

    The question's own mode is follow_up_mode; a bank saved before that field existed is read the old way (written
    text means written, else probe hints mean generated, else none). Text kept beside another mode (question_drafts
    keeps an old written follow-up when the professor switches to generated) is never spoken, and "written" with no
    text cannot be spoken. Under the "question_bank" policy only a configured follow-up is asked (written with text,
    or generated with a probe hint); under the other policies a question without one still gets a generated
    follow-up, as before; under "none" there is none."""
    if policy == "none":
        return "none"
    text = str(question.get("follow_up") or "").strip()
    hints = any(str(hint).strip() for hint in question.get("probe_hints") or [])
    mode = question.get("follow_up_mode") or ("written" if question.get("follow_up") else "generated" if question.get("probe_hints") else "none")
    if mode == "written" and text:
        return "written"
    if policy == "question_bank":
        return "generated" if mode == "generated" and hints else "none"
    return "generated"


def sentences(text: str) -> list[str]:
    parts = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part.strip()]
    return parts or [text.strip()]


def script_note(session: dict[str, Any]) -> str:
    switched = (session.get("runtime") or {}).get("switched")
    if switched:
        return f"switched before question {switched.get('question_number')}: {str(switched.get('reason', '')).replace('_', ' ')}"
    return "set when the session started"


def default_config() -> dict[str, Any]:
    """DEFAULT_CONFIG, with Professor Duke as the avatar on the box profiles."""
    return {**DEFAULT_CONFIG, **({"avatar_id": BOX_AVATAR} if sf_paths.box_like() else {})}


def bank_sentences(bank: dict[str, Any]) -> list[str]:
    """Every fixed sentence a bank can make the avatar say (opening, closing, visible questions, written
    follow-ups, transitions), split exactly the way _say speaks them, without repeats. The gateway
    pre-synthesizes these, and the clip builder renders one clip per sentence from this same list."""
    lines = [bank.get("opening", ""), bank.get("closing", CLOSING_FALLBACK), EARLY_END_LINE, *FIXED_LINES]
    lines += [q["text"] for q in bank.get("questions", []) if question_rules.usable(q)]  # any usable question may be drawn
    lines += [InterviewEngine._clean_question(q["follow_up"], FOLLOW_UP_FALLBACK, model_written=False)  # written follow-ups, as _follow_up speaks them
              for q in bank.get("questions", []) if follow_up_kind(q) == "written" and question_rules.usable(q)]
    lines += TRANSITIONS + [f"That's okay. {t}" for t in TRANSITIONS]
    # Index cards: the table's fixed lines, so picking the next card never waits on the voice
    visible = sum(1 for q in bank.get("questions", []) if question_rules.usable(q))
    lines += [BOARD_OPENING.format(cards=min(BOARD_SIZE, visible)), PICK_LINE, PICK_AGAIN_LINE]
    seen, out = set(), []
    for line in lines:
        for sentence in sentences(line):
            if sentence and sentence not in seen:
                seen.add(sentence)
                out.append(sentence)
    return out


class InterviewEngine:
    # how long a close by request (End, the professor's End exam, the idle or exam-closed close) waits for that
    # session's spoken-answer uploads still in flight: longer than the worst speech recognition expected on the box
    UPLOAD_WAIT_SECONDS = 90.0

    def __init__(self, root: Path, decider: DecisionModel, generate: Callable[[str, str, int], str],
                 speak: Callable[[int, str, bool], None], set_voice: Callable[[str, float, float], None],
                 log: Callable[[str, dict], None], catalog: Any, permutations: int = 1, moves: dict | None = None,
                 governor: Callable[[], dict] | None = None, backend_check: Callable[[], str | None] | None = None,
                 filler: Callable[[int], bool] | None = None) -> None:
        self.catalog = catalog
        found = sf_paths.resolve(root)
        self.bank_dir = found.banks
        self.session_dir = found.sessions
        self.config_path = found.interview_config
        from recordings import recording_root
        self.recording_dir = recording_root(root)
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.decider, self.generate, self.speak, self.set_voice = decider, generate, speak, set_voice
        # The professor's "Open student view" runs as a demo (2026-11-11): the session lives in this dict only.
        # _save never writes it (no session file, no transcript, no database row, no recording), it never counts
        # as an attempt or touches a class list, and nothing about it reaches the event log.
        self.demo_sessions: dict[str, dict[str, Any]] = {}

        def quiet_log(kind: str, data: dict) -> None:
            if isinstance(data, dict) and str(data.get("session", "")) in self.demo_sessions:
                return
            log(kind, data)
        self.log = quiet_log
        # optional hooks from the gateway: the governor's settings at session start (script mode, model),
        # a backend check that names a fault or returns None, and the pre-rendered "Okay." before a live follow-up
        self.governor, self.backend_check, self.filler = governor, backend_check, filler
        self.permutations = permutations
        self.priors: dict[tuple, dict[str, float]] = {}
        # pixel avatars: the local model picks a preset move per line (presentation only, never a grade)
        moves = moves or {}
        self.mover = MoveChooser(decider, timeout=float(moves.get("timeout_seconds", 1.5)),
                                 abstain_below=float(moves.get("abstain_below", 0.30)), log=log,
                                 use_assist=bool(moves.get("use_assist", True)))
        self.moves_enabled = bool(moves.get("enabled", True))
        self.lock = threading.RLock()
        # Issued only after consent and check-in. Reopening the exam rotates its
        # playback credential. Secrets stay in process memory and never enter transcripts.
        self.audio_grants: dict[str, tuple[str, float]] = {}
        self.activity: dict[str, float] = {}   # id -> time.monotonic() of the last save, for sessions still active
        # recorded answers waiting for the student to press Submit or Redo, one per session. Kept in memory
        # only: a redone recording is never written to disk, and a draft that is never submitted is never saved.
        self.drafts: dict[str, dict[str, Any]] = {}
        # spoken-answer uploads still running, by (session id, submission id): how many requests carry that id now.
        # nothing_heard reads it so a resend that hears nothing cannot release a recording whose first upload may
        # still hold a draft or save an answer (council runtime-answers minor, 2026-11-24)
        self.uploads: dict[tuple[str, str], int] = {}
        # when each of those keys went in flight (time.monotonic()), and the condition, on the engine lock, that every
        # upload's end notifies: a close by request waits on it for that session's uploads (Codex re-vote 3,
        # "end-discards", 2026-11-24), so an answer the gateway already received saves its turn before the close
        self.upload_started: dict[tuple[str, str], float] = {}
        self.uploads_done = threading.Condition(self.lock)
        # student check-in (controller/identity.py): class lists per course, attempts per exam, failed-try limits
        # the clock the auto-close check reads (a test sets a fake one); sweep() ends stale attempts
        self.clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
        self.class_lists = ClassLists(root, log)
        self.attempts = Attempts(root)
        self.tries = TryLimiter()

    # ---------------------------------------------------------------- question banks
    def banks(self) -> list[dict[str, Any]]:
        rows = []
        for path in sorted(self.bank_dir.glob("*.json")):
            try:
                bank = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            rows.append({"id": bank.get("id", path.stem), "title": bank.get("title", path.stem), "mode": bank.get("mode", "interview"),
                         "sample": bool(bank.get("sample")), "questions": len(bank.get("questions", [])),
                         # the professor account that owns it (ownership.py); none: the legacy owner
                         **({"owner": bank["owner"]} if bank.get("owner") is not None else {})})
        return rows

    def bank(self, bank_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", bank_id or ""):
            raise ValueError("bad bank id")
        return json.loads((self.bank_dir / f"{bank_id}.json").read_text(encoding="utf-8"))

    def save_bank(self, data: dict[str, Any], owner: int | None = None) -> dict[str, Any]:
        with self.lock:
            return self._save_bank(data, owner)

    def _save_bank(self, data: dict[str, Any], owner: int | None = None) -> dict[str, Any]:
        """owner: the professor account recorded on a NEW bank (ownership.py). A saved bank keeps its owner."""
        bank_id = str(data.get("id", "")).strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", bank_id):
            raise ValueError("Bank id must be lowercase letters, digits and dashes.")
        try:
            kept = json.loads((self.bank_dir / f"{bank_id}.json").read_text(encoding="utf-8")).get("owner")
        except (OSError, ValueError, AttributeError):
            kept = owner
        questions = []
        for index, question in enumerate(data.get("questions", [])[:60], 1):
            text = str(question.get("text", "")).strip()[:600]
            if not text:
                continue
            hints = [str(hint).strip()[:200] for hint in question.get("probe_hints", []) if str(hint).strip()][:6]
            questions.append({"id": str(question.get("id") or f"q{index}")[:24], "topic": str(question.get("topic", "")).strip()[:80],
                              "text": text, "probe_hints": hints, "hidden": bool(question.get("hidden", False)),
                              "priority": question.get("priority") if question.get("priority") in PRIORITY_RANK else "normal",
                              # optional: a written follow-up, points a strong answer covers (professor only), where it came from
                              **question_extras(question)})
        if not questions:
            raise ValueError("A bank needs at least one question.")
        bank = {"id": bank_id, "title": str(data.get("title") or bank_id).strip()[:120],
                "mode": data.get("mode") if data.get("mode") in {m["id"] for m in self.catalog_modes()} else "oral_exam",
                "sample": bool(data.get("sample", False)), "notes": str(data.get("notes", "")).strip()[:600],
                "follow_up_policy": data.get("follow_up_policy") if data.get("follow_up_policy") in ("none", "when_vague", "one_per_question") else "when_vague",
                "max_follow_ups": max(0, min(2, int(data.get("max_follow_ups", 1)))),
                "opening": str(data.get("opening") or "Hi, thanks for joining. Let's begin.").strip()[:600],
                "closing": str(data.get("closing") or "That's all of my questions. Thank you.").strip()[:600],
                "questions": questions, "updated": now(), **({"owner": kept} if kept is not None else {})}
        sf_paths.atomic_write_text(self.bank_dir / f"{bank_id}.json", json.dumps(bank, indent=2, ensure_ascii=False))
        self.log("interview_bank_saved", {"bank": bank_id, "questions": len(questions)})
        return bank

    def new_bank(self, bank_id: str, title: str, mode: str, owner: int | None = None) -> None:
        """An empty bank for a newly created exam (one bank per exam), owned like the exam's course. A bank that
        is already there is left as it is, and only its own owner may get it for a new exam: catalog.save_exam
        picks a free id first, so the refusal here is the backstop."""
        path = self.bank_dir / f"{bank_id}.json"
        if path.exists():
            try:
                kept = json.loads(path.read_text(encoding="utf-8")).get("owner")
            except (OSError, ValueError, AttributeError):
                kept = object()
            if kept != owner:
                raise ValueError("That question bank id is already in use. Pick a different exam id.")
            return
        self.save_bank({"id": bank_id, "title": title, "mode": mode, "follow_up_policy": "when_vague", "max_follow_ups": 1,
                        "opening": "Hi, thanks for joining. I'll ask you a few questions. Take your time and answer out loud. Your professor does all of the grading.",
                        "closing": "That was the last question. Thank you. Your professor will review this session.",
                        "questions": [{"id": "q1", "topic": "", "text": question_rules.PLACEHOLDER_TEXT}]}, owner)

    def catalog_modes(self) -> list[dict[str, Any]]:
        from catalog import MODES
        return MODES

    # ---------------------------------------------------------------- the professor's active setup
    def get_config(self) -> dict[str, Any]:
        try:
            stored = json.loads(self.config_path.read_text(encoding="utf-8"))
            if not isinstance(stored, dict):
                raise ValueError("the saved setup is not a JSON object")
        except FileNotFoundError:
            stored = {}                 # no setup saved yet: the defaults, and nothing to report
        except (OSError, ValueError) as exc:
            stored = {}
            if not getattr(self, "_config_unreadable_logged", False):
                # the file exists but cannot be read: say so once, because the defaults silently replace the
                # professor's setup until it is saved again
                self._config_unreadable_logged = True
                self.log("interview_config_unreadable", {"error_type": type(exc).__name__})
        config = {**default_config(), **{k: v for k, v in stored.items() if k in DEFAULT_CONFIG}}
        try:
            self.catalog.avatar(str(config["avatar_id"]))
        except ValueError:
            # the stored avatar is not offered here (Professor Duke on a laptop without his folder, or an avatar
            # that was deleted): the profile's default avatar keeps the student page working
            config["avatar_id"] = default_config()["avatar_id"]
        return config

    def set_config(self, data: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            return self._set_config(data)

    def _set_config(self, data: dict[str, Any]) -> dict[str, Any]:
        config = self._checked(self.get_config(), data)
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        sf_paths.atomic_write_text(self.config_path, json.dumps(config, indent=2))
        return config

    def _checked(self, config: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
        """config with the settings in data applied, each one checked. Nothing is saved."""
        config = dict(config)
        if "course_id" in data or "exam_id" in data:
            course_id = str(data.get("course_id", config["course_id"]))
            exam_id = str(data.get("exam_id", config["exam_id"]))
            self.catalog.find_exam(course_id, exam_id)  # raises if it does not exist
            config["course_id"], config["exam_id"] = course_id, exam_id
        if data.get("mode") in {m["id"] for m in self.catalog_modes()}:
            config["mode"] = data["mode"]
        if "questions" in data:
            config["questions"] = max(1, min(60, int(data["questions"])))
        if data.get("follow_up_policy") in ("none", "when_vague", "one_per_question", None):
            config["follow_up_policy"] = data.get("follow_up_policy", config["follow_up_policy"])
        if "max_follow_ups" in data:
            config["max_follow_ups"] = None if data["max_follow_ups"] is None else max(0, min(2, int(data["max_follow_ups"])))
        if "avatar_id" in data:
            self.catalog.avatar(str(data["avatar_id"]))  # raises if it does not exist
            config["avatar_id"] = str(data["avatar_id"])
        if "background_id" in data:
            value = str(data["background_id"] or "none")
            if value != "none":
                self.catalog.background(value)  # raises if it does not exist
            config["background_id"] = value
        if "background_soft" in data:
            config["background_soft"] = bool(data["background_soft"])
        if data.get("identity_check") in ("off", "class_list"):
            config["identity_check"] = data["identity_check"]
        if "session_minutes" in data:
            value = data["session_minutes"]
            config["session_minutes"] = None if value in (None, "", 0) else max(5, min(240, int(value)))
        if "attempts_allowed" in data:
            config["attempts_allowed"] = max(1, min(5, int(data["attempts_allowed"])))
        if data.get("question_order") in ("in_order", "random"):
            config["question_order"] = data["question_order"]
        if "redos_allowed" in data:
            config["redos_allowed"] = max(0, min(3, int(data["redos_allowed"] or 0)))
        if "show_transcript_to_student" in data:
            config["show_transcript_to_student"] = data["show_transcript_to_student"] is True
        if data.get("answer_style") in ANSWER_STYLES:
            config["answer_style"] = data["answer_style"]
        if "time_limit_seconds" in data:
            value = data["time_limit_seconds"]
            config["time_limit_seconds"] = None if value in (None, "", 0) else max(15, min(1800, int(value)))
        if "idle_close_minutes" in data:
            value = data["idle_close_minutes"]
            config["idle_close_minutes"] = 0 if value in (None, "") else max(0, min(IDLE_CLOSE_MAX, int(value)))
        if "closes_at" in data:
            config["closes_at"] = parse_close_time(data["closes_at"])
        return config

    # ---------------------------------------------------------------- the student picks the course and exam
    # The station still has ONE saved Setup. A student may take any exam that is open to students: the session then
    # runs that exam with the settings the exam carries (its "preset" in courses.json), and the saved Setup's value
    # for every setting the exam carries none for. The exam the professor saved in Setup runs exactly as saved.
    def _open_exams(self) -> list[tuple[dict[str, Any], dict[str, Any], int]]:
        """(course, exam, usable questions) for every exam a student may take: at least one usable question, a
        course that is not hidden, and an exam not closed to students ("open_to_students": false in courses.json;
        an exam without the flag is open)."""
        rows = []
        station = self.get_config()
        for course in self.catalog.courses():
            if course.get("hidden") is True:
                continue
            for exam in course.get("exams", []):
                if exam.get("open_to_students", True) is not False and int(exam.get("visible_questions") or 0) > 0:
                    if self._closed(self._exam_config(station, course, exam)):
                        continue                    # past its "Closes on" time: no longer open to students
                    rows.append((course, exam, int(exam["visible_questions"])))
        return rows

    # ---------------------------------------------------------------- auto-close (2026-11-11)
    def _closed(self, config: dict[str, Any], at: datetime | None = None) -> bool:
        """True when the exam these settings belong to is past its "Closes on" time."""
        closes = config.get("closes_at")
        if not closes:
            return False
        try:
            return (at or self.clock()) >= datetime.fromisoformat(closes)
        except (TypeError, ValueError):
            return False

    def _session_config(self, session: dict[str, Any]) -> dict[str, Any]:
        """The settings the session's exam runs with today (its preset over the saved Setup)."""
        station = self.get_config()
        try:
            course, exam = self.catalog.find_exam((session.get("course") or {}).get("id", ""), (session.get("exam") or {}).get("id", ""))
        except (ValueError, KeyError, TypeError):
            return station
        return self._exam_config(station, course, exam)

    def _stale_reason(self, session: dict[str, Any], at: datetime) -> str | None:
        """Why an active attempt must be ended now: the exam closed, or no activity for too long. None: keep it."""
        if session.get("status") != "active" or session.get("selftest"):
            return None
        config = self._session_config(session)
        if self._closed(config, at):
            return EXAM_CLOSED
        minutes = int(config.get("idle_close_minutes") or 0)
        try:
            last = datetime.fromisoformat(session.get("updated") or session["created"])
        except (KeyError, TypeError, ValueError):
            return None
        if minutes > 0 and at - last >= timedelta(minutes=minutes):
            return idle_reason(minutes)
        return None

    def _auto_close(self, session: dict[str, Any], at: datetime | None = None) -> bool:
        """End a stale attempt the way the end reason machinery ends any exam: status done, ended with a reason,
        everything answered so far kept. Nothing is spoken (the student is not there). True when it was ended."""
        reason = self._stale_reason(session, at or self.clock())
        if reason is None:
            return False
        if self._upload_running(session["id"]):    # an upload in flight is activity: it saves its turn first, and
            self.log("interview_auto_close_deferred", {"session": session["id"]})  # the next sweep or touch closes
            return False
        self.drafts.pop(session["id"], None)          # a recording never submitted is never saved
        opened = self._open_turn(session)
        session["status"] = "done"
        session["ended"] = {"at": now(), "reason": reason, **opened}
        self._save(session)
        self.log("interview_auto_closed", {"session": session["id"], "reason": reason})
        return True

    def sweep(self) -> int:
        """End every stale attempt (gateway start, and whenever sessions are listed or started). The number ended."""
        ended = 0
        at = self.clock()
        with self.lock:
            for path in sorted(self.session_dir.glob("*.json")):
                try:
                    session = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if isinstance(session, dict) and session.get("status") == "active" and "id" in session:
                    try:
                        ended += self._auto_close(session, at)
                    except (OSError, ValueError, KeyError) as exc:
                        self.log("auto_close_error", {"error_type": type(exc).__name__})
            for session in list(self.demo_sessions.values()):
                ended += self._auto_close(session, at)
        return ended

    def student_exams(self) -> dict[str, Any]:
        """The exams a student may choose from, and which one the professor's saved Setup points at."""
        station = self.get_config()
        modes = {m["id"]: m for m in self.catalog_modes()}
        exams = []
        for course, exam, visible in self._open_exams():
            config = self._exam_config(station, course, exam)
            mode = modes.get(config["mode"], self.catalog_modes()[0])
            cards = mode["id"] == INDEX_CARDS
            exams.append({"course_id": course["id"], "course_title": course["title"], "course_code": course.get("code", ""),
                          "exam_id": exam["id"], "exam_title": exam["title"], "mode": mode["id"], "mode_label": mode["label"],
                          "answer_style": config["answer_style"],
                          "questions": min(config["questions"], visible, BOARD_SIZE if cards else visible),
                          "current": course["id"] == station["course_id"] and exam["id"] == station["exam_id"]})
        return {"exams": exams, "current": {"course_id": station["course_id"], "exam_id": station["exam_id"]}}

    def _exam_config(self, station: dict[str, Any], course: dict[str, Any], exam: dict[str, Any]) -> dict[str, Any]:
        """The settings one exam runs with. The exam saved in Setup: the saved Setup, unchanged. Any other exam:
        its own mode and preset on top of the saved Setup. A preset value this machine cannot offer (an examiner
        or a background that is not here) is left at the saved Setup's value, as Use these settings does."""
        if course["id"] == station["course_id"] and exam["id"] == station["exam_id"]:
            return dict(station)
        # "Closes on" belongs to the exam it was set for: the saved Setup's close time is not passed on to the
        # other exams (an exam's own preset may carry one)
        config = {**station, "course_id": course["id"], "exam_id": exam["id"], "closes_at": None}
        preset = exam.get("preset") if isinstance(exam.get("preset"), dict) else {}
        ready = {m["id"] for m in self.catalog_modes() if m.get("ready")}
        for key, value in {"mode": exam.get("mode"), **preset}.items():
            if key not in DEFAULT_CONFIG or key in ("course_id", "exam_id") or (key == "mode" and value not in ready):
                continue
            try:
                config = self._checked(config, {key: value})
            except (ValueError, TypeError):
                continue
        return config

    def config_for(self, choice: Any = None) -> dict[str, Any]:
        """The settings for the exam a student chose ({"course_id", "exam_id"}), or the saved Setup with no choice."""
        station = self.get_config()
        if choice in (None, ""):
            return station
        if not isinstance(choice, dict):
            raise ValueError(NOT_OPEN)
        wanted = (str(choice.get("course_id", "")), str(choice.get("exam_id", "")))
        for course, exam, _visible in self._open_exams():
            if (course["id"], exam["id"]) == wanted:
                return self._exam_config(station, course, exam)
        raise ValueError(NOT_OPEN)

    @staticmethod
    def _selftest_bank() -> dict[str, Any]:
        return json.loads((Path(__file__).resolve().parents[1] / "config/question-banks/sample-oral-exam.json").read_text(encoding="utf-8"))

    @staticmethod
    def _selftest_config() -> dict[str, Any]:
        return {**DEFAULT_CONFIG, "avatar_id": BOX_AVATAR, "questions": 3, "identity_check": "off",
                "session_minutes": None, "follow_up_policy": "none", "redos_allowed": 0}

    def setup(self, selftest: bool = False, choice: Any = None, config: dict[str, Any] | None = None) -> dict[str, Any]:
        """The active setup, resolved for the student view: titles, mode, avatar and counts. choice: the exam a
        student picked (config_for); config: settings that were already resolved."""
        config = self._selftest_config() if selftest else config if config is not None else self.config_for(choice)
        if selftest:
            if self.has_active_session():
                raise ValueError("Finish the active exam before running the setup self-test.")
            bank = self._selftest_bank()
            course = {"id": "setup-selftest", "title": "Setup self-test", "code": "TEST"}
            exam = {"id": "setup-selftest", "title": "Setup sample exam", "bank_id": bank["id"]}
        else:
            course, exam = self.catalog.find_exam(config["course_id"], config["exam_id"])
            bank = self.bank(exam["bank_id"])
        visible = [q for q in bank.get("questions", []) if question_rules.usable(q)]  # the placeholder is not a question
        mode = next((m for m in self.catalog_modes() if m["id"] == config["mode"]), self.catalog_modes()[0])
        avatar = self.catalog.avatar(config["avatar_id"])
        self._prewarm_moves(avatar)  # the student page just asked for the setup: calibrate the move picker now
        revision = hashlib.sha256(json.dumps({"config": config, "bank": bank, "avatar": avatar}, sort_keys=True).encode("utf-8")).hexdigest()
        return {"revision": revision, "course": {"id": course["id"], "title": course["title"], "code": course.get("code", "")},
                "exam": {"id": exam["id"], "title": exam["title"], "bank_id": exam["bank_id"]},
                "mode": mode, "sample": bool(bank.get("sample")),
                # questions per session; for index cards, cards to answer, which the table's size also caps
                "questions": min(config["questions"], len(visible), BOARD_SIZE if mode["id"] == INDEX_CARDS else len(visible)),
                # index cards: how many cards the table holds and how many questions are missing for a full 5 x 5 table
                **({"board_size": min(BOARD_SIZE, len(visible)), "board_missing": max(0, BOARD_SIZE - len(visible))}
                   if mode["id"] == INDEX_CARDS else {}),
                "question_order": config["question_order"], "time_limit_seconds": config["time_limit_seconds"],
                "redos_allowed": config["redos_allowed"], "show_transcript_to_student": config["show_transcript_to_student"],
                "answer_style": config["answer_style"],
                "avatar": {"id": avatar["id"], "name": avatar["name"], "render": avatar.get("render", "static"),
                           "backend_avatar_id": avatar.get("backend_avatar_id"), "image_url": f"/gw/catalog/avatar/image?id={avatar['id']}",
                           "status": avatar.get("status", "ready"), "cutout": self.catalog.has_cutout(avatar), **self._disclosure_flags(avatar)},
                # the picture behind the examiner (None: the plain stage), and whether it is softly blurred
                "background": self.catalog.background_public(config["background_id"]),
                "background_soft": bool(config["background_soft"]),
                "identity_check": config["identity_check"], "session_minutes": config["session_minutes"]}

    @staticmethod
    def _disclosure_flags(avatar: dict[str, Any]) -> dict[str, Any]:
        """What the student page needs for the on-screen "AI-generated" label (box contract section 8): the
        avatar's own disclosure text, an explicit disclosure false (which turns the label off even for a synthetic
        persona), and the synthetic flag itself. Absent for an avatar whose entry carries none of them, so a real
        person's avatar is never labelled."""
        flags: dict[str, Any] = {}
        disclosure = avatar.get("disclosure")
        if isinstance(disclosure, str) and disclosure.strip():
            flags["disclosure"] = disclosure
        elif disclosure is False:
            flags["disclosure"] = False
        if "synthetic" in avatar:
            flags["synthetic"] = avatar["synthetic"] is True
        return flags

    def _pick_questions(self, bank: dict[str, Any], count: int, order: str) -> list[dict[str, Any]]:
        visible = [q for q in bank.get("questions", []) if question_rules.usable(q)]
        if order == "random":
            groups: dict[int, list] = {}
            for question in visible:
                groups.setdefault(PRIORITY_RANK.get(question.get("priority", "normal"), 1), []).append(question)
            visible = []
            for rank in sorted(groups):
                random.shuffle(groups[rank])
                visible.extend(groups[rank])  # high priority first, shuffled within each priority
        return visible[:count]

    # ---------------------------------------------------------------- sessions
    def _path(self, session_id: str) -> Path:
        if not SESSION_ID.fullmatch(session_id or ""):
            raise ValueError("bad session id")
        return self.session_dir / f"{session_id}.json"

    def exists(self, session_id: str) -> bool:
        """True when a saved session (or a demo session in memory) has this id. An id of the wrong shape is unknown."""
        if session_id in self.demo_sessions:
            return True
        try:
            return self._path(session_id).is_file()
        except ValueError:
            return False

    def _load(self, session_id: str) -> dict[str, Any]:
        """The session, after the auto-close check: a stale attempt someone touches is ended first. The read, the
        check and the auto-close's save happen under one hold of the engine lock (an RLock, so a caller that holds it
        already is fine): a read taken before the lock could be saved back by the auto-close over an answer another
        request saved in between, which Codex reproduced (council re-vote 4, "autoclose-snapshot", 2026-11-24)."""
        with self.lock:
            if session_id in self.demo_sessions:
                session = self.demo_sessions[session_id]
            else:
                session = json.loads(self._path(session_id).read_text(encoding="utf-8"))
            if session.get("status") == "active":
                self._auto_close(session)
            return session

    def _save(self, session: dict[str, Any]) -> None:
        # The 2 GB admission checks are at the entry points (start, answer, flip, a recording). Here only a small
        # reserve is asked for: _save runs after the examiner has already spoken the next line, so refusing at
        # this point lost the student's answer.
        if session.get("demo"):             # the professor's demo: kept in memory only, never persisted
            session["updated"] = now()
            self.demo_sessions[session["id"]] = session
            while len(self.demo_sessions) > DEMO_KEEP:
                self.demo_sessions.pop(next(iter(self.demo_sessions)))
            return
        require_space(self.session_dir, reserve=50 * 10**6)
        session["updated"] = now()
        path = self._path(session["id"])
        sf_paths.atomic_write_text(path, json.dumps(session, indent=2, ensure_ascii=False))
        if getattr(self.catalog, "course_db", None) is not None:
            import store
            try:
                store.save_attempt(self.catalog.course_db, session, self.recording_dir)
            except Exception as exc:
                # The JSON file above is the record. No database problem of any kind may fail a student's turn;
                # the next save, or sprintforge db-backfill, copies the attempt again.
                self.log("attempt_database_sync_pending", {"error_type": type(exc).__name__})
        path.with_suffix(".md").write_text(self.export_markdown(session["id"], session), encoding="utf-8")
        if session.get("status") == "active":
            self.activity[session["id"]] = time.monotonic()
        else:
            self.activity.pop(session["id"], None)

    def has_active_session(self) -> bool:
        """True while a session this engine saved is active and was touched within ACTIVE_WINDOW_SECONDS."""
        cutoff = time.monotonic() - ACTIVE_WINDOW_SECONDS
        return any(stamp >= cutoff for stamp in list(self.activity.values()))

    def _say(self, session: dict[str, Any], kind: str, text: str, first: bool, clip: bool = True,
             interrupt: bool | None = None) -> None:
        """Record an avatar line and speak it sentence by sentence. The gateway plays a sentence's
        pre-rendered clip when one exists; clip=False skips that lookup for text the model wrote from the
        student's answer (it is never in the clip cache). `interrupt` (default: `first`) cuts off whatever
        the avatar is still saying."""
        turn = {"t": now(), "speaker": "avatar", "kind": kind, "question_id": self._current_id(session), "text": text}
        session["turns"].append(turn)
        # the first line of each run of avatar lines gets a move; it is chosen while the speech is queued
        waiter = self._begin_move(session, kind, text) if first else None
        interrupt = first if interrupt is None else interrupt
        if session.get("backend_session"):
            for index, sentence in enumerate(sentences(text)):
                self.speak(int(session["backend_session"]), sentence, interrupt and index == 0, clip=clip)
        if waiter is not None:
            turn.update(waiter())

    def _prewarm_moves(self, avatar: dict[str, Any]) -> None:
        if self.moves_enabled and avatar.get("render") == "pixel":
            try:
                moves = self.catalog.pixel_moves(avatar["id"])
            except (OSError, ValueError, KeyError):
                return
            if moves:
                self.mover.prewarm(moves)

    def _begin_move(self, session: dict[str, Any], kind: str, text: str):
        if not self.moves_enabled or (session.get("avatar") or {}).get("render") != "pixel":
            return None
        try:
            moves = self.catalog.pixel_moves(session["avatar"]["id"])
        except (OSError, ValueError, KeyError) as exc:
            self.log("avatar_move_error", {"error": str(exc)[:200]})
            return None
        return self.mover.begin(kind, session.get("_route_label"), text, moves, use_model=not session.get("script_mode")) if moves else None

    @staticmethod
    def _current_id(session: dict[str, Any]) -> str | None:
        board = session.get("board")
        if board is not None and board.get("current") is None:
            return None  # index cards: between cards, nothing is being asked
        ids = session["question_ids"]
        return ids[session["cursor"]] if session["cursor"] < len(ids) else None

    @staticmethod
    def _choosing(session: dict[str, Any]) -> bool:
        """Index cards only: the board is waiting for the student to flip a card."""
        board = session.get("board")
        return board is not None and board.get("current") is None and session.get("status") == "active"

    def _question(self, session: dict[str, Any]) -> dict[str, Any] | None:
        current = self._current_id(session)
        return next((q for q in session["questions"] if q["id"] == current), None)

    def start(self, backend_session: int | None, student_label: str, consent: dict, student: dict | None = None,
              setup_revision: str | None = None, *, browser_audio: bool = False, exam: Any = None,
              demo: bool = False) -> dict[str, Any]:
        """demo: the professor's student view (the gateway passes it only for a signed-in professor). The session is
        kept in memory only: no file, transcript, recording, database row, attempt or class-list check."""
        from consent import validate_consent
        consent_record = validate_consent(consent)
        consent_record["at"] = consent_record["confirmed_at"]
        with self.lock:  # the check, the attempt count and the new session happen together: two tabs cannot both start
            if not demo:
                require_space(self.session_dir)
            chosen = self.config_for(exam)       # the exam the student picked, or the saved Setup
            if setup_revision is not None and setup_revision != self.setup(config=chosen)["revision"]:
                raise ValueError("The professor changed this exam setup. Review the updated preview before starting.")
            if not demo and self._closed(chosen):
                raise ValueError(EXAM_CLOSED_FOR_STUDENTS)
            if demo:
                try:
                    shown = self.validate_student(student)
                except ValueError:
                    shown = dict(DEMO_STUDENT)
                return self._with_audio_grant(self._start_new(backend_session, consent_record, shown,
                                                              {"method": "none", "checked_at": now()}, chosen, demo=True),
                                              browser_audio)
            student, identity, config = self._check_in(student, chosen)
            if identity["method"] == "class_list":
                resumable, used, allowed = self._attempt_state(config, student["jac_number"])
                if resumable is not None:
                    return self._with_audio_grant(self._resume(resumable, backend_session, consent_record), browser_audio)
                if used >= allowed:
                    raise ValueError(ALREADY_TAKEN)
            return self._with_audio_grant(self._start_new(backend_session, consent_record, student, identity, config), browser_audio)

    def _with_audio_grant(self, state: dict, enabled: bool) -> dict:
        now_mono = time.monotonic()
        self.audio_grants = {sid: value for sid, value in self.audio_grants.items() if value[1] > now_mono}
        self.audio_grants.pop(state["session_id"], None)
        if enabled:
            token = secrets.token_urlsafe(32)
            # Timed exams may last four hours. An untimed exam renews this idle lease on playback.
            self.audio_grants[state["session_id"]] = (token, now_mono + 8 * 3600)
            return {**state, "audio_token": token}
        return state

    def student_audio_line(self, session_id: str, token: str, turn: int) -> str:
        with self.lock:
            grant = self.audio_grants.get(session_id)
            now_mono = time.monotonic()
            if (not grant or now_mono >= grant[1] or not isinstance(token, str) or not token.isascii()
                    or not secrets.compare_digest(grant[0], token)):
                raise PermissionError("Start or resume this exam to play its audio.")
            session = self._load(session_id)
            turns = session["turns"]
            if type(turn) is not int or turn != len(turns) or not turns or turns[-1]["speaker"] != "avatar":
                raise ValueError("The examiner has moved to another turn.")
            # A resume response speaks only the new welcome-back line.
            text = turns[-1]["text"] if turns[-1]["kind"] == "resume" else self._public(session)["utterance"]
            if not text:
                raise ValueError("The current turn has no examiner audio.")
            if session["status"] == "active":
                self.audio_grants[session_id] = (token, now_mono + 8 * 3600)
            return text

    def start_selftest(self, backend_session, consent_record) -> dict[str, Any]:
        from consent import validate_consent
        consent_record = validate_consent(consent_record)
        consent_record["at"] = consent_record["confirmed_at"]
        with self.lock:
            if self.has_active_session():
                raise ValueError("Finish the active exam before running the setup self-test.")
            return self._start_new(backend_session, consent_record,
                {"first_name": "Setup", "last_name": "Selftest", "jac_number": "000000000"},
                {"method": "none", "checked_at": now()}, self._selftest_config(), selftest=True)

    def _start_new(self, backend_session, consent_record, student, identity, config, selftest=False, demo=False) -> dict[str, Any]:
        student_label = f"{student['first_name']} {student['last_name']}"
        setup = self.setup(selftest=selftest, config=config)
        bank = self._selftest_bank() if selftest else self.bank(setup["exam"]["bank_id"])
        mode = setup["mode"]
        cards = mode["id"] == INDEX_CARDS and not selftest
        # index cards: every visible question (up to 25) is a card on the board; "questions" is how many to answer.
        # The cards always land in random places, a new deal each session, whatever order the list was uploaded in.
        # With more than 25 questions, high-priority ones are kept on the table first (the random order's rule).
        if cards:
            questions = self._pick_questions(bank, BOARD_SIZE, "random")
            random.shuffle(questions)
        else:
            questions = self._pick_questions(bank, config["questions"], config["question_order"])
        if not questions:
            raise ValueError("This exam has no visible questions yet. Add or unhide some in Question banks.")
        avatar = self.catalog.avatar(config["avatar_id"])
        runtime = self._runtime()
        owner = None                  # the professor account that owns the exam's course (ownership.py)
        if not selftest:
            try:
                owner = self.catalog.find_exam(setup["course"]["id"], setup["exam"]["id"])[0].get("owner")
            except (ValueError, KeyError, AttributeError):
                owner = None
        session = {
            # the id is all a student route asks for, so it is unguessable: 128 random bits after the start time
            "id": datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(16),
            "created": now(), "updated": now(), "status": "active",
            "student_label": student_label,
            "student": student,
            "identity": identity,  # how the student was checked in; facial recognition will add a second method
            "time_allowed_minutes": config["session_minutes"],
            "deadline": (datetime.now(timezone.utc) + timedelta(minutes=config["session_minutes"])).isoformat(timespec="seconds") if config["session_minutes"] else None,
            "consent": consent_record,
            "course": setup["course"], "exam": setup["exam"],
            "bank": {"id": bank["id"], "title": setup["exam"]["title"], "mode": mode["id"], "sample": bool(bank.get("sample"))},
            "mode": {**mode, "note": None if mode["ready"] else f"{mode['label']} is a placeholder and runs like an oral exam for now."},
            "avatar": {"id": avatar["id"], "name": avatar["name"], "render": avatar.get("render", "static")},
            "background": ({"id": setup["background"]["id"], "name": setup["background"]["name"]} if setup.get("background") else None),
            "settings": {"questions": min(config["questions"], len(questions)) if cards else len(questions), "question_order": config["question_order"],
                         # index cards: the professor asks one follow-up on every card
                         "follow_up_policy": "one_per_question" if cards else config["follow_up_policy"] or "question_bank",
                         "max_follow_ups": 1 if cards else (0 if config["follow_up_policy"] == "none" else 1 if config["follow_up_policy"] in (None, "one_per_question") else config["max_follow_ups"] if config["max_follow_ups"] is not None else bank.get("max_follow_ups", 1)),
                         "voice": avatar.get("voice", "am_michael"), "persona": avatar["name"],
                         "time_limit_seconds": config["time_limit_seconds"], "redos_allowed": config["redos_allowed"],
                         "show_transcript_to_student": config["show_transcript_to_student"],
                         "answer_style": config["answer_style"]},
            "questions": questions, "question_ids": [q["id"] for q in questions], "cursor": 0,
            "follow_ups_used": 0, "rephrases_used": 0, "redirects_used": 0, "transition_index": 0,
            "backend_session": backend_session, "turns": [], "decisions": [], "professor_notes": "", "router_note": ROUTER_NOTE,
            # what this session runs on (governor at start, defaults without one); script mode = bank lines only, no live model
            "runtime": runtime, "script_mode": runtime["script_mode"],
            "selftest": selftest,
            **({"owner": owner} if owner is not None else {}),
            **({"demo": True} if demo else {}),
        }
        if cards:
            # cursor follows the flipped card; done lists finished cards in the order they were flipped
            session["board"] = {"size": len(questions), "target": session["settings"]["questions"], "current": None,
                                "done": [], "flips": []}
        # the avatar's id: the gateway's set_voice takes a persona id and uses that persona's voice
        self.set_voice(avatar["id"], float(avatar.get("speed", 1.0)), float(avatar.get("pitch", 1.0)))
        with self.lock:
            self._say(session, "opening", bank["opening"], first=True)
            redos = int(config["redos_allowed"] or 0)
            if config["answer_style"] == "hands_free" and redos > 0:  # how to redo, said like a person would
                self._say(session, "opening", f"{HANDS_FREE_REDO_TIP} {REDO_ALLOWANCE[min(redos, 3)]}", first=False)
            if cards:
                self._say(session, "board", BOARD_OPENING.format(cards=len(questions)), first=False)
            else:
                self._say(session, "question", questions[0]["text"], first=False)
            self._save(session)
            if identity["method"] == "class_list" and not demo:
                self.attempts.add(session["course"]["id"], session["exam"]["id"], student["jac_number"], session["id"])
        self.log("interview_started", {"session": session["id"], "bank": bank["id"], "questions": len(questions),
                                       "script_mode": session["script_mode"]})
        # Measure each question's calibration prior now, in the background, so the first answer to a
        # question costs one model call instead of two. Script mode runs no model.
        if not session["script_mode"]:
            threading.Thread(target=self._prewarm_priors, args=(bank["id"], list(questions)), daemon=True).start()
        return self._public(session)

    def _runtime(self) -> dict[str, Any]:
        """The governor's settings for a new session (contract 10b), or defaults when there are none."""
        settings: dict[str, Any] = {}
        if self.governor is not None:
            try:
                settings = dict(self.governor() or {})
            except Exception as exc:  # an unreadable governor file never blocks an exam: defaults apply
                self.log("governor_error", {"error": str(exc)[:200]})
        return {"source": settings.get("source", "defaults"), "profile": settings.get("profile"),
                "llm": settings.get("llm") or (self.decider.model if isinstance(getattr(self.decider, "model", None), str) else None), "tts": settings.get("tts"),
                "live_avatar": settings.get("live_avatar"), "script_mode": bool(settings.get("script_mode"))}

    def _check_backend(self, session: dict[str, Any]) -> None:
        """A backend fault during the exam (failed health check, CUDA out of memory) marks the session to
        switch to script mode at the next question boundary."""
        if self.backend_check is None or session.get("script_mode") or session.get("pending_script_mode") or not session.get("backend_session"):
            return
        try:
            fault = self.backend_check()
        except Exception as exc:
            fault = "backend_check_failed"
            self.log("backend_check_error", {"error": str(exc)[:200]})
        if fault:
            session["pending_script_mode"] = str(fault)[:60]
            self.log("script_mode_pending", {"session": session["id"], "reason": session["pending_script_mode"]})

    def _enter_script_mode(self, session: dict[str, Any]) -> None:
        reason = session.pop("pending_script_mode", None)
        if not reason or session.get("script_mode"):
            return
        session["script_mode"] = True
        # called from _next before the cursor moves: script mode starts with the next question (1-based)
        session.setdefault("runtime", {})["switched"] = {"at": now(), "reason": reason, "question_number": session["cursor"] + 2}
        self.log("script_mode_on", {"session": session["id"], "reason": reason, "question_number": session["cursor"] + 2})

    def _prewarm_priors(self, bank_id: str, questions: list[dict[str, Any]]) -> None:
        started, done = time.perf_counter(), 0
        for question in questions:
            try:
                self._prior(bank_id, question)
                done += 1
            except Exception as exc:  # the model is busy or down; the answer path measures it later
                self.log("prior_prewarm_error", {"error": str(exc)[:200]})
                return
        self.log("prior_prewarm", {"bank": bank_id, "questions": done, "seconds": round(time.perf_counter() - started, 2)})

    def _already_submitted(self, session: dict[str, Any], submission_id: str | None) -> dict[str, Any] | None:
        """A typed answer sent twice (its HTTP reply was lost): the result of the first save, not a second answer."""
        if not submission_id:
            return None
        saved = next((t for t in session["turns"] if t.get("submission_id") == submission_id), None)
        if saved is None:
            return None
        return {**self._public(session, heard=saved["text"]), "answer_replayed": True}

    @staticmethod
    def _check_turn(session: dict[str, Any], expected_turn: Any) -> None:
        """expected_turn is the audio_turn the page last saw. Absent (an older page): no check."""
        if expected_turn is None:
            return
        if type(expected_turn) is not int or expected_turn != len(session["turns"]):
            raise StaleTurn(STALE_TURN)

    def precheck(self, session_id: str, submission_id: str | None = None, expected_turn: Any = None,
                 as_draft: bool = False) -> dict[str, Any] | None:
        """A spoken answer, before speech recognition runs on it: the saved result when this submission id was
        answered already (a retry after a lost reply), StaleTurn when it is for a turn that is over, for an upload
        held for review (as_draft) the draft this submission id already holds for this turn, else None. answer(),
        time_up() and draft() check again under the lock when they save, so a turn that moves on while the
        recording is transcribed is still refused."""
        with self.lock:
            session = self._load(session_id)
            replay = self._already_submitted(session, submission_id)
            if replay is not None:
                return replay
            if session["status"] == "active":
                self._check_turn(session, expected_turn)
                if as_draft:
                    return self._same_draft(session, submission_id)
        return None

    def _same_draft(self, session: dict[str, Any], submission_id: str | None) -> dict[str, Any] | None:
        """The reply for the draft this submission id holds for the current turn, or None. Caller holds the lock."""
        held = self._live_draft(session)
        if (held is not None and submission_id and held.get("submission_id") == submission_id
                and held.get("turn") == len(session["turns"])):
            return self._draft_reply(session, held)
        return None

    @contextmanager
    def uploading(self, session_id: str, submission_id: str | None, as_draft: bool = False) -> Iterator[None]:
        """Counts one spoken-answer upload as in flight for its submission id while the block runs (the gateway wraps
        the whole request, precheck to reply, in it). An upload without a submission id (an older page) is not
        counted. An upload held for review (as_draft) is counted for nothing_heard but not timed in upload_started,
        so a close does not wait for it (End discards a held draft anyway) and it does not defer the auto-close."""
        key = (session_id, submission_id) if submission_id else None
        if key:
            with self.lock:
                self.uploads[key] = self.uploads.get(key, 0) + 1
                if not as_draft:
                    self.upload_started.setdefault(key, time.monotonic())
        try:
            yield
        finally:
            if key:
                with self.lock:
                    left = self.uploads.get(key, 1) - 1
                    if left > 0:
                        self.uploads[key] = left
                    else:
                        self.uploads.pop(key, None)
                        self.upload_started.pop(key, None)
                    self.uploads_done.notify_all()   # a close waiting for this session's uploads looks again

    def _upload_running(self, session_id: str) -> bool:
        """Whether a spoken-answer upload for this session is in flight and went in flight less than
        UPLOAD_WAIT_SECONDS ago (an older one, stuck, no longer holds the session open). Caller holds the lock."""
        oldest = min((at for (sid, _), at in self.upload_started.items() if sid == session_id), default=None)
        return oldest is not None and time.monotonic() - oldest < self.UPLOAD_WAIT_SECONDS

    def _wait_for_uploads(self, session_id: str) -> None:
        """Before a close by request (End, the professor's End exam): wait, releasing the engine lock, until no upload
        for this session is in flight, so an answer the gateway already received saves its turn first (time_up or
        answer). Bounded by UPLOAD_WAIT_SECONDS; past it the close goes ahead and the log says so. With no upload in
        flight it returns at once. Caller holds the lock."""
        def in_flight() -> bool:
            return any(sid == session_id for sid, _ in self.upload_started)
        if not in_flight():
            return
        started = time.monotonic()
        deadline = started + self.UPLOAD_WAIT_SECONDS
        while in_flight():
            left = deadline - time.monotonic()
            if left <= 0:
                self.log("interview_close_upload_wait_expired", {"session": session_id,
                                                                 "waited_seconds": round(time.monotonic() - started, 1)})
                return
            self.uploads_done.wait(left)
        self.log("interview_close_waited_for_upload", {"session": session_id,
                                                       "waited_seconds": round(time.monotonic() - started, 2)})

    def _open_turn(self, session: dict[str, Any]) -> dict[str, Any]:
        """The turn a spoken answer was being given for when a close by request ends the session (kept in
        session["ended"], so an answer for it that arrives after the close is still saved, _late). Empty when nothing
        is being asked (index cards between cards, or past the last question). Caller holds the lock."""
        question_id = self._current_id(session)
        if session.get("status") != "active" or question_id is None or self._choosing(session):
            return {}
        return {"open_turn": len(session["turns"]), "open_question": question_id}

    def _closes_now(self, session: dict[str, Any]) -> bool:
        """After a spoken answer is saved: the exam's "Closes on" passed while it was in flight (its close was deferred,
        _auto_close), so the session is closed now instead of the next question being asked. Caller holds the lock."""
        if session.get("status") != "active" or session.get("selftest") or not self._closed(self._session_config(session)):
            return False
        session["status"] = "done"
        session["ended"] = {"at": now(), "reason": EXAM_CLOSED}
        self.log("interview_auto_closed", {"session": session["id"], "reason": EXAM_CLOSED, "after_answer": True})
        return True

    def _late(self, session: dict[str, Any], text: str, recording: dict | None, submission_id: str,
              expected_turn: Any, timed_out: bool, audio_check: str | None = None) -> dict[str, Any]:
        """A spoken answer for a session closed before it was saved. Saved as a student turn marked late (after the
        closing line, for the question that was open) when it is for the turn open at the close (expected_turn equals
        session["ended"]["open_turn"]), within LATE_ANSWER_GRACE_SECONDS of the close, and no late answer was added
        yet. Otherwise ClosedNotSaved, logged, so the page keeps the recording. Caller holds the lock and has checked
        that this submission id was not saved already."""
        ended = session.get("ended") or {}
        reason = None
        if type(expected_turn) is not int or ended.get("open_turn") != expected_turn:
            reason = "not_open_turn"
        elif ended.get("late_answer"):
            reason = "late_answer_already_added"
        else:
            try:
                closed_at = datetime.fromisoformat(ended["at"])
            except (KeyError, TypeError, ValueError):
                closed_at = None
            if closed_at is None or (datetime.now(timezone.utc) - closed_at).total_seconds() > LATE_ANSWER_GRACE_SECONDS:
                reason = "past_grace"
        if reason is not None:
            self.log("interview_upload_after_close", {"session": session["id"], "saved": False, "why": reason})
            raise ClosedNotSaved(CLOSED_NOT_SAVED)
        reply = (text or "").strip()
        if recording and not reply:   # heard nothing, whatever kind of upload: the recording is kept and marked
            audio_check = audio_check or NO_SPEECH_CHECK      # (Codex council re-vote 4, "late-empty-hold")
        turn = {"t": now(), "speaker": "student", "kind": "time_up" if timed_out else "answer",
                "question_id": ended.get("open_question"),
                "text": reply or ("(No answer before the time limit.)" if timed_out else LATE_NO_ANSWER),
                "input_kind": "audio" if recording else "text", "submission_id": submission_id,
                "late": {"after_close": ended.get("reason"), "closed_at": ended.get("at")}}
        if timed_out:
            turn["timed_out"] = True
        if audio_check:
            turn["audio_check"] = audio_check
        if recording:
            self._store_recording(session, turn, recording)
        session["turns"].append(turn)
        ended["late_answer"] = submission_id
        try:
            self._save(session)
        except Exception:
            self._unlink_if_uncommitted(session, turn)
            raise
        self.log("interview_upload_after_close", {"session": session["id"], "saved": True, "timed_out": timed_out})
        return {**self._public(session, heard=reply), "answer_saved_after_close": True}

    def _unlink_if_uncommitted(self, session: dict[str, Any], turn: dict[str, Any]) -> None:
        """After a failed _save: remove the WAV written for turn unless the session JSON on disk already names it (the
        JSON commit succeeded and only a later step, such as the Markdown export, failed), so a failed save leaves no
        orphan recording that delete_session cannot find (KI-30; Codex council re-vote 5). Caller holds the lock."""
        recording_id = (turn.get("recording") or {}).get("id")
        if not recording_id:
            return
        try:
            committed = recording_id in self._path(session["id"]).read_text(encoding="utf-8")
        except OSError:
            committed = False
        if committed:
            return
        from recordings import path_for
        try:
            path_for(self.recording_dir, session["id"], recording_id).unlink(missing_ok=True)
        except OSError as exc:
            self.log("recording_orphan_cleanup_failed", {"session": session["id"], "error_type": type(exc).__name__})

    def _closed_without_id(self, session: dict[str, Any], recording: dict | None) -> None:
        """A recording without a submission id (an older page) for a session that closed while it was transcribed
        cannot be added as a late answer: ClosedNotSaved, so the page keeps it, instead of a 200 that saved nothing
        (found beside Codex council re-vote 4, 2026-11-24). A typed answer (no recording) still gets the closed
        session's state, as before. Caller holds the lock."""
        if recording:
            self.log("interview_upload_after_close", {"session": session["id"], "saved": False, "why": "no_submission_id"})
            raise ClosedNotSaved(CLOSED_NOT_SAVED)

    def late_check(self, session_id: str, guard: dict[str, Any], as_draft: bool = False) -> None:
        """Before speech recognition runs on an upload for a closed session: ClosedNotSaved unless it could still be
        saved as a late answer (_late; a draft for review never is). The save checks again under the lock."""
        with self.lock:
            session = self._load(session_id)
            if session["status"] == "active":
                return
            ended = session.get("ended") or {}
            if (as_draft or not guard.get("submission_id") or type(guard.get("expected_turn")) is not int
                    or ended.get("open_turn") != guard["expected_turn"] or ended.get("late_answer")):
                self.log("interview_upload_after_close", {"session": session_id, "saved": False, "why": "precheck"})
                raise ClosedNotSaved(CLOSED_NOT_SAVED)

    def nothing_heard(self, session_id: str, submission_id: str | None = None, recording: dict | None = None,
                      expected_turn: Any = None, gate_unheard: bool = False, as_draft: bool = False) -> dict[str, Any]:
        """A recording in which speech recognition heard nothing (Codex council re-vote, 2026-11-24). Everything is
        decided here, under the lock, against the turn and submission id the gateway checked before recognition
        (precheck): nothing read before recognition is trusted (Codex council re-vote 4, 2026-11-24).

        - This submission id was saved meanwhile (its first upload, a resend's twin): that saved result, replayed.
        - The session closed while it was transcribed: a review draft (as_draft) is refused as ClosedNotSaved and
          nothing is saved, because a draft is never saved without Submit ("late-draft"); any other upload with a submission id is a
          late answer for the turn open at the close (_late), saved with its recording, which _late marks
          NO_SPEECH_CHECK since nothing was heard, whatever the upload kind ("late-empty-hold"); without a
          submission id (an older page) ClosedNotSaved, never a 200 that saved nothing.
        - Active: the draft this submission id holds is returned, any other draft held for this turn refuses it
          like a second recording would be refused, and another upload of this submission id still running
          raises StillProcessing (the page keeps the recording to send again). Then the turn: when it moved on
          after precheck (expected_turn is no longer the turn count), nothing is handed back for the new turn
          ("unheard-wrong-question"): StaleTurn, so the page catches up. A gate_unheard recording that is not a
          draft is first kept for the professor against the question it was recorded for (_unheard_target), when
          that question is known and has no student answer since; with an answer saved for it, nothing is kept,
          as for any recording for a turn that is over. On the turn it was for, the turn is handed back unchanged,
          and a gate_unheard recording that is not a draft is kept (_retain_unheard): it may be quiet speech the
          speech-only filter dropped."""
        with self.lock:
            session = self._load(session_id)
            replay = self._already_submitted(session, submission_id)
            if replay is not None:
                return replay
            if session["status"] != "active":
                if as_draft:   # never saved without Submit: refused as late_check refuses it before recognition
                    self.log("interview_upload_after_close", {"session": session_id, "saved": False, "why": "draft"})
                    raise ClosedNotSaved(CLOSED_NOT_SAVED)
                if submission_id:   # closed while it was transcribed: a late answer, or refused as not saved
                    return self._late(session, "", recording, submission_id, expected_turn, timed_out=False)
                self._closed_without_id(session, recording)
                return self._public(session)
            keep = gate_unheard and not as_draft and recording is not None
            # the turn first (round-6 panel): a recording for a turn that is over is kept against its own question
            # even while a review draft is held for the new turn; _same_draft only matches the current turn anyway
            if expected_turn is not None and (type(expected_turn) is not int or expected_turn != len(session["turns"])):
                target = self._unheard_target(session, expected_turn) if keep and type(expected_turn) is int else None
                if target is not None and self._retain_unheard(session, recording, submission_id, *target):
                    raise StaleTurn(STALE_UNHEARD_KEPT)
                raise StaleTurn(STALE_TURN)
            same = self._same_draft(session, submission_id)
            if same is not None:
                return same
            if self._live_draft(session) is not None:
                raise ValueError(DRAFT_WAITING)
            if submission_id and self.uploads.get((session_id, submission_id), 0) > 1:
                raise StillProcessing(STILL_PROCESSING)
            if keep:
                self._retain_unheard(session, recording, submission_id, self._current_id(session), len(session["turns"]))
            return self._public(session)

    @staticmethod
    def _unheard_target(session: dict[str, Any], expected_turn: int) -> tuple[str, int] | None:
        """(question id, turn) an empty recording made for turn expected_turn belongs to, now that the turn moved on,
        or None. The question is the one the examiner's line just before that turn was about (the line the student
        was answering); None when that is not an examiner line about a question, or when a student turn for that
        question was saved since (its answer slot is filled, so the recording is refused like any stale one)."""
        turns = session["turns"]
        if not 1 <= expected_turn <= len(turns):
            return None
        asked = turns[expected_turn - 1]
        question_id = asked.get("question_id")
        if asked.get("speaker") != "avatar" or question_id is None:
            return None
        if any(t.get("speaker") == "student" and t.get("question_id") == question_id for t in turns[expected_turn:]):
            return None
        return question_id, expected_turn

    def _retain_unheard(self, session: dict[str, Any], recording: dict, submission_id: str | None,
                        question_id: str | None, turn: int) -> bool:
        """Keep a recording handed back as nothing_heard, marked NO_SPEECH_CHECK, in session["unheard"] (not a turn:
        the turn count and the question stay as they are, so the student answers again), filed under the question
        and turn it was recorded for (nothing_heard works them out under the lock). Once per submission id; nothing
        for a demo or without recording consent. True when the recording is kept (now or before). Caller holds the
        lock."""
        if session.get("demo") or not session.get("consent", {}).get("audio_saved"):
            return False
        kept = session.setdefault("unheard", [])
        if submission_id and any(item.get("submission_id") == submission_id for item in kept):
            return True
        item = {"t": now(), "question_id": question_id, "turn": turn, "audio_check": NO_SPEECH_CHECK}
        if submission_id:
            item["submission_id"] = submission_id
        self._store_recording(session, item, recording)
        kept.append(item)
        self._save(session)
        self.log("interview_unheard_kept", {"session": session["id"], "turn": item["turn"]})
        return True

    def answer(self, session_id: str, text: str, recording: dict | None = None, asr: dict[str, Any] | None = None,
               draft_id: str | None = None, submission_id: str | None = None, expected_turn: Any = None) -> dict[str, Any]:
        # stage times for the interview_turn log line, in whole milliseconds (the gateway's turn_timing has the totals)
        waiting = time.perf_counter()
        with self.lock:
            timing = {"lock_wait_ms": _ms(waiting)}
            require_space(self.session_dir)
            session = self._load(session_id)
            replay = self._already_submitted(session, submission_id)
            if replay is not None:
                return replay
            if session["status"] != "active":
                if submission_id:   # closed before it was saved: added as a late answer, or refused as not saved
                    return self._late(session, text, recording, submission_id, expected_turn, timed_out=False)
                self._closed_without_id(session, recording)
                return self._public(session)
            self._check_turn(session, expected_turn)
            if self._choosing(session):
                raise ValueError(NOT_FLIPPED)
            question = self._question(session)
            reply = (text or "").strip()
            asks_redo = self.hands_free(session) and self.asks_redo(reply)
            turn = {"t": now(), "speaker": "student", "kind": "redo_request" if asks_redo else "answer", "question_id": question["id"],
                    "text": reply, "input_kind": "audio" if recording else "text"}
            if draft_id:
                turn["draft_id"] = draft_id  # saved with the answer, so a lost HTTP reply can be retried
            if submission_id:
                turn["submission_id"] = submission_id  # the same for a typed answer
            streak = 0 if asks_redo else session.pop("redo_streak", 0)  # redos since the last submitted answer
            if streak:
                turn["redos"] = streak  # only the count: the redone recordings were never saved
            if recording:
                self._store_recording(session, turn, recording)
            if asr:
                turn["asr"] = {key: asr.get(key) for key in ("model_id", "rtf", "audio_seconds", "words")}
            session["turns"].append(turn)
            turn_number = len(session["turns"])  # this answer's 1-based place in the turns, as the gateway counts it
            started = time.perf_counter()
            self._check_backend(session)
            timing["check_ms"] = _ms(started)
            if self._overdue(session):  # the answer is kept, but the time allowed is over: no next question
                self._time_up(session)
                self._save(session)
                self.log("interview_time_up", {"session": session_id})
                return self._public(session, heard=reply)
            if self._closes_now(session):  # the exam's "Closes on" passed while it was transcribed: no next question
                self._save(session)
                return self._public(session, heard=reply)
            if asks_redo:
                label, rule, decision = "redo", "rule:redo", None
                timing["route_ms"] = 0
                started = time.perf_counter()
                action = self._voice_redo(session)
            else:
                undo = self._undo_point(session, question) if self.hands_free(session) else None
                started = time.perf_counter()
                label, rule, decision = self._route(session, question, reply)
                timing["route_ms"] = _ms(started)
                session["_route_label"] = label  # context for the avatar's move only, dropped before saving
                started = time.perf_counter()
                action = self._act(session, question, reply, label)
                session.pop("_route_label", None)
                if undo and label in ("answered", "partial", "skip") and session["status"] == "active":
                    session["undo"] = undo  # a real answer: the student may ask to redo it next
            timing["act_ms"] = _ms(started)
            session["decisions"].append({"t": now(), "question_id": question["id"], "rule": rule,
                                         "decision": decision.record() if decision else None, "label": label, "action": action})
            started = time.perf_counter()
            self._save(session)
            timing["save_ms"] = _ms(started)
        self.log("interview_turn", {"session": session_id, "turn": turn_number, "label": label, "rule": rule, "action": action,
                                    "confidence": round(decision.confidence, 3) if decision else None, **timing})
        return self._public(session, heard=reply)

    def _store_recording(self, session: dict[str, Any], turn: dict[str, Any], recording: dict) -> None:
        """Save a consented answer recording next to the session and link it from the turn."""
        if session.get("demo"):
            turn["recording_not_saved"] = "demo"     # the professor's demo keeps no recording
            return
        if not session.get("consent", {}).get("audio_saved"):
            raise ValueError("Start a new session and accept recording storage before submitting spoken answers.")
        from recordings import path_for
        recording_id = secrets.token_hex(16)
        self.recording_dir.mkdir(parents=True, exist_ok=True)
        require_space(self.recording_dir)
        path_for(self.recording_dir, session["id"], recording_id).write_bytes(recording["wav"])
        turn["recording"] = {"id": recording_id, "duration": recording["duration"], "waveform": recording["waveform"]}

    def time_up(self, session_id: str, text: str, recording: dict | None = None,
                draft_id: str | None = None, submission_id: str | None = None, expected_turn: Any = None,
                audio_check: str | None = None) -> dict[str, Any]:
        """The per-answer time limit ran out. Keep whatever the student said or typed (and its recording),
        mark it as timed out for the professor, and move on to the next question. No follow-up: that would
        only extend the time. If the time allowed for the whole exam is also over, the exam ends instead.
        audio_check (NO_SPEECH_CHECK) is saved on the turn so the professor listens to the recording.
        Nothing is graded here."""
        with self.lock:
            session = self._load(session_id)
            replay = self._already_submitted(session, submission_id)
            if replay is not None:
                return replay
            if session["status"] != "active":
                if submission_id:   # closed before it was saved: added as a late answer, or refused as not saved
                    return self._late(session, text, recording, submission_id, expected_turn, timed_out=True,
                                      audio_check=audio_check)
                self._closed_without_id(session, recording)
                return self._public(session)
            self._check_turn(session, expected_turn)
            if self._choosing(session):
                raise ValueError(NOT_FLIPPED)
            question = self._question(session)
            reply = (text or "").strip()
            turn = {"t": now(), "speaker": "student", "kind": "time_up", "question_id": question["id"],
                    "text": reply or "(No answer before the time limit.)", "input_kind": "audio" if recording else "text",
                    "timed_out": True, "time_limit_seconds": session["settings"].get("time_limit_seconds")}
            if draft_id:
                turn["draft_id"] = draft_id
            if submission_id:
                turn["submission_id"] = submission_id
            if audio_check:
                turn["audio_check"] = audio_check
            streak = session.pop("redo_streak", 0)
            if streak:
                turn["redos"] = streak
            if recording:
                self._store_recording(session, turn, recording)
            session["turns"].append(turn)
            if self._overdue(session):  # the exam's own time is over too: end it, as any late answer would
                self._time_up(session)
                action = "time_up_exam"
            elif self._closes_now(session):  # the exam's "Closes on" passed while it was transcribed
                action = "exam_closed"
            else:
                action = self._next(session, "Time is up for that one. ")
            session["decisions"].append({"t": now(), "question_id": question["id"], "rule": "rule:time_limit",
                                         "decision": None, "label": "time_up", "action": action})
            self._save(session)
        self.log("interview_answer_time_up", {"session": session_id, "had_answer": bool(reply), "action": action})
        return self._public(session, heard=reply)

    # ---------------------------------------------------------------- redo an answer before submitting it
    def _redo_state(self, session: dict[str, Any]) -> tuple[str, int, int]:
        """(current question id, redos used on it, redos allowed per question). Follow-ups share the question's redos."""
        question_id = self._current_id(session)
        used = int((session.get("redos") or {}).get(question_id, 0))
        return question_id, used, int(session["settings"].get("redos_allowed", 0))

    def _pending(self, session_id: str, draft_id: str) -> dict[str, Any]:
        draft = self.drafts.get(session_id)
        if not draft or draft["id"] != draft_id:
            raise ValueError("That recording is no longer waiting. Record your answer again.")
        return draft

    # ---------------------------------------------------------------- hands-free answers: redo by voice
    @staticmethod
    def hands_free(session: dict[str, Any]) -> bool:
        return (session.get("settings") or {}).get("answer_style") == "hands_free"

    @staticmethod
    def asks_redo(reply: str) -> bool:
        lowered = reply.lower().strip()
        return 0 < len(lowered.split()) <= REDO_LONGEST and bool(REDO_PATTERN.search(lowered))

    @staticmethod
    def _undo_point(session: dict[str, Any], question: dict[str, Any]) -> dict[str, Any]:
        """Where the interview stood just before this answer was acted on: a voice redo returns here."""
        return {"question_id": question["id"], "answer_index": len(session["turns"]) - 1,
                **{key: session[key] for key in ("cursor", "follow_ups_used", "rephrases_used", "redirects_used", "transition_index")}}

    def _voice_redo(self, session: dict[str, Any]) -> str:
        """The student asked to answer again. Step back to before their last answer, mark that answer withdrawn (kept for
        the professor) and what the examiner said after it as undone, then invite the new answer. Redos per question
        are the same allowance as the Redo button's; with none left the earlier answer stands."""
        undo = session.get("undo")
        if not undo:  # nothing answered to take back (the question was only just asked): just keep listening
            self._say(session, "redo", NOTHING_TO_REDO_LINE, first=True)
            return "redo_nothing"
        question_id = undo["question_id"]
        used = int((session.get("redos") or {}).get(question_id, 0))
        if used >= int(session["settings"].get("redos_allowed", 0)):
            last = next((t for t in reversed(session["turns"]) if t["speaker"] == "avatar" and t["kind"] in ("question", "follow_up", "rephrase", "redirect")), None)
            self._say(session, "redo_refused", NO_REDO_LINE, first=True)
            if last:  # ask again what is waiting to be answered
                self._say(session, "repeat", last["text"], first=False, clip=last["kind"] != "follow_up")
            return "redo_refused"  # the undo point stays, so asking again is refused again
        session.pop("undo")
        withdrawn = session["turns"][undo["answer_index"]]
        withdrawn["withdrawn"] = {"at": now(), "how": "voice_redo"}
        for later in session["turns"][undo["answer_index"] + 1:-1]:  # what came after it, up to this request
            later["undone"] = True
        for key in ("cursor", "follow_ups_used", "rephrases_used", "redirects_used", "transition_index"):
            session[key] = undo[key]
        session.setdefault("redos", {})[question_id] = used + 1
        session["redo_streak"] = int(withdrawn.get("redos", 0)) + 1  # recorded on the answer that replaces it
        self._say(session, "redo", VOICE_REDO_LINE, first=True)
        return "voice_redo"

    @staticmethod
    def shows_transcript(session: dict[str, Any]) -> bool:
        """Whether the student may see what was heard during this exam. The setting is copied into the session at
        start; sessions started before it existed always showed the transcript, so they keep doing so."""
        return bool((session.get("settings") or {}).get("show_transcript_to_student", True))

    def student_transcript(self, session: dict[str, Any], text: str | None) -> str | None:
        """What was heard, for a response sent to the student page: withheld when the professor turned it off,
        so it never reaches the page at all (hiding it on screen only would leave it in the response)."""
        return text if self.shows_transcript(session) else None

    def draft(self, session_id: str, text: str, recording: dict | None, expected_turn: Any = None,
              submission_id: str | None = None) -> dict[str, Any]:
        """Hold a recorded answer so the student can hear it and see the transcript before submitting it.
        expected_turn (the audio_turn the page saw when the recording started; absent from an older page) refuses a
        recording made for a turn that is over. The draft keeps the turn it is for (for an older page, the turn at
        receipt) and its submission id, and Submit and Redo check that turn again under the lock (_held). The same
        upload sent again (same submission id, its reply was lost) gets the same draft back."""
        with self.lock:
            session = self._load(session_id)
            if session["status"] != "active":   # closed while it was transcribed: a draft is never saved (exam_closed)
                self.log("interview_upload_after_close", {"session": session_id, "saved": False, "why": "draft"})
                raise ClosedNotSaved(CLOSED_NOT_SAVED)
            self._check_turn(session, expected_turn)
            if not session.get("consent", {}).get("audio_saved"):
                raise ValueError("Start a new session and accept recording storage before submitting spoken answers.")
            same = self._same_draft(session, submission_id)
            if same is not None:
                return same                                 # a retry of the upload that made it
            if self._live_draft(session) is not None:
                raise ValueError(DRAFT_WAITING)
            if self._choosing(session):
                raise ValueError(NOT_FLIPPED)
            question_id, _, _ = self._redo_state(session)
            draft = {"id": secrets.token_hex(8), "question_id": question_id, "text": (text or "").strip(), "recording": recording,
                     "held_at": time.monotonic(), "turn": len(session["turns"]), "submission_id": submission_id}
            self.drafts[session_id] = draft
            return self._draft_reply(session, draft)

    def _draft_reply(self, session: dict[str, Any], draft: dict[str, Any]) -> dict[str, Any]:
        _, used, allowed = self._redo_state(session)
        return {"session_id": session["id"], "draft_id": draft["id"], "transcript": self.student_transcript(session, draft["text"]),
                "redos_used": used, "redos_left": max(0, allowed - used), "review_seconds": REVIEW_SECONDS}

    def _live_draft(self, session: dict[str, Any]) -> dict[str, Any] | None:
        """The draft held for this session, or None. A draft whose turn is over (the exam moved on through another
        request while its reply was lost, so the page never learned its draft_id) can never be submitted, so it is
        dropped here instead of refusing the next recording and silencing Repeat, reconnect and a card flip. Caller
        holds the lock."""
        draft = self.drafts.get(session["id"])
        if draft is None:
            return None
        if self._draft_is_stale(session, draft):
            self.drafts.pop(session["id"], None)
            self.log("interview_draft_stale", {"session": session["id"], "orphaned": True})
            return None
        return draft

    def _draft_is_stale(self, session: dict[str, Any], draft: dict[str, Any]) -> bool:
        turn = draft.get("turn")
        return (turn is not None and turn != len(session["turns"])) or draft["question_id"] != self._current_id(session)

    def _held(self, session: dict[str, Any], draft_id: str) -> dict[str, Any]:
        """The held draft, checked under the lock against the turn it was made for. A draft whose turn is over (the
        exam moved on through another request) is dropped and refused as stale: it is never saved as the answer to a
        later question. A draft held before this check existed has no turn and is checked by question only."""
        draft = self._pending(session["id"], draft_id)
        if self._draft_is_stale(session, draft):
            self.drafts.pop(session["id"], None)
            self.log("interview_draft_stale", {"session": session["id"]})
            raise StaleTurn(STALE_TURN)
        return draft

    def redo(self, session_id: str, draft_id: str) -> dict[str, Any]:
        """Throw the held recording away (it is never saved) and let the student record the answer again."""
        with self.lock:
            session = self._load(session_id)
            draft = self._pending(session_id, draft_id)
            if session["status"] != "active":
                self.drafts.pop(session_id, None)
                raise ValueError("That recording is no longer waiting. Record your answer again.")
            self._held(session, draft_id)
            question_id, used, allowed = self._redo_state(session)
            if used >= allowed:
                raise ValueError("No redos are left for this question. Submit this answer.")
            if time.monotonic() - draft["held_at"] > REVIEW_SECONDS + REVIEW_GRACE_SECONDS:
                raise ValueError("The review time is over, so this answer can only be submitted.")
            self.drafts.pop(session_id, None)
            session.setdefault("redos", {})[question_id] = used + 1  # counts toward this question's limit
            session["redo_streak"] = session.get("redo_streak", 0) + 1  # noted on the answer that is submitted next
            self._save(session)
        self.log("interview_redo", {"session": session_id, "question": question_id, "used": used + 1})
        return {"session_id": session_id, "redos_used": used + 1, "redos_left": max(0, allowed - used - 1)}

    def submit_draft(self, session_id: str, draft_id: str, timed_out: bool = False) -> dict[str, Any]:
        """Submit the held recording as the answer (or as the answer the time limit cut off)."""
        with self.lock:
            session = self._load(session_id)
            submitted = next((t for t in session["turns"] if t.get("draft_id") == draft_id), None)
            if submitted is not None:
                if (self.drafts.get(session_id) or {}).get("id") == draft_id:
                    self.drafts.pop(session_id, None)
                return {**self.repeat(session_id), "transcript": self.student_transcript(session, submitted["text"]), "draft_replayed": True}
            draft = self._pending(session_id, draft_id)
            if session["status"] != "active":
                raise ValueError("This exam has ended. Your recording is still kept in this window; ask the professor for help.")
            self._held(session, draft_id)  # the turn it was recorded for is still the current one, or StaleTurn
            turn = draft.get("turn")
            if timed_out:
                state = self.time_up(session_id, draft["text"], draft["recording"], draft_id=draft_id, expected_turn=turn)
            else:
                state = self.answer(session_id, draft["text"], draft["recording"], draft_id=draft_id, expected_turn=turn)
            self.drafts.pop(session_id, None)  # keep it on any exception before acknowledgement
        return {**state, "transcript": self.student_transcript(session, draft["text"])}

    def _route(self, session: dict[str, Any], question: dict[str, Any], reply: str):
        lowered = reply.lower()
        words = len(lowered.split())
        if words == 0:
            return "clarify", "rule:empty", None
        for pattern, label, longest in QUICK_RULES:
            if words <= longest and re.search(pattern, lowered):
                return label, f"rule:{label}", None
        if session.get("script_mode"):
            return "answered", "script-mode", None  # no live model: every other reply moves on
        context = f"Current question: {question['text']}\nStudent's reply: \"{reply[:1200]}\""
        try:
            prior = self._prior(session["bank"]["id"], question)
            decision = self.decider.choice(ROUTE_TASK + "\n\n" + ROUTE_EXAMPLES, context, ROUTE_OPTIONS, permutations=self.permutations, prior=prior)
        except Exception as exc:  # the model is down: fall back to the safe default below
            self.log("interview_router_error", {"error": str(exc)[:200]})
            decision = None
        if (decision is not None and decision.abstained and words >= ABSTAIN_LONG_WORDS
                and session["settings"].get("follow_up_policy") == "when_vague"):
            return "answered", "noul-length", decision  # not confident, but a long reply is not a vague one
        if decision is None or decision.abstained:
            # Noul: not confident. Give the student another chance if a follow-up is left, else move on.
            fallback = "partial" if session["follow_ups_used"] < session["settings"]["max_follow_ups"] else "answered"
            return fallback, "noul-default" if decision else "router-error-default", decision
        return decision.label, None, decision

    def _prior(self, bank_id: str, question: dict[str, Any]) -> dict[str, float]:
        """The router's lean for this question with a content-free reply, measured once per model tag and cached."""
        key = (getattr(self.decider, "model", None), bank_id, question["id"], question["text"])
        if key not in self.priors:
            probe = self.decider.choice(ROUTE_TASK + "\n\n" + ROUTE_EXAMPLES, f"Current question: {question['text']}\nStudent's reply: \"N/A\"", ROUTE_OPTIONS)
            self.priors[key] = probe.probabilities
        return self.priors[key]

    def _act(self, session: dict[str, Any], question: dict[str, Any], reply: str, label: str) -> str:
        settings = session["settings"]
        policy = settings['follow_up_policy']
        kind = follow_up_kind(question, policy)  # written, generated or none (none also for policy "none")
        can_follow = kind != "none" and session["follow_ups_used"] < settings["max_follow_ups"]
        if label == "stop":
            # stopping before the last question: the bank's closing line ("that was the last question") would be untrue
            return self._close(session, "The student asked to stop.", line=EARLY_END_LINE)
        if label == "clarify" and session["rephrases_used"] < 2:
            session["rephrases_used"] += 1
            self._say(session, "rephrase", self._rephrase(question, live=not session.get("script_mode")), first=True)
            return "rephrase"
        if label == "off_topic" and session["redirects_used"] < 1:
            session["redirects_used"] += 1
            self._say(session, "redirect", "Let me bring us back to the question. " + question["text"], first=True)
            return "redirect"
        if (label == "partial" and can_follow) or (label == "answered" and can_follow and policy in ("one_per_question", "question_bank")):
            written = kind == "written"
            if written or not session.get("script_mode"):  # script mode asks only a bank's written follow-up
                session["follow_ups_used"] += 1
                filler = not written and self._filler(session)  # "Okay." covers the model's writing time
                # a follow-up the model writes from the student's answer never touches the clip cache
                self._say(session, "follow_up", self._follow_up(question, reply, kind), first=True, clip=written, interrupt=not filler)
                return "follow_up"
        return self._next(session, "That's okay. " if label == "skip" else "")

    def _filler(self, session: dict[str, Any]) -> bool:
        """Play the pre-rendered "Okay." clip while the model writes a live follow-up. True when it played,
        so the follow-up queues behind it instead of cutting it off."""
        if getattr(self, "filler", None) is None or not session.get("backend_session"):
            return False
        try:
            return bool(self.filler(int(session["backend_session"])))
        except Exception as exc:
            self.log("filler_error", {"error": str(exc)[:200]})
            return False

    def _next(self, session: dict[str, Any], prefix: str) -> str:
        self._enter_script_mode(session)  # a backend fault seen during this question switches here, at the boundary
        if session.get("board") is not None:
            return self._next_card(session, prefix)
        session["cursor"] += 1
        session["follow_ups_used"] = session["rephrases_used"] = session["redirects_used"] = 0
        question = self._question(session)
        if question is None:
            return self._close(session, "All questions asked.")
        index = session["transition_index"]
        if prefix.strip():  # "That's okay. " is already spoken: do not follow it with a transition that starts "Okay"
            index += next((step for step in range(len(TRANSITIONS))
                           if not TRANSITIONS[(index + step) % len(TRANSITIONS)].startswith("Okay")), 0)
        transition = TRANSITIONS[index % len(TRANSITIONS)]
        session["transition_index"] = index + 1
        self._say(session, "transition", (prefix + transition).strip(), first=True)
        self._say(session, "question", question["text"], first=False)
        return "next_question"

    # ---------------------------------------------------------------- index cards: flip a card, answer it and one follow-up
    def _next_card(self, session: dict[str, Any], prefix: str) -> str:
        """The card is finished: put it aside, then end the exam or ask for the next card."""
        board = session["board"]
        if board["current"] is not None and board["current"] not in board["done"]:
            board["done"].append(board["current"])
        board["current"] = None
        session["follow_ups_used"] = session["rephrases_used"] = session["redirects_used"] = 0
        if len(board["done"]) >= min(board["target"], board["size"]):
            return self._close(session, "All cards answered.")
        self._say(session, "board", (prefix + PICK_LINE).strip(), first=True)
        return "next_card"

    def flip(self, session_id: str, index: Any) -> dict[str, Any]:
        """The student flipped card `index` (0 based, in board order): the examiner asks its question."""
        with self.lock:
            require_space(self.session_dir)
            session = self._load(session_id)
            board = session.get("board")
            if board is None:
                raise ValueError("This exam does not use index cards.")
            if session["status"] != "active":
                return self._public(session)
            if type(index) is not int or not 0 <= index < board["size"]:
                raise ValueError("Pick one of the cards on the table.")
            if self._live_draft(session) is not None:
                raise ValueError("Submit or redo the answer you already recorded first.")
            if board["current"] is not None:
                if board["current"] == index:
                    return self._public(session)  # the same click arrived twice
                raise ValueError("Finish the card you already flipped first.")
            if index in board["done"]:
                raise ValueError("That card is already done. Pick a card that is still face down.")
            if self._overdue(session):
                opened = self._open_turn(session)  # so an upload already in flight for it is still saved (_late)
                self._time_up(session)
                session["ended"].update(opened)
                self._save(session)
                return self._public(session)
            self._enter_script_mode(session)
            board["current"], session["cursor"] = index, index
            board["flips"].append({"card": index + 1, "question_id": session["question_ids"][index], "t": now()})
            session["follow_ups_used"] = session["rephrases_used"] = session["redirects_used"] = 0
            question = self._question(session)
            self._say(session, "question", question["text"], first=True)
            self._save(session)
        self.log("interview_card_flipped", {"session": session_id, "card": index + 1, "done": len(board["done"])})
        return self._public(session)

    def _board_public(self, session: dict[str, Any]) -> dict[str, Any] | None:
        """What the student's table shows: plain card backs face down (the number is only the card's place on the
        table, for the page and the record, never printed on the card), the flipped card's question and, once it is
        asked, its follow-up, and the finished cards."""
        board = session.get("board")
        if board is None:
            return None
        cards = []
        for index, question_id in enumerate(session["question_ids"][:board["size"]]):
            state = "current" if index == board["current"] else "done" if index in board["done"] else "down"
            card = {"number": index + 1, "state": state}
            if state != "down":  # a face-down card never shows its question
                question = next((q for q in session["questions"] if q["id"] == question_id), {})
                card.update(text=question.get("text", ""), topic=question.get("topic", ""))
            if state == "current":  # the follow-up asked on this card, shown on the card as the examiner asks it
                follow = None
                for turn in reversed(session["turns"]):
                    if turn.get("question_id") != question_id or turn["speaker"] != "avatar":
                        continue
                    if turn["kind"] == "follow_up":
                        follow = turn["text"]
                        break
                    if turn["kind"] == "question":
                        break
                if follow:
                    card["follow_up"] = follow
            cards.append(card)
        return {"cards": cards, "choosing": self._choosing(session), "answered": len(board["done"]),
                "target": min(board["target"], board["size"]), "current": None if board["current"] is None else board["current"] + 1}

    def _close(self, session: dict[str, Any], reason: str, line: str | None = None) -> str:
        bank = self._selftest_bank() if session.get("selftest") else self.bank(session["bank"]["id"])
        self._say(session, "closing", line or bank.get("closing", CLOSING_FALLBACK), first=True)
        session["status"] = "done"
        session["ended"] = {"at": now(), "reason": reason}
        return "close"

    def _follow_up(self, question: dict[str, Any], reply: str, kind: str | None = None) -> str:
        """The follow-up's words: the written one (kind "written", from follow_up_kind), else the model's."""
        if (kind or follow_up_kind(question)) == "written":
            return self._clean_question(question["follow_up"], FOLLOW_UP_FALLBACK, model_written=False)
        hints = "; ".join(question.get("probe_hints", [])) or "none given"
        user = (f"Current question: {question['text']}\nTopic: {question.get('topic', '')}\n"
                f"What the professor wants probed (guidance for you only, never read it aloud): {hints}\n"
                f"Student's answer: {reply[:1500]}\nFollow-up question:")
        return self._clean_question(self.generate(FOLLOW_UP_SYSTEM, user, 60), FOLLOW_UP_FALLBACK)

    @staticmethod
    def has_configured_followup(question):
        """Whether the bank itself sets a follow-up for this question (what the "question_bank" policy asks)."""
        return follow_up_kind(question, "question_bank") != "none"

    def _rephrase(self, question: dict[str, Any], live: bool = True) -> str:
        # script mode (live=False) asks no model: the question is said again as written
        text = self.generate(REPHRASE_SYSTEM, f"Question: {question['text']}\nRephrased question:", 70) if live else ""
        return "Sure. " + self._clean_question(text, question["text"])

    @staticmethod
    def _clean_question(text: str, fallback: str, model_written: bool = True) -> str:
        """Tidy a line before the avatar says it. strip_judgment applies only to model_written text (a generated
        follow-up or rephrasing); a professor's written follow-up is never edited for judgment words, and the
        fallback (bank text) is returned as given."""
        text = (text or "").strip().strip('"').strip()
        text = re.sub(r"\s*\u2014\s*", ", ", text).replace("\u2013", "-")  # no em or en dashes in anything the avatar says
        text = re.sub(r"\s+", " ", text).replace(" ,", ",")
        text = re.sub(r"^(follow-?up( question)?|rephrased( question)?|question)\s*:\s*", "", text, flags=re.I)
        if model_written:
            text = strip_judgment(text)  # "Great answer! Can you give an example?" is asked as "Can you give an example?"
        match = re.search(r"^.*?\?", text)
        text = (match.group(0) if match else text)[:240].strip()
        if model_written and judges_answer(text):
            return fallback  # "Can you explain why that answer was wrong?" grades out loud: ask the neutral line instead
        if model_written:
            text = drop_praise_lead_in(text)  # "That's a great point, how would it scale?" is asked as "How would it scale?"
            if judges_answer(text):
                return fallback
        return text if len(text.split()) >= 3 else fallback

    # ---------------------------------------------------------------- sessions: repeat, end, notes, listing and the Markdown record
    def reconnect(self, session_id: str, backend_session: int) -> dict[str, Any]:
        with self.lock:
            session = self._load(session_id)
            if session["status"] != "active":
                return self._public(session)  # acknowledge a lost final Submit reply after reconnect
            session["backend_session"] = backend_session
            avatar = self.catalog.avatar(session["avatar"]["id"])
            self.set_voice(avatar["id"], float(avatar.get("speed", 1.0)), float(avatar.get("pitch", 1.0)))
            self._save(session)
            if self._live_draft(session) is not None:
                return self._public(session)
            return self.repeat(session_id)

    def repeat(self, session_id: str) -> dict[str, Any]:
        with self.lock:
            session = self._load(session_id)
            if self._live_draft(session) is not None:
                return self._public(session)  # review/reconnect must not expire an unsubmitted recording
            last = next((t for t in reversed(session["turns"]) if t["speaker"] == "avatar" and t["kind"] in ("question", "follow_up", "rephrase", "redirect")), None)
            if self._overdue(session):
                opened = self._open_turn(session)  # so an upload already in flight for it is still saved (_late)
                self._time_up(session)
                session["ended"].update(opened)
                self._save(session)
            elif self._choosing(session):  # index cards, between cards: there is no question to repeat
                self._say(session, "board", PICK_AGAIN_LINE, first=True)
                self._save(session)
            elif session["status"] == "active" and last:
                self._say(session, "repeat", last["text"], first=True, clip=last["kind"] != "follow_up")
                self._save(session)
        return self._public(session)

    def end(self, session_id: str, by_professor: bool = False) -> dict[str, Any]:
        """End the exam now. by_professor: the professor pressed End exam (Sessions or Live), so the record and the
        student's end screen say so; without it the student pressed End on their own page."""
        with self.lock:
            # an upload the gateway already received saves its turn first (bounded wait; Codex re-vote 3)
            self._wait_for_uploads(session_id)
            self.drafts.pop(session_id, None)  # an answer that was never submitted is never saved
            session = self._load(session_id)
            opened = self._open_turn(session)
            if self._overdue(session):
                self._time_up(session)
                session["ended"].update(opened)
                self._save(session)
            elif session["status"] == "active":
                self._close(session, "Ended by the professor." if by_professor else "Ended from the screen.", line=EARLY_END_LINE)
                session["ended"].update(opened)
                self._save(session)
        return self._public(session)

    def get(self, session_id: str) -> dict[str, Any]:
        return self._load(session_id)

    def save_notes(self, session_id: str, notes: str) -> dict[str, Any]:
        with self.lock:
            session = self._load(session_id)
            session["professor_notes"] = str(notes)[:20000]
            self._save(session)
            return session

    def suggest_attainment(self, session_id, turn_index):
        from attainment import suggest
        with self.lock:
            session = self._load(session_id)
            if session['status'] == 'active':
                raise ValueError('Finish the exam before generating attainment suggestions.')
            if type(turn_index) is not int or not 0 <= turn_index < len(session['turns']) or session['turns'][turn_index]['speaker'] != 'student':
                raise ValueError('Select a student answer.')
            turn = session['turns'][turn_index]
            question = self.assessment_question(session, turn_index)
            answer = turn['text']
        # Do not hold the session lock during model inference or involve the live turn pipeline.
        result = suggest(question, answer, getattr(self, 'attainment_generate', self.generate))
        result.update({'generated_at': now(), 'model': self.decider.model, 'criteria_source': 'exam question snapshot'})
        with self.lock:
            session = self._load(session_id)  # deleted sessions are never recreated
            if session['turns'][turn_index]['text'] != answer:
                raise ValueError('The answer changed. Generate the suggestion again.')
            session['turns'][turn_index]['attainment'] = result
            self._save(session)
        return session

    @staticmethod
    def assessment_question(session, turn_index):
        turn = session['turns'][turn_index]
        parent = next(q for q in session['questions'] if q['id'] == turn['question_id'])
        asked = next((t for t in reversed(session['turns'][:turn_index]) if t['speaker'] == 'avatar' and t['kind'] in ('question', 'follow_up', 'rephrase', 'redirect')), None)
        if asked and asked['kind'] == 'follow_up':
            written = follow_up_kind(parent) == 'written'
            return {**parent, 'text': asked['text'], 'answer_requirement': parent.get('follow_up_answer_requirement', 'auto'), 'strong_points': parent.get('follow_up_strong_points', []) if written else []}
        return parent

    @staticmethod
    def validate_student(student):
        if not isinstance(student, dict):
            raise ValueError("Enter the student's first name, last name, and nine-digit JAC card number.")
        first = str(student.get("first_name", "")).strip()
        last = str(student.get("last_name", "")).strip()
        jac = student.get("jac_number", "")
        if not first or not last or len(first) > 60 or len(last) > 60 or any(ord(c) < 32 for c in first + last):
            raise ValueError("First and last name are required and must each be at most 60 characters.")
        if not isinstance(jac, str):
            raise ValueError("JAC card number must be exactly nine digits (include any leading zeros).")
        jac = normalize_jac(jac)  # spaces and dashes dropped; exactly nine digits, leading zeros kept
        return {"first_name": first, "last_name": last, "jac_number": jac}

    # ---------------------------------------------------------------- student check-in
    def _check_in(self, student: Any, config: dict[str, Any] | None = None) -> tuple[dict[str, str], dict[str, Any], dict[str, Any]]:
        """Validate the details and, when the class-list check is on, match them to the course's class list.

        Returns (student as recorded, identity record, config). Every mismatch gets the same message, so the
        page never says which part was wrong, and repeated misses lock the number (and then the station) for a while.
        """
        config = config if config is not None else self.get_config()
        student = self.validate_student(student)
        if config["identity_check"] != "class_list":
            return student, {"method": "none", "checked_at": now()}, config
        jac = student["jac_number"]
        self.tries.check(jac)
        entry = self.class_lists.match(config["course_id"], student["first_name"], student["last_name"], jac)
        if entry is None:
            self.tries.fail(jac)
            self.log("check_in_failed", {"course": config["course_id"], "exam": config["exam_id"], "jac": mask_jac(jac)})
            raise ValueError(GENERIC_MISMATCH)
        self.tries.clear(jac)
        identity = {"method": "class_list", "checked_at": now(), "course_id": config["course_id"],
                    "entered": {"first_name": student["first_name"], "last_name": student["last_name"]},
                    "preferred_name": entry.get("preferred_name") or ""}
        # the class list spelling is the official one, whatever case or accents the student typed
        return {"first_name": entry["first_name"], "last_name": entry["last_name"], "jac_number": jac}, identity, config

    def _attempt_state(self, config: dict[str, Any], jac: str) -> tuple[dict[str, Any] | None, int, int]:
        """(an unfinished session still within its time, attempts used, attempts allowed) for this exam."""
        record = self.attempts.record(config["course_id"], config["exam_id"], jac)
        resumable = None
        for row in reversed(record["sessions"]):
            try:
                session = self._load(row["session_id"])
            except (OSError, ValueError, json.JSONDecodeError):
                continue  # deleted by the professor: it still counts as an attempt
            if session["status"] != "active":
                continue
            if self._overdue(session):
                opened = self._open_turn(session)  # so an upload already in flight for it is still saved (_late)
                self._time_up(session)  # the time ran out while the student was away: it counts and is closed
                session["ended"].update(opened)
                self._save(session)
            elif resumable is None:
                resumable = session
        allowed = int(config["attempts_allowed"]) + len(record["retakes"])
        return resumable, len(record["sessions"]), allowed

    def check_student(self, student: Any, exam: Any = None) -> dict[str, Any]:
        """The student page's early check (on Continue): same rules as Start, but nothing is created."""
        with self.lock:
            chosen = self.config_for(exam)
            if self._closed(chosen):
                raise ValueError(EXAM_CLOSED_FOR_STUDENTS)
            student, identity, config = self._check_in(student, chosen)
            resume = None
            if identity["method"] == "class_list":
                resumable, used, allowed = self._attempt_state(config, student["jac_number"])
                if resumable is not None:
                    resume = {"seconds_left": self._seconds_left(resumable), "question_number": min(resumable["cursor"] + 1, len(resumable["question_ids"])),
                              "question_total": len(resumable["question_ids"])}
                elif used >= allowed:
                    raise ValueError(ALREADY_TAKEN)
            return {"ok": True, "checked": identity["method"], "first_name": student["first_name"], "last_name": student["last_name"], "resume": resume}

    def _resume(self, session: dict[str, Any], backend_session: int | None, consent_record: dict[str, Any]) -> dict[str, Any]:
        """Pick an unfinished session back up: the clock keeps running from the first start."""
        last = next((t for t in reversed(session["turns"]) if t["speaker"] == "avatar" and t["kind"] in ("question", "follow_up", "rephrase", "redirect")), None)
        session["backend_session"] = backend_session  # the voice goes to this page's new link
        session.setdefault("resumes", []).append({"at": now(), "consent": consent_record})
        if self._choosing(session):
            line = f"{RESUME_LINE} {PICK_AGAIN_LINE}"
        else:
            line = f"{RESUME_LINE} {last['text']}" if last else RESUME_LINE
        self._say(session, "resume", line, first=True)
        self._save(session)
        self.log("interview_resumed", {"session": session["id"]})
        # say only the welcome-back line, not the earlier lines still waiting for an answer
        return {**self._public(session), "utterance": line, "resumed": True}

    def _deadline(self, session: dict[str, Any]) -> datetime | None:
        value = session.get("deadline")
        return datetime.fromisoformat(value) if value else None

    def _seconds_left(self, session: dict[str, Any]) -> int | None:
        deadline = self._deadline(session)
        return None if deadline is None else max(0, int((deadline - datetime.now(timezone.utc)).total_seconds()))

    def _overdue(self, session: dict[str, Any]) -> bool:
        deadline = self._deadline(session)
        return session.get("status") == "active" and deadline is not None and datetime.now(timezone.utc) >= deadline

    def _time_up(self, session: dict[str, Any]) -> None:
        self._say(session, "closing", TIME_UP_LINE, first=True)
        session["status"] = "done"
        session["ended"] = {"at": now(), "reason": "The time allowed ran out."}

    def attempts_for(self, session_id: str) -> dict[str, Any]:
        """Attempts used and allowed for this session's student on this exam (class-list sessions only)."""
        session = self._load(session_id)
        identity = session.get("identity") or {}
        if identity.get("method") != "class_list":
            return {"tracked": False}
        course, exam, jac = session["course"]["id"], session["exam"]["id"], session["student"]["jac_number"]
        record = self.attempts.record(course, exam, jac)
        return {"tracked": True, "used": len(record["sessions"]), "allowed": int(self.get_config()["attempts_allowed"]) + len(record["retakes"]),
                "retakes": len(record["retakes"])}

    def allow_retake(self, session_id: str, note: str = "") -> dict[str, Any]:
        """A professor lets this student take the exam once more (a dropped connection, an accommodation)."""
        with self.lock:
            session = self._load(session_id)
            if (session.get("identity") or {}).get("method") != "class_list":
                raise ValueError("Retakes apply to sessions checked against a class list.")
            self.attempts.grant_retake(session["course"]["id"], session["exam"]["id"], session["student"]["jac_number"], note)
        self.log("retake_allowed", {"session": session_id})
        return self.attempts_for(session_id)

    def delete_session(self, session_id: str) -> dict:
        with self.lock:
            if self.demo_sessions.pop(session_id, None) is not None:
                self.drafts.pop(session_id, None)
                return {"ok": True, "session_id": session_id}
            path = self._path(session_id)
            # Only remove this validated session's record and generated transcript.
            # No directory traversal or recursive deletion. The lock also prevents
            # an in-flight answer from recreating the session after deletion.
            session = self._load(session_id)
            from recordings import path_for
            if getattr(self.catalog, "course_db", None) is not None:
                import store
                store.remove_attempt(self.catalog.course_db, session_id)
            for turn in session.get("turns", []) + session.get("unheard", []):
                if turn.get("recording"):
                    path_for(self.recording_dir, session_id, turn["recording"]["id"]).unlink(missing_ok=True)
            path.with_suffix(".md").unlink(missing_ok=True)
            path.with_suffix(".tmp").unlink(missing_ok=True)
            path.unlink()
        self.log("interview_deleted", {"session": session_id})
        return {"ok": True, "session_id": session_id}

    def recording(self, session_id, recording_id):
        with self.lock:
            session = self._load(session_id)
            if not any(t.get("recording", {}).get("id") == recording_id
                       for t in session.get("turns", []) + session.get("unheard", [])):
                raise FileNotFoundError("Recording unavailable for this answer.")
            from recordings import path_for
            return path_for(self.recording_dir, session_id, recording_id).read_bytes()

    def peek(self, session_id: str) -> dict[str, Any]:
        """The student-facing state without changing anything (used when no words were heard)."""
        return self._public(self._load(session_id))

    def list_sessions(self, limit: int | None = None) -> list[dict[str, Any]]:
        rows = []
        for path in sorted(self.session_dir.glob("*.json"), reverse=True)[:limit]:
            try:
                session = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            course = session.get("course") or {"id": "unfiled", "title": "Sessions from before courses existed"}
            exam = session.get("exam") or {"id": session["bank"]["id"], "title": session["bank"]["title"]}
            rows.append({"id": session["id"], "created": session["created"], "updated": session.get("updated"), "status": session["status"],
                         "student_label": session["student_label"], "student": session.get("student"), "bank_title": session["bank"]["title"], "mode": session["bank"]["mode"],
                         "identity_method": (session.get("identity") or {}).get("method", "none"), "ended_reason": (session.get("ended") or {}).get("reason"),
                         "course_id": course["id"], "course_title": course["title"], "exam_id": exam["id"], "exam_title": exam["title"],
                         "avatar_name": (session.get("avatar") or {}).get("name", session["settings"].get("persona", "Interviewer")),
                         "answers": sum(1 for t in session["turns"] if t["speaker"] == "student"),
                         "questions": self._progress(session)[1], "reached": self._progress(session)[0],
                         **({"owner": session["owner"]} if session.get("owner") is not None else {})})
        return rows

    def _public(self, session: dict[str, Any], heard: str | None = None) -> dict[str, Any]:
        spoken = []  # what the avatar just said: the run of avatar turns at the end
        for turn in reversed(session["turns"]):
            if turn["speaker"] != "avatar":
                break
            if turn["kind"] == "board" and spoken:
                break  # index cards: a flipped card's question (or a new "pick a card") starts its own run
            spoken.insert(0, turn["text"])
            if session.get("board") is not None and turn["kind"] == "repeat":
                break  # index cards: a repeat is said on its own, not after the line (or the repeats) before it
        run = len(session["turns"]) - len(spoken)
        lead = session["turns"][run] if spoken else None
        # only the move's name reaches the student view (how it was chosen stays in the record)
        move = {"name": lead["move"], "seq": run} if lead and lead.get("move") else None
        board = self._board_public(session)
        number, total = self._progress(session)
        return {"session_id": session["id"], "audio_turn": len(session["turns"]), "status": session["status"], "done": session["status"] != "active",
                "utterance": " ".join(spoken), "heard": self.student_transcript(session, heard), "move": move, "question_number": number,
                "question_total": total, "mode": session["bank"]["mode"], "persona": session["settings"]["persona"],
                "mode_note": (session.get("mode") or {}).get("note"),
                "deadline": session.get("deadline"), "seconds_left": self._seconds_left(session) if session["status"] == "active" else None,
                "ended_reason": (session.get("ended") or {}).get("reason"),   # why it ended, so the end screen can say it truthfully
                **({"board": board} if board is not None else {})}

    @staticmethod
    def _progress(session: dict[str, Any]) -> tuple[int, int]:
        """(question or card number, total). Index cards count the cards to answer, not the cards on the table."""
        board = session.get("board")
        if board is None:
            return min(session["cursor"] + 1, len(session["question_ids"])), len(session["question_ids"])
        target = min(board["target"], board["size"])
        return min(len(board["done"]) + 1, target), target

    def export_markdown(self, session_id: str, session: dict[str, Any] | None = None) -> str:
        session = session or self._load(session_id)
        persona = session["settings"].get("persona", "Interviewer")
        course = (session.get("course") or {}).get("title", "")
        lines = [f"# {session['bank']['title']}", "",
                 *([f"- Course: {course}"] if course else []),
                 f"- Session: `{session['id']}`", f"- Student: {session['student_label']}", f"- Started: {session['created']}",
                 *([f"- First name: {session['student']['first_name']}", f"- Last name: {session['student']['last_name']}", f"- JAC card number: {session['student']['jac_number']}"] if session.get("student") else []),
                 *([f"- Check-in: matched the course class list at {session['identity']['checked_at']}"] if (session.get("identity") or {}).get("method") == "class_list" else []),
                 *([f"- Time allowed: {session['time_allowed_minutes']} minutes"] if session.get("time_allowed_minutes") else []),
                 f"- Status: {session['status']}", f"- Mode: {session['bank']['mode'].replace('_', ' ')}",
                 f"- Avatar: {persona}",
                 *([f"- Index cards: {len(session['board']['done'])} of {min(session['board']['target'], session['board']['size'])} answered, "
                    f"{session['board']['size']} cards on the table; turned over in this order (table places, counted from the top left): "
                    + (", ".join(str(f["card"]) for f in session["board"]["flips"]) or "none")] if session.get("board") else []),
                 *([f"- Script mode: bank lines only, no live model ({script_note(session)})"] if session.get("script_mode") else []),
                 f"- Consent: text logging agreed at {session['consent']['at']}; audio retained for playback" if session['consent'].get('audio_saved') else f"- Consent: text logging agreed at {session['consent']['at']}; no audio or video saved",
                 f"- Note: {ROUTER_NOTE}", "", "## Transcript", ""]
        for turn in session["turns"]:
            who = persona if turn["speaker"] == "avatar" else session["student_label"]
            redone = f", redone {turn['redos']} time{'' if turn['redos'] == 1 else 's'}" if turn.get("redos") else ""
            redone += ", withdrawn: the student asked to answer again" if turn.get("withdrawn") else ""
            redone += ", taken back by a redo" if turn.get("undone") else ""
            lines.append(f"**{who}** ({turn['kind'].replace('_', ' ')}{redone}): {turn['text']}")
            if turn.get("audio_check"):
                lines.append(f"Recording check: {turn['audio_check']}.")
            if turn.get('attainment'):
                from attainment import COVERAGE, POINT_WORDS   # the same words as the professor's screen
                suggestion = turn['attainment']
                lines.append(f"Suggested coverage of the expected points (not a grade): {COVERAGE.get(suggestion.get('level'), 'No criteria provided')}. {suggestion['explanation']}")
                for point in suggestion.get('points', []):
                    lines.append(f"- {point['criterion']}: {POINT_WORDS.get(point['status'], point['status'])}. {point['reason']}")
            if turn.get('professor_attainment'):
                from attainment import LEVELS
                review = turn['professor_attainment']
                lines.append(f"Professor attainment decision: {LEVELS[review['level']]}. {review['note']}")
            lines.append("")
        if session.get("unheard"):
            lines += ["## Recordings with no speech detected", "",
                      "Speech recognition heard nothing in these recordings, so none was saved as an answer. Each is "
                      "kept, for the question it was recorded for, in case it holds quiet speech.", ""]
            for item in session["unheard"]:
                lines.append(f"- {item['t']}, question {item.get('question_id')}: {item['audio_check']}.")
            lines.append("")
        lines += ["## Routing log (not grades)", ""]
        for item in session["decisions"]:
            detail = item["rule"] or (f"model {item['decision']['label'] or 'abstained'} at {item['decision']['confidence']:.2f}" if item.get("decision") else "default")
            lines.append(f"- {item['question_id']}: {item['label']} -> {item['action']} ({detail})")
        moved = [t for t in session["turns"] if t.get("move")]
        if moved:
            lines += ["", "## Avatar moves (presentation only, not grades)", ""]
            for turn in moved:
                how = turn.get("move_source", "rule") + (f" at {turn['move_confidence']:.2f}" if turn.get("move_confidence") is not None else "")
                lines.append(f"- {turn['kind'].replace('_', ' ')}: {turn['move']} ({how}, {turn.get('move_ms', 0)} ms)")
        if session.get("professor_notes"):
            lines += ["", "## Legacy professor notes", "", session["professor_notes"], ""]
        return "\n".join(lines)
