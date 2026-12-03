"""Choose which preset animation a pixel avatar plays at the start of each line it speaks.

The local decision model (decision.DecisionModel over model_route.ChatRoute: the assist machine
first, this computer's own Ollama last, all from config) picks one move from the avatar's move
library, keyed by name and described in plain English in its pixel.json. The call has a hard
timeout; on an abstain, an error or a timeout a fixed rule map decides instead, so a line is never
held up for long and the avatar always does something sensible. MoveChooser calls the router's own
decider (not a copy, since 2026-10-13), so a model change reaches the moves too, and its calibration
priors are kept per model tag. In script mode (no live model) the rule map decides at once.

Moves are presentation only. Nothing here grades or reacts to how good an answer was:
- the router's label for the student's last reply is context in neutral words, never a score;
- expressive moves (happy_bounce, celebrate, surprised) are only offered for the opening and the
  closing, so the model cannot pick them as a reaction to an answer; the prompt says the same;
- the student view only receives the move's name.

Used by: interview.py (MoveChooser, built from the gateway's decision model and the optional moves
block of config/sources.json) and build_demo_fixtures.py (rule_move, STATES and EXPRESSIVE for the
scripted demo). The chosen move plays in upstream/web/src/sprintforge/PixelAvatar.vue.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

MOVE_TASK = ("You direct the body language of a small pixel-art character who runs a spoken practice session with a "
             "student. Pick the one short animation it plays as it starts saying the line below. This is presentation "
             "only. Never grade, praise, reward or react to whether the student's answer was right, good, bad or "
             "complete, and never show a judgment. Stay calm and neutral. Happy bounces and celebrations belong only "
             "to the opening greeting and the closing goodbye, never to an answer.")
# Few-shot guidance, the same way the answer router steers llama3.2 3B (it otherwise leans on a
# couple of letters). The model can still pick something else when the line calls for it.
MOVE_EXAMPLES = """Examples from other sessions:
- the greeting at the start -> wave
- asking the next question -> idle
- a follow-up asking the student to say more -> think
- saying the question again in simpler words -> tilt
- a short transition after the student replied -> nod
- a short transition after the student chose to skip -> nod (neutral; a head shake could read as disapproval)
- the goodbye at the end, all questions done -> celebrate
- the goodbye after the student asked to stop -> wave"""

# the kinds of avatar line the interview engine produces, in words the model can use
LINE_KINDS = {
    "opening": "the greeting at the very start of the session",
    "question": "asking the next question",
    "follow_up": "a follow-up question asking the student to say more about their own answer",
    "rephrase": "saying the question again in simpler words because the student asked",
    "redirect": "bringing the conversation back to the question",
    "transition": "a short transition before the next question",
    "repeat": "repeating the question because the student asked",
    "board": "inviting the student to pick an index card from the table",
    "closing": "the goodbye at the very end of the session",
}
# the router's label for the student's last reply, as neutral context (never a score)
ROUTER_WORDS = {
    None: "nothing yet, or the student pressed a button",
    "answered": "the student replied to the question",
    "partial": "the student replied briefly",
    "clarify": "the student asked for the question again",
    "skip": "the student chose to skip this question",
    "off_topic": "the student talked about something else",
    "stop": "the student asked to end the session",
}
STATES = {"talk", "listen"}                                    # played by the view itself, never picked for a line
EXPRESSIVE = {"happy_bounce", "celebrate", "surprised"}        # openings and closings only
EXPRESSIVE_OK = {"opening", "closing"}
MAX_OPTIONS = 10                                               # decision.LETTERS


def rule_move(line_kind: str, router_label: str | None, available: set[str]) -> str:
    """The deterministic fallback, and the reference answer for each kind of line."""
    if line_kind == "opening":
        move = "wave"
    elif line_kind == "closing":
        move = "wave" if router_label in (None, "stop") else "celebrate"  # ended early: a plain goodbye
    elif line_kind == "follow_up":
        move = "think"
    elif line_kind in ("rephrase", "redirect", "repeat"):
        move = "tilt"
    elif line_kind in ("transition", "board"):
        move = "nod"  # skips included: never a gesture that could read as judging the answer
    else:
        move = "idle"
    return move if move in available else ("idle" if "idle" in available else next(iter(sorted(available)), "idle"))


def options_for(line_kind: str, moves: dict[str, str]) -> dict[str, str]:
    """The moves the model may choose from for this kind of line."""
    options = {name: f"{name}: {text}" for name, text in moves.items()
               if name not in STATES and (name not in EXPRESSIVE or line_kind in EXPRESSIVE_OK)}
    return dict(list(options.items())[:MAX_OPTIONS])


class MoveChooser:
    """Runs the move decision next to the speech call, with a hard deadline."""

    def __init__(self, decider: Any, timeout: float = 1.5, abstain_below: float = 0.30,
                 log: Callable[[str, dict], None] | None = None, use_assist: bool = True) -> None:
        # the router's own decider, not a copy (a copy never saw a model change, 2026-10-13): same model
        # and route, with this picker's own threshold, timeout and (optionally) route on every call
        self.decider = decider
        self.route = None
        route = getattr(decider, "route", None)
        if not use_assist and route is not None:
            # config moves.use_assist = false: move picks go straight to this machine's own Ollama
            from model_route import ChatRoute
            self.route = ChatRoute([], log=getattr(route, "log", None), local=getattr(route, "local", None))
        self.abstain_below = abstain_below
        self.call_timeout = max(0.5, timeout)
        self.timeout = timeout
        self.log = log or (lambda kind, data: None)
        # contextual calibration ("calibrate before use", as the answer router does): the model's lean
        # toward each option for a content-free line, measured once per model tag and option set and divided out
        self.priors: dict[tuple, dict[str, float]] = {}
        self.priors_lock = threading.Lock()

    def _choice(self, context: str, options: dict[str, str], prior: dict[str, float] | None = None) -> Any:
        return self.decider.choice(MOVE_TASK + "\n\n" + MOVE_EXAMPLES, context, options, prior=prior,
                                   abstain_below=self.abstain_below, timeout=self.call_timeout, route=self.route)

    def _key(self, options: dict[str, str]) -> tuple:
        return (getattr(self.decider, "model", None), tuple(sorted(options.items())))

    def _prior(self, options: dict[str, str]) -> dict[str, float] | None:
        key = self._key(options)
        with self.priors_lock:
            if key in self.priors:
                return self.priors[key]
        blank = "Kind of line: N/A\nWhat the student last did: N/A\nLine about to be spoken: \"N/A\""
        probe = self._choice(blank, options)
        with self.priors_lock:
            self.priors[key] = probe.probabilities
        return probe.probabilities

    def prewarm(self, moves: dict[str, str]) -> None:
        """Measure the priors for both option sets in the background (called when a session starts)."""
        def work() -> None:
            for kind in ("opening", "question"):
                try:
                    self._prior(options_for(kind, moves))
                except Exception as exc:
                    self.log("avatar_move_prewarm_error", {"error": str(exc)[:200]})
        threading.Thread(target=work, daemon=True, name="pixel-move-prewarm").start()

    def begin(self, line_kind: str, router_label: str | None, line_text: str, moves: dict[str, str],
              use_model: bool = True) -> Callable[[], dict]:
        """Start choosing now; the returned function waits (at most until the deadline) and gives the choice.
        use_model=False (script mode, no live model) takes the rule map's move at once."""
        started = time.perf_counter()
        available = set(moves)
        fallback = rule_move(line_kind, router_label, available)
        options = options_for(line_kind, moves)
        box: dict[str, Any] = {}
        done = threading.Event()

        def work() -> None:
            try:
                if len(options) < 2:
                    raise ValueError("fewer than two moves to choose from")
                context = (f"Kind of line: {LINE_KINDS.get(line_kind, line_kind)}\n"
                           f"What the student last did: {ROUTER_WORDS.get(router_label, 'the student replied')}\n"
                           f"Line about to be spoken: \"{(line_text or '')[:300]}\"")
                prior = self.priors.get(self._key(options))  # only if already measured: never wait for it here
                box["decision"] = self._choice(context, options, prior=prior)
            except Exception as exc:  # the model host is down or refused: the rule map decides
                box["error"] = str(exc)[:200]
            finally:
                done.set()

        if use_model:
            threading.Thread(target=work, daemon=True, name="pixel-move").start()
        else:
            box["error"], box["script_mode"] = "script mode", True
            done.set()

        def finish() -> dict:
            remaining = self.timeout - (time.perf_counter() - started)
            done.wait(max(0.0, remaining))
            ms = round((time.perf_counter() - started) * 1000)
            decision = box.get("decision")
            result = {"move": fallback, "move_source": "rule", "move_confidence": None, "move_ms": ms}
            if not done.is_set():
                result["move_reason"] = "timeout"
            elif box.get("script_mode"):
                result["move_reason"] = "script_mode"
            elif "error" in box:
                result["move_reason"] = "error"
            elif decision is None or decision.abstained or decision.label not in options:
                result["move_reason"] = "abstained"
                if decision is not None:
                    result["move_confidence"] = round(decision.confidence, 3)
            else:
                host = decision.source.split("@", 1)[1] if "@" in decision.source else "local"
                result.update({"move": decision.label, "move_source": f"model@{host}",
                               "move_confidence": round(decision.confidence, 3)})
            self.log("avatar_move", {"kind": line_kind, **result})
            return result

        return finish

    def choose(self, line_kind: str, router_label: str | None, line_text: str, moves: dict[str, str]) -> dict:
        return self.begin(line_kind, router_label, line_text, moves)()


def choose_move(decider: Any, line_kind: str, router_label: str | None, line_text: str, avatar_moves: dict[str, str],
                timeout: float = 1.5, abstain_below: float = 0.30) -> dict:
    """One-shot helper: the move for one line (see MoveChooser)."""
    return MoveChooser(decider, timeout=timeout, abstain_below=abstain_below).choose(line_kind, router_label, line_text, avatar_moves)
