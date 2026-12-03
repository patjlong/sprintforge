"""--ui-preview: the setup page with a sample run, for showing it without installing anything.

It replays a realistic run (check the box, the plan, copying with moving bars, the software setup, a
step for the box owner, the health check, the start) at an adjustable speed (--ui-speed). The item
sizes come from the stick's manifest when one is found (read only); otherwise from sample numbers
close to the real build. Nothing is written anywhere: no report, no state, no lock, no file under
~/sprintforge. The page says "Preview, nothing is being installed" in its header.
"""
import json
import os
import socket
import time

from . import VERSION, budget, events, ports, rootsteps, uiplan, uiserver
from . import manifest as mf
from . import stage as src
from .util import lan_ip

G, M = 10**9, 10**6
# the preview shows the box profile (main's meta says so) with its default ports, never this machine's env
PORTS = ports.for_profile("box", environ={})
# (id, kind, tier, target, bytes on the stick, bytes once installed); close to the 2026-10-14 build plan
SAMPLE = [
    ("tool-python", "tool", "floor", "tools/python", 49 * M, 170 * M),
    ("tool-uv", "tool", "floor", "tools/uv", 17 * M, 45 * M),
    ("wheels-backend", "wheelhouse", "floor", "venvs/backend", 4300 * M, 7400 * M),
    ("wheels-gateway", "wheelhouse", "floor", "venvs/gateway", 350 * M, 900 * M),
    ("wheels-tts", "wheelhouse", "upgrade", "venvs/tts", 4000 * M, 700 * M),
    ("ollama-runtime", "ollama-runtime", "floor", "ollama/0.40.3", 1437 * M, 2250 * M),
    ("ollama-model-llama3.2-latest", "ollama-model", "floor", "ollama/models", 2019 * M, 2019 * M),
    ("ollama-model-qwen3-4b-instruct-2507-q4_K_M", "ollama-model", "upgrade", "ollama/models", 2500 * M, 2500 * M),
    ("model-kokoro-onnx", "model", "floor", "models/kokoro", 88 * M, 88 * M),
    ("model-kokoro-voices", "model", "floor", "models/kokoro", 28 * M, 28 * M),
    ("model-wav2lip", "model", "floor", "models/upstream", 436 * M, 436 * M),
    ("model-faster-whisper-base-en", "model", "floor", "home/.cache/huggingface/hub/whisper-base", 145 * M, 145 * M),
    ("model-faster-whisper-small-en", "model", "floor", "home/.cache/huggingface/hub/whisper-small", 484 * M, 484 * M),
    ("model-silero-vad", "model", "upgrade", "home/.cache/huggingface/hub/silero-vad", 2 * M, 2 * M),
    ("model-parakeet-v2", "model", "upgrade", "models/parakeet-tdt-0.6b-v2", 661 * M, 661 * M),
    ("model-musetalk-v15", "model", "upgrade", "models/upstream/musetalk/musetalkV15", 3400 * M, 3400 * M),
    ("model-qwen3-tts", "model", "upgrade", "home/.cache/huggingface/hub/qwen3-tts", 2498 * M, 2498 * M),
    ("avatar-prof_duke", "avatar", "floor", "data/upstream/avatars/prof_duke", 600 * M, 600 * M),
    ("clips-am_michael", "clips", "floor", "data/clips/am_michael", 300 * M, 300 * M),
    ("app", "app", "floor", "app/2026.10.17-1", 62 * M, 70 * M),
]
SAMPLE_INTERNET = {"model-silero-vad": "network: https://huggingface.co/onnx-community/silero-vad"}
DOCTOR_PASS = [
    "PASS  units installed        6 units in ~/.config/systemd/user",
    "PASS  gpu                    NVIDIA RTX PRO 2000 Blackwell, 16303 MiB, driver 580.95.05",
    "PASS  torch sm_120           torch 2.9.1+cu128 can use sm_120",
    "PASS  ollama                 0.40.3 on 127.0.0.1:11535",
    "PASS  model llama3.2:latest  answered in 0.6 s",
    "PASS  ollama residency       llama3.2:latest fully on the GPU, kept loaded",
    "PASS  backend /health        ready (wav2lip, prof_duke)",
    "PASS  gateway /health        up (kokoro am_michael, faster-whisper base.en)",
    "PASS  tts sidecar            sample rate 24000, ready as the flagged upgrade",
    "PASS  edge                   https %d and kiosk %d answer" % (PORTS["SF_EDGE_PORT"], PORTS["SF_KIOSK_PORT"]),
    "PASS  tls                    leaf valid for 30 days; the CA covers the room network",
    "PASS  footprint              %s in ~/sprintforge (budget 40.0 GB)",
    "PASS  quota                  %s used of 80.0 GB, %s left",
]
DOCTOR_FAIL_GPU = "FAIL  gpu                    nvidia-smi: No devices were found"
# the self-test's checks as controller/selftest.py names them (contract 10g); the sample replays them
SELFTEST_CHECKS = ("live_status", "setup_avatar", "offer_video", "exam_start", "first_question", "answer_1",
                   "answer_2", "end_and_fps")


class Stop(Exception):
    pass


class Preview:
    def __init__(self, opts, ui, manifest, source_note, stick):
        self.opts, self.ui, self.bus = opts, ui, ui.bus
        self.speed = max(0.05, float(getattr(opts, "ui_speed", 1.0) or 1.0))
        self.pause_at = getattr(opts, "ui_preview_pause_at", None)
        self.outcome = getattr(opts, "ui_preview_outcome", "pending") or "pending"
        self.m, self.source_note, self.stick = manifest, source_note, stick

    # ------------------------------------------------------------------------- helpers
    def say(self, line=""):
        print(line, flush=True)
        events.log(line)

    def wait(self, seconds):
        end = time.monotonic() + seconds / self.speed
        while time.monotonic() < end:
            if self.bus.close_requested:
                raise Stop()
            time.sleep(min(0.05, max(0.0, end - time.monotonic())))

    def hold(self, moment):
        if self.pause_at != moment:
            return
        self.say("  (preview paused at %s; press Ctrl-C to stop)" % moment)
        while not self.bus.close_requested:
            time.sleep(0.2)
        raise Stop()

    # ------------------------------------------------------------------------- the run
    def run(self):
        self.say("SprintForge setup %s  (preview: nothing is installed, nothing is written)" % VERSION)
        self.check()
        if not self.plan():
            return 0
        self.install()
        self.owner()
        if not self.health():
            return 0
        self.selftest()
        self.launch()
        self.hold("end")
        return 0

    def check(self):
        self.say("")
        self.say("== PROBE (read-only)")
        events.step("check", "working")
        for key in ("os", "cpu_ram", "disk", "gpu", "network", "ports", "tools", "desktop"):
            self.say("  probing %s ..." % key)
            events.emit("probe", key=key, state="working")
            events.activity("Checking this box: %s" % uiplan.PROBE_SECTIONS[key].lower().replace("gpu", "GPU"))
            self.wait(0.45 if key not in ("gpu", "network") else 0.9)
            events.emit("probe", key=key, state="done")
            if key == "network":
                self.hold("check")
        f = {"os_pretty": "Ubuntu 26.04 LTS", "nvidia_smi_ok": True, "driver_major": 580, "driver_version": "580.95.05",
             "gpu_present": True, "internet_ok": True, "desktop_installed": True}
        probe = {"gpu": {"nvidia_smi": {"name": "NVIDIA RTX PRO 2000 Blackwell"}}}
        self.space = {"limit": budget.QUOTA_BYTES, "used": int(6.4 * G), "has_quota": True}
        events.emit("probe_rows", rows=uiplan.probe_rows(f, probe, self.space, False))
        self.say("  Ubuntu 26.04 LTS (sample values in this preview); setup itself needs nothing beyond python3.")
        events.step("check", "done")

    def items(self):
        if self.m:
            return list(self.m["items"])
        out = []
        for iid, kind, tier, target, size, installed in SAMPLE:
            out.append({"id": iid, "kind": kind, "tier": tier, "target": target, "installed_bytes": installed,
                        "files": [{"path": "payload/%s.bin" % iid, "size": size, "sha256": "0" * 64}],
                        "network_fallback": None})
        return out

    def label(self, it):
        if not self.m:
            return SAMPLE_INTERNET.get(it["id"], "stick")
        if not self.stick:
            return "stick"
        absent = [f for f in it["files"] if not src.on_stick(self.stick, f)]
        if not absent:
            return "stick"
        nf = it.get("network_fallback") or {}
        alt = src.url_for(it, absent[0]) or nf.get("index_url") or \
            ("ollama pull " + nf["ollama_pull"] if nf.get("ollama_pull") else None)
        if not alt:
            return "MISSING"
        return ("network: " if len(absent) == len(it["files"]) else "stick + network: ") + alt

    def plan(self):
        self.say("")
        self.say("== PLAN (only adds, never removes)")
        events.step("plan", "working")
        events.activity("Reading the plan from the stick")
        self.wait(1.0)
        items = self.items()
        skip = bool(getattr(self.opts, "skip_upgrades", False))
        rows, needed, labels = [], [], {}
        for it in items:
            tgt = "app/" + (self.m or {}).get("app_version", "2026.10.17-1") if it["kind"] == "app" else it["target"]
            if it["tier"] == "upgrade" and skip:
                rows.append(("SKIP", it, tgt, "upgrade tier, --skip-upgrades"))
                continue
            labels[it["id"]] = self.label(it)
            rows.append(("ADD", it, tgt, labels[it["id"]]))
            needed.append(it)
        for what, it, tgt, note in rows:
            self.say("    %-6s %-22s %-14s %-7s -> %-24s %10s  %s" % (what, it["id"][:22], it["kind"], it["tier"], tgt[:24],
                                                                  budget.gb(mf.item_bytes(it)), note))
        add = budget.estimate(needed)
        b = budget.check(add, 0, self.space)
        missing = [] if self.outcome == "finished" else list(rootsteps.BASE_PACKAGES)
        a = {"sudo": "none", "driver": ("ok", "NVIDIA driver 580.95.05 works"), "driver_plan": None,
             "packages": list(rootsteps.BASE_PACKAGES), "missing_packages": missing, "linger": False,
             "linger_self": "no", "firewall_on": False}

        class O:
            no_systemd = False
        self.app_version = (self.m or {}).get("app_version") or "2026.10.17-1"
        m = self.m or {"app_version": self.app_version, "built_utc": "2026-10-17T00:00:00Z"}
        plan = uiplan.plan_event(m, rows, needed, labels, b, self.space, 0, add, a, O, os.path.expanduser("~/sprintforge"),
                                 False, "ask")
        plan["sf_home"] = "~/sprintforge"
        events.emit("plan", **plan)
        self.needed, self.add = needed, add
        for line in b["lines"]:
            self.say("  " + line)
        self.say("")
        if self.pause_at == "plan":
            self.bus.ask("plan", question="Install SprintForge as planned?", auto_after=None)
            self.hold("plan")
        auto = 25.0 / self.speed if self.speed > 1 else 25.0
        events.activity("Waiting for Install or Cancel")
        approve = self.ui.ask_yes_no("  Proceed? [y/N] ", auto_after=auto)
        if not approve:
            events.step("plan", "failed", "Cancel was chosen")
            events.final("stopped", "Stopped", "Cancel was chosen at the plan. Nothing was changed (and in a "
                         "preview nothing would be anyway).", exit_code=4,
                         eject="Preview only: nothing was installed.")
            return False
        events.step("plan", "done")
        return True

    def install(self):
        self.say("")
        self.say("== INSTALL (from the stick, written once; no staging copy)")
        events.step("copy", "working")
        total = sum(mf.item_bytes(it) for it in self.needed) or 1
        rate = max(total / 32.0, 1.0)            # bytes per preview second: copying takes about 32 s at speed 1
        copied, held = 0, False
        order = {k: i for i, k in enumerate(("tool", "wheelhouse", "ollama-runtime", "ollama-model", "model", "avatar",
                                             "clips", "app"))}
        for it in sorted(self.needed, key=lambda x: order.get(x["kind"], 9)):
            name, what = uiplan.item_name(it)
            size = mf.item_bytes(it)
            self.say("  %s %s -> %s" % (it["kind"], it["id"], it["target"]))
            events.item_begin(it["id"], name, size, what=what, note="starting")
            internet = self.label(it).startswith("network")
            if internet:
                where = uiplan.host_name(self.label(it).split(": ", 1)[1]) if ": " in self.label(it) else "the internet"
                events.item_note("downloading from %s" % where)
            else:
                events.item_note("checking on the stick" if it["kind"] in ("tool", "wheelhouse", "ollama-runtime", "app")
                                 else "copying and checking")
            done = 0
            steps = max(6, int(size / rate / 0.1))
            chunk = size / float(steps)
            for i in range(steps):
                self.wait(0.1)
                n = int(chunk * (i + 1)) - int(chunk * i)
                done += n
                copied += n
                events.add_bytes(n)
                if not held and copied >= 0.45 * total:
                    held = True
                    self.hold("copy")
            if internet:
                events.item_note("downloaded and checked",
                                 source="Downloaded from %s, checked against the stick's fingerprint" % where)
                self.say("  fetching %s from %s" % (it["id"], where))
            if it["kind"] == "wheelhouse":
                label = uiplan.venv_label(it)
                events.item_note("installing the packages")
                with events.substep(uiplan.venv_sub_id(it), label,
                                    activity_text="Building the %s%s. This is one of the longer parts."
                                                  % (label[0].lower(), label[1:])):
                    self.say("  $ uv venv --python ~/sprintforge/tools/python/bin/python3 ~/sprintforge/%s" % it["target"])
                    self.say("  $ uv pip install --no-index --find-links <stick wheel folder> -r requirements.lock")
                    if it["id"] == "wheels-backend":
                        self.hold("setup")
                    self.wait(3.0 if it["id"] == "wheels-backend" else 1.5)
            elif it["kind"] == "ollama-runtime":
                with events.substep("ollama", uiplan.OLLAMA_LABEL):
                    events.item_note("unpacking")
                    self.wait(1.2)
                    self.say("  $ ~/sprintforge/ollama/0.40.3/bin/ollama -v")
            elif it["kind"] == "app":
                with events.substep("app", uiplan.APP_LABEL):
                    events.item_note("unpacking")
                    self.wait(1.2)
            elif it["kind"] == "tool":
                events.item_note("unpacking")
                self.wait(0.4)
            events.item_end("done", item_id=it["id"])
        events.step("copy", "done")

        class O:
            no_systemd = False
        for sub_id, label, line in (("env", uiplan.ENV_LABEL, " (g) unit environment"),
                                    ("units", uiplan.units_label(O), " (h) user units"),
                                    ("tls", uiplan.TLS_LABEL, " (i) TLS")):
            self.say(line)
            with events.substep(sub_id, label):
                self.wait(0.8)
        events.step("setup", "done")

    def owner(self):
        self.say(" (j) root steps")
        events.step("owner", "working")
        events.activity("Checking the system steps: the graphics driver, system tools and the firewall")
        self.wait(1.0)
        pending = []
        if self.outcome != "finished":
            pending = [rootsteps._pkg_step(list(rootsteps.BASE_PACKAGES),
                                           "apt packages %s (not needed by the floor; build-essential is for a flagged "
                                           "upgrade)" % " ".join(rootsteps.BASE_PACKAGES))]
        notes = ["Linger is off, which is fine: SprintForge runs while the team is logged in on the box (start it "
                 "with ~/sprintforge/bin/sfctl start)."]
        events.emit("owner", **uiplan.owner_event(pending, notes, rootsteps.RESUME))
        if pending:
            events.step("owner", "attention")
            self.say("")
            self.say("PENDING (not a failure): everything this user can do is done.")
            for line in rootsteps.owner_block(pending, notes):
                self.say(line)
        else:
            events.step("owner", "skipped", "nothing needs the box owner")
        self.hold("owner")
        self.foot = int(self.add * 0.97)
        events.emit("space", footprint=self.foot, budget=budget.FOOTPRINT_BUDGET_BYTES,
                    used=self.space["used"] + self.foot, limit=self.space["limit"],
                    left=self.space["limit"] - self.space["used"] - self.foot)

    def health(self):
        self.say("")
        self.say("== VERIFY (sfctl doctor)")
        events.step("health", "working")
        events.activity("Starting SprintForge for the health check")
        for name in ("sf-ollama", "sf-backend", "sf-gateway", "sf-edge"):
            self.say("    started %s" % name)
            self.wait(0.4)
        events.activity("Running the health check (sfctl doctor)")
        lines = list(DOCTOR_PASS)
        used = self.space["used"] + self.foot
        lines[-2] = lines[-2] % budget.gb(self.foot)
        lines[-1] = lines[-1] % (budget.gb(used), budget.gb(self.space["limit"] - used))
        if self.outcome == "stopped":
            lines = lines[:1] + [DOCTOR_FAIL_GPU]
        for i, line in enumerate(lines):
            self.wait(0.6)
            self.say("    " + line)
            row = uiplan.parse_doctor_line(line)
            title, plain = uiplan.check_title(row["name"])
            events.check(row["name"], row["result"], title, plain, row["reason"])
            events.activity("Health check: %s" % title)
            if i == 6:
                self.hold("health")
        if self.outcome == "stopped":
            events.step("health", "failed", "the graphics card did not answer")
            events.skip_waiting(("selftest", "launch"), "stopped at the health check")
            events.final("failed", "Stopped: bring the stick back to Pat's laptop",
                         "The health check failed: the graphics card did not answer (nvidia-smi found no device). "
                         "Everything about this run is saved on the USB stick (preview: not written).",
                         report="reports/%s-<time> on the stick (preview: not written)" % socket.gethostname(),
                         exit_code=1, eject="Preview only: nothing was installed.", focus="health")
            return False
        events.step("health", "done")
        return True

    def selftest(self):
        self.say("")
        self.say("== SELF-TEST (a short exam runs by itself; nothing is played)")
        events.step("selftest", "working")
        events.activity("Self-test: a short exam runs by itself with no one watching")
        frames, total = 0, len(SELFTEST_CHECKS)
        for i, name in enumerate(SELFTEST_CHECKS):
            for tick in range(3):
                self.wait(0.35)
                frames += 9
                events.emit("selftest", line=json.dumps({"t": round(i + tick / 3.0, 1), "check": name, "state": "running",
                                                         "done": i, "total": total, "frames": frames, "fps": 25.0,
                                                         "audio_level": round(0.04 + 0.03 * tick, 4)}))
            events.emit("selftest", line=json.dumps({"t": i + 1.0, "check": name, "state": "ok", "done": i + 1,
                                                     "total": total, "frames": frames, "fps": 25.0, "audio_level": 0.0}))
            self.say("    self-test %s: ok" % name)
            if i == 3:
                self.hold("selftest")
        events.step("selftest", "done")

    def launch(self):
        self.say("")
        self.say("== LAUNCH")
        events.step("launch", "working")
        events.activity("Starting SprintForge")
        self.wait(1.5)
        ip = lan_ip()
        student, kiosk = ports.student_url(ip, PORTS), ports.kiosk_url(PORTS)
        self.say("student URL:   %s" % student)
        self.say("kiosk URL:     %s   (the box's own browser)" % kiosk)
        events.launch(student, kiosk,
                      prof_base="http://127.0.0.1:%d/prof?token=" % PORTS["SF_KIOSK_PORT"],
                      preview_token="PREVIEW-NOT-A-REAL-LINK",
                      foreground=False, note="Preview: nothing is running; the links are examples.")
        events.step("launch", "done")
        self.hold("launch")
        eject = "Preview only: nothing was installed. On a real run this says when it is safe to remove the stick."
        report = "reports/%s-<time> on the stick (preview: not written)" % socket.gethostname()
        if self.outcome == "finished":
            events.final("ok", "Complete", "SprintForge is installed, passed its self-test and is running.",
                         report=report, exit_code=0, eject=eject, focus="launch")
        else:
            events.final("pending", "Waiting on the box owner",
                         "SprintForge is installed and running. One system step is left for %s (step 5); "
                         "SprintForge works without it." % rootsteps.OWNER, report=report, exit_code=5, eject=eject,
                         focus="launch")


def load_manifest(opts, find_stick):
    """The stick's manifest when one is found (read only), else None (sample numbers)."""
    stick = os.path.abspath(opts.stick) if getattr(opts, "stick", None) else None
    if not stick and find_stick:
        try:
            stick = find_stick()
        except Exception:  # noqa: BLE001
            stick = None
    for path in ([os.path.join(stick, "setup", "manifest.json")] if stick else []):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                m = json.load(fh)
            if not mf.validate(m):
                return m, "Item sizes come from this stick's manifest; the box details are examples.", stick
        except (OSError, ValueError):
            continue
    return None, "All numbers are examples close to the real build.", stick


def main(opts, find_stick=None):
    m, note, stick = load_manifest(opts, find_stick)
    ui = None
    try:
        ui = uiserver.UI(preview=True, no_open=bool(getattr(opts, "ui_no_open", False))).start()
    except Exception as exc:  # noqa: BLE001
        print("The setup page could not start (%s)." % exc)
        return 1
    try:
        ui.bus.emit("meta", box=socket.gethostname(), app_version=(m or {}).get("app_version") or "2026.10.17-1 (sample)",
                    sfsetup=VERSION, profile="box", dry_run=False, resume=False, preview=True,
                    preview_note="This replays a sample run so you can see each step. " + note)
        print("SprintForge setup page preview (nothing is installed, nothing is written).")
        ui.announce_and_open()
        try:
            Preview(opts, ui, m, note, stick).run()
        except Stop:
            pass
        except KeyboardInterrupt:
            print("\nPreview stopped.")
            return 0
        ui.linger()
        return 0
    finally:
        ui.stop()
