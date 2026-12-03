"""Build the static fixtures and voice clips that SprintForge's demo mode plays.

This is Contract 3 in docs/demo-mode/CONTRACT.md. Run it from anywhere with the gateway's Python:

    gateway-venv\\Scripts\\python.exe controller\\build_demo_fixtures.py

What it does, in order:
1. Starts a throwaway copy of the real gateway (controller/gateway.py) on 127.0.0.1:38190 with a temporary
   session folder. In that copy every language-model call, the model warm-up, retrieval, the Mac mini query,
   web search and the lip-sync backend are switched off, and any outbound HTTP call is refused. The capture
   reads this laptop's own files and uses the local Kokoro voice, nothing else.
2. Captures every GET body the demo needs: health, voices, modes, courses, banks, config, setup, avatars,
   sessions; every bank; every exam's materials, Markdown, drafting settings and drafts; the most recent 25
   finished sessions with their detail and export.
3. Copies the avatar pictures and the pixel and sprite packs through the gateway's own /catalog/avatar/*
   routes, and rewrites the URLs inside the fixtures to the static /demo/ paths.
4. Writes the scripted demo exam (demo-script.json) from the live engine's own wording in
   controller/interview.py and the setup's question bank, with pixel moves from the rule map in
   controller/pixel_moves.py.
5. Speaks every scripted line through the gateway's own /tts route (same Kokoro model, voice, speed and pitch
   handling as live), one sentence per call exactly the way the live interviewer feeds the backend, for every
   distinct avatar voice. Clips are WAV unless ffmpeg is on PATH, then Ogg Opus.
6. Builds demo-drafts from the stored draft history, writes manifest.json and PRIVATE-README.txt, checks that
   every JSON file parses and every URL resolves, and prints a size summary.

The throwaway gateway is always stopped in a finally block. Everything is built in a temporary folder first
and only replaces upstream/web/public/demo/ once it validates, so a failed run leaves the old fixtures alone.

Box web build (2026-10-13, deploy/ubuntu/build_dist.py, box contract section 10d). With no options nothing
changes. The options build a persona-limited copy elsewhere:
    --root DIR              the SprintForge tree to capture: its controller/ code runs the throwaway gateway and
                            its config/ and runtime/ are what gets read (default: this file's tree)
    --out DIR               the demo folder to write (default: <root>/upstream/web/public/demo); /avatars/ URLs
                            are checked in the avatars/ folder next to it
    --persona ID            keep only these avatars (repeat it); the first one the catalog has becomes the setup's
                            avatar, and the voices are spoken only for the kept ones
    --no-sessions           capture no session records
    --text-only             build a silent demo, without voice models or captured sessions
    --synthetic-sessions N  add N invented sample sessions ("Sample student A", ...) built from the setup's bank
                            and the engine's own wording; they say they are invented
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

HOME_ROOT = Path(__file__).resolve().parents[1]
ROOT = HOME_ROOT                 # ROOT, CONTROLLER, WEB_PUBLIC, OUT, OUT_GIVEN and PORT follow --root, --out and --port (configure)
CONTROLLER = ROOT / "controller"
WEB_PUBLIC = ROOT / "upstream" / "web" / "public"
OUT = WEB_PUBLIC / "demo"
OUT_GIVEN = False                # True when --out named the folder (configure)
HOST = "127.0.0.1"
PORT = 38190                     # the contract's throwaway port (38190 to 38199 are free for temporary use)
SESSION_LIMIT = 25               # most recent finished sessions to capture
DEMO_QUESTIONS = 3               # questions in the scripted demo exam
SENTENCE_GAP = 0.25              # seconds between sentences of one line (Kokoro's own sentence_pause)
SIZE_LIMIT = 25 * 1024 * 1024    # the whole demo folder stays under this
PREVIEW_TEXT = "Hi, I'm {name}. I'll be asking your questions today."  # SetupTab.vue preview(), word for word
DEMO_DRAFT_LABEL = "Demo: these drafts were written earlier by the local model."
DEMO_DRAFT_DELAY_MS = 2500
IMAGE_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/svg+xml": "svg"}
PACK_FILES = {"json": None, "sheet": "sheet.png", "preview": "preview.png"}  # json name depends on the pack
BANNED_UI_WORDS = ("KODA", "DAWG OS", "Claude", "Codex")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # loopback only, never through a proxy
# --synthetic-sessions: invented answers, generic on purpose, so nothing reads as a real student's work
SAMPLE_ANSWERS = (
    "I would start with the main idea, then give one example from a class project.",
    "I think it depends on what the users need first, so I would ask them before deciding.",
    "On our team project we wrote that down early, and it kept everyone working on the same scope.",
    "I would compare two options, list the trade-offs, and pick the one that is easier to test.",
    "I am not fully sure. My guess is that it helps the team find problems before the build gets expensive.",
)
SAMPLE_NOTE = "Invented sample session for the demo. Not a real student."


def configure(root: Path, out: Path | None, port: int) -> None:
    """Point the module at another tree (--root), demo folder (--out) and throwaway port (--port)."""
    global ROOT, CONTROLLER, WEB_PUBLIC, OUT, OUT_GIVEN, PORT
    ROOT = root.resolve()
    CONTROLLER = ROOT / "controller"
    OUT = out.resolve() if out else ROOT / "upstream" / "web" / "public" / "demo"
    OUT_GIVEN = out is not None  # the not-a-demo-folder guard in build() applies only to a folder the caller named
    WEB_PUBLIC = OUT.parent
    PORT = port


class CaptureError(RuntimeError):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def q(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")


# ------------------------------------------------------------------------------------------- serve mode
def serve_gateway(session_dir: str, port: int, *, text_only: bool = False) -> int:
    """Run the real gateway with everything that would leave this laptop, or needs a model, switched off.

    This runs in the child process the builder starts. Nothing here changes gateway.py on disk.
    """
    sys.path.insert(0, str(CONTROLLER))

    def refuse(url: Any, *args: Any, **kwargs: Any) -> Any:
        target = getattr(url, "full_url", None) or str(url)
        print(f"[capture] outbound call refused: {target}", file=sys.stderr, flush=True)
        raise urllib.error.URLError(f"outbound calls are off during fixture capture ({target})")

    urllib.request.urlopen = refuse  # the gateway, model route and decision model all call through this

    import model_route

    def no_model(self: Any, body: dict, timeout: float, assist_timeout: float | None = None) -> Any:
        raise RuntimeError("model calls are off during fixture capture")

    model_route.ChatRoute.chat = no_model

    import gateway
    gateway.Gateway.warm_model = lambda self: None
    gateway.Gateway.poll_research = lambda self: None
    gateway.Gateway.agent_call = lambda self, *a, **k: None
    gateway.Gateway.mac_query = lambda self, mode: []
    gateway.Gateway.web_search = lambda self, query: []
    gateway.Gateway.speak_backend = lambda self, *a, **k: None
    if text_only:
        gateway.Gateway.load_asr = lambda self: None
        gateway.Gateway.load_tts = lambda self: None
        gateway.Gateway.prewarm_bank = lambda self: None
    sys.argv = [str(CONTROLLER / "gateway.py"), "--session-dir", session_dir, "--port", str(port)]
    return int(gateway.main() or 0)


# ------------------------------------------------------------------------------------------- HTTP helpers
def call(method: str, path: str, body: Any = None, timeout: float = 60.0) -> tuple[int, str, bytes, Any]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"} if data is not None else {}
    request = urllib.request.Request(f"http://{HOST}:{PORT}{path}", data=data, method=method, headers=headers)
    try:
        with OPENER.open(request, timeout=timeout) as response:
            return response.status, response.headers.get("Content-Type", ""), response.read(), response.headers
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read(), exc.headers


def get_json(path: str, timeout: float = 60.0) -> Any:
    status, _, body, _ = call("GET", path, timeout=timeout)
    if status != 200:
        raise CaptureError(f"GET {path} answered HTTP {status}: {body[:200]!r}")
    return json.loads(body.decode("utf-8"))


def port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((HOST, port)) == 0


# ------------------------------------------------------------------------------------------- the builder
class Builder:
    def __init__(self, stage: Path, personas: list[str] | None = None, sessions: bool = True, synthetic: int = 0) -> None:
        self.stage = stage
        self.personas = list(personas or [])   # empty: every avatar in the catalog
        self.keep_sessions = sessions
        self.synthetic = max(0, int(synthetic))
        self.fixtures: dict[str, Any] = {}
        self.notes: list[str] = []
        self.missing: list[str] = []
        self.ffmpeg = shutil.which("ffmpeg")
        self.audio_ext = "ogg" if self.ffmpeg else "wav"
        self.audio_type = "audio/ogg; codecs=opus" if self.ffmpeg else "audio/wav"

    # ---------------------------------------------------------------- writing
    def write_json(self, rel: str, data: Any) -> str:
        path = self.stage / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return "/demo/" + rel

    def write_bytes(self, rel: str, data: bytes) -> str:
        path = self.stage / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return "/demo/" + rel

    # ---------------------------------------------------------------- captures
    def capture(self, *, text_only: bool = False) -> dict[str, Any]:
        top = {}
        # /tts/voices loads the Kokoro model on first use, so it gets a long timeout
        for name, path, timeout in (("voices", "/tts/voices", 300), ("modes", "/catalog/modes", 60),
                                    ("courses", "/catalog/courses", 120), ("banks", "/interview/banks", 60),
                                    ("config", "/interview/config", 60), ("setup", "/interview/setup", 60),
                                    ("avatars", "/catalog/avatars", 60), ("sessions", "/interview/sessions", 120)):
            if name == "voices" and text_only:
                top[name] = {"voices": []}
                continue
            if name == "sessions" and not self.keep_sessions:
                top[name] = {"sessions": []}  # --no-sessions: not even read
                continue
            top[name] = get_json(path, timeout)
        self.top = top
        self.limit_personas()

        # every bank in the list, plus any bank an exam names that the list missed
        bank_ids = [row["id"] for row in top["banks"].get("banks", [])]
        for course in top["courses"].get("courses", []):
            for exam in course.get("exams", []):
                if exam.get("bank_id") and exam["bank_id"] not in bank_ids:
                    bank_ids.append(exam["bank_id"])
        self.banks: dict[str, Any] = {}
        self.fixtures["bank"] = {}
        for bank_id in bank_ids:
            status, _, body, _ = call("GET", f"/interview/bank?id={q(bank_id)}")
            if status != 200:
                self.missing.append(f"bank {bank_id}: HTTP {status}")
                continue
            self.banks[bank_id] = json.loads(body.decode("utf-8"))
            self.fixtures["bank"][bank_id] = self.write_json(f"fixtures/bank/{bank_id}.json", self.banks[bank_id])

        # every exam's materials, their Markdown, drafting settings and pending drafts
        for key in ("materials", "markdown", "draft_settings", "drafts"):
            self.fixtures[key] = {}
        self.exams: list[tuple[dict, dict]] = []
        for course in top["courses"].get("courses", []):
            for exam in course.get("exams", []):
                self.exams.append((course, exam))
                pair = f"{course['id']}__{exam['id']}"
                args = f"course={q(course['id'])}&exam={q(exam['id'])}"
                materials = get_json(f"/catalog/materials?{args}", 300)
                self.fixtures["materials"][pair] = self.write_json(f"fixtures/materials/{pair}.json", materials)
                self.fixtures["markdown"][pair] = {}
                for n, row in enumerate(materials.get("materials", []), 1):
                    status, _, body, _ = call("GET", f"/catalog/materials/markdown?{args}&name={q(row['name'])}", timeout=120)
                    if status != 200:
                        self.missing.append(f"markdown {pair} {row['name']}: HTTP {status}")
                        continue
                    url = self.write_json(f"fixtures/markdown/{pair}__{n}.json", json.loads(body.decode("utf-8")))
                    self.fixtures["markdown"][pair][row["name"]] = {"n": n, "url": url}
                self.fixtures["draft_settings"][pair] = self.write_json(
                    f"fixtures/draft-settings/{pair}.json", get_json(f"/catalog/materials/draft-settings?{args}"))
                self.fixtures["drafts"][pair] = self.write_json(
                    f"fixtures/drafts/{pair}.json", get_json(f"/catalog/materials/drafts?{args}"))

        # the most recent finished sessions, their detail and their export
        rows = top["sessions"].get("sessions", [])
        done = sorted((row for row in rows if row.get("status") == "done"), key=lambda row: row.get("created") or "", reverse=True)
        self.fixtures["session"], self.fixtures["export"] = {}, {}
        self.session_details: list[dict[str, Any]] = []
        kept = []
        for row in done[:SESSION_LIMIT]:
            status, _, body, _ = call("GET", f"/interview/session?id={q(row['id'])}")
            if status != 200:
                self.missing.append(f"session {row['id']}: HTTP {status}")
                continue
            detail = json.loads(body.decode("utf-8"))
            status, ctype, export, headers = call("GET", f"/interview/export?id={q(row['id'])}")
            if status != 200:
                self.missing.append(f"export {row['id']}: HTTP {status}")
                continue
            disposition = headers.get("Content-Disposition", "") if headers else ""
            match = re.search(r'filename="([^"]+)"', disposition)
            self.fixtures["session"][row["id"]] = self.write_json(f"fixtures/session/{row['id']}.json", detail)
            self.fixtures["export"][row["id"]] = {
                "url": self.write_bytes(f"fixtures/export/{row['id']}.md", export),
                "content_type": ctype, "filename": match.group(1) if match else f"sprintforge-session-{row['id']}.md"}
            self.session_details.append(detail)
            kept.append(row)
        active = sum(1 for row in rows if row.get("status") != "done")
        self.sessions_kept = kept
        if not self.keep_sessions:
            self.notes.append("No session records were captured (--no-sessions).")
        else:
            self.notes.append(f"sessions.json lists the {len(kept)} most recent finished sessions, each with a captured detail and "
                              f"export. The live list had {len(rows)} rows; {active} unfinished and {max(0, len(done) - len(kept))} "
                              f"older finished sessions were left out so every row in the list opens.")
        return top

    # ---------------------------------------------------------------- --persona: only these avatars
    def limit_personas(self) -> None:
        """Keep only the --persona avatars and make the first one the catalog has the setup's avatar."""
        catalog = self.top["avatars"].get("avatars", [])
        if self.personas:
            known = {avatar["id"] for avatar in catalog}
            for persona in self.personas:
                if persona not in known:
                    self.notes.append(f"Persona {persona} is not in the catalog yet, so it is left out.")
                    print(f"  persona {persona}: not in the catalog, left out", flush=True)
            catalog = [avatar for avatar in catalog if avatar["id"] in self.personas]
            if not catalog:
                raise CaptureError(f"none of the personas {', '.join(self.personas)} is in the catalog")
            self.top["avatars"]["avatars"] = catalog
        by_id = {avatar["id"]: avatar for avatar in catalog}
        setup_avatar = self.top["setup"].get("avatar") or {}
        preferred = next((persona for persona in self.personas if persona in by_id), None)
        if preferred and setup_avatar.get("id") != preferred:
            chosen = by_id[preferred]
            self.notes.append(f"The setup's avatar is {chosen['id']}, the first persona the catalog has (the captured setup named "
                              f"{setup_avatar.get('id')}).")
            setup_avatar = {"id": chosen["id"], "name": chosen["name"], "render": chosen.get("render", "static"),
                            "backend_avatar_id": chosen.get("backend_avatar_id"), "image_url": chosen.get("image_url"),
                            "status": chosen.get("status", "ready")}
            self.top["setup"]["avatar"] = setup_avatar
            self.top["config"]["avatar_id"] = chosen["id"]
        # a synthetic persona's disclosure flags (box contract section 8) reach the student page through the setup
        entry = by_id.get(setup_avatar.get("id")) or {}
        for key in ("synthetic", "disclosure"):
            if key in entry:
                setup_avatar[key] = entry[key]

    # ---------------------------------------------------------------- avatars
    def copy_avatars(self) -> None:
        self.avatar_files: dict[str, Any] = {}
        for avatar in self.top["avatars"].get("avatars", []):
            avatar_id = avatar["id"]
            entry: dict[str, Any] = {"render": avatar.get("render"), "kind": avatar.get("kind")}
            status, ctype, body, _ = call("GET", f"/catalog/avatar/image?id={q(avatar_id)}")
            ext = IMAGE_EXT.get(ctype.split(";")[0].strip().lower())
            if status == 200 and ext:
                entry["image"] = self.write_bytes(f"avatars/{avatar_id}/image.{ext}", body)
                avatar["image_url"] = entry["image"]
            else:
                self.missing.append(f"avatar image {avatar_id}: HTTP {status} {ctype}")
            for render, route, json_name in (("pixel", "pixel", "pixel.json"), ("sprite", "sprite", "sprite.json")):
                if avatar.get("render") != render:
                    continue
                pack: dict[str, str] = {}
                for file, name in PACK_FILES.items():
                    status, _, body, _ = call("GET", f"/catalog/avatar/{route}?id={q(avatar_id)}&file={file}")
                    if status != 200:
                        self.missing.append(f"{render} {file} for {avatar_id}: HTTP {status}")
                        continue
                    pack[file] = self.write_bytes(f"avatars/{avatar_id}/{render}/{name or json_name}", body)
                entry[render] = pack
                if "json" in pack:
                    avatar[f"{render}_url"] = pack["json"]
            if avatar.get("render") == "puppet":
                rig = WEB_PUBLIC / "avatars" / f"{avatar_id}-puppet" / "puppet.json"
                entry["puppet_rig"] = f"/avatars/{avatar_id}-puppet/"
                if not rig.is_file():
                    self.missing.append(f"puppet rig for {avatar_id}: {rig} does not exist")
            self.avatar_files[avatar_id] = entry
        setup_avatar = self.top["setup"].get("avatar") or {}
        image = self.avatar_files.get(setup_avatar.get("id"), {}).get("image")
        if image:
            setup_avatar["image_url"] = image
        else:
            self.missing.append(f"setup avatar image for {setup_avatar.get('id')}")

    def pixel_moves(self) -> set[str]:
        """Moves every pixel avatar in the catalog has (the rule map falls back to idle when one is missing)."""
        sets = []
        for avatar_id, entry in self.avatar_files.items():
            url = (entry.get("pixel") or {}).get("json")
            if url:
                spec = json.loads((self.stage / url[len("/demo/"):]).read_text(encoding="utf-8"))
                sets.append(set((spec.get("moves") or {}).keys()))
        return set.intersection(*sets) if sets else {"idle", "wave", "nod", "think", "tilt", "celebrate"}

    # ---------------------------------------------------------------- the scripted exam
    def build_script(self) -> dict[str, Any]:
        sys.path.insert(0, str(CONTROLLER))
        from interview import QUICK_RULES, ROUTER_NOTE, TRANSITIONS, InterviewEngine, follow_up_kind  # noqa: E402
        from pixel_moves import EXPRESSIVE, STATES, rule_move  # noqa: E402

        source = (CONTROLLER / "interview.py").read_text(encoding="utf-8")
        templates = {}
        for name, pattern in (("follow_up_fallback", r'"(Can you say a bit more about that, with an example\?)"'),
                              ("rephrase_prefix", r'return "(Sure\. )" \+'),
                              ("redirect_prefix", r'"(Let me bring us back to the question\. )" \+'),
                              ("skip_prefix", r'"(That\'s okay\. )" if label == "skip"'),
                              ("closing_default", r'"(Thank you\. That\'s the end of the session\.)"')):
            match = re.search(pattern, source)
            if not match:
                raise CaptureError(f"interview.py no longer has the {name} template; update build_demo_fixtures.py")
            templates[name] = match.group(1)

        setup = self.top["setup"]
        config = self.top["config"]
        bank_id = setup["exam"]["bank_id"]
        bank = self.banks[bank_id]
        visible = [question for question in bank.get("questions", []) if not question.get("hidden")]
        chosen = visible[:DEMO_QUESTIONS]
        if not chosen:
            raise CaptureError(f"bank {bank_id} has no visible questions to script")
        available = self.pixel_moves()
        policy = config.get("follow_up_policy") or bank.get("follow_up_policy", "when_vague")
        max_follow_ups = config["max_follow_ups"] if config.get("max_follow_ups") is not None else bank.get("max_follow_ups", 1)

        def follow_up(question: dict[str, Any]) -> tuple[str, dict[str, Any]]:
            if follow_up_kind(question) == "written":  # the bank's own written follow-up, spoken as written (the G3 resolver)
                return InterviewEngine._clean_question(question["follow_up"], templates["follow_up_fallback"],
                                                       model_written=False), {"from": "bank"}
            found = []  # follow-ups the live local model actually asked for this question, in captured sessions
            for detail in self.session_details:
                if (detail.get("bank") or {}).get("id") != bank_id:
                    continue
                asked = next((item for item in detail.get("questions", []) if item.get("id") == question["id"]), None)
                if not asked or asked.get("text") != question["text"]:
                    continue
                for turn in detail.get("turns", []):
                    if turn.get("speaker") == "avatar" and turn.get("kind") == "follow_up" and turn.get("question_id") == question["id"]:
                        found.append((len(turn["text"]), turn["text"], detail["id"]))
            if found:
                _, text, session_id = min(found)  # the shortest is the least tied to one student's answer
                return InterviewEngine._clean_question(text, templates["follow_up_fallback"]), {
                    "from": "live_session", "session_id": session_id,
                    "note": "written by the local model in a live session for this question; the bank has no written follow-up"}
            return templates["follow_up_fallback"], {"from": "engine_fallback"}

        lines: dict[str, dict[str, Any]] = {}

        def line(key: str, kind: str, text: str, label: str | None, lead: bool = True, move_kind: str | None = None,
                 **extra: Any) -> None:
            """One spoken line. `kind` is the engine's turn kind; `move_kind` (when different) is the kind the rule map
            reads. A line whose move depends on what happened before it gets move None and says why."""
            text = re.sub(r"\s+", " ", text).strip()
            move = rule_move(move_kind or kind, label, available) if lead else None
            lines[key] = {"text": text, "kind": kind, "move": move, **extra}

        line("opening", "opening", bank.get("opening", ""), None)
        questions = []
        for number, question in enumerate(chosen, 1):
            text, origin = follow_up(question)
            questions.append({"question_id": question["id"], "text": question["text"], "follow_up": text,
                              "topic": question.get("topic", ""), "probe_hints": question.get("probe_hints", []),
                              "follow_up_source": origin})
            # a question always follows another line in the same run, so live never gives it a move of its own
            line(f"q{number}", "question", question["text"], None, lead=False, question_number=number)
            line(f"fu{number}", "follow_up", text, "answered", question_number=number)
            line(f"rephrase{number}", "rephrase", templates["rephrase_prefix"] + question["text"], "clarify", question_number=number,
                 note="live asks the local model for a simpler wording; with no model it says the question again after this prefix")
        # t1, t2, t3 are the engine's TRANSITIONS in its rotation order, so a list of the "transition" lines is that
        # rotation. The variant after a skip has its own kind, so it never joins the rotation; its move is still the
        # rule map's move for a transition.
        for number, transition in enumerate(TRANSITIONS, 1):
            line(f"t{number}", "transition", transition, "answered", transition_index=number - 1)
            if number < len(chosen):
                line(f"t{number}_skip", "transition_after_skip", (templates["skip_prefix"] + transition).strip(), "skip",
                     move_kind="transition", transition_index=number - 1,
                     note="interview.py _next: the skip prefix in front of the transition, spoken as one run")
        closing = bank.get("closing") or templates["closing_default"]
        closing_moves = {"all_questions_asked": rule_move("closing", "answered", available),
                         "skipped_the_last_question": rule_move("closing", "skip", available),
                         "student_asked_to_stop": rule_move("closing", "stop", available),
                         "ended_from_the_screen": rule_move("closing", None, available)}
        line("closing", "closing", closing, None, lead=False, moves=closing_moves,
             note="the move depends on how the session ended (moves); the rule map reads the router's last label")

        total = len(chosen)

        def after(number: int, skip: bool) -> dict[str, Any]:
            if number < total:
                key = f"t{number}_skip" if skip else f"t{number}"
                return {"action": "next_question", "say": [key, f"q{number + 1}"], "move": lines[key]["move"],
                        "question_number": number + 1, "done": False}
            reason = "skipped_the_last_question" if skip else "all_questions_asked"
            return {"action": "close", "say": ["closing"], "move": closing_moves[reason], "question_number": number,
                    "done": True, "reason": "All questions asked."}

        per_question = {}
        flow = [{"id": "start", "on": "start", "action": "start", "say": ["opening", "q1"], "move": lines["opening"]["move"],
                 "question_number": 1, "done": False}]
        for number in range(1, total + 1):
            per_question[str(number)] = {
                "question_id": chosen[number - 1]["id"],
                "follow_up": {"action": "follow_up", "say": [f"fu{number}"], "move": lines[f"fu{number}"]["move"],
                              "question_number": number, "done": False},
                "next": after(number, skip=False),
                "skip": after(number, skip=True),
                "rephrase": {"action": "rephrase", "say": [f"rephrase{number}"], "move": lines[f"rephrase{number}"]["move"],
                             "question_number": number, "done": False},
            }
            flow.append({"id": f"q{number}_answer", "on": "answer", "label": "answered", "follow_ups_used": 0,
                         **per_question[str(number)]["follow_up"]})
            flow.append({"id": f"q{number}_follow_up_answer", "on": "answer", "label": "answered", "follow_ups_used": 1,
                         **per_question[str(number)]["next"]})

        return {
            "version": 1,
            "exam_id": setup["exam"]["id"], "course_id": setup["course"]["id"], "bank_id": bank_id,
            "exam_title": setup["exam"]["title"], "course": setup["course"], "mode": setup["mode"],
            "avatar_id": setup["avatar"]["id"], "persona": setup["avatar"]["name"],
            "question_total": total, "questions": questions, "lines": lines, "flow": flow,
            "per_question": per_question,
            "repeat": {"kind": "repeat", "replays_last_of_kinds": ["question", "follow_up", "rephrase", "redirect"],
                       "move": rule_move("repeat", None, available),
                       "how": "say the student's most recent avatar line of those kinds again, with its own clip, as a repeat turn"},
            "end": {"action": "close", "say": ["closing"], "move": closing_moves["ended_from_the_screen"], "done": True,
                    "reason": "Ended from the screen."},
            "stop": {"action": "close", "say": ["closing"], "move": closing_moves["student_asked_to_stop"], "done": True,
                     "reason": "The student asked to stop."},
            "routing": {
                "follow_up_policy": policy, "max_follow_ups": max_follow_ups, "max_rephrases": 2,
                "rules": [{"pattern": pattern, "label": label, "max_words": longest, "flags": "i"} for pattern, label, longest in QUICK_RULES],
                "empty_reply_label": "clarify",
                "default_label": "answered",
                "order": [
                    "Lowercase the reply. Empty: clarify. Else the first rule whose pattern matches, if the reply has at most max_words words.",
                    "No rule matched: the label is answered (live asks the local decision model here).",
                    "stop: say stop.say and finish.",
                    "clarify with fewer than max_rephrases rephrases on this question: per_question[n].rephrase.",
                    "answered or partial while a follow-up is left (policy is not none, follow-ups used < max_follow_ups; "
                    "policy one_per_question also follows up a full answer): per_question[n].follow_up.",
                    "skip: per_question[n].skip. Anything else: per_question[n].next.",
                    "Moving to a new question resets follow-ups and rephrases used.",
                ],
            },
            "spoken_answer": {"logged_as": "(spoken answer, not transcribed in demo mode)",
                              "caption": "Demo mode: spoken answers are not transcribed. Turn Live on for speech recognition.",
                              "label": "answered"},
            "state": {"utterance": "the texts of say, joined with one space",
                      "move": "{ name: move, seq: index of the first said line in the session's turns }; moves only play on pixel avatars",
                      "question_total": total},
            "router_note": ROUTER_NOTE,
            "templates": templates,
            "transitions": TRANSITIONS,
            "moves_available": sorted(available),
            "moves_never_for_lines": sorted(STATES), "moves_opening_closing_only": sorted(EXPRESSIVE),
            "notes": [
                f"The demo asks the first {total} visible questions of bank {bank_id} in bank order. The live setup "
                f"says question_order {config.get('question_order')} and {setup.get('questions')} questions.",
                "Every line's wording comes from the bank or from controller/interview.py; follow-ups the bank does not "
                "write come from a live session's model follow-up for the same question.",
                "Moves are what the rule map in controller/pixel_moves.py gives, the same fallback live uses when the "
                "model does not answer in time.",
            ],
        }

    # ---------------------------------------------------------------- --synthetic-sessions
    def add_synthetic_sessions(self, script: dict[str, Any]) -> None:
        """Invented finished sessions in the engine's own record shape, so the professor's Sessions tab has rows.

        Every line the avatar says comes from the bank or the demo script (the engine's wording); the student
        answers come from SAMPLE_ANSWERS. Each record says it is invented, in its label and in its notes.
        """
        if not self.synthetic:
            return
        from interview import InterviewEngine  # noqa: E402  (CONTROLLER is on sys.path from build_script)
        setup, config = self.top["setup"], self.top["config"]
        bank = self.banks[setup["exam"]["bank_id"]]
        visible = [question for question in bank.get("questions", []) if not question.get("hidden")]
        questions = visible[:max(1, min(int(setup.get("questions") or len(visible)), len(visible)))]
        avatar = next(a for a in self.top["avatars"]["avatars"] if a["id"] == setup["avatar"]["id"])
        lines = script["lines"]
        follow_up = {item["question_id"]: item["follow_up"] for item in script["questions"]}
        started = datetime.now(timezone.utc).replace(hour=14, minute=0, second=0, microsecond=0)
        for index in range(self.synthetic):
            letter = chr(ord("A") + index % 26) + (str(index // 26 + 1) if index >= 26 else "")
            label = f"Sample student {letter}"
            created = started - timedelta(days=self.synthetic - index)
            clock = [created]

            def stamp() -> str:
                clock[0] += timedelta(seconds=35)
                return clock[0].isoformat(timespec="seconds")

            session_id = created.strftime("%Y%m%d-%H%M%S") + "-" + hashlib.sha256(label.encode()).hexdigest()[:4]
            # every third one is ended from the screen while its last question is open, like a student who stops early
            ended_early = index % 3 == 1 and len(questions) > 1
            answered = questions[:-1] if ended_early else questions
            turns: list[dict[str, Any]] = []
            decisions: list[dict[str, Any]] = []
            follow_ups_used = 0

            def say(kind: str, text: str, question_id: str | None) -> None:
                turns.append({"t": stamp(), "speaker": "avatar", "kind": kind, "question_id": question_id, "text": text})

            def decide(question_id: str, label_: str, action: str) -> None:
                decisions.append({"t": clock[0].isoformat(timespec="seconds"), "question_id": question_id, "rule": "sample",
                                  "decision": None, "label": label_, "action": action})

            # the same order as interview.py: opening and the first question, then per answer the follow-up or the
            # transition and the next question (both on the next question's id), then the closing
            say("opening", lines["opening"]["text"], questions[0]["id"])
            say("question", questions[0]["text"], questions[0]["id"])
            for number, question in enumerate(answered):
                answer = SAMPLE_ANSWERS[(index + number) % len(SAMPLE_ANSWERS)]
                turns.append({"t": stamp(), "speaker": "student", "kind": "answer", "question_id": question["id"], "text": answer})
                follow_ups_used = 0
                if number == 0 and question["id"] in follow_up:  # one follow-up, on the first question
                    decide(question["id"], "partial", "follow_up")
                    say("follow_up", follow_up[question["id"]], question["id"])
                    follow_ups_used = 1
                    answer = SAMPLE_ANSWERS[(index + number + 2) % len(SAMPLE_ANSWERS)]
                    turns.append({"t": stamp(), "speaker": "student", "kind": "answer", "question_id": question["id"], "text": answer})
                if number + 1 < len(questions):
                    decide(question["id"], "answered", "next_question")
                    follow_ups_used = 0
                    say("transition", script["transitions"][number % len(script["transitions"])], questions[number + 1]["id"])
                    say("question", questions[number + 1]["text"], questions[number + 1]["id"])
                else:
                    decide(question["id"], "answered", "close")
            cursor = len(answered)  # past the end when all were asked, else the open question
            reason = "Ended from the screen." if ended_early else "All questions asked."
            say("closing", lines["closing"]["text"], questions[cursor]["id"] if cursor < len(questions) else None)
            session = {
                "id": session_id, "created": created.isoformat(timespec="seconds"), "updated": clock[0].isoformat(timespec="seconds"),
                "status": "done", "student_label": label,
                "consent": {"text_logging": True, "at": created.isoformat(timespec="seconds"), "audio_saved": False, "video_saved": False},
                "course": setup["course"], "exam": setup["exam"],
                "bank": {"id": bank["id"], "title": setup["exam"]["title"], "mode": setup["mode"]["id"], "sample": bool(bank.get("sample"))},
                "mode": {**setup["mode"], "note": None if setup["mode"].get("ready", True) else
                         f"{setup['mode']['label']} is a placeholder and runs like an oral exam for now."},
                "avatar": {"id": avatar["id"], "name": avatar["name"], "render": avatar.get("render", "static")},
                "settings": {"questions": len(questions), "question_order": config.get("question_order"),
                             "follow_up_policy": config.get("follow_up_policy") or bank.get("follow_up_policy", "when_vague"),
                             "max_follow_ups": config["max_follow_ups"] if config.get("max_follow_ups") is not None else bank.get("max_follow_ups", 1),
                             "voice": str(avatar.get("voice") or avatar.get("voice_kokoro") or "am_michael"), "persona": avatar["name"],
                             "time_limit_seconds": config.get("time_limit_seconds")},
                "questions": questions, "question_ids": [q["id"] for q in questions], "cursor": cursor,
                "follow_ups_used": follow_ups_used, "rephrases_used": 0, "redirects_used": 0, "transition_index": len(questions) - 1,
                "backend_session": None, "turns": turns, "decisions": decisions, "professor_notes": SAMPLE_NOTE,
                "router_note": script["router_note"], "ended": {"at": clock[0].isoformat(timespec="seconds"), "reason": reason},
                "sample_session": True,
            }
            export = InterviewEngine.export_markdown(None, session_id, session).encode("utf-8")  # self is unused when the session is passed
            self.fixtures["session"][session_id] = self.write_json(f"fixtures/session/{session_id}.json", session)
            filename = f"sprintforge-session-{session_id}.md"
            self.fixtures["export"][session_id] = {"url": self.write_bytes(f"fixtures/export/{session_id}.md", export),
                                                   "content_type": "text/markdown; charset=utf-8", "filename": filename}
            self.sessions_kept.append({
                "id": session_id, "created": session["created"], "updated": session["updated"], "status": "done",
                "student_label": label, "bank_title": session["bank"]["title"], "mode": session["bank"]["mode"],
                "course_id": setup["course"]["id"], "course_title": setup["course"]["title"],
                "exam_id": setup["exam"]["id"], "exam_title": setup["exam"]["title"], "avatar_name": avatar["name"],
                "answers": sum(1 for t in turns if t["speaker"] == "student"), "questions": len(questions),
                "reached": min(session["cursor"] + 1, len(questions))})
        self.sessions_kept.sort(key=lambda row: row.get("created") or "", reverse=True)
        self.notes.append(f"{self.synthetic} invented sample session(s) were added (Sample student A, ...). Their answers are "
                          "generic sample text, not a real student's work, and each record says so in its notes.")

    # ---------------------------------------------------------------- voices
    def voice_table(self) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
        voices: dict[str, dict[str, Any]] = {}
        avatar_voice: dict[str, str] = {}
        for avatar in self.top["avatars"].get("avatars", []):
            voice = str(avatar.get("voice") or avatar.get("voice_kokoro") or "am_michael")  # persona presets name voice_kokoro
            speed = max(0.7, min(1.3, float(avatar.get("speed", 1.0))))   # gateway.set_voice and synthesize clamp the same way
            pitch = max(0.75, min(1.25, float(avatar.get("pitch", 1.0))))
            key = f"{voice}_s{round(speed * 100):03d}_p{round(pitch * 100):03d}"
            voices.setdefault(key, {"voice": voice, "speed": speed, "pitch": pitch, "avatars": []})["avatars"].append(avatar["id"])
            avatar_voice[avatar["id"]] = key
        return voices, avatar_voice

    def synthesize(self, text: str, voice: dict[str, Any], split: bool) -> tuple[bytes, float]:
        """Speech for one line through the gateway's own /tts. split=True feeds it one sentence per call,
        the way the live interviewer feeds the lip-sync backend; the clips are joined with a short pause."""
        from interview import sentences  # noqa: E402
        parts = sentences(text) if split else [text]
        chunks: list[bytes] = []
        params = None
        for part in parts:
            status, ctype, body, _ = call("POST", "/tts", {"text": part, "voice": voice["voice"], "speed": voice["speed"],
                                                           "pitch": voice["pitch"]}, timeout=300)
            if status != 200 or "wav" not in ctype:
                raise CaptureError(f"/tts answered HTTP {status} {ctype} for {part[:60]!r}")
            with wave.open(io.BytesIO(body), "rb") as handle:
                here = (handle.getnchannels(), handle.getsampwidth(), handle.getframerate())
                if params and here != params:
                    raise CaptureError("the voice changed format between sentences")
                params = here
                chunks.append(handle.readframes(handle.getnframes()))
        channels, width, rate = params
        gap = b"\x00" * (int(rate * SENTENCE_GAP) * width * channels)
        pcm = gap.join(chunks)
        out = io.BytesIO()
        with wave.open(out, "wb") as handle:
            handle.setnchannels(channels)
            handle.setsampwidth(width)
            handle.setframerate(rate)
            handle.writeframes(pcm)
        return out.getvalue(), round(len(pcm) / (rate * width * channels), 3)

    def encode(self, wav: bytes) -> bytes:
        if not self.ffmpeg:
            return wav
        done = subprocess.run([self.ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "wav", "-i", "pipe:0", "-c:a", "libopus",
                               "-b:a", "32k", "-f", "ogg", "pipe:1"], input=wav, capture_output=True, check=True,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return done.stdout

    def build_audio(self, script: dict[str, Any]) -> dict[str, Any]:
        voices, avatar_voice = self.voice_table()
        audio: dict[str, dict[str, Any]] = {}
        previews: dict[str, str] = {}
        previews_by_avatar: dict[str, Any] = {}
        catalog = self.top["avatars"].get("avatars", [])
        names = {avatar["id"]: avatar["name"] for avatar in catalog}
        renders = {avatar["id"]: avatar.get("render") for avatar in catalog}
        setup_avatar = (self.top["setup"].get("avatar") or {}).get("id")
        # the avatar whose line becomes the voice's own preview.<ext>: the setup's avatar, then the drawn avatars
        # that talk in demo mode (pixel, puppet, sprite), then the rest, in catalog order within each group
        rank = {"pixel": 1, "puppet": 2, "sprite": 3, "static": 4, "lipsync": 5}
        clips = 0
        for key, voice in voices.items():
            started = time.perf_counter()
            audio[key] = {}
            for line_key, line in script["lines"].items():
                wav, seconds = self.synthesize(line["text"], voice, split=True)
                url = self.write_bytes(f"audio/{key}/{line_key}.{self.audio_ext}", self.encode(wav))
                audio[key][line_key] = {"url": url, "seconds": seconds}
                clips += 1
            for avatar_id in voice["avatars"]:
                text = PREVIEW_TEXT.format(name=names[avatar_id])
                wav, seconds = self.synthesize(text, voice, split=False)  # the Setup tab's preview is one /tts call
                url = self.write_bytes(f"audio/{key}/preview-{avatar_id}.{self.audio_ext}", self.encode(wav))
                previews_by_avatar[avatar_id] = {"url": url, "text": text, "voice_key": key, "seconds": seconds}
                clips += 1
            lead = min(voice["avatars"], key=lambda a: (a != setup_avatar, rank.get(renders.get(a), 9), voice["avatars"].index(a)))
            shutil.copyfile(self.stage / previews_by_avatar[lead]["url"][len("/demo/"):], self.stage / f"audio/{key}/preview.{self.audio_ext}")
            previews[key] = f"/demo/audio/{key}/preview.{self.audio_ext}"
            voice["preview_avatar"] = lead
            clips += 1
            print(f"  voice {key}: {len(script['lines'])} lines, {len(voice['avatars'])} preview(s), "
                  f"{time.perf_counter() - started:.1f} s", flush=True)
        return {"voices": voices, "avatar_voice": avatar_voice, "audio": audio, "previews": previews,
                "previews_by_avatar": previews_by_avatar, "clips": clips}

    # ---------------------------------------------------------------- demo drafts
    def build_demo_drafts(self) -> None:
        sys.path.insert(0, str(CONTROLLER))
        import question_drafts as qd  # noqa: E402
        from materials_md import md_path  # noqa: E402
        self.fixtures["demo_drafts"] = {}
        for course, exam in self.exams:
            pair = f"{course['id']}__{exam['id']}"
            folder = ROOT / "runtime" / "materials" / course["id"] / exam["id"]
            settings = qd.load_settings(folder)
            rows = json.loads((self.stage / self.fixtures["materials"][pair][len("/demo/"):]).read_text(encoding="utf-8")).get("materials", [])
            chosen = [row for row in rows if (row.get("markdown") or {}).get("status") == "converted" and row["name"] not in settings["skip_materials"]]
            store = qd.load_drafts(folder)
            history = [draft for draft in store.get("drafts", []) if isinstance(draft, dict) and draft.get("question")]
            if not history:
                # nothing was ever drafted for this exam: no file, so the demo runtime says so in its own words
                if chosen:
                    self.missing.append(f"demo drafts {pair}: materials but no stored draft history")
                else:
                    self.notes.append(f"No demo-drafts for {pair}: it has no converted materials and no draft history.")
                continue
            sections = 0
            for row in chosen:
                try:
                    sections += len(qd.split_sections(md_path(folder, row["name"]).read_text(encoding="utf-8"), row["name"], row.get("kind", "File")))
                except OSError:
                    pass
            bank = self.banks.get(exam.get("bank_id", ""), {})
            existing = [(f"bank question {i + 1}", str(item.get("text", ""))) for i, item in enumerate(bank.get("questions", []))]
            drafts = []
            for draft in history:
                fresh = {key: value for key, value in draft.items() if key not in ("decided", "edited", "question_id", "accepted_text")}
                fresh["status"] = "pending"
                fresh["in_bank_already"] = qd.find_duplicate(fresh["question"], existing)
                drafts.append(fresh)
            last = store.get("last_run") or {}
            topics = last.get("topics") or []
            hosts = sorted({draft.get("model_host") for draft in drafts if draft.get("model_host")})
            host = Counter(draft.get("model_host") for draft in drafts if draft.get("model_host")).most_common(1)
            files = last.get("files") or [row["name"] for row in chosen]
            message = qd._message(len(drafts), settings["count"], len(drafts) + len(topics), len(topics), 0, len(files), True, "")
            result = {
                "ok": True, "drafts": drafts, "topics": topics, "requested": settings["count"], "written": len(drafts),
                "duplicates": 0, "dropped": 0, "skipped": [], "problems": [], "sections_scanned": sections,
                "candidates": len(drafts) + len(topics), "files": files, "settings": settings, "message": message,
                "ms": DEMO_DRAFT_DELAY_MS,
                "model": {"ok": True, "host": host[0][0] if host else None, "hosts": hosts,
                          "calls": math.ceil(len(drafts) / qd.per_call(settings)), "error": ""},
                "demo": True, "demo_label": DEMO_DRAFT_LABEL, "written_at": last.get("at"),
                "demo_note": "Every draft from the stored history, reset to pending. in_bank_already names a bank question "
                             "a draft matches (live would skip it), for information only.",
            }
            self.fixtures["demo_drafts"][pair] = self.write_json(f"fixtures/demo-drafts/{pair}.json", result)

    # ---------------------------------------------------------------- final files
    def write_tops(self, health: dict[str, Any]) -> None:
        sessions = {"sessions": self.sessions_kept}
        for name, data in (("health", health), ("voices", self.top["voices"]), ("modes", self.top["modes"]),
                           ("courses", self.top["courses"]), ("banks", self.top["banks"]), ("config", self.top["config"]),
                           ("setup", self.top["setup"]), ("avatars", self.top["avatars"]), ("sessions", sessions)):
            self.fixtures[name] = self.write_json(f"fixtures/{name}.json", data)

    def readme(self) -> None:
        if self.personas:
            # a persona-limited build ships with the box web build, so its note names only what is in it
            text = (
                "SprintForge demo-mode fixtures, limited to these avatars: "
                + ", ".join(avatar["id"] for avatar in self.top["avatars"].get("avatars", [])) + ".\n\n"
                "Demo mode plays them in the browser. The question banks and courses are samples, and any sessions\n"
                "here are invented samples, not real students.\n\n"
                "Generated by controller/build_demo_fixtures.py for the box web build (deploy/ubuntu/build_dist.py).\n"
                f"Built {now()}.\n"
            )
            (self.stage / "README.txt").write_text(text, encoding="utf-8")
            return
        text = (
            "PRIVATE: do not share this folder.\n\n"
            "This folder (upstream/web/public/demo/) holds the fixtures SprintForge's demo mode plays in the browser.\n"
            "It contains avatar images derived from Pat's photo and other people's photos, voice clips, course\n"
            "material converted to Markdown, and session records from the prototype.\n\n"
            "It must never be included in a shared package, a zip for the team, a deployment, a public repository\n"
            "or anything sent outside this laptop. The avatar pictures are Tier 1 material in the team's\n"
            "DATA-HANDLING.md (a person's likeness).\n\n"
            "It is generated. Rebuild it with:\n"
            "    gateway-venv\\Scripts\\python.exe controller\\build_demo_fixtures.py\n"
            f"Built {now()}.\n"
        )
        (self.stage / "PRIVATE-README.txt").write_text(text, encoding="utf-8")


# ------------------------------------------------------------------------------------------- validation
def walk_strings(value: Any, path: str = "") -> list[tuple[str, str]]:
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            found += walk_strings(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found += walk_strings(item, f"{path}[{index}]")
    elif isinstance(value, str):
        found.append((path, value))
    return found


def validate(folder: Path) -> tuple[list[str], dict[str, Any]]:
    problems: list[str] = []
    stats: dict[str, Any] = {"json_files": 0, "urls_checked": 0, "banned_words": [], "dashes": []}
    for path in sorted(folder.rglob("*.json")):
        rel = path.relative_to(folder).as_posix()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(f"{rel} does not parse: {exc}")
            continue
        stats["json_files"] += 1
        if rel.startswith(("avatars/",)):
            continue  # pixel and sprite packs are the builders' own data
        for where, value in walk_strings(data):
            if "/gw/" in value or "/catalog/avatar/" in value:
                problems.append(f"{rel}{where} still points at the gateway: {value[:120]}")
            if "{" in value:
                continue  # a URL pattern such as /demo/audio/{voiceKey}/{lineKey}.wav, not a file
            if value.startswith("/demo/") and " " not in value:
                stats["urls_checked"] += 1
                target = folder / urllib.parse.unquote(value.split("?")[0][len("/demo/"):])
                if not target.is_file():
                    problems.append(f"{rel}{where} points at a missing file: {value}")
            elif value.startswith("/avatars/") and " " not in value:
                stats["urls_checked"] += 1
                target = WEB_PUBLIC / value.lstrip("/")
                if not (target.is_file() or (target / "puppet.json").is_file()):
                    problems.append(f"{rel}{where} points at a missing static file: {value}")
            for word in BANNED_UI_WORDS:
                if word in value:
                    stats["banned_words"].append(f"{rel}{where}: {word}")
            if chr(0x2014) in value or chr(0x2013) in value:
                stats["dashes"].append(f"{rel}{where}")
    return problems, stats


def size_summary(folder: Path) -> tuple[int, dict[str, int]]:
    parts: dict[str, int] = {}
    total = 0
    for path in folder.rglob("*"):
        if path.is_file():
            size = path.stat().st_size
            total += size
            rel = path.relative_to(folder).parts
            group = "/".join(rel[:2]) if len(rel) > 2 else rel[0]
            parts[group] = parts.get(group, 0) + size
    return total, parts


# ------------------------------------------------------------------------------------------- main
def wait_health(process: subprocess.Popen, log: Path, seconds: float = 180.0) -> dict[str, Any]:
    started = time.monotonic()
    while time.monotonic() - started < seconds:
        if process.poll() is not None:
            raise CaptureError(f"the throwaway gateway exited with {process.returncode}:\n" + log.read_text(encoding="utf-8", errors="replace")[-2000:])
        try:
            status, _, body, _ = call("GET", "/health", timeout=3)
            if status == 200 and json.loads(body.decode("utf-8")).get("ok"):
                return json.loads(body.decode("utf-8"))
        except (OSError, ValueError):
            pass
        time.sleep(0.5)
    raise CaptureError("the throwaway gateway did not answer /health in time")


def build(personas: list[str] | None = None, sessions: bool = True, synthetic: int = 0,
          *, text_only: bool = False) -> int:
    if port_open(PORT):
        print(f"Port {PORT} is already in use. Stop whatever is on it (it is not this builder's) and run again.")
        return 2
    if not text_only and ROOT == HOME_ROOT and not (ROOT / "gateway-venv").is_dir():  # with --root the caller picks the Python
        print("gateway-venv is missing.")
        return 2
    if OUT_GIVEN and OUT.exists() and any(OUT.iterdir()) and not (OUT / "manifest.json").is_file():
        print(f"{OUT} is not empty and is not a demo folder (no manifest.json), so it is left alone. Pick another --out.")
        return 2
    work = Path(tempfile.mkdtemp(prefix="sf-demo-build-"))
    stage = work / "demo"
    session_dir = work / "gateway-session"
    log_path = work / "gateway.log"
    stage.mkdir(parents=True)
    builder = Builder(stage, personas, sessions and not text_only, synthetic)
    process = None
    log = open(log_path, "w", encoding="utf-8")
    print(f"Building demo fixtures in {stage}")
    if ROOT != HOME_ROOT or personas:
        print(f"root: {ROOT}; out: {OUT}; personas: {', '.join(personas or []) or 'all'}; sessions: "
              f"{'captured' if builder.keep_sessions else 'none'}; invented samples: {synthetic}")
    if not text_only:
        print(f"ffmpeg: {builder.ffmpeg or 'not on PATH, clips stay WAV'}")
    env = None
    if text_only:
        env = dict(os.environ, SF_PROFILE="laptop", SF_DATA_DIR=str(work / "sample-data"))
    try:
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--serve-gateway",
                                    "--session-dir", str(session_dir), "--port", str(PORT), "--root", str(ROOT),
                                    *(["--text-only"] if text_only else [])],
                                   cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT,
                                   stdin=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        print(f"Throwaway gateway pid {process.pid} on {HOST}:{PORT}")
        wait_health(process, log_path)
        print("Capturing gateway bodies")
        builder.capture(text_only=text_only)
        builder.copy_avatars()
        print("Writing the demo script")
        script = builder.build_script()
        builder.add_synthetic_sessions(script)
        if text_only:
            voice_table, avatar_voice = builder.voice_table()
            voices = {"voices": voice_table, "avatar_voice": avatar_voice, "audio": {},
                      "previews": {}, "previews_by_avatar": {}, "clips": 0}
            builder.notes.append("Text-only demo: no audio clips or voice previews were generated.")
        else:
            print("Speaking the demo lines")
            voices = builder.build_audio(script)
            script["audio_pattern"] = f"/demo/audio/{{voiceKey}}/{{lineKey}}.{builder.audio_ext}"
        builder.fixtures["demo_script"] = builder.write_json("fixtures/demo-script.json", script)
        if text_only:
            builder.fixtures["demo_drafts"] = {}
        else:
            print("Building demo drafts")
            builder.build_demo_drafts()
        # health last, after the voice and speech recognition have had time to load
        health = get_json("/health", 10)
        if not text_only:
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline and not (health.get("tts_ready") and health.get("asr_ready")):
                time.sleep(2)
                health = get_json("/health", 10)
        if not text_only and not health.get("asr_ready"):
            builder.notes.append("health.json was captured before speech recognition finished loading (asr_ready false).")
        if personas and health.get("service") != "sprintforge-gateway":
            # a persona-limited build ships to the box: the dev gateway's service name carries the dev folder name
            health["service"] = "sprintforge-gateway"
            builder.notes.append("health.json names the service sprintforge-gateway; the capture's own name was left out.")
        builder.write_tops(health)
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=15)
        log.close()
    for _ in range(40):
        if not port_open(PORT):
            break
        time.sleep(0.25)
    port_free = not port_open(PORT)
    gateway_log = log_path.read_text(encoding="utf-8", errors="replace")
    refused = gateway_log.count("[capture] outbound call refused")

    builder.readme()
    manifest = {
        "version": 1,
        "captured_at": now(),
        "notes": builder.notes + [
            f"Captured from a throwaway gateway on {HOST}:{PORT} running the controller against "
            + ("a temporary data folder seeded from config/ samples" if text_only else "config/ and runtime/ data")
            + ", with model calls, retrieval, " + ("" if personas else "the Mac mini, ")
            + "web search and the lip-sync backend off.",
            "URLs inside the fixtures point at /demo/ files. The Duke puppet rig stays at /avatars/duke-dog-puppet/.",
        ] + ([] if text_only else [
            f"Voice clips are {builder.audio_ext.upper()} from the gateway's own /tts (Kokoro, the avatar's voice, speed and pitch), "
            f"one sentence per call as live speaks them, joined with {SENTENCE_GAP} s pauses.",
            "previews holds one clip per voice, saying the Setup tab's preview line for voices[key].preview_avatar (the setup's "
            "avatar first, then pixel, puppet and sprite avatars). Avatars that share a voice name themselves in their line, so "
            "previews_by_avatar[avatar id] is the exact clip for each avatar.",
            "Previews use the avatar's own speed and pitch, as the exam does. Live's Setup preview sends only the voice, so "
            "the gateway applies whatever speed and pitch it last set.",
        ]),
        "fixtures": builder.fixtures,
        "voices": {key: {k: v for k, v in voice.items() if k != "avatars"} for key, voice in voices["voices"].items()},
        "voice_avatars": {key: voice["avatars"] for key, voice in voices["voices"].items()},
        "avatar_voice": voices["avatar_voice"],
        "previews": voices["previews"],
        "previews_by_avatar": voices["previews_by_avatar"],
        "audio": voices["audio"],
        "audio_ext": builder.audio_ext,
        "audio_content_type": builder.audio_type,
        "sentence_gap_seconds": SENTENCE_GAP,
        "avatars": builder.avatar_files,
        "routes": {
            "GET /gw/health": "fixtures.health", "GET /gw/tts/voices": "fixtures.voices", "GET /gw/catalog/modes": "fixtures.modes",
            "GET /gw/catalog/courses": "fixtures.courses", "GET /gw/interview/banks": "fixtures.banks",
            "GET /gw/interview/config": "fixtures.config", "GET /gw/interview/setup": "fixtures.setup",
            "GET /gw/catalog/avatars": "fixtures.avatars", "GET /gw/interview/sessions": "fixtures.sessions",
            "GET /gw/interview/bank?id={id}": "fixtures.bank[id]",
            "GET /gw/interview/session?id={id}": "fixtures.session[id]",
            "GET /gw/interview/export?id={id}": "fixtures.export[id].url (content_type, filename)",
            "GET /gw/catalog/materials?course={c}&exam={e}": "fixtures.materials[c__e]",
            "GET /gw/catalog/materials/markdown?course={c}&exam={e}&name={name}": "fixtures.markdown[c__e][name].url",
            "GET /gw/catalog/materials/draft-settings?course={c}&exam={e}": "fixtures.draft_settings[c__e]",
            "GET /gw/catalog/materials/drafts?course={c}&exam={e}": "fixtures.drafts[c__e]",
            "POST /gw/catalog/materials/draft {course, exam}": "fixtures.demo_drafts[c__e], after about ms milliseconds",
            "GET /gw/catalog/avatar/image?id={id}": "avatars[id].image",
            "GET /gw/catalog/avatar/pixel?id={id}&file={json|sheet|preview}": "avatars[id].pixel[file]",
            "GET /gw/catalog/avatar/sprite?id={id}&file={json|sheet|preview}": "avatars[id].sprite[file]",
            "POST /gw/tts {text, voice} from the Setup tab preview": "previews_by_avatar (match text), else previews[avatar_voice[id]]",
            "student exam lines": "audio[voiceKey][lineKey].url with voiceKey = avatar_voice[avatar id]",
        },
        "missing": builder.missing,
        "capture": {"port": PORT, "port_free_after": port_free, "outbound_calls_refused": refused,
                    "sessions_captured": len(builder.fixtures.get("session", {})), "clips": voices["clips"]},
    }
    (stage / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")

    problems, stats = validate(stage)
    total, parts = size_summary(stage)
    if total > SIZE_LIMIT:
        problems.append(f"the folder is {total / 1048576:.1f} MB, over the {SIZE_LIMIT / 1048576:.0f} MB limit")
    if problems:
        print(f"Validation failed; the existing {OUT.name} folder was left alone:")
        for problem in problems:
            print("  " + problem)
        print(f"The rejected build is in {stage}")
        return 1

    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(stage, OUT)
    problems, stats = validate(OUT)
    total, parts = size_summary(OUT)
    shutil.rmtree(work, ignore_errors=True)

    print("")
    print(f"Wrote {OUT}")
    print(f"  JSON files: {stats['json_files']} parse; URLs checked: {stats['urls_checked']}; problems: {len(problems)}")
    for problem in problems:
        print("  PROBLEM " + problem)
    print(f"  voices: {', '.join(manifest['voices'])}; clips: {voices['clips']} ({builder.audio_ext})")
    print(f"  sessions: {manifest['capture']['sessions_captured']}; banks: {len(builder.fixtures['bank'])}; "
          f"exams: {len(builder.fixtures['materials'])}; avatars: {len(builder.avatar_files)}")
    print(f"  outbound calls refused in the throwaway gateway: {refused}; port {PORT} free after: {port_free}")
    if builder.missing:
        print("  not captured:")
        for item in builder.missing:
            print("    " + item)
    if stats["banned_words"]:
        print("  words kept out of UI text, found in captured data: " + "; ".join(stats["banned_words"][:10]))
    if stats["dashes"]:
        print(f"  em or en dashes in captured data: {len(stats['dashes'])} strings, first: " + "; ".join(stats["dashes"][:5]))
    print(f"  size: {total / 1048576:.2f} MB total")
    for group, size in sorted(parts.items(), key=lambda item: -item[1]):
        print(f"    {group:<40} {size / 1024:9.1f} KB")
    return 0 if not problems and port_free else 1


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--serve-gateway", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--session-dir", help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, default=PORT, help="throwaway gateway port (default %(default)s)")
    parser.add_argument("--root", type=Path, help="the SprintForge tree to capture (default: this file's tree)")
    parser.add_argument("--out", type=Path, help="the demo folder to write (default: <root>/upstream/web/public/demo)")
    parser.add_argument("--persona", action="append", default=[], metavar="ID",
                        help="keep only these avatars, first present one is the setup's (repeat it)")
    parser.add_argument("--no-sessions", action="store_true", help="capture no session records")
    parser.add_argument("--text-only", action="store_true", help="build a silent demo without capturing sessions")
    parser.add_argument("--synthetic-sessions", type=int, default=0, metavar="N", help="add N invented sample sessions")
    args = parser.parse_args()
    configure(args.root or HOME_ROOT, args.out, args.port)
    if args.serve_gateway:
        return serve_gateway(args.session_dir, args.port, text_only=args.text_only)
    return build(args.persona, not args.no_sessions, args.synthetic_sessions, text_only=args.text_only)


if __name__ == "__main__":
    raise SystemExit(main())
