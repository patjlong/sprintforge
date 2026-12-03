"""Exam report for the professor: what was asked, how and when, what the student said, and what it rests on.

Trello card "Analytics report (never a grade)": "As a professor, I want to be able to read a report on content,
voice and tone that never assigns a grade so that I grade with evidence." The layout follows the whiteboard
sketch: EXAM REPORT, the full exam recording in the top corner, then one numbered row per question with
QE (the exam question), QA (how and when it was asked), R (the response) and the documents used, each a link.

NEVER A GRADE. This module reads only the saved session record and its answer recordings. It never calls a
model, and it leaves out everything that could read as a verdict: the optional AI answer coverage
(turn["attainment"]), the professor's own attainment decision, the routing labels in session["decisions"] and
the professor's private notes. What it adds is measured, not judged: lengths, timings, pauses, loudness and
pitch from the WAV, and words heard in the transcript. `assert_no_grade` is checked by the tests.

Browser based. Plain HTML pages with no script and no outside files, served by the gateway, so any browser
signed in as the professor on the server can open them. Every link is relative to the page's own address,
/gw/interview/report_page?id=..., so it resolves under /gw/interview/ through the Vite /gw proxy on a laptop
and through the box edge (controller/edge.py), where every /gw/* route other than the student's needs the
professor cookie. Nothing points off the machine. The audio routes answer byte ranges, so seeking works.

Routes (gateway.py, all GET, professor only on the box):
  /interview/report?id=           this report as JSON
  /interview/report_page?id=      this report as a self-contained HTML page (no script)
  /interview/report_question?id=&n=[&play=<turn>]   one question: how and when it was asked, each answer's player
                                  (play= starts that answer) and its full transcript, the measured facts, the documents
  /interview/report_audio?id=     the full exam recording: every saved answer in order, one second apart
  /interview/report_material?id=&name=[&as=md]   a document a question in this session was drafted from
"""

from __future__ import annotations

import array
import html
import io
import math
import re
import sys
import wave
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from recordings import path_for

RATE = 16000
FRAME = 320             # 20 ms analysis frames
GAP_SECONDS = 1.0       # silence between answers in the full exam recording
PAUSE_SECONDS = 1.0     # a silence this long inside an answer counts as a pause
NO_ANSWER = "(No answer before the time limit.)"   # interview.time_up's placeholder text

# how each avatar line that put the question to the student is described (QA)
ASKED_HOW = {"question": "Asked", "follow_up": "Follow-up asked", "rephrase": "Rephrased", "redirect": "Brought back to the question",
             "repeat": "Repeated at the student's request", "resume": "Asked again after a reconnect"}
FILLERS = ("um", "uh", "uhm", "umm", "erm", "er", "hmm", "mm")
HEDGES = ("i think", "i guess", "i believe", "i'm not sure", "im not sure", "not sure", "maybe", "probably",
          "kind of", "sort of", "i don't know", "i dont know")
STOPWORDS = set("""about above after again against also among because been before being below between both could does doing
during each from further have having here into itself just more most other over same should some such than that their
theirs them then there these they this those through under until very were what when where which while with would your
yours example examples give""".split())
# fields that must never appear in a report (assert_no_grade)
GRADE_KEYS = {"grade", "score", "level", "attainment", "professor_attainment", "decision", "decisions", "label", "points_awarded"}

MEDIA = {".pdf": ("application/pdf", True), ".md": ("text/plain; charset=utf-8", True), ".txt": ("text/plain; charset=utf-8", True),
         ".csv": ("text/plain; charset=utf-8", True)}


# ------------------------------------------------------------------------------------ small helpers
def _when(stamp: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(stamp))
    except (TypeError, ValueError):
        return None


def _mmss(seconds: float | None) -> str:
    if seconds is None:
        return ""
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _clock(stamp: str | None) -> str:
    moment = _when(stamp)
    return moment.astimezone().strftime("%b %d, %I:%M:%S %p %Z").replace(" 0", " ") if moment else ""


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", (text or "").lower())


def _count_phrases(text: str, phrases: tuple[str, ...]) -> dict[str, int]:
    low = " " + " ".join(_words(text)) + " "
    found = {}
    for phrase in phrases:
        hits = low.count(" " + phrase + " ")
        if hits:
            found[phrase] = hits
    # "not sure" inside "i'm not sure" is one hedge, not two
    for longer, shorter in (("i'm not sure", "not sure"), ("im not sure", "not sure")):
        if longer in found and shorter in found:
            found[shorter] -= found[longer]
            if found[shorter] <= 0:
                found.pop(shorter)
    return found


def _content_words(text: str) -> list[str]:
    seen = []
    for word in re.findall(r"[a-z][a-z'-]+", (text or "").lower()):
        word = word.strip("'-")
        if len(word) >= 4 and word not in STOPWORDS and word not in seen:
            seen.append(word)
    return seen


def _stem(word: str) -> str:
    for ending in ("ies", "es", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)]
    return word


# ------------------------------------------------------------------------------------ audio
def read_samples(data: bytes) -> list[int]:
    """16-bit mono PCM samples from a saved answer WAV (the format recordings.encode_audio writes)."""
    with wave.open(io.BytesIO(data)) as wav:
        if wav.getsampwidth() != 2 or wav.getnchannels() != 1:
            raise ValueError("Unexpected recording format.")
        frames = wav.readframes(wav.getnframes())
    samples = array.array("h")
    samples.frombytes(frames)
    if sys.byteorder == "big":
        samples.byteswap()
    return list(samples)


def _pitch(samples: list[int], voiced: list[int]) -> dict[str, Any] | None:
    """Median and spread of the speaking pitch from voiced frames, or None without numpy or enough voice."""
    try:
        import numpy as np
    except ImportError:
        return None
    if len(voiced) < 10:
        return None
    signal = np.asarray(samples, dtype=np.float64) / 32768.0
    step = max(1, len(voiced) // 600)            # at most ~600 frames: fast enough for a long answer
    low, high = RATE // 400, RATE // 70           # 70 to 400 Hz covers speaking voices
    found = []
    for index in voiced[::step]:
        start = index * FRAME
        window = signal[start:start + 2 * FRAME]
        if len(window) < 2 * FRAME:
            continue
        window = window - window.mean()
        energy = float(np.dot(window, window))
        if energy <= 1e-9:
            continue
        corr = np.correlate(window, window, mode="full")[len(window) - 1:]
        lag = low + int(np.argmax(corr[low:high]))
        if corr[lag] / energy >= 0.45:
            found.append(RATE / lag)
    if len(found) < 5:
        return None
    p10, median, p90 = (float(v) for v in np.percentile(found, [10, 50, 90]))
    return {"median_hz": round(median), "range_hz": [round(p10), round(p90)],
            "spread_semitones": round(12 * math.log2(p90 / p10), 1) if p10 > 0 else None}


def _frame_levels(samples: list[int]) -> list[float]:
    """RMS level (0..1) of each 20 ms frame. numpy when present (the box has it: a long exam renders in well under
    a second), plain Python otherwise."""
    frames = len(samples) // FRAME
    if not frames:
        return []
    try:
        import numpy as np
    except ImportError:
        return [math.sqrt(sum(v * v for v in samples[i * FRAME:(i + 1) * FRAME]) / FRAME) / 32768.0 for i in range(frames)]
    block = np.asarray(samples[:frames * FRAME], dtype=np.float64).reshape(frames, FRAME) / 32768.0
    return np.sqrt((block * block).mean(axis=1)).tolist()


def voice_facts(samples: list[int]) -> dict[str, Any]:
    """Measured facts about one answer's sound. Descriptive only: no 'good' or 'bad'."""
    seconds = len(samples) / RATE
    rms = _frame_levels(samples)
    if not rms:
        return {"seconds": round(seconds, 1), "speech_heard": False}
    ordered = sorted(rms)
    loud = ordered[int(len(ordered) * 0.95) - 1 if len(ordered) > 1 else 0]
    threshold = max(0.01, loud * 0.15)
    voiced = [i for i, value in enumerate(rms) if value >= threshold]
    if not voiced:
        return {"seconds": round(seconds, 1), "speech_heard": False}
    frame_seconds = FRAME / RATE
    pauses, longest, run = 0, 0.0, 0
    for i in range(voiced[0], voiced[-1] + 1):
        if rms[i] < threshold:
            run += 1
            continue
        if run * frame_seconds >= PAUSE_SECONDS:
            pauses += 1
            longest = max(longest, run * frame_seconds)
        run = 0
    levels = [20 * math.log10(rms[i]) for i in voiced if rms[i] > 0]
    mean = sum(levels) / len(levels)
    spread = math.sqrt(sum((v - mean) ** 2 for v in levels) / len(levels))
    return {"seconds": round(seconds, 1), "speech_heard": True,
            "started_after": round(voiced[0] * frame_seconds, 1),
            "speaking_seconds": round(len(voiced) * frame_seconds, 1),
            "pauses_over_1s": pauses, "longest_pause": round(longest, 1),
            "level_dbfs": round(mean, 1), "level_variation_db": round(spread, 1),
            "pitch": _pitch(samples, voiced)}


def content_facts(text: str, question: dict[str, Any], seconds: float | None) -> dict[str, Any]:
    """Words heard in the transcript, set beside the professor's own expected points. A word match is
    evidence for the professor to check, not a judgment that a point was made."""
    words = _words(text)
    heard = {_stem(w) for w in _content_words(text)}
    points = []
    for point in question.get("strong_points") or []:
        options = [part.strip().rstrip(":") for part in str(point).split("|") if part.strip()]
        terms = []
        for option in options:
            terms += [w for w in _content_words(option) if w not in terms]
        points.append({"point": options[0] if options else str(point),
                       "words_heard": [w for w in terms if _stem(w) in heard],
                       "words_not_heard": [w for w in terms if _stem(w) not in heard]})
    return {"words": len(words),
            # a rate from a few seconds of speech is noise, so it is shown only for an answer of 5 seconds or more
            "words_per_minute": round(len(words) / (seconds / 60)) if seconds and seconds >= 5 and words else None,
            "fillers": _count_phrases(text, FILLERS),
            "hedges": _count_phrases(text, HEDGES),
            "expected_points": points}


# ------------------------------------------------------------------------------------ the report
def _session_link(session_id: str) -> str:
    return f"session?id={quote(session_id)}"


def _recording_link(session_id: str, recording_id: str) -> str:
    return f"recording?session_id={quote(session_id)}&recording_id={quote(recording_id)}"


def _question_link(session_id: str, number: int, play: int | None = None, anchor: str = "") -> str:
    """The question's own page: its wording, when it was asked, and each answer with its player and transcript.
    play=<turn index> starts that answer playing and scrolls to it."""
    link = f"report_question?id={quote(session_id)}&n={number}"
    return link + (f"&play={play}#a{play}" if play is not None else f"#{anchor}" if anchor else "")


def _material_link(session_id: str, name: str, markdown: bool = False) -> str:
    return f"report_material?id={quote(session_id)}&name={quote(name)}" + ("&as=md" if markdown else "")


def _answer_audio(session: dict[str, Any], recording_dir: Path) -> dict[int, list[int]]:
    """Each saved answer's samples by turn index. A missing or unreadable file is left out."""
    found = {}
    for index, turn in enumerate(session.get("turns", [])):
        recording = turn.get("recording") or {}
        if turn.get("speaker") != "student" or not recording.get("id"):
            continue
        try:
            found[index] = read_samples(path_for(recording_dir, session["id"], recording["id"]).read_bytes())
        except (OSError, ValueError, EOFError, wave.Error):
            continue
    return found


def _cues(audio: dict[int, list[int]]) -> dict[int, float]:
    """Where each answer starts in the full exam recording, in seconds."""
    cues, at = {}, 0.0
    for index in sorted(audio):
        cues[index] = round(at, 2)
        at += len(audio[index]) / RATE + GAP_SECONDS
    return cues


def full_recording(session: dict[str, Any], recording_dir: Path) -> bytes:
    """Every saved answer in exam order, one second of silence apart, as one 16 kHz WAV."""
    audio = _answer_audio(session, recording_dir)
    if not audio:
        raise FileNotFoundError("This session has no saved answer recordings.")
    pcm = array.array("h")
    gap = array.array("h", [0]) * int(GAP_SECONDS * RATE)
    for number, index in enumerate(sorted(audio)):
        if number:
            pcm.extend(gap)
        pcm.extend(array.array("h", audio[index]))
    if sys.byteorder == "big":
        pcm.byteswap()
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(pcm.tobytes())
    return out.getvalue()


def _available_materials(catalog: Any, session: dict[str, Any]) -> dict[str, dict[str, Any]]:
    course, exam = (session.get("course") or {}).get("id"), (session.get("exam") or {}).get("id")
    if not catalog or not course or not exam:
        return {}
    try:
        return {row["name"]: row for row in catalog.materials(course, exam) if row.get("name")}
    except (OSError, ValueError, KeyError):
        return {}


def build(session: dict[str, Any], recording_dir: Path, catalog: Any = None) -> dict[str, Any]:
    sid = session["id"]
    turns = session.get("turns", [])
    started = _when(session.get("created"))
    audio = _answer_audio(session, recording_dir)
    cues = _cues(audio)
    materials = _available_materials(catalog, session)
    questions = session.get("questions") or [{"id": qid, "text": ""} for qid in session.get("question_ids", [])]

    def elapsed(stamp: str | None) -> float | None:
        moment = _when(stamp)
        return (moment - started).total_seconds() if moment and started else None

    rows = []
    for number, question in enumerate(questions, start=1):
        qid = question.get("id")
        asked, responses, last_ask = [], [], None
        for index, turn in enumerate(turns):
            if turn.get("question_id") != qid:
                continue
            if turn.get("speaker") == "avatar" and turn.get("kind") in ASKED_HOW:
                last_ask = turn
                asked.append({"how": ASKED_HOW[turn["kind"]], "kind": turn["kind"], "text": turn.get("text", ""),
                              "at": turn.get("t"), "clock": _clock(turn.get("t")), "elapsed": elapsed(turn.get("t")),
                              "link": _question_link(sid, number, anchor="asked")})
            elif turn.get("speaker") == "student":
                recording = turn.get("recording") or {}
                samples = audio.get(index)
                seconds = len(samples) / RATE if samples is not None else recording.get("duration")
                after = None
                if last_ask:
                    a, b = _when(last_ask.get("t")), _when(turn.get("t"))
                    after = (b - a).total_seconds() if a and b else None
                responses.append({
                    "turn_index": index, "link": _question_link(sid, number, play=index), "text": turn.get("text", ""), "at": turn.get("t"), "clock": _clock(turn.get("t")),
                    "elapsed": elapsed(turn.get("t")), "submitted_after_asked": after,
                    "input": turn.get("input_kind", "text"), "timed_out": bool(turn.get("timed_out")),
                    "redos": int(turn.get("redos") or 0),
                    "recording": ({"link": _recording_link(sid, recording["id"]), "seconds": round(seconds, 1) if seconds else None,
                                   "available": samples is not None} if recording.get("id") else None),
                    "full_recording_at": cues.get(index),
                    "voice": voice_facts(samples) if samples is not None else None,
                    # the time-limit placeholder is the system's wording, not the student's
                    "content": content_facts("" if turn.get("text") == NO_ANSWER else turn.get("text", ""), question, seconds),
                })
        documents = []
        source = question.get("source") if isinstance(question.get("source"), dict) else None
        if source and source.get("file"):
            name = str(source["file"])
            row = materials.get(name)
            converted = bool(row and (row.get("markdown") or {}).get("status") == "converted")
            documents.append({"file": name, "where": source.get("where", ""), "available": row is not None,
                              "link": _material_link(sid, name) if row else None,
                              "markdown_link": _material_link(sid, name, markdown=True) if converted else None})
        rows.append({"number": number, "question_id": qid, "topic": question.get("topic", ""),
                     "question": {"text": question.get("text", ""), "origin": question.get("origin", "bank"),
                                  # each point as the professor wrote it: the main wording, then accepted alternatives
                                  "expected_points": [[part.strip().rstrip(":") for part in str(p).split("|") if part.strip()]
                                                      for p in question.get("strong_points") or []],
                                  "link": _question_link(sid, number)},
                     "reached": bool(asked), "asked": asked, "responses": responses, "documents": documents})

    total = sum(len(s) for s in audio.values()) / RATE + GAP_SECONDS * max(0, len(audio) - 1)
    saved = [t for t in turns if t.get("speaker") == "student" and (t.get("recording") or {}).get("id")]
    report = {
        "title": "Exam report",
        "never_a_grade": ("This report shows what was asked, how and when, what the student said, and the documents behind each "
                          "question. Everything in it is measured or quoted from the saved record. It does not grade, score or "
                          "rank any answer. The professor grades."),
        "session": {"id": sid, "course": (session.get("course") or {}).get("title", ""),
                    "exam": (session.get("exam") or {}).get("title") or session.get("bank", {}).get("title", ""),
                    "student_label": session.get("student_label", ""),
                    "jac_number": (session.get("student") or {}).get("jac_number"),
                    "started": session.get("created"), "started_clock": _clock(session.get("created")),
                    "ended": (session.get("ended") or {}).get("at"), "ended_clock": _clock((session.get("ended") or {}).get("at")),
                    "end_reason": (session.get("ended") or {}).get("reason"), "status": session.get("status"),
                    "avatar": (session.get("avatar") or {}).get("name") or session.get("settings", {}).get("persona", ""),
                    "audio_consent": bool((session.get("consent") or {}).get("audio_saved")),
                    "time_allowed_minutes": session.get("time_allowed_minutes"),
                    "record_link": _session_link(sid), "transcript_link": f"export?id={quote(sid)}"},
        "full_recording": {"available": bool(audio), "link": f"report_audio?id={quote(sid)}" if audio else None,
                           "seconds": round(total, 1) if audio else 0, "answers": len(audio),
                           "missing": len(saved) - len(audio),
                           "note": ("The student's saved answers in order, one second apart. The avatar's spoken questions are "
                                    "not recorded; their wording and times are in each row.")},
        "rows": rows,
    }
    assert_no_grade(report)
    return report


def assert_no_grade(value: Any, where: str = "report") -> None:
    """Refuse to hand out a report that carries a grade-like field anywhere."""
    if isinstance(value, dict):
        for key, item in value.items():
            if str(key).lower() in GRADE_KEYS:
                raise AssertionError(f"{where}.{key} looks like a grade; the exam report never carries one.")
            assert_no_grade(item, f"{where}.{key}")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            assert_no_grade(item, f"{where}[{i}]")


# ------------------------------------------------------------------------------------ documents
def material_file(catalog: Any, session: dict[str, Any], name: str, markdown: bool) -> tuple[bytes, str, str | None]:
    """A document one of this session's questions was drafted from: (body, content type, download name or None).
    Only names a question in this session points to are served, from this session's course and exam folder."""
    used = {str((q.get("source") or {}).get("file")) for q in session.get("questions") or [] if isinstance(q.get("source"), dict)}
    if not name or name not in used:
        raise FileNotFoundError(name)
    row = _available_materials(catalog, session).get(name)
    if row is None:
        raise FileNotFoundError(name)
    folder = catalog._material_folder(session["course"]["id"], session["exam"]["id"]).resolve()
    if markdown:
        summary = row.get("markdown") or {}
        path = (folder / str(summary.get("file", ""))).resolve()
        if summary.get("status") != "converted" or not path.is_relative_to(folder / "md") or not path.is_file():
            raise FileNotFoundError(name)
        return path.read_bytes(), "text/plain; charset=utf-8", None
    path = (folder / row["name"]).resolve()
    if path.parent != folder or not path.is_file():
        raise FileNotFoundError(name)
    content_type, inline = MEDIA.get(path.suffix.lower(), ("application/octet-stream", False))
    return path.read_bytes(), content_type, None if inline else path.name


# ------------------------------------------------------------------------------------ the page
def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _a(link: str | None, text: str, cls: str = "") -> str:
    """A link (a plain span without one). Every link opens in the same window: the box's Professor window may be
    a WebKitGTK view, which ignores links that ask for a new window. The browser's Back (Alt+Left) returns."""
    if not link:
        return f'<span class="{cls}">{_e(text)}</span>'
    return f'<a class="{cls}" href="{_e(link)}">{_e(text)}</a>'


# the professor's app, from /gw/interview/<page>: Live mode, Professor view, back on the Sessions tab
APP_LINK = "../../?mode=live#/professor"




def _time(stamp: str | None) -> str:
    """Clock time only, in the box's time zone: 1:04 PM."""
    moment = _when(stamp)
    return moment.astimezone().strftime("%I:%M %p").lstrip("0") if moment else ""


def _plural(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else (many or one + 's')}"


def _listed(found: dict[str, int], quote_marks: bool = False) -> str:
    def shown(phrase: str) -> str:
        phrase = re.sub(r"\bi('m)?\b", lambda m: "I" + (m.group(1) or ""), phrase)  # "i think" -> "I think"
        return f"“{phrase}”" if quote_marks else phrase
    return ", ".join(shown(k) + (f" ×{v}" if v > 1 else "") for k, v in found.items())


def _tags(resp: dict[str, Any]) -> str:
    tags = []
    if resp["timed_out"]:
        tags.append("Time ran out")
    if resp["redos"]:
        tags.append(f"Redone {resp['redos']}×")
    if resp["input"] == "text":
        tags.append("Typed")
    return "".join(f'<span class="tag">{_e(t)}</span>' for t in tags)


def _play_label(resp: dict[str, Any]) -> str:
    rec = resp["recording"]
    if rec and rec["available"]:
        return f"▶ Play answer · {_mmss(rec['seconds'])}"
    if rec:
        return "Read answer (recording file missing)"
    return "Read typed answer"


def _chips(resp: dict[str, Any]) -> list[str]:
    """The few facts that fit in the table, in plain words. The question page has the rest."""
    content, voice, chips = resp["content"], resp["voice"] or {}, []
    if resp["submitted_after_asked"] is not None:
        chips.append(f"Answered {_mmss(resp['submitted_after_asked'])} after asked")
    if content.get("words_per_minute"):
        chips.append(f"{content['words_per_minute']} words/min")
    if voice and not voice.get("speech_heard"):
        chips.append("No speech heard")
    elif voice.get("pauses_over_1s"):          # zero pauses is not worth a chip
        chips.append(_plural(voice["pauses_over_1s"], "long pause"))
    if content["fillers"]:
        chips.append("Filler sounds: " + _listed(content["fillers"]))
    if content["hedges"]:
        chips.append("Phrases such as maybe or I think: " + _listed(content["hedges"], quote_marks=True))
    return chips


STYLE = """
:root{--bg:#f7f5fb;--card:#fff;--text:#1d1830;--muted:#5d5670;--line:#d9d3e6;--accent:#450084;--accent-text:#4a1a8a;--on-accent:#fff;--gold:#cbb677;--chip:#efeaf7;--hi:#fbf6e6}
@media (prefers-color-scheme:dark){:root{--bg:#141119;--card:#1d1926;--text:#ece8f4;--muted:#a9a1bb;--line:#3a3348;--accent:#b48cf2;--accent-text:#cdb3f7;--on-accent:#1a1324;--gold:#d8c58c;--chip:#2a2436;--hi:#2c2717}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Ubuntu,sans-serif}
main{max-width:1200px;margin:0 auto;padding:24px 16px 48px}
a{color:var(--accent-text);text-decoration-thickness:1px;text-underline-offset:3px}
header.top{display:grid;grid-template-columns:minmax(0,1fr) minmax(260px,340px);gap:20px;align-items:start;border-bottom:3px double var(--gold);padding-bottom:16px}
h1{margin:0;font-size:30px;letter-spacing:.06em;text-transform:uppercase}
.meta{color:var(--muted);margin:6px 0 0}.meta a{white-space:nowrap}
.notice{margin:12px 0 0;padding:10px 12px;border-left:4px solid var(--gold);background:var(--chip);border-radius:4px;font-size:14px}
.full{border:2px solid var(--accent);border-radius:8px;padding:12px;background:var(--card)}
.full h2,.label{margin:0 0 6px;font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);font-weight:600}
audio{width:100%;margin:6px 0}.small{font-size:13px;color:var(--muted);margin:4px 0 0}
table{width:100%;border-collapse:collapse;margin-top:20px;background:var(--card);border:1px solid var(--line);border-radius:8px;overflow:hidden}
th,td{text-align:left;vertical-align:top;padding:12px;border-top:1px solid var(--line)}
th{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);background:var(--chip);border-top:0}
td.n{font-size:22px;font-weight:700;color:var(--accent-text);width:44px}
td.qe{width:28%}td.qa{width:18%}td.docs{width:12%}
.when{display:block;color:var(--muted);font-size:13px}
.ask+.ask,.resp+.resp{margin-top:12px;padding-top:12px;border-top:1px dashed var(--line)}
.said{display:block;font-style:italic;margin-top:2px}
.play{display:inline-block;font-weight:650;padding:3px 10px;border-radius:999px;background:var(--accent);color:var(--on-accent);text-decoration:none;font-size:14px}
.play.plain{background:var(--chip);color:var(--accent-text)}
.quote{display:block;margin:6px 0 0;color:var(--text);text-decoration:none}
.quote:hover{text-decoration:underline}
.chips{display:flex;flex-wrap:wrap;gap:4px;margin-top:6px}
.chips span,.tag{font-size:12px;padding:1px 8px;border-radius:999px;background:var(--chip);color:var(--muted)}
.tag{margin-left:6px;background:var(--hi);color:var(--text)}
.doc{display:inline-flex;flex-direction:column;align-items:center;justify-content:center;width:46px;height:56px;margin:0 6px 6px 0;border:1.5px solid var(--accent);border-radius:4px;font-size:11px;font-weight:700;text-decoration:none;text-align:center;line-height:1.2}
.doc small{font-weight:400;font-size:10px}
.doc.gone{border-style:dashed;color:var(--muted)}
.none{color:var(--muted)}
.card{margin-top:20px;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px 18px}
.card.playing{border:2px solid var(--accent);background:linear-gradient(var(--hi),var(--card) 120px)}
.card h2{margin:0 0 8px;font-size:18px}
.transcript{font-size:17px;line-height:1.6;margin:8px 0 0;padding:10px 14px;border-left:4px solid var(--accent);background:var(--chip);border-radius:4px;white-space:pre-wrap}
dl.facts{display:grid;grid-template-columns:max-content 1fr;gap:4px 18px;margin:10px 0 0;font-size:14px}
dl.facts dt{color:var(--muted)}dl.facts dd{margin:0}
.back{display:inline-block;margin-bottom:12px;font-weight:600}
h1.q{font-size:22px;letter-spacing:0;text-transform:none;line-height:1.35;margin-top:4px}
.heard{color:var(--accent-text);font-weight:600}
ul{margin:6px 0 0;padding-left:20px}
@media (max-width:820px){header.top{grid-template-columns:1fr}table,thead,tbody,tr,td{display:block}thead{display:none}
tr{border-top:2px solid var(--line);padding:6px 0}td{border-top:0;padding:6px 12px;width:auto!important}
td::before{content:attr(data-label);display:block;font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)}
dl.facts{grid-template-columns:1fr}dl.facts dd{margin-bottom:6px}}
@media print{audio{display:none}a{color:inherit}.play{background:none;color:inherit;padding:0}}
"""


def _page(title: str, body: list[str]) -> str:
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{_e(title)}</title><style>{STYLE}</style></head><body><main>" + "".join(body) + "</main></body></html>")


def render_html(report: dict[str, Any]) -> str:
    """The report: EXAM REPORT, the full recording top right, then one row per question (QE, QA, R, documents)."""
    s, full = report["session"], report["full_recording"]
    meta = [s["course"], s["exam"], s["student_label"] + (f" (JAC {s['jac_number']})" if s.get("jac_number") else ""),
            f"started {s['started_clock']}" if s["started_clock"] else "", f"ended {_time(s['ended'])}" if s["ended"] else "in progress"]
    out = [f'<nav class="meta">{_a(APP_LINK, "← Back to Exams", "back")}</nav>', '<header class="top"><div>', "<h1>Exam report</h1>",
           f'<p class="meta">{_e(" · ".join(m for m in meta if m))}</p>',
           f'<p class="meta">Avatar: {_e(s["avatar"])}' + (f" · {_e(s['end_reason'])}" if s.get("end_reason") else "")
           + f' · {_a(s["transcript_link"], "Download transcript")}</p>',
           f'<p class="notice">{_e(report["never_a_grade"])}</p></div>',
           '<div class="full"><h2>Full exam recording</h2>']
    if full["available"]:
        out.append(f'<audio controls preload="none" src="{_e(full["link"])}"></audio>'
                   f'<p class="small">{_mmss(full["seconds"])} · {_plural(full["answers"], "answer")} · '
                   + _a(full["link"], "open on its own") + "</p>")
    else:
        out.append('<p class="none">No answer recordings were saved for this session.</p>')
    if full.get("missing"):
        out.append(f'<p class="small">{_plural(full["missing"], "saved recording")} could not be read and {"is" if full["missing"] == 1 else "are"} left out.</p>')
    out.append(f'<p class="small">{_e(full["note"])}</p></div></header>')

    out.append('<table><thead><tr><th>#</th><th>Question (QE)</th><th>Asked (QA)</th><th>Response (R)</th><th>Documents</th></tr></thead><tbody>')
    for row in report["rows"]:
        q = row["question"]
        out.append(f'<tr id="row{row["number"]}"><td class="n" data-label="#">{row["number"]}</td>')
        out.append(f'<td class="qe" data-label="Question (QE)">{_a(q["link"], q["text"] or row["question_id"])}'
                   + (f'<span class="when">{_e(row["topic"])}</span>' if row["topic"] else "") + "</td>")
        cell = []
        for ask in row["asked"]:
            when = _time(ask["at"]) + (f" · {_mmss(ask['elapsed'])} into the exam" if ask["elapsed"] is not None else "")
            cell.append(f'<div class="ask">{_a(ask["link"], ask["how"])}<span class="when">{_e(when)}</span>'
                        + (f'<span class="said">“{_e(ask["text"])}”</span>' if ask["kind"] not in ("question", "repeat") else "") + "</div>")
        out.append(f'<td class="qa" data-label="Asked (QA)">{"".join(cell) or "<span class=none>Not reached</span>"}</td>')
        cell = []
        for resp in row["responses"]:
            playable = bool(resp["recording"] and resp["recording"]["available"])
            text = resp["text"] if len(resp["text"]) <= 180 else resp["text"][:177].rstrip() + "…"
            cell.append(f'<div class="resp">{_a(resp["link"], _play_label(resp), "play" if playable else "play plain")}{_tags(resp)}'
                        f'{_a(resp["link"], "“" + text + "”", "quote")}'
                        f'<div class="chips">{"".join(f"<span>{_e(c)}</span>" for c in _chips(resp))}</div></div>')
        out.append(f'<td data-label="Response (R)">{"".join(cell) or "<span class=none>No response</span>"}</td>')
        out.append(f'<td class="docs" data-label="Documents">{"".join(_doc_boxes(row)) or "<span class=none>None recorded</span>"}</td></tr>')
    out.append("</tbody></table>")
    return _page(f"Exam report · {s['exam']} · {s['student_label']}", out)


def _doc_boxes(row: dict[str, Any]) -> list[str]:
    boxes = []
    for doc in row["documents"]:
        ext = Path(doc["file"]).suffix.lstrip(".").upper()[:4] or "FILE"
        hint = doc["file"] + (f" ({doc['where']})" if doc["where"] else "")
        if not doc["available"]:
            boxes.append(f'<span class="doc gone" title="{_e(hint)} is no longer in this exam\'s materials">{_e(ext)}<small>gone</small></span>')
            continue
        boxes.append(f'<a class="doc" href="{_e(doc["link"])}" title="{_e(hint)}">{_e(ext)}<small>open</small></a>')
        if doc["markdown_link"] and Path(doc["file"]).suffix.lower() not in (".md", ".txt"):  # a text file is its own text
            boxes.append(f'<a class="doc" href="{_e(doc["markdown_link"])}" title="{_e(hint)} as text">TXT<small>text</small></a>')
    return boxes


def _voice_facts_list(resp: dict[str, Any]) -> list[tuple[str, str]]:
    """Every measured fact for one answer, labelled in plain words."""
    voice, content, facts = resp["voice"], resp["content"], []
    if voice and voice.get("speech_heard"):
        facts += [("Recording length", f"{_mmss(voice['seconds'])} ({voice['seconds']} s)"),
                  ("Time spent talking", f"{voice['speaking_seconds']} s"),
                  ("Started talking after", f"{voice['started_after']} s"),
                  ("Pauses over 1 second", str(voice["pauses_over_1s"]) + (f" (longest {voice['longest_pause']} s)" if voice["pauses_over_1s"] else ""))]
    elif voice:
        facts.append(("Recording", f"{voice['seconds']} s, no speech louder than the room"))
    facts.append(("Words", str(content["words"])))
    if content.get("words_per_minute"):
        facts.append(("Speaking speed", f"{content['words_per_minute']} words per minute"))
    # counts only, named for what was counted: "hedging" read like a verdict on the student
    facts.append(("Filler sounds, counted", _listed(content["fillers"]) or "none"))
    facts.append(("Phrases such as maybe or I think, counted", _listed(content["hedges"], quote_marks=True) or "none"))
    if voice and voice.get("speech_heard"):
        facts.append(("Volume", f"average {voice['level_dbfs']} dB (0 is the loudest a recording can be); "
                                f"rose and fell by about {voice['level_variation_db']} dB"))
        if voice.get("pitch"):
            p = voice["pitch"]
            facts.append(("Pitch", f"mostly around {p['median_hz']} Hz, from {p['range_hz'][0]} to {p['range_hz'][1]} Hz"))
    return facts


def render_question_page(report: dict[str, Any], number: int, play: int | None = None) -> str:
    """One question: its wording, when and how it was asked, and each answer with its player and full transcript.
    `play` (a turn index) starts that answer playing and highlights it."""
    row = next((r for r in report["rows"] if r["number"] == number), None)
    if row is None:
        raise FileNotFoundError(f"question {number}")
    s, full, q = report["session"], report["full_recording"], row["question"]
    back = f"report_page?id={quote(s['id'])}#row{number}"
    total = len(report["rows"])
    nav = [_a(back, "← Exam report", "back")]
    if number > 1:
        nav.append(_a(_question_link(s["id"], number - 1), f"‹ Question {number - 1}", "back"))
    if number < total:
        nav.append(_a(_question_link(s["id"], number + 1), f"Question {number + 1} ›", "back"))
    out = [f'<nav class="meta" style="display:flex;gap:16px;flex-wrap:wrap">{"".join(nav)}</nav>',
           f'<p class="label">Question {number} of {total} · {_e(s["student_label"])} · {_e(s["exam"])}</p>',
           f'<h1 class="q">{_e(q["text"])}</h1>',
           f'<p class="small">{_e(row["topic"]) + " · " if row["topic"] else ""}'
           + ("Drafted from course materials" if q["origin"] == "materials" else "Written by the professor" if q["origin"] == "professor"
              else "From the question bank") + "</p>"]

    out.append('<section class="card" id="asked"><h2>How and when it was asked</h2>')
    if row["asked"]:
        out.append("<ul>")
        for ask in row["asked"]:
            when = ask["clock"] + (f", {_mmss(ask['elapsed'])} into the exam" if ask["elapsed"] is not None else "")
            out.append(f'<li><strong>{_e(ask["how"])}</strong> at {_e(when)}<span class="said">“{_e(ask["text"])}”</span></li>')
        out.append("</ul>")
    else:
        out.append('<p class="none">The exam ended before this question was reached.</p>')
    out.append("</section>")

    for count, resp in enumerate(row["responses"], start=1):
        rec = resp["recording"]
        playing = play == resp["turn_index"]
        heading = "Answer" if len(row["responses"]) == 1 else f"Answer {count} of {len(row['responses'])}"
        out.append(f'<section class="card{" playing" if playing else ""}" id="a{resp["turn_index"]}"><h2>{heading}{_tags(resp)}</h2>')
        when = f"Answered at {resp['clock']}" + (f", {_mmss(resp['submitted_after_asked'])} after it was asked" if resp["submitted_after_asked"] is not None else "")
        out.append(f'<p class="small">{_e(when)}</p>')
        if rec and rec["available"]:
            out.append(f'<audio controls preload="metadata"{" autoplay" if playing else ""} src="{_e(rec["link"])}"></audio>')
            links = [_a(rec["link"], "Open this recording")]
            if resp["full_recording_at"] is not None and full["link"]:
                links.append(_a(f'{full["link"]}#t={resp["full_recording_at"]}', f"Hear it in the full recording (at {_mmss(resp['full_recording_at'])})"))
            out.append(f'<p class="small">{" · ".join(links)}</p>')
            if playing:
                out.append('<p class="small">If it does not start on its own, press play.</p>')
        elif rec:
            out.append('<p class="none">The recording file for this answer is missing. The transcript is below.</p>')
        else:
            out.append('<p class="small">The student typed this answer, so there is no recording.</p>')
        out.append('<p class="label" style="margin-top:12px">Transcript</p>'
                   f'<p class="transcript">{_e(resp["text"]) or "<span class=none>(empty)</span>"}</p>')
        out.append('<p class="label" style="margin-top:14px">Measured from the recording and transcript (not judged)</p><dl class="facts">'
                   + "".join(f"<dt>{_e(k)}</dt><dd>{_e(v)}</dd>" for k, v in _voice_facts_list(resp)) + "</dl></section>")
    if not row["responses"] and row["asked"]:
        out.append('<section class="card"><h2>Answer</h2><p class="none">No answer was saved for this question.</p></section>')

    if q["expected_points"]:
        heard_by_point: dict[int, list[str]] = {}
        for resp in row["responses"]:
            for i, point in enumerate(resp["content"]["expected_points"]):
                heard_by_point.setdefault(i, [])
                heard_by_point[i] += [w for w in point["words_heard"] if w not in heard_by_point[i]]
        out.append('<section class="card"><h2>Your expected points</h2>'
                   '<p class="small">Words from each point that appear in the transcript. This is a word match to help you check, '
                   "not a judgment that the point was made.</p><ul>")
        for i, options in enumerate(q["expected_points"]):
            heard = heard_by_point.get(i, [])
            point = (options[0] if options else "") + (f" (also accepted: {'; '.join(options[1:])})" if len(options) > 1 else "")
            out.append(f"<li>{_e(point)}" + (f' · heard: <span class="heard">{_e(", ".join(heard))}</span>' if heard else " · none of its words heard")
                       + "</li>")
        out.append("</ul></section>")

    out.append('<section class="card"><h2>Documents used</h2>')
    if row["documents"]:
        for doc in row["documents"]:
            where = f" ({_e(doc['where'])})" if doc["where"] else ""
            if doc["available"]:
                extra = (" · " + _a(doc["markdown_link"], "as text")) if doc["markdown_link"] and Path(doc["file"]).suffix.lower() not in (".md", ".txt") else ""
                out.append(f'<p>{_a(doc["link"], doc["file"])}{where}{extra}</p>')
            else:
                out.append(f'<p class="none">{_e(doc["file"])}{where}: no longer in this exam\'s materials</p>')
    else:
        out.append('<p class="none">None recorded for this question.</p>')
    out.append(f'</section><p class="notice">{_e(report["never_a_grade"])}</p>')
    return _page(f"Question {number} · {s['student_label']}", out)
