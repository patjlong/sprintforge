"""The setup's automatic headless exam on the box (deploy/ubuntu/CONTRACT.md 10g, "Selftest step").

    selftest.py [--base http://127.0.0.1:<kiosk port>] [--json PATH] [--frames DIR] [--min-fps 20] [--timeout 900] [--progress]

`sfctl selftest` runs it with the backend venv python (it needs aiortc, av, numpy and PIL; everything else is
stdlib) after the health check. It is a headless exam client against the edge's kiosk listener: student routes
only (contract 9), `X-SprintForge: 1` on every POST, the session labelled "Setup self-test" with consent true, and
two fixed sample answers that are written here and belong to no student. Audio is received and measured, never
played. The peer connection is closed and the exam session ended on every path: pass, failure, timeout, Ctrl-C
and SIGTERM. It grew out of deploy/ubuntu/wsltest/edge_rehearsal.py, which passed against a real install.

ICE: stock aioice never offers 127.0.0.1 as a host candidate. This process (and only this process) adds it to
the normal LAN candidates, so the test also connects on a box with no network, where the server offers loopback
only (SF_ICE_LOOPBACK=1, or SF_LAN_IP=127.0.0.1). The server's own patch (upstream/src/server/aioice_patch.py)
is not touched. No STUN server is used, so nothing leaves the box.

Checks, in order (the contract's pass bar, one named check per item):
  live_status      live status ready within 120 s (gateway, backend and ollama all true)
  setup_avatar     the setup answers with an avatar
  offer_video      offer 200 and the first video frame within 30 s
  exam_start       exam start 200
  first_question   the first question is spoken (is_speaking true, then false, within 90 s) with loud audio frames
  typed_answers    two typed answers each get 200, and the avatar speaks again within 180 s each time
  exam_end         end 200
  video_rate       an average video rate of at least --min-fps (720x960 expected on prof_duke), measured over the
                   whole window from the first frame to the end of the last spoken turn, and no stall: the newest
                   frame never older than STALL_S (3 s) while the avatar was speaking
A failure in the first four stops the run (nothing after them would mean anything); the others are recorded
and the run goes on, so the report shows as much as possible. Checks that never ran are written with ok null
and detail "not run". A spoken turn counts as spoken when is_speaking turned true, then read false twice once
the POST had answered, with at least LOUD_MIN_PER_TURN loud audio frames in between (all three turns). Only an
answer that is HTTP 200 with a real JSON boolean in "data" is a reading: an error, a timeout or a body without
a true or false is retried within the turn's limit and never counts as false. When the limit passes without two
false readings the turn fails with "could not confirm that speech ended".
The reply limit was 90 s until 2026-10-15 (contract 10g): a live, uncached reply once took 91 s to synthesize
under CPU load. A spoken turn that took more than WARN_S (30 s) to start speaking or to finish speaking is a
warning, never a failure: it goes into the JSON's "warnings" list and gets a progress line with state "warn".

Exit codes: 0 every check passed, 1 a check failed (also when the whole run ran past --timeout), 2 the test
could not run (aiortc missing, the edge never answered, interrupted, or an internal error).

JSON (--json PATH, written on every path, also on exit 2):
  {"schema": 1, "pass": bool, "checks": [{"name", "ok", "detail", "seconds"}, ...],
   "metrics": {"first_frame_s", "fps", "frames", "size", "audio_frames", "loud_frames", "turn_latency_s"},
   "frames": ["frame-1-idle.jpg", ...], "warnings": [text, ...], "error": null or why it could not run,
   "seconds": total, "utc": start}
  warnings        one plain sentence per slow spoken turn, for example "answer 1 reply took 91 s to finish;
                  live voice is slow on this box" (empty when nothing was slow); they never fail the test
  first_frame_s   seconds from the offer to the first video frame
  fps             video frames per second from the first frame to the end of the last spoken turn (so video
                  that runs and then freezes lowers it; frames after that moment are not counted)
  size            [width, height] of the last video frame
  turn_latency_s  per spoken turn, seconds from its POST to the start of speech (the first loud audio frame
                  after the POST; the first is_speaking true when no loud frame came). The first entry is
                  exam start to the first question, then one per typed answer; null for a turn with no speech.
Frames (--frames DIR): up to 3 JPEGs taken from the avatar's video track (idle, asking the first question,
replying to the first answer). Only video frames, never page text.

Progress (--progress): one JSON object per line on stdout, at least once per second from the first check until
the process exits. This format is stable; the setup page's live self-test rows read it:
  {"t": 12.5, "check": "first_question", "state": "running", "done": 4, "total": 8,
   "frames": 310, "fps": 25.0, "audio_level": 0.0831}
  t            seconds since the self-test started
  check        the check running now; after the last check, the last one that finished
  state        "running" while it runs, then "ok" or "fail" on the line that records its result (printed at
               once); after the last check that result line repeats each tick until exit. "warn" is printed
               once, at the moment a slow spoken turn adds a warning (the check keeps running and the next
               tick says "running" again); the warning's text is in the JSON, not on the line
  done, total  checks finished so far (ok or fail) out of all checks (8)
  frames, fps  video frames received so far and their average rate from the first frame up to now (metrics.fps
               is the same rate measured up to the end of the last spoken turn)
  audio_level  RMS of the last audio frame received, 0..1 linear (1 = full scale); measured, never played
Checks that never run get no line. When the test cannot start at all (aiortc missing) no line is printed.
Human-readable lines always go to stderr, never stdout. Nothing here prints or saves what the avatar says.
"""
from __future__ import annotations

import argparse
import asyncio
import bisect
import http.client
import json
import os
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

# the kiosk listener: SF_KIOSK_PORT, else 8699 on the box (SF_PROFILE=box) and 8444 elsewhere (station_ports.py)
DEFAULT_BASE = "http://127.0.0.1:%s" % ((os.environ.get("SF_KIOSK_PORT") or "").strip()
                                       or ("8699" if os.environ.get("SF_PROFILE", "").strip().lower() == "box" else "8444"))
STUDENT_LABEL = "Setup self-test"
# Generic sample answers that fit any oral-exam question. They are not tied to any real student.
SAMPLE_ANSWERS = (
    "I would start with what the user needs, build the smallest piece that works, and test it with real people "
    "before adding more.",
    "The biggest risk is guessing wrong about what people want, so I would show a short demo early and change "
    "the plan based on what we learn.",
)
CHECKS = ("live_status", "setup_avatar", "offer_video", "exam_start", "first_question", "typed_answers",
          "exam_end", "video_rate")
STOPPING = ("live_status", "setup_avatar", "offer_video", "exam_start")   # a failure here ends the run

READY_S = 120.0           # live status ready within 120 s
STATUS_POLL_S = 2.0
SETUP_TIMEOUT_S = 30.0
OFFER_S = 30.0            # offer 200 and the first video frame within 30 s
START_TIMEOUT_S = 120.0   # the start POST itself; the first question's 90 s window runs from the same moment
SPEAK_S = 90.0            # the first question: is_speaking true, then false, within 90 s of the start POST
REPLY_S = 180.0           # each typed answer's reply, within 180 s of its POST (90 s until 2026-10-15)
WARN_S = 30.0             # a turn slower than this to start or to finish speaking is a warning, not a failure
SPEAK_POLL_S = 0.3
END_TIMEOUT_S = 30.0
LOUD_RMS = 300 / 32768    # the rehearsal's int16 threshold, normalized: clearly above silence
LOUD_MIN_PER_TURN = 10    # 0.2 s of 20 ms frames: a spoken turn has far more
STALL_S = 3.0             # the newest video frame older than this while the avatar speaks: the video froze
PROGRESS_TICK_S = 0.5
FRAME_DELAY_S = 1.5       # a frame is taken this long into the idle loop or into a spoken turn
EXPECTED_SIZE = {"prof_duke": (720, 960)}
USER_AGENT = "SprintForge-selftest/1"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never a proxy, even with http_proxy set


class CouldNotRun(Exception):
    """The test could not run (exit 2), as opposed to a check that failed (exit 1)."""


# ------------------------------------------------------------------------------------------------ the edge, over HTTP
def _parse(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, ValueError):
        return {}


def http_json(base: str, method: str, path: str, body: Any = None, timeout: float = 30.0) -> tuple[int, Any]:
    """(HTTP status, parsed JSON body or {}) for one request to the edge; status 0 when nothing answered."""
    data = json.dumps(body).encode("utf-8") if body is not None else (b"" if method == "POST" else None)
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if path.startswith("/__sf/selftest/"):
        from urllib.parse import urlsplit
        target = urlsplit(base)
        if target.scheme != "http" or target.hostname != "127.0.0.1":
            return 403, {"error": "Setup self-test requires the local kiosk listener."}
        try:
            headers["X-SF-Internal"] = Path(os.environ["SF_INTERNAL_SECRET_FILE"]).read_text(encoding="ascii").strip()
        except (KeyError, OSError):
            return 403, {"error": "Start SprintForge before running the setup self-test."}
    if method == "POST":
        headers["X-SprintForge"] = "1"
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with OPENER.open(request, timeout=timeout) as response:
            return response.status, _parse(response.read())
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        except (OSError, http.client.HTTPException):
            raw = b""
        return exc.code, _parse(raw)
    except (OSError, http.client.HTTPException, ValueError) as exc:   # refused, timed out, reset, bad URL
        return 0, {"_error": type(exc).__name__}


def speaking_reading(status: int, body: Any) -> bool | None:
    """What one /is_speaking answer says: True or False when it is HTTP 200 and "data" is a real JSON boolean,
    otherwise None (an error, a timeout, a body that is not an object, or "data" missing, null, a string or a
    number). Only a reading counts; None is retried and never counts as "not speaking"."""
    if status == 200 and isinstance(body, dict) and isinstance(body.get("data"), bool):
        return body["data"]
    return None


def unusable_answer(status: int) -> str:
    """Words for an /is_speaking answer that was no reading, for a check's detail."""
    return "nothing" if not status else (str(status) if status != 200 else "200 without a plain true or false")


async def in_thread(fn: Callable[..., Any], *args: Any) -> Any:
    """Run a blocking call in a daemon thread so the event loop keeps receiving media meanwhile. A daemon thread,
    unlike the default executor, never holds up the exit after a timeout or Ctrl-C."""
    loop = asyncio.get_running_loop()
    future = loop.create_future()

    def settle(result: Any, error: BaseException | None) -> None:
        if future.done():
            return
        if error is not None:
            future.set_exception(error)
        else:
            future.set_result(result)

    def work() -> None:
        try:
            result, error = fn(*args), None
        except BaseException as exc:  # handed to the awaiting coroutine
            result, error = None, exc
        try:
            loop.call_soon_threadsafe(settle, result, error)
        except RuntimeError:  # the loop is already closed: nobody is waiting any more
            pass

    threading.Thread(target=work, name="selftest-http", daemon=True).start()
    return await future


# ---------------------------------------------------------------------------------------- what arrives on the tracks
class Media:
    """Counts what arrives on the video and audio tracks. Audio is measured here, never played."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, frames_dir: Path | None = None) -> None:
        self.clock = clock
        self.frames_dir = frames_dir
        self.frames = 0
        self.size: tuple[int, int] | None = None
        self.first_at: float | None = None
        self.last_at: float | None = None
        self.audio_frames = 0
        self.loud_frames = 0
        self.level = 0.0
        self.loud_times: list[float] = []
        self.wanted: list[tuple[str, float]] = []
        self.saved: list[str] = []
        # the video is judged up to the end of the last spoken turn (mark_observed), not up to the last frame
        self.observed_at: float | None = None
        self.observed_frames = 0
        self.speaking_stale = 0.0     # the oldest the newest frame was while the avatar was speaking

    def on_video(self, width: int, height: int, image: Callable[[], Any] | None = None) -> None:
        now = self.clock()
        self.frames += 1
        if self.first_at is None:
            self.first_at = now
        self.last_at = now
        self.size = (int(width), int(height))
        if self.wanted and image is not None and self.frames_dir is not None and self.wanted[0][1] <= now:
            name, _ = self.wanted.pop(0)
            try:
                image().convert("RGB").save(str(self.frames_dir / name), "JPEG", quality=85)
                self.saved.append(name)
            except Exception as exc:  # a frame that cannot be saved never fails the test
                print(f"selftest: frame {name} not saved ({type(exc).__name__})", file=sys.stderr, flush=True)

    def on_audio(self, rms: float) -> None:
        """One audio frame; rms is its level normalized to 0..1."""
        self.audio_frames += 1
        self.level = max(0.0, min(1.0, float(rms)))
        if self.level >= LOUD_RMS:
            self.loud_frames += 1
            self.loud_times.append(self.clock())

    def want_frame(self, name: str, not_before: float) -> None:
        """Save the first video frame that arrives at or after not_before as name (with --frames only)."""
        if self.frames_dir is not None and len(self.saved) + len(self.wanted) < 3:
            self.wanted.append((name, not_before))
            self.wanted.sort(key=lambda item: item[1])

    def first_loud_after(self, moment: float) -> float | None:
        index = bisect.bisect_left(self.loud_times, moment)
        return self.loud_times[index] if index < len(self.loud_times) else None

    def loud_between(self, start: float, end: float) -> int:
        return bisect.bisect_right(self.loud_times, end) - bisect.bisect_left(self.loud_times, start)

    def sample_stale(self) -> float:
        """Seconds since the newest video frame arrived (0 before the first). The worst value sampled while the
        avatar speaks is kept in speaking_stale: a stream that froze shows up here even though its early frames
        were fast."""
        if self.last_at is None:
            return 0.0
        age = max(0.0, self.clock() - self.last_at)
        self.speaking_stale = max(self.speaking_stale, age)
        return age

    def mark_observed(self) -> None:
        """Judge the video up to now, the end of a spoken turn. The latest mark wins, so once the last spoken turn
        is over it is the end of that turn; frames that arrive after it do not count."""
        self.sample_stale()
        self.observed_at, self.observed_frames = self.clock(), self.frames

    def span(self) -> float:
        """The window the rate is measured over: from the first frame to the end of the last spoken turn (to now
        while no turn has ended). Time with no frames at the end of it counts, so a freeze lowers the rate."""
        if self.first_at is None:
            return 0.0
        end = self.observed_at if self.observed_at is not None else self.clock()
        return max(0.0, end - self.first_at)

    def fps(self) -> float:
        """Video frames per second over span()."""
        frames = self.observed_frames if self.observed_at is not None else self.frames
        span = self.span()
        return (frames - 1) / span if frames > 1 and span > 0 else 0.0

    def live_fps(self) -> float:
        """The rate from the first frame up to now, for the progress lines (a freeze lowers it as it happens)."""
        if self.first_at is None or self.frames < 2:
            return 0.0
        span = self.clock() - self.first_at
        return (self.frames - 1) / span if span > 0 else 0.0


# ------------------------------------------------------------------------------------------- aiortc, client side only
def allow_loopback_candidates() -> bool:
    """Add 127.0.0.1 to the host addresses aioice gathers in this process, next to the normal LAN ones.

    Stock aioice (0.10.x) leaves 127.0.0.1 out of get_host_addresses, a module function that
    Connection.gather_candidates looks up at call time. Without this, a box whose server offers only loopback
    (no network) can never connect. Returns False when aioice has no such function."""
    from aioice import ice
    original = getattr(ice, "get_host_addresses", None)
    if original is None:
        return False
    if getattr(original, "sf_selftest_loopback", False):
        return True

    def get_host_addresses(use_ipv4: bool, use_ipv6: bool) -> list[str]:
        addresses = list(original(use_ipv4, use_ipv6))
        if use_ipv4 and "127.0.0.1" not in addresses:
            addresses.append("127.0.0.1")
        return addresses

    get_host_addresses.sf_selftest_loopback = True  # type: ignore[attr-defined]
    ice.get_host_addresses = get_host_addresses
    return True


def load_media_stack() -> None:
    """Import what the media side needs (raises ImportError when the venv lacks it) and allow loopback ICE."""
    import aiortc  # noqa: F401
    import av  # noqa: F401
    import numpy  # noqa: F401
    from PIL import Image  # noqa: F401
    if not allow_loopback_candidates():
        print("selftest: aioice has no get_host_addresses; loopback candidates are not added", file=sys.stderr,
              flush=True)


def audio_rms(frame: Any) -> float:
    """Normalized RMS (0..1) of one decoded audio frame (s16 from aiortc's Opus decoder, or float)."""
    import numpy as np
    samples = frame.to_ndarray()
    if not samples.size:
        return 0.0
    if samples.dtype.kind == "f":
        return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
    return float(np.sqrt(np.mean(np.square(samples.astype(np.float64))))) / 32768.0


class AiortcPeer:
    """A receive-only peer connection (video and audio) that feeds a Media. No STUN server, so nothing leaves the
    box; host candidates are the LAN ones plus 127.0.0.1 (allow_loopback_candidates)."""

    def __init__(self, media: Media) -> None:
        from aiortc import RTCConfiguration, RTCPeerConnection
        self.media = media
        self.pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.pc.addTransceiver("video", direction="recvonly")
        self.pc.addTransceiver("audio", direction="recvonly")
        self.tasks: list[asyncio.Task] = []

        @self.pc.on("track")
        def on_track(track: Any) -> None:
            reader = self._video(track) if track.kind == "video" else self._audio(track)
            self.tasks.append(asyncio.ensure_future(reader))

    async def _video(self, track: Any) -> None:
        while True:
            try:
                frame = await track.recv()
            except Exception:  # MediaStreamError once the connection closes
                return
            self.media.on_video(frame.width, frame.height, frame.to_image)

    async def _audio(self, track: Any) -> None:
        while True:
            try:
                frame = await track.recv()
            except Exception:
                return
            self.media.on_audio(audio_rms(frame))

    async def offer(self) -> dict[str, str]:
        await self.pc.setLocalDescription(await self.pc.createOffer())
        return {"sdp": self.pc.localDescription.sdp, "type": self.pc.localDescription.type}

    async def accept(self, answer: dict[str, Any]) -> None:
        from aiortc import RTCSessionDescription
        await self.pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type=answer["type"]))

    async def close(self) -> None:
        try:
            await self.pc.close()
        finally:
            for task in self.tasks:
                task.cancel()


def make_peer(media: Media) -> Any:
    return AiortcPeer(media)


# -------------------------------------------------------------------------------------------------------- the exam
class SelfTest:
    def __init__(self, base: str = DEFAULT_BASE, min_fps: float = 20.0, timeout: float = 900.0,
                 frames_dir: Path | None = None, progress: bool = False, out: Any = None, err: Any = None) -> None:
        self.base = base.rstrip("/")
        self.min_fps = float(min_fps)
        self.timeout = float(timeout)
        self.frames_dir = frames_dir
        self.progress = progress
        self.out = out if out is not None else sys.stdout
        self.err = err if err is not None else sys.stderr
        self.clock = time.monotonic
        self.t0 = self.clock()
        self.started_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.checks = [{"name": name, "ok": None, "detail": "not run", "seconds": 0.0} for name in CHECKS]
        self.current: int | None = None
        self.current_started = 0.0
        self.last_finished: int | None = None
        self.media = Media(self.clock, frames_dir)
        self.peer: Any = None
        self.avatar: dict[str, Any] = {}
        self.setup_revision: str | None = None
        self.sid: Any = None
        self.session_id: str | None = None
        self.exam_done = False
        self.ended = False
        self.first_frame_s: float | None = None
        self.latencies: list[float | None] = []
        self.turn_task: asyncio.Task | None = None
        self.warnings: list[str] = []
        self.error: str | None = None
        self.seconds = 0.0

    # ---------------------------------------------------------------- output
    def say(self, text: str) -> None:
        try:
            print(f"[{self.clock() - self.t0:7.1f}] {text}", file=self.err, flush=True)
        except (OSError, ValueError):
            pass

    def progress_line(self, state: str | None = None) -> dict[str, Any] | None:
        index = self.current if self.current is not None else self.last_finished
        if index is None:
            return None
        check = self.checks[index]
        if state is None:
            state = "running" if check["ok"] is None else ("ok" if check["ok"] else "fail")
        return {"t": round(self.clock() - self.t0, 1), "check": check["name"], "state": state,
                "done": sum(1 for c in self.checks if c["ok"] is not None), "total": len(self.checks),
                "frames": self.media.frames, "fps": round(self.media.live_fps(), 1), "audio_level": round(self.media.level, 4)}

    def emit(self, state: str | None = None) -> None:
        if not self.progress:
            return
        line = self.progress_line(state)
        if line is None:
            return
        try:
            self.out.write(json.dumps(line) + "\n")
            self.out.flush()
        except (OSError, ValueError):  # the reader went away; the run itself goes on
            self.progress = False

    async def ticker(self) -> None:
        while True:
            await asyncio.sleep(PROGRESS_TICK_S)
            self.emit()

    # ---------------------------------------------------------------- bookkeeping
    def finish(self, index: int, ok: bool, detail: str) -> None:
        check = self.checks[index]
        check["ok"] = bool(ok)
        check["detail"] = detail
        check["seconds"] = round(self.clock() - self.current_started, 2)
        if self.current == index:
            self.current = None
        self.last_finished = index
        self.emit("ok" if ok else "fail")
        self.say(f"{check['name']}: {'ok' if ok else 'FAIL'} ({check['seconds']:.1f} s) {detail}")

    def warn(self, text: str) -> None:
        """A slow turn: recorded in the JSON and shown on a "warn" progress line, never a failure."""
        self.warnings.append(text)
        self.emit("warn")
        self.say(f"warning: {text}")

    def fail_current(self, detail: str) -> None:
        """Fail the running check; between two checks, the next one that has not run."""
        if self.current is None:
            self.current = next((i for i, check in enumerate(self.checks) if check["ok"] is None), None)
            self.current_started = self.clock()
        if self.current is not None:
            self.finish(self.current, False, detail)

    async def step(self, name: str, body: Callable[[], Any]) -> bool:
        index = CHECKS.index(name)
        self.current, self.current_started = index, self.clock()
        self.emit("running")
        try:
            ok, detail = await body()
        except CouldNotRun as exc:
            self.error = str(exc)
            self.finish(index, False, str(exc))
            raise
        self.finish(index, ok, detail)
        return bool(ok) or name not in STOPPING

    # ---------------------------------------------------------------- HTTP helpers (in a thread, so media keeps flowing)
    async def get(self, path: str, timeout: float) -> tuple[int, Any]:
        return await in_thread(http_json, self.base, "GET", path, None, timeout)

    async def post(self, path: str, body: dict[str, Any], timeout: float) -> tuple[int, Any]:
        return await in_thread(http_json, self.base, "POST", path, body, timeout)

    # ---------------------------------------------------------------- the checks
    async def live_status(self) -> tuple[bool, str]:
        started = self.clock()
        deadline = started + READY_S
        answered, last_status, last = False, 0, {}
        while True:
            status, body = await self.get("/__sf/live/status", timeout=min(10.0, max(1.0, deadline - self.clock())))
            last_status = status
            if status:
                answered = True
            if status == 200 and isinstance(body, dict):
                last = body
                if all(body.get(key) is True for key in ("gateway", "backend", "ollama")):
                    return True, f"gateway, backend and ollama ready after {self.clock() - started:.1f} s"
            if self.clock() + STATUS_POLL_S >= deadline:
                break
            await asyncio.sleep(STATUS_POLL_S)
        if not answered:
            raise CouldNotRun(f"the edge at {self.base} never answered in {READY_S:.0f} s")
        if last_status != 200:
            return False, f"not ready after {READY_S:.0f} s: /__sf/live/status answered {last_status or 'nothing'}"
        parts = ", ".join(f"{key} {'up' if last.get(key) is True else 'down'}" for key in ("gateway", "backend", "ollama"))
        return False, f"not ready after {READY_S:.0f} s: {parts}"

    async def setup_avatar(self) -> tuple[bool, str]:
        status, body = await self.get("/__sf/selftest/setup", timeout=SETUP_TIMEOUT_S)
        if status != 200 or not isinstance(body, dict):
            return False, f"GET /__sf/selftest/setup answered {status or 'nothing'}"
        avatar = body.get("avatar")
        if not isinstance(avatar, dict) or not avatar.get("id"):
            return False, "the setup answered without an avatar"
        self.avatar = avatar
        self.setup_revision = body.get("revision")
        state = avatar.get("status", "ready")
        detail = (f"avatar {avatar.get('id')} ({avatar.get('render', 'static')}, backend "
                  f"{avatar.get('backend_avatar_id') or 'default'}), {body.get('questions', '?')} questions")
        return True, detail if state == "ready" else f"{detail}, avatar status {state}"

    async def offer_video(self) -> tuple[bool, str]:
        started = self.clock()
        self.peer = make_peer(self.media)
        description = await self.peer.offer()
        body: dict[str, Any] = {"sdp": description["sdp"], "type": description["type"]}
        if self.avatar.get("backend_avatar_id"):
            body["avatar_id"] = self.avatar["backend_avatar_id"]
        status, answer = await self.post("/offer", body, timeout=max(1.0, OFFER_S - (self.clock() - started)))
        if status != 200 or not isinstance(answer, dict):
            reason = answer.get("error") if isinstance(answer, dict) and isinstance(answer.get("error"), str) else ""
            return False, f"POST /offer answered {status or 'nothing'}" + (f": {reason[:120]}" if reason else "")
        if answer.get("sessionid") is None or not answer.get("sdp"):
            return False, "POST /offer answered 200 without a session or an answer"
        self.sid = answer["sessionid"]
        await self.peer.accept(answer)
        while self.media.first_at is None and self.clock() - started < OFFER_S:
            await asyncio.sleep(0.05)
        if self.media.first_at is None:
            return False, f"POST /offer answered 200, but no video frame arrived within {OFFER_S:.0f} s"
        self.first_frame_s = self.media.first_at - started
        self.media.want_frame("frame-1-idle.jpg", self.media.first_at + FRAME_DELAY_S)
        width, height = self.media.size or (0, 0)
        return True, f"first video frame {self.first_frame_s:.1f} s after the offer, {width}x{height}"

    async def exam_start(self) -> tuple[bool, str]:
        status, notice = await self.get("/gw/interview/consent", timeout=SETUP_TIMEOUT_S)
        if status != 200 or not isinstance(notice, dict) or not notice.get("version"):
            return False, "The current consent notice could not be loaded for the synthetic setup test."
        body = {"backend_session": self.sid, "student_label": STUDENT_LABEL,
                "setup_revision": self.setup_revision,
                "student": {"first_name": "Setup", "last_name": "Selftest", "jac_number": "000000000"},
                "consent": {"document_version": notice["version"], "information_accepted": True,
                            "information_accepted_at": datetime.now(timezone.utc).isoformat(),
                            "start_confirmed": True, "typed_name": "Setup Selftest", "age_attested": True}}
        sent = self.clock()
        post = asyncio.ensure_future(self.post("/__sf/selftest/start", body, timeout=START_TIMEOUT_S))
        self.turn_task = asyncio.ensure_future(self.watch_turn(sent, post, "frame-2-question.jpg", SPEAK_S, "first question"))
        status, state = await post
        session_id = state.get("session_id") if isinstance(state, dict) else None
        if status != 200 or not session_id:
            self.turn_task.cancel()
            reason = state.get("error") if isinstance(state, dict) and isinstance(state.get("error"), str) else ""
            return False, f"POST /__sf/selftest/start answered {status or 'nothing'}" + (f": {reason[:120]}" if reason else "")
        self.session_id = str(session_id)
        self.exam_done = bool(state.get("done"))
        return True, f"exam started ({state.get('question_total', '?')} questions)"

    async def first_question(self) -> tuple[bool, str]:
        turn = await self.turn_task
        self.latencies.append(turn["latency"])
        return turn["ok"], turn["detail"]

    async def typed_answers(self) -> tuple[bool, str]:
        ok, details = True, []
        for number, text in enumerate(SAMPLE_ANSWERS, 1):
            if self.exam_done:
                details.append(f"the exam ended before answer {number}, so it could not be sent")
                return False, "; ".join(details)
            sent = self.clock()
            post = asyncio.ensure_future(self.post("/gw/interview/answer", {"session_id": self.session_id, "text": text},
                                                   timeout=REPLY_S))
            watch = asyncio.ensure_future(self.watch_turn(sent, post, "frame-3-reply.jpg" if number == 1 else None,
                                                          REPLY_S, f"answer {number} reply"))
            status, state = await post
            if status != 200:
                watch.cancel()
                details.append(f"answer {number}: POST /gw/interview/answer answered {status or 'nothing'}")
                return False, "; ".join(details)
            self.exam_done = bool(state.get("done")) if isinstance(state, dict) else False
            turn = await watch
            self.latencies.append(turn["latency"])
            details.append(f"answer {number}: {turn['detail']}")
            ok = ok and turn["ok"]
        return ok, "; ".join(details)

    async def exam_end(self) -> tuple[bool, str]:
        status, state = await self.post("/gw/interview/end", {"session_id": self.session_id}, timeout=END_TIMEOUT_S)
        self.ended = status == 200
        if status != 200:
            return False, f"POST /gw/interview/end answered {status or 'nothing'}"
        return True, f"exam ended (status {state.get('status', '?') if isinstance(state, dict) else '?'})"

    async def video_rate(self) -> tuple[bool, str]:
        """The rate over the whole window to the end of the last spoken turn, so video that ran and then froze
        cannot pass on its early frames, and no stall: the newest frame never older than STALL_S while speaking."""
        if self.media.observed_at is None:   # no spoken turn was followed: judge up to now
            self.media.mark_observed()
        fps, size = self.media.fps(), self.media.size
        backend_avatar = self.avatar.get("backend_avatar_id") or ""
        expected = EXPECTED_SIZE.get(backend_avatar)
        shown = f"{size[0]}x{size[1]}" if size else "no size"
        detail = (f"{fps:.1f} fps average over {self.media.span():.1f} s ({self.media.observed_frames} frames), "
                  f"{shown}")
        problems = []
        if fps < self.min_fps:
            problems.append(f"below {self.min_fps:g} fps")
        if self.media.speaking_stale > STALL_S:
            problems.append(f"the video froze: the newest frame was {self.media.speaking_stale:.1f} s old while the "
                            f"avatar was speaking (limit {STALL_S:g} s)")
        if expected and size != expected:
            problems.append(f"{expected[0]}x{expected[1]} expected on {backend_avatar}")
        return not problems, detail + (f": {'; '.join(problems)}" if problems else "")

    # ---------------------------------------------------------------- one spoken turn
    async def watch_turn(self, sent: float, post: asyncio.Future, frame: str | None, limit_s: float,
                         label: str) -> dict[str, Any]:
        """Follow one spoken turn from its POST: is_speaking turns true, then reads false twice once the POST has
        answered (by then every line of the turn is queued), all within limit_s, with loud audio in between.
        Only an answer with a real boolean in "data" is a reading (speaking_reading): an error, a timeout or a
        malformed body is retried within limit_s and never counts as false, so the turn cannot pass without
        proving the speech ended. A turn that ends but took more than WARN_S to start or to finish speaking adds
        a warning. At the end of the turn the video is marked as observed up to that moment (Media.mark_observed)."""
        deadline = sent + limit_s
        seen_true: float | None = None
        ended: float | None = None
        falses, frame_asked = 0, frame is None
        unusable, last_reading, last_unusable = 0, None, ""
        while self.clock() < deadline:
            status, body = await self.post("/is_speaking", {"sessionid": self.sid},
                                           timeout=min(10.0, max(1.0, deadline - self.clock())))
            last_reading = speaking_reading(status, body)
            if last_reading is None:
                unusable += 1                 # retried; neither a true nor a false
                last_unusable = unusable_answer(status)
            elif last_reading:
                falses = 0
                self.media.sample_stale()     # the avatar is speaking: the video must be flowing
                if seen_true is None:
                    seen_true = self.clock()
            elif seen_true is not None and post.done():
                falses += 1
                if falses >= 2:
                    ended = self.clock()
                    break
            if not frame_asked:
                start = self.media.first_loud_after(sent) or seen_true
                if start is not None:
                    self.media.want_frame(frame, start + FRAME_DELAY_S)
                    frame_asked = True
            await asyncio.sleep(SPEAK_POLL_S)
        self.media.mark_observed()            # the video is judged up to the end of this turn
        loud_start = self.media.first_loud_after(sent)
        start = loud_start if loud_start is not None else seen_true
        latency = round(start - sent, 2) if start is not None else None
        loud = self.media.loud_between(sent, ended if ended is not None else self.clock())
        limit = f"{limit_s:.0f} s"
        if not post.done():
            return {"ok": False, "latency": latency, "detail": f"the POST did not answer within {limit}"}
        if seen_true is None:
            note = f" (is_speaking answered {last_unusable})" if last_reading is None and unusable else ""
            return {"ok": False, "latency": latency, "detail": f"is_speaking never turned true within {limit}{note}"}
        if ended is None:
            if last_reading is True:
                detail = f"still speaking {limit} after the POST ({loud} loud audio frames)"
            elif last_reading is None:
                detail = (f"could not confirm that speech ended within {limit}: is_speaking answered {last_unusable} "
                          f"({unusable} answer(s) without a true or false)")
            else:
                detail = (f"could not confirm that speech ended within {limit}: is_speaking read false {falses} "
                          f"time(s) after the POST answered, two needed")
            return {"ok": False, "latency": latency, "detail": detail}
        spoke = ended - (start if start is not None else seen_true)
        detail = f"spoke {spoke:.1f} s, speech began {latency:.1f} s after the POST, {loud} loud audio frames"
        if spoke > WARN_S or (latency is not None and latency > WARN_S):
            began = f" (speech began {latency:.0f} s after the POST)" if latency is not None and latency > WARN_S else ""
            self.warn(f"{label} took {ended - sent:.0f} s to finish{began}; live voice is slow on this box")
        if loud < LOUD_MIN_PER_TURN:
            return {"ok": False, "latency": latency, "detail": f"{detail}: at least {LOUD_MIN_PER_TURN} needed"}
        return {"ok": True, "latency": latency, "detail": detail}

    async def exam(self) -> None:
        for name in CHECKS:
            if not await self.step(name, getattr(self, name)):
                return

    # ---------------------------------------------------------------- the run
    async def run(self) -> int:
        """Run every check and clean up on every path. Returns the exit code (0, 1 or 2)."""
        self.t0 = self.clock()
        interrupted = False
        try:
            load_media_stack()
        except ImportError as exc:
            self.error = f"aiortc, av, numpy or PIL is missing (run it with the backend venv python): {exc}"
            self.say(f"cannot run: {self.error}")
            return self.result_code()
        if self.frames_dir is not None:
            try:
                self.frames_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                self.error = f"cannot create the frames folder: {type(exc).__name__}"
                return self.result_code()
        loop = asyncio.get_running_loop()
        task = asyncio.current_task()
        signals = []
        for sig in (getattr(signal, "SIGTERM", None),):
            if sig is None or task is None:
                continue
            try:
                loop.add_signal_handler(sig, task.cancel)
                signals.append(sig)
            except (NotImplementedError, RuntimeError, ValueError):  # Windows, or not the main thread
                pass
        ticker = asyncio.ensure_future(self.ticker())
        self.say(f"self-test against {self.base} (min {self.min_fps:g} fps, timeout {self.timeout:.0f} s)")
        try:
            await asyncio.wait_for(self.exam(), timeout=self.timeout)
        except asyncio.TimeoutError:
            self.fail_current(f"the self-test ran out of time ({self.timeout:.0f} s)")
        except CouldNotRun:
            pass
        except asyncio.CancelledError:
            interrupted = True
            if task is not None and hasattr(task, "uncancel"):
                task.uncancel()
            self.error = "interrupted (Ctrl-C or a stop signal)"
            self.fail_current(self.error)
        except Exception as exc:  # a bug here must still end the session and write the report
            self.error = f"internal error: {type(exc).__name__}: {str(exc)[:200]}"
            self.fail_current(self.error)
        finally:
            await self.cleanup()
            ticker.cancel()
            for sig in signals:
                loop.remove_signal_handler(sig)
        if interrupted:
            self.say("interrupted; the session was ended and the connection closed")
        return self.result_code()

    async def cleanup(self) -> None:
        """End the exam session and close the peer connection, whatever happened before."""
        for pending in (self.turn_task,):
            if pending is not None and not pending.done():
                pending.cancel()
        if self.session_id and not self.ended:
            try:
                status, _ = await asyncio.wait_for(
                    self.post("/gw/interview/end", {"session_id": self.session_id}, timeout=10.0), 15.0)
                self.ended = status == 200
                self.say(f"cleanup: exam session ended ({status or 'no answer'})")
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception) as exc:
                self.say(f"cleanup: ending the exam session failed ({type(exc).__name__})")
        if self.peer is not None:
            try:
                await asyncio.wait_for(self.peer.close(), 10.0)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception) as exc:
                self.say(f"cleanup: closing the connection failed ({type(exc).__name__})")
            self.peer = None

    def result_code(self) -> int:
        self.seconds = round(self.clock() - self.t0, 1)
        if self.error:
            return 2
        return 0 if all(check["ok"] is True for check in self.checks) else 1

    def report(self) -> dict[str, Any]:
        size = list(self.media.size) if self.media.size else None
        return {
            "schema": 1,
            "pass": all(check["ok"] is True for check in self.checks) and not self.error,
            "checks": [dict(check) for check in self.checks],
            "metrics": {
                "first_frame_s": round(self.first_frame_s, 2) if self.first_frame_s is not None else None,
                "fps": round(self.media.fps(), 2), "frames": self.media.frames, "size": size,
                "audio_frames": self.media.audio_frames, "loud_frames": self.media.loud_frames,
                "turn_latency_s": list(self.latencies)},
            "frames": list(self.media.saved), "warnings": list(self.warnings),
            "error": self.error, "seconds": self.seconds, "utc": self.started_utc}


# --------------------------------------------------------------------------------------------------------- the CLI
def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    os.replace(temp, path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SprintForge setup self-test: a headless exam through the kiosk listener.")
    parser.add_argument("--base", default=DEFAULT_BASE, help=f"edge base URL (default {DEFAULT_BASE})")
    parser.add_argument("--json", type=Path, help="write the result JSON here")
    parser.add_argument("--frames", type=Path, help="save up to 3 JPEG frames of the avatar into this folder")
    parser.add_argument("--min-fps", type=float, default=20.0, help="lowest passing average video rate (default 20)")
    parser.add_argument("--timeout", type=float, default=900.0, help="limit for the whole run in seconds (default 900; above the sum of the check limits)")
    parser.add_argument("--progress", action="store_true", help="print one JSON progress line per second on stdout")
    args = parser.parse_args(argv)
    test = SelfTest(args.base, args.min_fps, args.timeout, args.frames, args.progress)
    try:
        code = asyncio.run(test.run())
    except KeyboardInterrupt:  # a second Ctrl-C while cleaning up
        test.error = test.error or "interrupted (Ctrl-C)"
        code = test.result_code()
    for check in test.checks:
        if check["ok"] is None:
            check["detail"] = "not run"
    result = test.report()
    if args.json:
        try:
            write_json(args.json, result)
        except OSError as exc:
            print(f"selftest: could not write {args.json} ({type(exc).__name__})", file=sys.stderr)
            code = code or 2
    elif not args.progress:
        print(json.dumps(result, indent=1))
    passed = sum(1 for check in test.checks if check["ok"] is True)
    failed = next((check for check in test.checks if check["ok"] is False), None)
    m = result["metrics"]
    summary = f"{passed} of {len(test.checks)} checks passed; {m['fps']:.1f} fps, {m['frames']} frames, " \
              f"{m['loud_frames']} loud audio frames" + \
              (f"; {len(test.warnings)} warning(s)" if test.warnings else "")
    if code == 0:
        print(f"Self-test passed: {summary}", file=sys.stderr)
    elif code == 2:
        print(f"Self-test could not run: {test.error}. {summary}", file=sys.stderr)
    else:
        print(f"Self-test FAILED at {failed['name'] if failed else '?'}: "
              f"{failed['detail'] if failed else ''}. {summary}", file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
