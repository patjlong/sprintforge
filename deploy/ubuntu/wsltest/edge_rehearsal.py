"""Headless exam against an installed SprintForge, through the edge's kiosk listener (127.0.0.1:8444).

Same client as the EAB rehearsal, pointed at the box edge: student routes only, X-SprintForge on every
POST, no /__sf/live/start (the services are already up). Audio is received and measured, never played.
Run with the installed backend venv python (it has aiortc). usage: edge_rehearsal.py OUTDIR [BASE_URL]
"""
import asyncio
import json
import math
import os
import sys
import time
from pathlib import Path
import urllib.error
import urllib.request

from aiortc import RTCPeerConnection, RTCConfiguration
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "controller"))
from selftest import allow_loopback_candidates
allow_loopback_candidates()

PAGE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8444"
OUT = sys.argv[1]
LOG = []


def log(msg):
    line = "[%7.1f] %s" % (time.time() - T0, msg)
    LOG.append(line)
    print(line, flush=True)


def req(method, path, body=None, headers=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"} if body is not None else {}
    if method == "POST":
        h["X-SprintForge"] = "1"
    h.update(headers or {})
    r = urllib.request.Request(PAGE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read().decode() or "{}"
            return resp.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode() or "{}"
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"raw": raw[:300]}


class Media:
    def __init__(self):
        self.vframes = 0
        self.vsize = None
        self.afr = 0
        self.loud = 0
        self.first_video = None
        self.saved = []
        self.save_at = set()

    async def video(self, track):
        while True:
            try:
                f = await track.recv()
            except Exception:
                return
            self.vframes += 1
            if self.first_video is None:
                self.first_video = time.time() - T0
            self.vsize = (f.width, f.height)
            if self.save_at and min(self.save_at) <= time.time() - T0:
                t = min(self.save_at)
                self.save_at.discard(t)
                p = os.path.join(OUT, "frame-%03ds.jpg" % int(t))
                f.to_image().save(p, quality=85)
                self.saved.append(p)

    async def audio(self, track):
        while True:
            try:
                f = await track.recv()
            except Exception:
                return
            self.afr += 1
            arr = f.to_ndarray()
            if arr.size:
                rms = math.sqrt(float((arr.astype("float64") ** 2).mean()))
                if rms > 300:  # int16 scale: clearly above silence
                    self.loud += 1


async def wait_speaking_done(sid, limit=90.0):
    """Wait for the avatar to start then stop speaking; returns seconds spoken."""
    start = time.time()
    began = None
    while time.time() - start < limit:
        st, body = req("POST", "/is_speaking", {"sessionid": sid}, timeout=10)
        speaking = bool(body.get("data")) if isinstance(body, dict) else False
        if speaking and began is None:
            began = time.time()
        if began is not None and not speaking:
            return time.time() - began
        await asyncio.sleep(0.4)
    return None if began is None else time.time() - began


async def main():
    ready = False
    for _ in range(100):
        st, s = req("GET", "/__sf/live/status", timeout=10)
        if s.get("gateway") and s.get("backend") and s.get("ollama"):
            ready = True
            break
        await asyncio.sleep(3)
    log("services ready: %s (gateway %s, backend %s, ollama %s)" % (ready, s.get("gateway"), s.get("backend"), s.get("ollama")))
    if not ready:
        return 2

    st, setup = req("GET", "/gw/interview/setup")
    av = (setup.get("avatar") or {})
    log("setup: avatar %s (%s, backend %s), questions %s, order %s" % (
        av.get("id"), av.get("render"), av.get("backend_avatar_id"),
        (setup.get("settings") or setup).get("questions"), (setup.get("settings") or setup).get("question_order")))

    media = Media()
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    pc.addTransceiver("video", direction="recvonly")
    pc.addTransceiver("audio", direction="recvonly")

    @pc.on("track")
    def on_track(track):
        asyncio.ensure_future(media.video(track) if track.kind == "video" else media.audio(track))

    await pc.setLocalDescription(await pc.createOffer())
    body = {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type}
    if av.get("backend_avatar_id"):
        body["avatar_id"] = av["backend_avatar_id"]
    st, ans = req("POST", "/offer", body, timeout=120)
    log("offer: %s sessionid %s" % (st, ans.get("sessionid")))
    if st != 200:
        return 3
    from aiortc import RTCSessionDescription
    await pc.setRemoteDescription(RTCSessionDescription(sdp=ans["sdp"], type=ans["type"]))
    sid = ans["sessionid"]
    await asyncio.sleep(3)
    log("idle video: %d frames, size %s, first frame at %.1fs" % (media.vframes, media.vsize, media.first_video or -1))
    media.save_at.add(int(time.time() - T0) + 1)

    from datetime import datetime, timezone
    st, notice = req("GET", "/gw/interview/consent")
    if st != 200:
        await pc.close()
        return 4
    st, state = req("POST", "/gw/interview/start", {"backend_session": sid, "setup_revision": setup.get("revision"),
        "student": {"first_name": "Synthetic", "last_name": "Rehearsal", "jac_number": "000000001"}, "consent": {
            "document_version": notice["version"], "information_accepted": True, "start_confirmed": True,
            "information_accepted_at": datetime.now(timezone.utc).isoformat(), "typed_name": "Synthetic Rehearsal", "age_attested": True}})
    log("exam start: %s; first line: %r" % (st, (state.get("say") or state.get("question") or "")[:90] if isinstance(state, dict) else state))
    session_id = state.get("session_id") or (state.get("session") or {}).get("id")
    v0, a0 = media.vframes, media.loud
    t_start = time.time()
    spoke = await wait_speaking_done(sid)
    media.save_at.add(int(time.time() - T0) - 2)
    log("question 1 spoken for %s s; first speech %.1fs after start; video +%d frames, loud audio +%d" % (
        None if spoke is None else round(spoke, 1), time.time() - t_start - (spoke or 0), media.vframes - v0, media.loud - a0))

    answers = ["A use case describes how an actor reaches a goal with the system, step by step, including what can go wrong.",
               "A sequence diagram shows the messages between objects over time for one scenario."]
    for i, text in enumerate(answers, 1):
        st, state = req("POST", "/gw/interview/answer", {"session_id": session_id, "text": text}, timeout=180)
        nxt = (state.get("say") or state.get("question") or state.get("status") or "") if isinstance(state, dict) else ""
        log("answer %d: %s -> %r (done=%s)" % (i, st, str(nxt)[:90], state.get("done") if isinstance(state, dict) else None))
        v0, a0 = media.vframes, media.loud
        spoke = await wait_speaking_done(sid)
        media.save_at.add(int(time.time() - T0) - 1)
        log("  avatar spoke %s s; video +%d frames, loud audio +%d" % (
            None if spoke is None else round(spoke, 1), media.vframes - v0, media.loud - a0))
        if isinstance(state, dict) and state.get("done"):
            break
    await asyncio.sleep(1.5)
    st, end = req("POST", "/gw/interview/end", {"session_id": session_id})
    log("end: %s" % st)
    dur = time.time() - T0
    log("TOTAL video frames %d (avg %.1f fps over the run), size %s; audio frames %d, loud %d; saved %s" % (
        media.vframes, media.vframes / max(1.0, dur - (media.first_video or 0)), media.vsize, media.afr, media.loud,
        [os.path.basename(p) for p in media.saved]))
    await pc.close()
    return 0


if __name__ == "__main__":
    T0 = time.time()
    rc = asyncio.run(main())
    with open(os.path.join(OUT, "rehearsal-log.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(LOG) + "\n")
    sys.exit(rc)
