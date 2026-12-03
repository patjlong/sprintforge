"""Per-turn stage breakdown from the gateway's session-log.jsonl.

    python tools/turn_stages.py LOG [LOG ...] [--format md|json]

Each log line is {"time": ISO-8601, "kind": ..., ...} (controller/gateway.py Session.event). Two formats are read:

New format (the per-turn timing event contract, package F):
  turn_timing     {session, turn, bytes, asr_ms, engine_ms, total_ms, outcome}, written once per answer handler,
                  spoken (answer_audio) and typed (/interview/answer, bytes 0) alike.
  Written from the Sprint 4 handover PR on (gateway timed_turn): answer_kind (spoken or typed), submission_id
                  when the page sent one, and the outcomes replayed and stale_turn. Logs from older releases lack
                  them: there a replay is inferred (see cohorts) and a stale upload logs error. Other events of a
                  turn do not carry submission_id yet (benchmarks/README.md, "Known issues for the register").
  interview_turn  {session, turn, label, ..., lock_wait_ms, check_ms, route_ms, act_ms, save_ms}
  generate, clip_played, asr   carry session and turn when they were written inside a turn (no submission_id yet)
  tts             carries no session or turn today (it is written on the backend's callback thread)
  Every turn_timing is its own row, even when its (session, turn) repeats (a nothing_heard retry, a draft and its
  redo, a retry of a lost reply). Another event joins a row only when its session matches, its turn number matches
  (rows from an interview_turn with no turn_timing are matched by time alone, see below) and, when both name one,
  its submission_id matches. Among those rows the one whose window [turn_timing time minus total_ms, turn_timing
  time] holds the event wins; an event that no window holds goes to the nearest such row within 60 s.
  interview_turn is placed by time only (its turn is the saved-turn count after the answer, not the turn_timing
  number), inside the same session and with a matching submission_id when both name one; when two windows hold it,
  it goes to the upload whose turn_timing came nearest at or after it (answer() saves, then the handler returns).
  One with no window (a submitted draft, or a typed answer in a log from before typed answers wrote turn_timing) is
  its own row.
  A tts event without both a session and a turn cannot be tied to a turn: it is left out of every row and counted.
Old format (no turn fields): the events between two interview_turn lines belong to the second. A row with an asr
  event is spoken, one without is typed. tts events carry no session here either and are left out the same way.

Rows by cohort. Only "spoken" rows are ranked; the others are listed in their own table and counted:
  spoken          a completed spoken turn: bytes above 0 (or answer_kind spoken) and outcome
                  answered. Old format: an interview_turn with an asr event.
  typed           bytes 0 (or answer_kind typed)
  replayed        the outcome replayed; older logs (inferred): a spoken answered row with asr_ms 0
                  and engine_ms 0 (a retry that arrived after the save), and every answered row that repeats an
                  answered (session, turn) except the one that got the interview_turn, or with none the first to
                  finish (a retry sent while the first upload was still running: it runs STT, waits on the engine
                  lock and gets the saved result, so its asr_ms and engine_ms are above 0)
  stale           the outcome stale_turn; releases before this PR log error for a stale upload, so there it is an
                  error row
  draft           outcome draft (the recording is held for review; its submission is a separate untimed row)
  error           outcome error
  nothing_heard, timed_out   those outcomes of a spoken answer
  untimed         an interview_turn with no turn_timing (a submitted draft, or an older typed answer)

Columns (milliseconds):
  silence wait        2000, the browser's hands-free endSilenceMs (voiceTurn.js). Config, not measured.
  upload+STT          asr_ms from turn_timing; in old logs the asr event's seconds
  backend check       check_ms
  route (model)       route_ms
  act                 follow-up generate ms + clip_played ms + tts seconds x 1000 for tts events tied to the turn
                      (these can run after the handler returned, so the columns need not add up to total)
  save                save_ms
  controller remainder  engine_ms minus lock wait, check, route, act_ms and save (the measured parts of answer())
  total               total_ms, the answer handler's wall time

Then the per-stage medians over the spoken rows only and the two biggest measured stages. Avatar rendering and video
to the browser are not logged by the server, so they are not here. Nothing from inside an answer is read or printed.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime, timedelta
from pathlib import Path

SILENCE_WAIT_MS = 2000          # upstream/web/src/sprintforge/voiceTurn.js VOICE_DEFAULTS.endSilenceMs
NEAR_WINDOW = timedelta(seconds=60)
SLACK = timedelta(milliseconds=250)     # logged times and measured durations are rounded
STAGES = [("silence_wait", "Silence wait (config, not measured)"), ("upload_stt", "Upload+STT"),
          ("backend_check", "Backend check"), ("route", "Route (model)"), ("act", "Act"), ("save", "Save"),
          ("remainder", "Controller remainder"), ("total", "Total")]
RANKED = ("upload_stt", "backend_check", "route", "act", "save", "remainder")   # measured stages, not total
PARTS = ("lock_wait_ms", "check_ms", "route_ms", "act_ms", "save_ms")
COMPLETED = "spoken"            # the only cohort the medians and the ranking use
COHORTS = ("spoken", "typed", "replayed", "stale", "draft", "error", "nothing_heard", "timed_out", "untimed")
ANSWER_KINDS = ("spoken", "typed")
KIND_FIELDS = ("answer_kind", "input")  # where a turn_timing names spoken or typed
STAGE_EVENTS = ("generate", "clip_played", "asr", "tts")
NOT_LOGGED = "Avatar rendering and video to the browser are not logged server-side, so they are not in this table."


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(str(text).replace("Z", "+00:00"))


def is_timing(event: dict) -> bool:
    """A turn_timing line. A gateway that wrote its answer kind into the "kind" key would have replaced the event
    name with spoken or typed, so a line of that shape with total_ms and turn counts as one too."""
    if "turn" not in event:
        return False
    return event["kind"] == "turn_timing" or (event["kind"] in ANSWER_KINDS and "total_ms" in event)


def answer_kind(event: dict) -> tuple[str, bool]:
    """spoken or typed, and whether the log said so (True) or it was inferred from bytes (False)."""
    for field in KIND_FIELDS:
        if event.get(field) in ANSWER_KINDS:
            return event[field], True
    if event["kind"] in ANSWER_KINDS:
        return event["kind"], True
    return ("typed" if event.get("bytes") == 0 else "spoken"), False


def cohort_of(timing: dict) -> str:
    outcome = str(timing.get("outcome") or "")
    if outcome == "replayed":
        return "replayed"
    if outcome in ("stale_turn", "stale"):
        return "stale"
    if outcome in ("draft", "error"):
        return outcome
    kind, stated = answer_kind(timing)
    if kind == "typed":
        return "typed"
    if outcome == "answered":
        if not stated and timing.get("asr_ms") == 0 and timing.get("engine_ms") == 0:
            return "replayed"           # an older log: the retry was answered from the saved result
        return COMPLETED
    return outcome or "error"


def read_events(path: Path) -> list[dict]:
    events = []
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            record["_t"] = parse_time(record["time"])
            if not isinstance(record.get("kind"), str):
                raise ValueError("no kind")
        except (ValueError, KeyError, TypeError, AttributeError):
            print(f"skipped {path}:{number}: not a log event", file=sys.stderr)
            continue
        record["_n"] = number
        events.append(record)
    events.sort(key=lambda e: (e["_t"], e["_n"]))
    return events


class Turn:
    def __init__(self, session, number, fmt: str) -> None:
        self.session, self.number, self.format = session, number, fmt
        self.timing: dict | None = None
        self.interview: dict | None = None
        self.submission = None
        self.replay = False         # inferred: a repeat of an answered (session, turn) that did not save the turn
        self.events: list[dict] = []
        self.start = self.end = None

    def cohort(self) -> str:
        if self.replay:
            return "replayed"
        if self.timing is not None:
            return cohort_of(self.timing)
        if self.format == "old":
            return COMPLETED if any(e["kind"] == "asr" for e in self.events) else "typed"
        return "untimed"

    def row(self) -> dict:
        timing, interview = self.timing or {}, self.interview or {}
        generate = sum(e.get("ms", 0) for e in self.events if e["kind"] == "generate")
        clips = sum(e.get("ms", 0) for e in self.events if e["kind"] == "clip_played")
        tts = sum(e.get("seconds", 0) * 1000 for e in self.events if e["kind"] == "tts")
        has_act = any(e["kind"] in ("generate", "clip_played", "tts") for e in self.events)
        asr = timing.get("asr_ms")
        if asr is None:
            seconds = [e["seconds"] for e in self.events if e["kind"] == "asr" and isinstance(e.get("seconds"), (int, float))]
            asr = sum(seconds) * 1000 if seconds else None
        engine = timing.get("engine_ms")
        remainder = None
        if engine is not None:
            remainder = engine - sum(interview.get(part) or 0 for part in PARTS)
        cohort = self.cohort()
        row = {"session": self.session, "turn": self.number, "format": self.format, "cohort": cohort,
               "ranked": cohort == COMPLETED, "outcome": timing.get("outcome") or interview.get("label") or "-",
               "silence_wait": SILENCE_WAIT_MS, "upload_stt": asr,
               "backend_check": interview.get("check_ms"), "route": interview.get("route_ms"),
               "act": generate + clips + tts if has_act else None, "save": interview.get("save_ms"),
               "remainder": remainder, "total": timing.get("total_ms")}
        return {key: round(val) if isinstance(val, float) else val for key, val in row.items()}


def same_submission(event: dict, turn: Turn) -> bool:
    """False only when the event and the turn both name a submission and the two differ."""
    named = event.get("submission_id")
    return not named or not turn.submission or named == turn.submission


def group(events: list[dict]) -> tuple[list[Turn], int, int]:
    """Turns found in one log, in time order, how many events could not be placed, and how many tts events could not
    be tied to a turn.

    Every turn_timing is its own anchor, even when its (session, turn) repeats: a nothing_heard answer and a draft
    return before a turn is saved, so the retry or redo that follows logs the same turn number again. Other events
    need the same session, the same turn number (except on a row that has no turn_timing) and the same submission
    when both name one; time picks among the rows left. interview_turn.turn counts the saved turns after the answer,
    so it is not the turn_timing number; it is matched by session, submission and time only.
    """
    turns: list[Turn] = []

    def add(session, number, fmt: str = "new") -> Turn:
        turn = Turn(session, number, fmt)
        turns.append(turn)
        return turn

    def holds(turn: Turn, at: datetime) -> bool:
        return turn.start is not None and turn.start - SLACK <= at <= turn.end + SLACK

    def candidates(event: dict, by_number: bool) -> list[Turn]:
        session, number = event.get("session"), event.get("turn")
        return [turn for turn in turns
                if turn.format == "new" and turn.session == session and same_submission(event, turn)
                and (not by_number or turn.timing is None or turn.number == number)]

    for event in events:                                  # anchors: one turn_timing per answer handler
        if is_timing(event):
            turn = add(event.get("session"), event["turn"])
            turn.timing, turn.end, turn.submission = event, event["_t"], event.get("submission_id")
            turn.start = event["_t"] - timedelta(milliseconds=event.get("total_ms") or 0)
    for event in events:                                  # new-format interview_turn: the turn_timing around it
        if event["kind"] != "interview_turn" or "turn" not in event:
            continue
        held = [turn for turn in candidates(event, by_number=False)
                if turn.timing is not None and turn.interview is None and holds(turn, event["_t"])]
        if held:                                          # the matching submission, then the upload that ended
            named = event.get("submission_id")            # nearest at or after the event (answer() saves, then returns)
            turn = min(held, key=lambda t: (not (bool(named) and t.submission == named), t.end - event["_t"]))
        else:                                             # a submitted draft, or an older typed answer
            turn = add(event.get("session"), event["turn"])
            turn.end, turn.submission = event["_t"], event.get("submission_id")
            turn.start = event["_t"] - timedelta(milliseconds=sum(event.get(part) or 0 for part in PARTS))
        turn.interview = event
    mark_replays(turns)

    pending: list[dict] = []                              # old format: events since the last interview_turn
    old_count = tts_left_out = 0
    for event in events:
        kind, at = event["kind"], event["_t"]
        if kind == "interview_turn" and "turn" not in event:   # old format: closes the events since the last one
            old_count += 1
            turn = add(event.get("session"), f"old-{old_count}", "old")
            turn.interview, turn.events, turn.end = event, pending, at
            turn.start = pending[0]["_t"] if pending else at
            pending = []
            continue
        if kind not in STAGE_EVENTS:
            continue
        if kind == "tts" and ("turn" not in event or not event.get("session")):
            tts_left_out += 1                             # no session and turn: it cannot be tied to a turn
            continue
        if "turn" not in event:
            pending.append(event)
            continue
        same = candidates(event, by_number=True)
        held = [turn for turn in same if holds(turn, at)]
        if held:                                          # prefer a timed row with the event's number, then (except
            turn = max(held, key=lambda t: (t.timing is not None,   # for asr, which a retry runs too) one that is
                                            kind == "asr" or not t.replay, t.start))   # not a replay, then the latest
        else:                                             # outside every window: the nearest row with its number
            near = [t for t in same if t.timing is not None and abs(at - t.end) <= NEAR_WINDOW]
            turn = min(near, key=lambda t: abs(at - t.end)) if near else None
        if turn is None:
            turn = add(event.get("session"), event["turn"])
            turn.start = turn.end = at
            turn.submission = event.get("submission_id")
        turn.events.append(event)
    ordered = sorted(turns, key=lambda t: (t.start, str(t.session), str(t.number)))
    return ordered, len(pending), tts_left_out


def mark_replays(turns: list[Turn]) -> None:
    """A session answers each turn number once: answer() saves the turn and the number moves on. When one session
    has more than one answered turn_timing with the same number, the others are retries of a lost reply that
    answer() handed the saved result. A retry that arrived after the save returns early (asr_ms 0, engine_ms 0), but
    one sent while the first upload was still running runs STT and waits on the engine lock, so it looks like a
    spoken turn. Every such row except the one that got the interview_turn (or, with none, the first to finish) is
    marked replayed. Inferred: no gateway logs which upload saved the turn."""
    repeats: dict[tuple, list[Turn]] = {}
    for turn in turns:
        if turn.timing is not None and turn.format == "new" and turn.timing.get("outcome") == "answered":
            repeats.setdefault((str(turn.session), str(turn.number)), []).append(turn)
    for rows in repeats.values():
        if len(rows) < 2:
            continue
        saved = [t for t in rows if t.interview is not None]
        if not saved:
            saved = sorted((t for t in rows if cohort_of(t.timing) != "replayed"), key=lambda t: t.end)
        keep = saved[0] if saved else None
        for turn in rows:
            if turn is not keep:
                turn.replay = True


def medians(rows: list[dict]) -> dict:
    out = {}
    for key, _ in STAGES:
        values = [row[key] for row in rows if isinstance(row.get(key), (int, float))]
        out[key] = round(statistics.median(values)) if values else None
    return out


def biggest(median: dict) -> list[str]:
    names = dict(STAGES)
    measured = [(median[key], key) for key in RANKED if median.get(key) is not None]
    return [names[key] for _, key in sorted(measured, key=lambda item: (-item[0], RANKED.index(item[1])))[:2]]


def analyse(paths: list[Path]) -> dict:
    rows, loose, tts_left_out = [], 0, 0
    for path in paths:
        turns, unplaced, unattributed = group(read_events(path))
        rows += [turn.row() for turn in turns]
        loose += unplaced
        tts_left_out += unattributed
    ranked = [row for row in rows if row["ranked"]]
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["cohort"]] = counts.get(row["cohort"], 0) + 1
    order = {name: index for index, name in enumerate(COHORTS)}
    counts = dict(sorted(counts.items(), key=lambda item: (order.get(item[0], len(order)), item[0])))
    median = medians(ranked)
    return {"turns": rows, "ranked_turns": len(ranked), "cohorts": counts, "medians": median,
            "two_biggest": biggest(median), "unplaced_events": loose, "tts_left_out": tts_left_out,
            "notes": ["Only completed spoken turns (outcome answered) are ranked; typed, replayed, stale, draft, "
                      "error, nothing heard, timed out and untimed rows are listed apart.",
                      f"Silence wait is the configured {SILENCE_WAIT_MS} ms endSilenceMs, not a measurement, and is not ranked.",
                      "Act is generate + clip_played + tts; tts runs on the backend thread and may finish after the "
                      "handler, so the columns need not add up to Total. A tts event without a session and turn is "
                      "left out, so Act holds no examiner speech until the gateway tags tts events.", NOT_LOGGED]}


def cell(value) -> str:
    return "-" if value is None else str(value)


def short(session) -> str:
    text = str(session or "-")
    return text if len(text) <= 12 else "..." + text[-8:]


def table(rows: list[dict], with_cohort: bool) -> list[str]:
    first = ["Session", "Turn", "Format"] + (["Cohort"] if with_cohort else []) + ["Outcome"]
    header = first + [label for _, label in STAGES]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(first) + "---:|" * len(STAGES)]
    for row in rows:
        named = [short(row["session"]), str(row["turn"]), row["format"]] + ([row["cohort"]] if with_cohort else [])
        lines.append("| " + " | ".join(named + [row["outcome"]] + [cell(row[key]) for key, _ in STAGES]) + " |")
    return lines


def render_md(result: dict) -> str:
    ranked = [row for row in result["turns"] if row["ranked"]]
    others = [row for row in result["turns"] if not row["ranked"]]
    lines = ["Completed spoken turns (ranked):", ""]
    lines += table(ranked, with_cohort=False) if ranked else ["(none)"]
    lines += ["", f"Per-stage medians, completed spoken turns only (n = {result['ranked_turns']}, ms):", "",
              "| Stage | Median |", "|---|---:|"]
    lines += [f"| {label} | {cell(result['medians'][key])} |" for key, label in STAGES]
    top = result["two_biggest"]
    lines += ["", "Two biggest stages: " + (", ".join(top) if top else "not enough measured stages")]
    lines.append("Rows by cohort: " + ", ".join(f"{name} {count}" for name, count in result["cohorts"].items()))
    if result["tts_left_out"]:
        lines.append(f"TTS events left out of the ranking (no session and turn to tie them to a turn): {result['tts_left_out']}")
    if result["unplaced_events"]:
        lines.append(f"Events that belong to no turn (after the last interview_turn): {result['unplaced_events']}")
    if others:
        lines += ["", "Not ranked (typed, replayed, stale, draft, error, nothing heard, timed out, untimed):", ""]
        lines += table(others, with_cohort=True)
    lines += [""] + [f"Note: {note}" for note in result["notes"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Per-turn stage breakdown from session-log.jsonl files.")
    parser.add_argument("logs", nargs="+", type=Path, metavar="LOG")
    parser.add_argument("--format", choices=("md", "json"), default="md")
    args = parser.parse_args(argv)
    missing = [str(path) for path in args.logs if not path.is_file()]
    if missing:
        print("Error: no such log: " + ", ".join(missing), file=sys.stderr)
        return 2
    result = analyse(args.logs)
    print(json.dumps(result, indent=2, default=str) if args.format == "json" else render_md(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
