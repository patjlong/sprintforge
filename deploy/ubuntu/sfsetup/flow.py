"""Command line and the phase flow: PROBE, PLAN, INSTALL, VERIFY, LAUNCH.

There is no STAGE phase any more (contract 10e): INSTALL reads every payload file from the stick,
verifies it and writes it once to its final place.

Exit codes: 0 done, 1 failed (the message says what to fix), 2 usage, 3 reboot needed,
4 stopped at the plan, 5 PENDING (everything this user can do is done; root steps for the box
owner are printed, then `sfsetup resume` carries on), 6 the self-test failed (contract 10g),
7 another setup run holds this box's setup lock ("SprintForge Setup is already running in another window.";
nothing was touched).

After VERIFY, SELF-TEST runs `sprintforge selftest` (a short headless exam, controller/selftest.py) on run and on
resume; --skip-selftest is for debugging only. Every failure ends as "Stopped: bring the stick back to Pat's
laptop", with the diagnostic bundle written and synced before the page shows it; a refusal at PLAN (a port taken,
no space) ends as "Stopped: nothing was changed". A video_rate-only self-test miss at 12 fps or more passes with a
note. Setup never runs sudo unless --use-sudo is given (2026-10-19), and SIGHUP and SIGTERM end a run the way
Ctrl-C does (report, bundle, resume hint).

Field kit (contract 10f): every run first copies what is pending on the box (diagnostic bundles, tester
feedback) to the stick, and ends with a diagnostic bundle (diag.py): setup-failed, setup-pending, or a
light setup-ok. `sfsetup collect` makes one by hand. A bundle never changes an exit code or a message.
"""
import argparse
import errno
import glob
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import traceback

from . import PHASES, VERSION
from . import budget, desktop, diag, events
from . import install as inst
from . import manifest as mf
from . import ports as station_ports
from . import preload, preview, probing, rootsteps, uiplan, uiserver, units
from . import stage as src
from .state import Paths, Report, State
from .util import (ALREADY_RUNNING_LINE, AlreadyRunning, Pending, SetupError, StopBeforeVerify, UserAbort,
                   ask_yes_no, human, label_mounts, out, qrun, sha256_file, utc_now)
from .util import lan_ip as _lan_ip

PERSISTED = ("profile", "no_driver", "no_systemd", "kiosk", "skip_upgrades", "no_network", "no_sudo", "use_sudo",
               "with_optional_root_steps", "airgap")
PKG_DIR = os.path.dirname(os.path.abspath(__file__))
PKG_PARENT = os.path.dirname(PKG_DIR)
_SAFE_HOME = re.compile(r"^/[A-Za-z0-9._/+@-]+$")
STICK_LABEL = "SPRINTFORGE"
EXIT_ALREADY_RUNNING = 7
LAUNCHER_NAME = "Launch this"                # the stick-root double-click (contract 10g)
ICON_NAME = "sprintforge.png"                # the pixel Duke icon, shipped inside the sfsetup package
DOCTOR_WAIT_S = 600                          # sprintforge doctor --wait: a slow first model load must not be a hard failure
SERVICE_READY_TIMEOUT_S = DOCTOR_WAIT_S      # a service row still not ready after this is failed (contract 10g)
SELFTEST_TIMEOUT_S = 960                     # selftest.py's own --timeout is 900 s; this is the outer guard
SELFTEST_TARGET_FPS = 20                     # controller/selftest.py --min-fps default
SELFTEST_SLOW_OK_FPS = 12                    # a video_rate-only failure at or above this passes with a note
SLOW_START_HINT = "A first start can be slow: run resume once more."
STOPPED_TITLE = "Stopped: bring the stick back to Pat's laptop"
NOTHING_CHANGED_TITLE = "Stopped: nothing was changed"       # PORTS TAKEN and BUDGET REFUSED: PLAN stopped before any write
EJECT_BACK = ("In Files, click the eject arrow next to SPRINTFORGE. When it disappears, unplug the stick and bring "
              "it to Pat's laptop.")


class BudgetRefused(SetupError):
    """PLAN refused: the install would not fit the team's space (contract 10e)."""


class PortsTaken(SetupError):
    """PLAN refused: a port SprintForge needs is used by another program and nothing of ours is installed."""


class SelftestFailed(Exception):
    """VERIFY passed, but the automatic exam (sprintforge selftest) did not pass, or could not run: exit 6."""


def build_parser():
    p = argparse.ArgumentParser(prog="sfsetup", description="SprintForge box setup (see START-HERE.txt).")
    p.add_argument("command", nargs="?", default="run",
                   choices=("run", "resume", "ollama-preload", "version", "collect"),
                   help="run (default), resume after a reboot or a fix, ollama-preload (used by sf-ollama), version, "
                        "collect (a diagnostic bundle for the laptop, copied to the stick)")
    p.add_argument("--stick", help="the mounted stick (setup.sh passes this)")
    p.add_argument("--sf-home", help="install root (default $SF_HOME or ~/sprintforge)")
    p.add_argument("--yes", action="store_true", help="answer yes to the plan")
    p.add_argument("--dry-run", action="store_true", help="print every command and file operation, change nothing")
    p.add_argument("--resume", action="store_true", help="same as the resume command")
    p.add_argument("--profile", choices=("box", "laptop8g"), default=None, help="box (default) or laptop8g (Docker test)")
    p.add_argument("--no-driver", action="store_const", const=True, default=None, help="leave the NVIDIA driver step out")
    p.add_argument("--no-sudo", action="store_const", const=True, default=None,
                   help="never run sudo: list every root step for the box owner instead (this is the default)")
    p.add_argument("--use-sudo", action="store_const", const=True, default=None,
                   help="let setup run the root steps itself with the team's sudo (default: setup never runs sudo "
                        "and lists the root steps for the box owner)")
    p.add_argument("--no-systemd", action="store_const", const=True, default=None,
                   help="no user units: run the services under a foreground supervisor (Docker or WSL test)")
    p.add_argument("--kiosk", action="store_const", const=True, default=None,
                   help="at the end, open the box's own browser at the kiosk page (sprintforge start --kiosk)")
    p.add_argument("--skip-upgrades", action="store_const", const=True, default=None,
                   help="install the floor tier only (laptop8g implies it)")
    p.add_argument("--with-optional-root-steps", action="store_const", const=True, default=None,
                   help="also do the optional root steps: apt packages zstd sox build-essential, linger through "
                        "sudo, ufw rules for LAN laptops (none is needed by the box's own screen)")
    p.add_argument("--no-network", action="store_const", const=True, default=None,
                   help="never use the network: no reachability probe, no download fallback")
    p.add_argument("--airgap", action="store_const", const=True, default=None,
                   help="persist on-box only mode; no LAN listener, certificates or downloads")
    p.add_argument("--until", choices=PHASES, help="stop after this phase")
    p.add_argument("--model", help="ollama-preload: model tag (default: live_model from the app's models.json)")
    p.add_argument("--to", metavar="DIR", help="collect: copy the bundles and feedback to DIR instead of the stick")
    p.add_argument("--crash", metavar="UNIT", help="collect: a crash bundle for this unit (sf-diag@.service)")
    p.add_argument("--reason", help="collect: why it was asked for (summary.json, and the end of the bundle's name)")
    p.add_argument("--skip-selftest", action="store_true",
                   help="leave the self-test out (debugging only; the page then says skipped)")
    p.add_argument("--ui", action="store_true",
                   help="always open the setup page in the browser (default: on with a desktop session and a terminal)")
    p.add_argument("--no-ui", action="store_true", help="no setup page: the terminal only")
    p.add_argument("--ui-preview", action="store_true",
                   help="show the setup page with a sample run; installs nothing and changes nothing")
    p.add_argument("--ui-speed", type=float, default=1.0, help="--ui-preview: replay speed (2 = twice as fast)")
    p.add_argument("--ui-preview-outcome", choices=("pending", "finished", "stopped"), default="pending",
                   help="--ui-preview: how the sample run ends (default pending: one step for the box owner)")
    p.add_argument("--from-launcher", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--ui-no-open", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--ui-preview-pause-at", choices=("check", "plan", "copy", "setup", "owner", "health", "selftest",
                                                     "launch", "end"),
                   help=argparse.SUPPRESS)
    return p


def resolve_options(opts, state):
    resume = opts.command == "resume" or opts.resume
    saved = state.get("options") or {}
    cli_no_sudo = bool(opts.no_sudo)            # --no-sudo given on this command line (a saved value never counts)
    cli_airgap = bool(getattr(opts, "airgap", False))
    for key in PERSISTED:
        if getattr(opts, key, None) is None:
            setattr(opts, key, saved.get(key) if resume and key in saved else None)
    if opts.profile is None:
        env_profile = os.environ.get("SF_PROFILE", "")
        opts.profile = env_profile if env_profile in ("box", "laptop8g") else "box"
    # laptop8g is the Docker pre-box test: no driver work, no user systemd, floor tier only
    for key in ("no_driver", "no_systemd", "skip_upgrades"):
        if getattr(opts, key) is None:
            setattr(opts, key, opts.profile == "laptop8g")
    for key in ("no_driver", "no_systemd", "kiosk", "no_network", "no_sudo", "use_sudo", "with_optional_root_steps"):
        setattr(opts, key, bool(getattr(opts, key)))
    # Setup never runs sudo unless --use-sudo says so, for every profile (2026-10-19): the root steps are listed for
    # the box owner. --use-sudo is remembered for a resume; --no-sudo on the command line always wins.
    opts.use_sudo = opts.use_sudo and not cli_no_sudo
    opts.no_sudo = not opts.use_sudo
    from .util import available_lan_ip
    explicit_airgap = os.environ.get("SF_AIRGAP")
    opts.airgap = cli_airgap or (explicit_airgap == "1" if explicit_airgap in ("0", "1") else bool(opts.airgap))
    if not cli_airgap and explicit_airgap not in ("0", "1"):
        try:
            home = os.path.abspath(os.path.expanduser(opts.sf_home or os.environ.get("SF_HOME") or "~/sprintforge"))
            mode = units.load_env_file(os.path.join(home, "env")).get("SF_AIRGAP")
            if mode in ("0", "1"):
                opts.airgap = mode == "1"
        except (OSError, ValueError):
            pass
    opts.auto_airgap = not available_lan_ip()
    if opts.airgap or opts.auto_airgap:
        opts.no_network = True
        out("NOTE: air-gapped mode: on-box only")
    opts.resume = resume
    return opts


def resolve_home(opts):
    raw = opts.sf_home or os.environ.get("SF_HOME") or "~/sprintforge"
    home = os.path.abspath(os.path.expanduser(raw))
    if not _SAFE_HOME.match(home):
        raise SetupError("SF_HOME %r must be an absolute path without spaces or special characters." % home)
    return home


def is_our_stick(path):
    return bool(path) and os.path.isfile(os.path.join(path, "setup", "manifest.json")) \
        and os.path.isfile(os.path.join(path, "START-HERE.txt"))


def _mounted(path):
    try:
        return os.path.ismount(path)
    except OSError:
        return False


def stick_candidates():
    """Where the stick is: SF_STICK, then wherever findmnt sees the label SPRINTFORGE, then the desktop's automount
    folders, each only when it is a mount point: /run/media/$USER/SPRINTFORGE (Ubuntu 26.04) and
    /media/$USER/SPRINTFORGE (older releases; SPRINTFORGE1 when two share the label). Then the manual mount point
    /mnt/usb (the sudo fallback of START-HERE.txt), then anything else the desktop mounted for this user."""
    user = os.environ.get("USER") or ""
    out = [os.environ.get("SF_STICK") or ""]
    out += label_mounts(STICK_LABEL)
    bases = ["/run/media/%s" % user, "/media/%s" % user] if user else []
    for base in bases:
        guesses = ["%s/%s" % (base, STICK_LABEL)] + sorted(glob.glob("%s/%s?*" % (glob.escape(base), STICK_LABEL)))
        out += [p for p in guesses if _mounted(p)]
    out.append("/mnt/usb")
    for base in bases:
        out += [p for p in sorted(glob.glob("%s/*" % glob.escape(base))) if _mounted(p)]
    seen = []
    for p in out:
        if p and p not in seen:
            seen.append(p)
    return seen


def find_stick(saved=None):
    for path in ([saved] if saved else []) + stick_candidates():
        if is_our_stick(path):
            return os.path.abspath(path)
    return None


# ------------------------------------------------------------------------------ phases
def phase_probe(ctx):
    ctx.header("PROBE (read-only)")
    events.step("check", "working")
    events.activity("Checking this box")
    mod = probing.load_probe(probing.probe_candidates(ctx.stick, PKG_PARENT))
    probe = probing.run_probe(mod, no_network=ctx.no_network, say=ctx.say,
                              ports=station_ports.for_profile(ctx.opts.profile))
    f = probing.facts(probe, os.uname().release)
    if f["arch"] != "x86_64":
        raise SetupError("This stick is built for x86_64; this machine is %s." % f["arch"])
    if f["os_id"] != "ubuntu":
        raise SetupError("This setup is for Ubuntu (found %r)." % (f["os_id"] or "unknown"))
    ctx.say("  %s (%s), system python %s; setup itself needs nothing beyond it."
            % (f["os_pretty"], f["os_codename"] or "?", f["python"] or sys.version.split()[0]))
    for line in probe.get("verdict") or []:
        ctx.say("  " + line)
    ctx.report.save_json("probe.json", probe)
    ctx.report.step("probe", "probe", "done", "probe %s from %s on %s" % (
        probe.get("probe_version"), os.path.basename(mod.__sfsetup_path__), f["os_pretty"]))
    ctx.probe_mod, ctx.probe, ctx.facts = mod, probe, f
    if events.active():
        try:
            rows = uiplan.probe_rows(f, probe, probing.space(mod, probe.get("disk") or {}), ctx.no_network)
            events.emit("probe_rows", rows=rows)
        except Exception as exc:  # noqa: BLE001 - the page never stops setup
            events.ui_error(exc)
    events.step("check", "done")
    return f


def manifest_path(ctx):
    if ctx.stick and os.path.isfile(os.path.join(ctx.stick, "setup", "manifest.json")):
        return os.path.join(ctx.stick, "setup", "manifest.json")
    for path in (ctx.paths.manifest_copy, ctx.paths.staged("setup/manifest.json")):
        if os.path.isfile(path):
            return path
    raise SetupError("No manifest: mount the stick (START-HERE.txt) and run bash <stick>/setup.sh, "
                     "or pass --stick <mount point>.")


def check_sums(ctx, mpath):
    """If the stick's SHA256SUMS (setup/SHA256SUMS, written by build_usb.py) lists the manifest,
    the manifest must match it."""
    if not ctx.stick or not mpath.startswith(ctx.stick):
        return
    sums = next((p for p in (os.path.join(ctx.stick, "setup", "SHA256SUMS"), os.path.join(ctx.stick, "SHA256SUMS"))
                 if os.path.isfile(p)), None)
    if not sums:
        return
    with open(sums, "r", encoding="ascii", errors="replace") as fh:
        for line in fh:
            parts = line.strip().split()
            if len(parts) == 2 and parts[1].lstrip("*") == "setup/manifest.json":
                if sha256_file(mpath) != parts[0].lower():
                    raise SetupError("setup/manifest.json does not match SHA256SUMS: the stick is damaged. Rebuild it.")
                return


def source_label(ctx, item):
    """stick | stick + network (...) | network: ... | MISSING"""
    absent = [f for f in item["files"] if not src.on_stick(ctx.stick, f)]
    if not absent:
        return "stick"
    nf = item.get("network_fallback") or {}
    alt = src.url_for(item, absent[0]) or nf.get("index_url") or \
        ("ollama pull " + nf["ollama_pull"] if nf.get("ollama_pull") else None)
    if alt and not ctx.no_network:
        return ("network: " if len(absent) == len(item["files"]) else "stick + network: ") + alt
    return "MISSING" + ("" if ctx.stick else " (the stick is not mounted)")


def superseded(paths):
    """Folders an update swapped out (<name>.old-<utc>, kept by _fresh_extract): they count against the quota."""
    found = []
    for pattern in ("*/*.old-*", "*/*/*.old-*"):
        found += [p for p in glob.glob(os.path.join(glob.escape(paths.root), pattern)) if os.path.isdir(p)]
    return sorted(found)


def phase_plan(ctx, f):
    ctx.header("PLAN (only adds, never removes)")
    events.step("plan", "working")
    events.activity("Reading the plan from the stick")
    mpath = manifest_path(ctx)
    check_sums(ctx, mpath)
    m = mf.load(mpath)
    msha = sha256_file(mpath)
    commits = m.get("commits") or {}
    ctx.say("  App %s, built %s (root %s, upstream %s)" % (m["app_version"], m.get("built_utc", "?"),
                                                          str(commits.get("root", "?"))[:10],
                                                          str(commits.get("upstream", "?"))[:10]))
    ctx.say("  Everything lands in %s, read straight from the stick (no staging copy). Existing data there is kept."
            % ctx.paths.root)
    o = ctx.opts
    ctx.say("  Profile %s: driver step %s, %s, %s%s%s%s." % (
        o.profile, "off" if o.no_driver else "on", "foreground supervisor (no user units)" if o.no_systemd
        else "user units, not enabled at boot", "floor tier only" if o.skip_upgrades else "floor and upgrade tiers",
        ", kiosk browser at the end" if o.kiosk else "", ", no network" if o.no_network else "",
        ", never sudo" if o.no_sudo else ""))
    needed, rows, labels = [], [], {}
    for it in m["items"]:
        rec = ctx.state["installed"].get(it["id"]) or {}
        tgt = "app/" + m["app_version"] if it["kind"] == "app" else it["target"]
        if it["tier"] == "upgrade" and ctx.opts.skip_upgrades:
            rows.append(("SKIP", it, tgt, "upgrade tier, --skip-upgrades"))
        elif rec.get("fp") == mf.fingerprint(it):
            rows.append(("KEEP", it, tgt, "already installed"))
        else:
            label = source_label(ctx, it)
            labels[it["id"]] = label
            what = "UPDATE" if rec else "ADD"
            note = label + ("; app/current flips, the old version stays for rollback" if it["kind"] == "app" and rec else "")
            rows.append((what, it, tgt, note))
            needed.append(it)
    for what, it, tgt, note in rows:
        ctx.say("    %-6s %-22s %-14s %-7s -> %-24s %10s  %s" % (what, it["id"], it["kind"], it["tier"], tgt,
                                                              human(mf.item_bytes(it)), note))
    missing = [it["id"] for what, it, _t, note in rows if note.startswith("MISSING")]
    if missing:
        if not ctx.stick:
            raise SetupError("The stick is not mounted, and these items still need it: %s. Plug it in (the desktop "
                             "mounts it), then run: %s --stick <where it is mounted>"
                             % (", ".join(missing), resume_cmd(ctx.paths)))
        raise SetupError("These items are missing on the stick and have no usable network source: %s. "
                         "Rebuild the stick." % ", ".join(missing))

    # space: the team's 80 GB holds everything, recordings included (contract 10e)
    add = budget.estimate(needed)
    sf_now = budget.du_bytes(ctx.paths.root) or 0
    space = probing.space(ctx.probe_mod, ctx.probe.get("disk") or {})
    b = budget.check(add, sf_now, space)
    ctx.say("")
    for line in b["lines"]:
        ctx.say("  " + line)
    if os.path.isdir(ctx.paths.stage):
        ctx.say("  NOTE: %s is a staging folder from an older setup (%s). Nothing uses it now; it can be removed "
                "with: rm -rf %s" % (ctx.paths.stage, budget.gb(budget.du_bytes(ctx.paths.stage)), ctx.paths.stage))
    for old in superseded(ctx.paths):
        ctx.say("  NOTE: %s is a copy an update replaced (%s); setup never deletes it. Once the new one works it "
                "can be removed with: rm -rf %s" % (old, budget.gb(budget.du_bytes(old)), old))
    free = src.free_bytes(ctx.paths.root)
    if f["our_tcp_ports_busy"]:
        busy = ", ".join(str(p) for p in f["our_tcp_ports_busy"])
        foreign = foreign_busy_ports(ctx, f["our_tcp_ports_busy"])
        if os.path.lexists(ctx.paths.app_current) and foreign:
            # SprintForge is installed, but it never listened on these ports (an install from before 2026-11-09 used
            # 8443/8444): another team's program holds a port in our range, so stop before writing anything
            raise PortsTaken("Port %s is already used by another program on this box, and the SprintForge installed "
                             "here has never used it, so it is not ours. Ask %s which program uses it (another team's "
                             "software may be running in our range 8600-8699), stop it, then run setup again."
                             % (", ".join(str(p) for p in foreign), rootsteps.OWNER))
        if not os.path.lexists(ctx.paths.app_current):
            # no SprintForge here yet, so the ports belong to another program on the shared box: stop before writing
            # anything instead of failing at the health check 15 minutes later (2026-10-19)
            raise PortsTaken("Port %s is already used by another program on this box, and SprintForge is not "
                             "installed for this user yet, so it is not ours. Ask %s which program uses it (another "
                             "team's software may be running), stop it, then run setup again." % (busy, rootsteps.OWNER))
        ctx.say("  NOTE: ports already in use: %s (fine if they are our own services from an earlier install)." % busy)
    a = rootsteps.assess(f, ctx.opts)
    ctx.say("")
    ctx.say("  ROOT STEPS (each skipped when already done; with no sudo they are listed for %s)" % rootsteps.OWNER)
    for line in rootsteps.describe(a, ctx.opts):
        ctx.say("  " + line)
    plan_rec = {"manifest_sha256": msha, "app_version": m["app_version"],
                "rows": [{"action": w, "id": it["id"], "kind": it["kind"], "tier": it["tier"], "target": t,
                          "bytes": mf.item_bytes(it), "note": n} for w, it, t, n in rows],
                "root_steps": rootsteps.describe(a, ctx.opts), "free_bytes": free,
                "space": {"add_estimate": add, "sf_home_now": sf_now, "used_now": space["used"],
                          "limit": b["limit"], "footprint_after": b["footprint_after"], "left_after": b["left_after"],
                          "quota_source": space["tool"], "has_quota": space["has_quota"],
                          "reserve": budget.RECORDINGS_RESERVE_BYTES, "footprint_budget": budget.FOOTPRINT_BUDGET_BYTES}}
    ctx.report.save_json("plan.json", plan_rec)
    prev = ctx.state.get("plan") or {}
    resumed = bool(ctx.opts.resume and prev.get("approved") and prev.get("manifest_sha256") == msha)
    if events.active():
        try:
            approval = "dry" if ctx.dry else "resume" if resumed else "yes" if ctx.opts.yes else "ask"
            events.emit("plan", **uiplan.plan_event(m, rows, needed, labels, b, space, sf_now, add, a, ctx.opts,
                                                    ctx.paths.root, ctx.dry, approval, prev.get("approved_utc")))
        except Exception as exc:  # noqa: BLE001 - the page never stops setup
            events.ui_error(exc)
    if not b["ok"]:
        raise BudgetRefused("\n  ".join(b["problems"]))
    if needed and free < add + budget.SAFETY_MARGIN_BYTES and not ctx.dry:
        raise BudgetRefused("Not enough free disk at %s: %s free, about %s needed."
                            % (ctx.paths.root, human(free), human(add + budget.SAFETY_MARGIN_BYTES)))
    approved_utc = utc_now()
    ctx.say("")
    if ctx.dry:
        ctx.say("  [dry-run] would ask: Proceed? [y/N]")
    elif resumed:
        ctx.say("  Plan approved on %s; resuming." % prev.get("approved_utc"))
        approved_utc = prev.get("approved_utc") or approved_utc
    elif ctx.opts.yes:
        ctx.say("  --yes given: proceeding.")
    else:
        events.activity("Waiting for Install or Cancel")
        if not ask_yes_no("  Proceed? [y/N] "):
            raise UserAbort("Stopped at the plan. Nothing was changed.")
    if not ctx.dry:
        # the first write under SF_HOME: a no at the plan leaves the box exactly as it was
        ctx.mkdir(ctx.paths.root, 0o700)
        secure_home(ctx)
        if ctx.stick:
            ctx.state.set("stick", ctx.stick)
        ctx.state.set("options", {k: getattr(ctx.opts, k) for k in PERSISTED})
        ctx.state.set("plan", {"approved": True, "approved_utc": approved_utc, "manifest_sha256": msha,
                               "app_version": m["app_version"]})
        ctx.state.save()
    ctx.report.step("plan", "plan", "approved" if not ctx.dry else "dry-run",
                    "%d to add or update, %d kept, %d skipped; adds about %s" % (
                        len(needed), sum(1 for r in rows if r[0] == "KEEP"), sum(1 for r in rows if r[0] == "SKIP"),
                        budget.gb(add)))
    events.step("plan", "done", note="dry run: the plan only" if ctx.dry else None)
    return m, needed, mpath


SFSETUP_WRAPPER = """#!/bin/sh
# SprintForge setup, the copy on the SSD. Usage: ~/sprintforge/tools/sfsetup resume [--stick <where it is mounted>]
here="$(cd "$(dirname "$0")" && pwd)"
py=python3
[ -x "$here/python/bin/python3" ] && py="$here/python/bin/python3"
PYTHONPATH="$here/sfsetup.d" PYTHONDONTWRITEBYTECODE=1 exec "$py" -m sfsetup --sf-home "$(dirname "$here")" "$@"
"""


def secure_home(ctx):
    """$SF_HOME is private to the team: 0700 when setup creates it and again on every run, so a folder an earlier
    run (or the lock or report) made with the default mode is closed too (shared box, 2026-10-19). Never raises."""
    if ctx.dry:
        return
    try:
        if os.path.isdir(ctx.paths.root):
            os.chmod(ctx.paths.root, 0o700)
    except OSError as exc:
        ctx.say("  NOTE: could not make %s private (chmod 700): %s" % (ctx.paths.root, exc))


def install_self(ctx, template_dir, probe_file, mpath):
    """Copy sfsetup, probe.py, the unit templates and the manifest to $SF_HOME so `sfsetup resume`
    works without the stick once the files are in."""
    dest = os.path.join(ctx.paths.tools, "sfsetup.d")
    ctx.mkdir(ctx.paths.root, 0o700)
    secure_home(ctx)
    ctx.mkdir(ctx.paths.state, 0o700)
    if os.path.realpath(mpath) != os.path.realpath(ctx.paths.manifest_copy):
        ctx.copy_file(mpath, ctx.paths.manifest_copy, 0o644)
    if os.path.realpath(PKG_PARENT) == os.path.realpath(dest):
        return
    ctx.mkdir(ctx.paths.tools)
    for name in sorted(os.listdir(PKG_DIR)):
        if name.endswith(".py") or name == ICON_NAME:
            ctx.copy_file(os.path.join(PKG_DIR, name), os.path.join(dest, "sfsetup", name), 0o644)
    if probe_file:
        ctx.copy_file(probe_file, os.path.join(dest, "probe.py"), 0o644)
    if template_dir:                    # on a built stick the templates come with the app tar instead
        for name in units.UNIT_FILES + units.OPTIONAL_UNIT_FILES:
            if name in units.UNIT_FILES or os.path.isfile(os.path.join(template_dir, name)):
                ctx.copy_file(os.path.join(template_dir, name), os.path.join(dest, "systemd", name), 0o644)
    ctx.write(ctx.paths.sfsetup, SFSETUP_WRAPPER, 0o755, what="sfsetup resume wrapper")


RUNNING_STATES = ("active", "activating", "reloading", "deactivating")
STOPPED_STATES = ("inactive", "failed")
STATION_UNITS = ["sprintforge.target"] + ["%s.service" % n for n in units.START_ORDER + ("sf-tts",)]


def unit_states(names, timeout=30):
    """[state per unit] from `systemctl --user is-active` (read-only), or None when the user manager could not be
    asked: systemctl missing, a timeout, or not one state line per unit (no bus, no session)."""
    rc, out, _ = qrun(["systemctl", "--user", "is-active"] + list(names), timeout=timeout)
    states = out.split()
    if rc is None or rc < 0 or len(states) != len(names):
        return None
    return states


def stop_running_units(ctx):
    """An update must not swap venvs, models or the app under running services. If any of our own
    units runs, stop them first (what sprintforge stop does). Other users' services are never touched.
    Nothing is replaced unless that is confirmed: when the user manager cannot be asked, or a unit is not
    inactive (or failed) after its stop, the install stops here with SetupError (Codex review 2026-10-15)."""
    if ctx.opts.no_systemd:
        return
    names = STATION_UNITS
    states = unit_states(names)                     # read-only, also in dry-run
    if states is None:
        if ctx.dry:
            ctx.dry_note("could not ask systemctl --user whether SprintForge runs; a real run stops here")
            return
        raise SetupError("Could not ask systemctl --user whether SprintForge is running, so nothing was replaced. "
                         "Log in to the team profile on the box desktop and run setup from a terminal there, or add "
                         "--no-systemd to run SprintForge in the foreground.")
    running = [n for n, s in zip(names, states) if s not in STOPPED_STATES]
    if not running:
        return
    ctx.say("  SprintForge is running (%s); %s it before the update." % (", ".join(running),
                                                                       "would stop" if ctx.dry else "stopping"))
    for name in running:
        ctx.run(["systemctl", "--user", "stop", name], check=False, timeout=120)
    if ctx.dry:
        ctx.report.step("install", "stop-running", "dry-run", ", ".join(running))
        return
    after = unit_states(names)
    if after is None:
        still = ["systemctl --user did not answer"]
    else:
        still = ["%s (%s)" % (n, s) for n, s in zip(names, after) if s not in STOPPED_STATES]
    if still:
        ctx.report.step("install", "stop-running", "fail", ", ".join(still))
        raise SetupError("SprintForge could not be stopped before the update (not confirmed stopped: %s), so nothing "
                         "was replaced. Run sprintforge stop, then run setup again." % ", ".join(still))
    ctx.report.step("install", "stop-running", "done", ", ".join(running))


def report_space(ctx):
    """After INSTALL: the real footprint (du -s $SF_HOME) and what is left of the team's space."""
    if ctx.dry:
        ctx.dry_note("print the footprint (du -s %s) and the space left in the team quota" % ctx.paths.root)
        return None
    foot = budget.du_bytes(ctx.paths.root)
    mod = ctx.probe_mod
    disk = mod.section(mod.disks) if hasattr(mod, "disks") else {}
    space = probing.space(mod, disk if isinstance(disk, dict) else {})
    df_free = src.free_bytes(os.path.expanduser("~"))
    rec = {"footprint_bytes": foot, "footprint_budget_bytes": budget.FOOTPRINT_BUDGET_BYTES,
           "used_bytes": space["used"], "limit_bytes": space["limit"], "left_bytes": space["left"],
           "quota_source": space["tool"], "has_quota": space["has_quota"], "df_home_free_bytes": df_free,
           "recordings_reserve_bytes": budget.RECORDINGS_RESERVE_BYTES}
    ctx.say("  Footprint: %s in %s (budget %s)." % (budget.gb(foot), ctx.paths.root, budget.gb(budget.FOOTPRINT_BUDGET_BYTES)))
    ctx.say("  Team space: %s used of %s, %s left (%s of that is for recordings)%s."
            % (budget.gb(space["used"]), budget.gb(space["limit"]), budget.gb(space["left"]),
               budget.gb(budget.RECORDINGS_RESERVE_BYTES), "" if space["has_quota"] else "; no quota is set on this box, "
               "so the instructor's 80 GB is used, and df shows %s free on the home disk" % budget.gb(df_free)))
    ctx.report.install["space"] = rec
    ctx.report.step("install", "space", "done", "footprint %s, %s left of %s" % (
        budget.gb(foot), budget.gb(space["left"]), budget.gb(space["limit"])))
    return rec


def phase_install(ctx, f, m, needed, mpath):
    ctx.header("INSTALL (from the stick, written once; no staging copy)")
    tdir = units.find_templates(units.template_candidates(ctx.stick, PKG_PARENT), required=False)
    probe_file = next((p for p in probing.probe_candidates(ctx.stick, PKG_PARENT) if os.path.isfile(p)), None)
    ctx.say(" (a) setup files")
    install_self(ctx, tdir, probe_file, mpath)
    ctx.say(" (b)-(f) tools, venvs, Ollama, models, app")
    events.step("copy", "working")
    events.activity("Copying and checking the files from the stick")
    if needed:
        stop_running_units(ctx)
    inst.install_items(ctx, m, needed)
    events.step("copy", "done", note="dry run: nothing copied" if ctx.dry else None)
    ctx.say(" (g) unit environment")
    with events.substep("env", uiplan.ENV_LABEL, dry=ctx.dry):
        inst.write_env(ctx)
    ctx.say(" (h) user units")
    with events.substep("units", uiplan.units_label(ctx.opts), dry=ctx.dry):
        tdir = units.find_templates(units.template_candidates(ctx.stick, PKG_PARENT, ctx.paths.app_current),
                                    required=not ctx.dry)
        tls_py = os.path.join(ctx.paths.app_current, "controller", "tls_ca.py")
        leaf = inst.tls_commands(inst.tool_python(ctx), tls_py)["leaf"] if os.path.isfile(tls_py) and not ctx.dry else "leaf"
        inst.install_units(ctx, tdir, leaf)
        desktop.install(ctx)
    ctx.say(" (i) TLS")
    with events.substep("tls", uiplan.TLS_LABEL, dry=ctx.dry):
        try:
            inst.setup_tls(ctx)
        except SetupError as exc:
            ctx.say("WARNING: LAN TLS is unavailable; the on-box window still works. " + str(exc))
            ctx.report.step("install", "tls-ca", "warning", str(exc))
    events.step("setup", "done", note="dry run: shown, not done" if ctx.dry else None)
    ctx.say(" (j) root steps")
    events.step("owner", "working")
    events.activity("Checking the system steps: the graphics driver, system tools and the firewall")
    root = rootsteps.run_root(ctx, f, ctx.opts)
    ctx.pending, ctx.notes = root["pending"], root["notes"]
    ctx.root_sudo = root.get("sudo")             # whether the team has sudo here decides how a restart is worded
    owner_update(ctx)
    if not ctx.dry:
        ctx.state["root"].update({"driver": root["driver"], "utc": utc_now(),
                                  "pending": [p["step"] for p in root["pending"]]})
        if root["reboot_needed"]:
            ctx.state.set("reboot_needed", True)
        ctx.state["phases"]["install"] = utc_now()
        ctx.state.save()
    ctx.say(" (k) space")
    rec = report_space(ctx)
    if rec:
        events.emit("space", footprint=rec["footprint_bytes"], budget=rec["footprint_budget_bytes"],
                    used=rec["used_bytes"], limit=rec["limit_bytes"], left=rec["left_bytes"])
    # gate before VERIFY: the GPU driver must be live
    if ctx.opts.no_driver or ctx.dry:
        return
    ok, text = probing.gpu_ready()
    if ok:
        ctx.state.set("reboot_needed", False)
        ctx.state.save()
        return
    if any(p["blocks_verify"] for p in ctx.pending):
        raise Pending("No working NVIDIA driver yet (%s)." % text)
    if ctx.state.get("reboot_needed") or root["driver"] in ("installed", "reboot"):
        raise StopBeforeVerify("The NVIDIA driver is installed but not loaded (%s)." % text, reboot=True)
    raise StopBeforeVerify("No working NVIDIA driver (%s). Driver step: %s" % (text, root.get("driver_reason")))


def owner_update(ctx):
    """Step 5 on the setup page: the root steps this user could not run, with the exact commands."""
    if not events.active():
        return
    try:
        pending = getattr(ctx, "pending", []) or []
        sudo_ran = [str(s.get("step", ""))[len("root:"):] for s in ctx.report.install.get("steps", [])
                    if str(s.get("step", "")).startswith("root:") and s.get("result") == "done"]
        events.emit("owner", **uiplan.owner_event(pending, getattr(ctx, "notes", []), rootsteps.RESUME, sudo_ran))
        if ctx.dry:
            events.step("owner", "skipped", note=("dry run, %d step(s) would need the box owner" % len(pending))
                        if pending else "dry run")
        elif pending:
            events.step("owner", "attention")
        elif sudo_ran:
            events.step("owner", "done", note="setup ran these with the team's sudo")
        else:
            events.step("owner", "skipped", note="nothing needs the box owner")
    except Exception as exc:  # noqa: BLE001 - the page never stops setup
        events.ui_error(exc)


def doctor_line(line):
    """One line of `sprintforge doctor` output -> a health check row on the setup page."""
    row = uiplan.parse_doctor_line(line)
    if row is None:
        return None
    title, plain = uiplan.check_title(row["name"])
    events.check(row["name"], row["result"], title, plain, row["reason"])
    events.activity("Health check: %s" % title)
    return title


_DOCTOR_TOTAL = re.compile(r"^\s*doctor: (\d+) checks")


class DoctorCounter:
    """doctor_line, plus a `count` event per check (contract 10h): sprintforge doctor first says how many checks it
    runs ("doctor: 13 checks"); with an older sfctl the count has no total."""

    def __init__(self):
        self.total, self.done = None, 0

    def __call__(self, line):
        m = _DOCTOR_TOTAL.match(line)
        if m:
            self.total = int(m.group(1))
            events.count("health", "Health checks", 0, self.total)
            return
        title = doctor_line(line)
        if title is not None:
            self.done += 1
            events.count("health", "Health checks", self.done, self.total, current=title)


def foreign_busy_ports(ctx, busy):
    """The busy ports an existing install (its saved $SF_HOME/env) never listened on. Never raises."""
    try:
        saved = units.load_env_file(ctx.paths.env_file) if os.path.isfile(ctx.paths.env_file) else {}
    except (OSError, ValueError):
        saved = {}
    ours = station_ports.previously_ours(saved)
    return [p for p in busy if p not in ours]


def current_ports(ctx=None):
    """The ports in $SF_HOME/env, the profile's defaults (ports.py) filling any gap."""
    saved = {}
    path = getattr(getattr(ctx, "paths", None), "env_file", None)
    try:
        if path and os.path.isfile(path):
            saved = units.load_env_file(path)
    except (OSError, ValueError):
        saved = {}
    profile = getattr(getattr(ctx, "opts", None), "profile", None) or os.environ.get("SF_PROFILE")
    return station_ports.from_env_file(saved, profile)


def service_urls(env):
    """The four health URLs the service rows watch (contract 10h), from the sfctl environment."""
    ollama = (env.get("SF_OLLAMA_URL") or "http://127.0.0.1:11535").rstrip("/")
    backend = (env.get("SF_BACKEND_URL") or "http://127.0.0.1:38110").rstrip("/")
    gateway = (env.get("SF_GATEWAY_URL") or "http://127.0.0.1:38100").rstrip("/")
    kiosk = str(station_ports.from_env_file(env)["SF_KIOSK_PORT"])
    return {"Ollama": ollama + "/api/version", "Avatar backend": backend + "/health", "Gateway": gateway + "/health",
            "Web edge": "http://127.0.0.1:%s/__sf/live/status" % kiosk}


ROW_UNITS = {"Ollama": "sf-ollama", "Avatar backend": "sf-backend", "Gateway": "sf-gateway", "Web edge": "sf-edge"}


def process_seen_for(ctx, sup=None):
    """name -> bool for servicewatch: is the row's process there while its port is still closed? Under systemd its
    unit is active or activating; under the foreground supervisor its process is alive. Without it a backend that
    loads its model for over a minute before it opens its port showed "Not started yet" the whole time (box-profile
    systemd run, 2026-10-15). Never raises."""
    if getattr(ctx.opts, "no_systemd", False):
        if sup is None:
            return None

        def alive(name):
            entry = getattr(sup, "procs", {}).get(ROW_UNITS.get(name))
            return bool(entry) and entry[0].poll() is None
        return alive

    def active(name):
        unit = ROW_UNITS.get(name)
        if not unit:
            return False
        rc, out, _ = qrun(["systemctl", "--user", "is-active", unit + ".service"], timeout=5)
        return rc is not None and out.strip() in ("active", "activating", "reloading")
    return active


def start_service_watch(ctx, env, sup=None):
    """servicewatch.py (its own module) emits a `service` row per service while they start and the doctor runs.
    Only with a page or a recording bus; a missing or broken module never stops setup."""
    if ctx.dry or not events.active():
        return None
    try:
        from . import servicewatch
        return servicewatch.start(service_urls(env), events.emit, timeout=SERVICE_READY_TIMEOUT_S,
                                  process_seen=process_seen_for(ctx, sup))
    except Exception as exc:  # noqa: BLE001 - the rows are for the page; setup goes on without them
        events.ui_error(exc)
        return None


def stop_service_watch(handle):
    if handle is None:
        return
    try:
        handle.stop()
    except Exception as exc:  # noqa: BLE001
        events.ui_error(exc)


def tee_run(argv, env, cwd=None, on_line=None):
    p = subprocess.Popen(argv, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         errors="replace")
    lines = []
    for line in p.stdout:
        line = line.rstrip("\n")
        print("    " + line, flush=True)
        events.log("    " + line)
        if on_line:
            try:
                on_line(line)
            except Exception as exc:  # noqa: BLE001 - the page never stops setup
                events.ui_error(exc)
        lines.append(line)
    p.stdout.close()
    return p.wait(), lines


def lan_ip():
    """SF_LAN_IP (the env file's install-time value), else the default-route IP: the rule of util.lan_ip(),
    which also wrote SF_LAN_IP, and of controller/tls_ca.py lan_ip()."""
    return _lan_ip()


def runtime_dir(env, sf_root):
    """$XDG_RUNTIME_DIR when it is a usable folder, else $SF_HOME/run (Docker). sfctl uses the same rule."""
    run_dir = env.get("XDG_RUNTIME_DIR")
    if not run_dir or not os.path.isdir(run_dir) or not os.access(run_dir, os.W_OK):
        run_dir = os.path.join(sf_root, "run")
        os.makedirs(run_dir, mode=0o700, exist_ok=True)
    return run_dir


def write_secret_file(path, value):
    """A runtime secret file: folder 0700, file 0600 from the moment it exists. The value is never printed."""
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    os.chmod(folder, 0o700)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(value)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def runtime_env(ctx):
    """Environment for the foreground supervisor (and the doctor it runs): the person's environment plus
    the SF_* values, a runtime dir, a fresh professor token and, on the box-like profiles setup installs
    (box, laptop8g), a fresh internal secret at SF_INTERNAL_SECRET_FILE (contract section 9), written
    before any service starts. Each unit adds its own EnvironmentFile."""
    env = inst.sfctl_env(ctx)
    run_dir = runtime_dir(env, ctx.paths.root)
    env["XDG_RUNTIME_DIR"] = run_dir
    sf_run = os.path.join(run_dir, "sprintforge")
    os.makedirs(sf_run, mode=0o700, exist_ok=True)
    token_file = env.get("SF_PROF_TOKEN_FILE") or os.path.join(sf_run, "prof-token")
    env["SF_PROF_TOKEN_FILE"] = token_file
    write_secret_file(token_file, secrets.token_urlsafe(24))
    if ctx.opts.profile in ("box", "laptop8g"):
        secret_file = env.get("SF_INTERNAL_SECRET_FILE") or os.path.join(sf_run, "internal-secret")
        env["SF_INTERNAL_SECRET_FILE"] = secret_file
        write_secret_file(secret_file, secrets.token_urlsafe(32))
    env["SF_NO_SYSTEMD"] = "1"
    return env


def sfctl_path(ctx):
    return os.path.join(ctx.paths.app_current, "controller", "sfctl.py")


def tilde(path):
    """/home/team/sprintforge/bin/sfctl -> sprintforge, the way the end text names commands."""
    home = os.path.expanduser("~")
    if home != "/" and path.startswith(home + "/"):
        return "~" + path[len(home):]
    return path


def sfctl_say(paths, args):
    """The sfctl wrapper's command line as the end text prints it, e.g. sprintforge start --kiosk."""
    return "sprintforge " + args


def doctor_rows(lines, result="FAIL"):
    """The rows of sprintforge doctor's output with this result: [{result, name, reason}]."""
    rows = (uiplan.parse_doctor_line(line) for line in lines)
    return [r for r in rows if r and r["result"] == result]


def gpu_memory_row(row):
    """A failed doctor row about the GPU's memory or about the model being resident on the GPU."""
    reason = (row.get("reason") or "").lower()
    return row["name"].startswith("ollama residency") or any(
        word in reason for word in ("vram", "out of memory", "gpu memory", "partly on the cpu"))


def other_gpu_mib(ctx):
    """MiB of GPU memory other programs held when PROBE looked (before SprintForge started), or None."""
    try:
        total = ((getattr(ctx, "probe", None) or {}).get("gpu") or {}).get("compute_processes", {}).get("vram_mib_total")
    except AttributeError:
        return None
    return total if isinstance(total, int) and not isinstance(total, bool) and total > 0 else None


def doctor_hints(ctx, lines):
    """Sentences for the end text of a failed `sprintforge doctor`, from its FAIL rows: a slow first start (backend health),
    another team's program on the GPU (memory or residency). Never raises."""
    try:
        rows = doctor_rows(lines)
        hints = []
        if any(r["name"].startswith("backend /health") for r in rows):
            hints.append(SLOW_START_HINT)
        if any(gpu_memory_row(r) for r in rows):
            used = other_gpu_mib(ctx)
            hints.append("Another program may be using the GPU memory.%s Run %s again when it is free, then %s."
                         % ((" About %d MiB were in use by other programs when setup checked." % used) if used else "",
                            sfctl_say(ctx.paths, "doctor"), sfctl_say(ctx.paths, "start --kiosk")))
        return hints
    except Exception:  # noqa: BLE001 - a hint never changes the failure it explains
        return []


def phase_verify(ctx):
    ctx.header("VERIFY (sprintforge doctor)")
    sfctl = sfctl_path(ctx)
    py = inst.tool_python(ctx)
    if ctx.dry:
        if ctx.opts.no_systemd:
            ctx.dry_note("start the units in %s under the foreground supervisor" % ctx.paths.units)
        ctx.dry_note("run: %s %s doctor%s --wait %d" % (py, sfctl, " --no-start" if ctx.opts.no_systemd else "",
                                                       DOCTOR_WAIT_S))
        events.step("health", "skipped", note="dry run")
        return None
    events.step("health", "working")
    events.activity("Starting SprintForge for the health check")
    events.waiting("health", "Starting the services and waiting for each one to answer its health check")
    if not os.path.isfile(sfctl):
        ctx.report.step("verify", "doctor", "fail", "controller/sfctl.py missing")
        raise SetupError("FAIL: controller/sfctl.py is missing from the app (%s). The app on this stick predates "
                         "sfctl, so the install cannot be checked. Rebuild the stick." % sfctl)
    sup = None
    env = inst.sfctl_env(ctx)
    cmd = [py, sfctl, "doctor"]
    if ctx.opts.no_systemd:
        env = runtime_env(ctx)
        sup = units.Supervisor(ctx.paths.units, ctx.paths.logs, base_env=env, say=ctx.say, stick=ctx.stick)
        try:
            sup.start_all()
        except SetupError:
            sup.stop_all()
            raise
        cmd.append("--no-start")            # the supervisor started the services, not systemd
    else:
        # sprintforge doctor starts sprintforge.target. When none of our units ran before, setup is the one starting
        # the station, so a failed run stops it again (end_stopped) instead of leaving the GPU held.
        before = unit_states(STATION_UNITS)
        ctx.station_started = before is None or all(s in STOPPED_STATES for s in before)
    cmd += ["--wait", str(DOCTOR_WAIT_S)]      # a slow first model load is not a failure (sfctl's own default is 300)
    ctx.run_env = env
    watch = start_service_watch(ctx, env, sup)
    events.activity("Running the health check (sprintforge doctor)")
    try:
        rc, lines = tee_run(cmd, env=env, cwd=ctx.paths.app_current, on_line=DoctorCounter())
    finally:
        stop_service_watch(watch)
    ctx.report.save_text("doctor.txt", "\n".join(lines) + "\n")
    if rc != 0:
        if sup:
            sup.stop_all()
        ctx.report.step("verify", "doctor", "fail", "exit %d" % rc)
        if sup and any("box-only command" in line for line in lines):
            raise SetupError("FAIL: this app's sprintforge doctor needs a systemd user session and does not run under "
                             "--no-systemd (it was given SF_NO_SYSTEMD=1 and --no-start). Update controller/sfctl.py "
                             "or run the test where systemctl --user works.")
        raise SetupError(" ".join(["FAIL: sprintforge doctor exit %d. Its output is above and in the report (doctor.txt)."
                                   % rc] + doctor_hints(ctx, lines)))
    ctx.report.step("verify", "doctor", "done")
    events.step("health", "done")
    return sup, env


# ------------------------------------------------------------------------------ SELF-TEST (contract 10g)
def selftest_command(ctx, json_path, frames_dir):
    """sprintforge selftest with the tool python, as VERIFY runs sprintforge doctor (tests replace this)."""
    return [inst.tool_python(ctx), sfctl_path(ctx), "selftest", "--json", json_path, "--frames", frames_dir,
            "--progress"]


def _kill_group(proc, flag):
    flag.append(True)
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        pass


def run_selftest(cmd, env, cwd, timeout=None):
    """Run the self-test. Each --progress JSON line goes on unchanged as a `selftest` event (`line`), the human
    lines and each check's result go to the terminal. Returns (exit code, timed out)."""
    p = subprocess.Popen(cmd, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
    killed = []
    timer = threading.Timer(timeout or SELFTEST_TIMEOUT_S, _kill_group, (p, killed))
    timer.daemon = True
    timer.start()
    shown = set()
    try:
        for raw in p.stdout:
            line = raw.rstrip("\n")
            obj = None
            if line.startswith("{"):
                try:
                    obj = json.loads(line)
                except ValueError:
                    obj = None
            if isinstance(obj, dict):
                events.emit("selftest", line=line)
                key = (obj.get("check"), obj.get("state"))
                if obj.get("state") in ("ok", "fail", "warn") and key not in shown:
                    shown.add(key)
                    out("    self-test %s: %s (%s of %s checks done)" % (obj.get("check"), obj.get("state"),
                                                                       obj.get("done"), obj.get("total")))
                continue
            out("    " + line)
        p.stdout.close()
        rc = p.wait()
    finally:
        timer.cancel()
    return rc, bool(killed)


def selftest_reason(result, rc, timed_out):
    """One line on what failed, from the self-test JSON when there is one."""
    if timed_out:
        return "the self-test did not finish within %d s" % SELFTEST_TIMEOUT_S
    if isinstance(result, dict):
        bad = [c for c in result.get("checks") or [] if isinstance(c, dict) and not c.get("ok")]
        if bad:
            return "; ".join("%s: %s" % (c.get("name"), c.get("detail") or "failed") for c in bad[:3])
    if rc == 2:
        return "the self-test could not run (exit 2; its lines are above and in the report)"
    if not isinstance(result, dict):
        return "the self-test wrote no result (exit %s)" % rc
    return "the self-test did not say pass (exit %s)" % rc


def slow_video_only(result):
    """The measured fps when the exam worked and ONLY the video rate check failed, for speed alone, at or above
    SELFTEST_SLOW_OK_FPS (the 20 fps bar came from a laptop GPU, not from the box's RTX PRO 2000). Any other failed
    or unrun check, a frozen or wrong-sized video, a run that could not finish, or a lower rate: None, so the
    self-test still fails (exit 6)."""
    if not isinstance(result, dict) or result.get("error"):
        return None
    checks = result.get("checks")
    if not isinstance(checks, list) or not checks:
        return None
    bad = [c for c in checks if not (isinstance(c, dict) and c.get("ok") is True)]
    if len(bad) != 1 or not isinstance(bad[0], dict) or bad[0].get("name") != "video_rate" or bad[0].get("ok") is not False:
        return None
    detail = str(bad[0].get("detail") or "")
    if "froze" in detail or "expected on" in detail:
        return None
    fps = (result.get("metrics") or {}).get("fps")
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or fps < SELFTEST_SLOW_OK_FPS:
        return None
    return float(fps)


def phase_selftest(ctx, verified):
    """A short headless exam against the kiosk listener (sprintforge selftest, controller/selftest.py). The step turns
    green only when its JSON says pass; anything else is exit 6. The JSON and the frames go into the run report."""
    ctx.header("SELF-TEST (a short exam runs by itself; nothing is played)")
    if ctx.dry:
        ctx.dry_note("run: sprintforge selftest --json <report>/selftest.json --frames <report>/selftest --progress")
        events.step("selftest", "skipped", note="dry run")
        return None
    if getattr(ctx.opts, "skip_selftest", False):
        ctx.say("  Skipped (--skip-selftest, for debugging only).")
        ctx.report.step("selftest", "selftest", "skip", "--skip-selftest")
        events.step("selftest", "skipped", note="--skip-selftest (debugging only)")
        return None
    events.step("selftest", "working")
    events.activity("%s: %s" % (uiplan.SELFTEST_TITLE, uiplan.SELFTEST_PLAIN))
    events.waiting("selftest", "Starting the self-test: it opens the kiosk page the way a student's browser does")
    rdir = ctx.report.dir or ctx.report._ensure()
    json_path, frames_dir = os.path.join(rdir, "selftest.json"), os.path.join(rdir, "selftest")
    env = verified[1] if verified else inst.sfctl_env(ctx)
    rc, timed_out = run_selftest(selftest_command(ctx, json_path, frames_dir), env, ctx.paths.app_current)
    try:
        with open(json_path, "r", encoding="utf-8") as fh:
            result = json.load(fh)
    except (OSError, ValueError):
        result = None
    passed = rc == 0 and isinstance(result, dict) and result.get("pass") is True
    slow = None if passed or timed_out or rc != 1 else slow_video_only(result)
    if not (passed or slow is not None):
        reason = selftest_reason(result, rc, timed_out)
        ctx.report.step("selftest", "selftest", "fail", reason)
        if verified and verified[0]:
            verified[0].stop_all()           # the foreground supervisor's services: setup ends here
        raise SelftestFailed(reason)
    ctx.selftest_passed = True               # end_ok says so under "Waiting on the box owner" too
    m = result.get("metrics") or {}
    warnings = [str(w) for w in result.get("warnings") or []]
    if slow is not None:
        # the exam worked and only the video rate missed the bar, which came from a laptop GPU (2026-10-19)
        warnings.append("Video ran at %.1f fps, below the %d fps target; the exam works, it is just less smooth"
                        % (slow, SELFTEST_TARGET_FPS))
        ctx.say("  Self-test passed with a note: %d of %d checks met their target; %s video frames at %s per second." % (
            sum(1 for c in result.get("checks") or [] if isinstance(c, dict) and c.get("ok") is True),
            len(result.get("checks") or []), m.get("frames"), m.get("fps")))
    else:
        ctx.say("  Self-test passed: %d checks, %s video frames at %s per second." % (
            len(result.get("checks") or []), m.get("frames"), m.get("fps")))
    for w in warnings:                       # slow turns and the like: still a pass, shown as notes
        ctx.say("  NOTE (self-test): %s" % w)
    ctx.report.step("selftest", "selftest", "done", "fps %s, first frame after %s s%s" % (
        m.get("fps"), m.get("first_frame_s"), "; warnings: " + "; ".join(warnings) if warnings else ""))
    events.step("selftest", "done", note=("passed, with %d note(s): %s" % (len(warnings), "; ".join(warnings)))[:300]
                if warnings else None)
    return result


def print_urls(ip, token=None, ports=None):
    p = ports or current_ports()
    out("")
    local = os.environ.get("SF_AIRGAP_ACTIVE", os.environ.get("SF_AIRGAP")) == "1" or ip == "127.0.0.1"
    if not local:
        out("  Student:   %s" % station_ports.student_url(ip, p))
    if token and not local:
        # never a token link: the edge refuses /prof?token= over the network (review 2026-11-09, docs/launcher.md)
        out("  Professor: on this box, sprintforge open professor; from a laptop, the 'SprintForge Professor "
            "(Room 2011)' shortcut (one-time sign-in)")
    out("  Kiosk:     %s   (the box's own browser)" % station_ports.kiosk_url(p))


def box_ip(ctx):
    """The address in the links: SF_LAN_IP from $SF_HOME/env (sprintforge start refreshes it), else lan_ip()."""
    try:
        if os.path.isfile(ctx.paths.env_file):
            ip = (units.load_env_file(ctx.paths.env_file).get("SF_LAN_IP") or "").strip()
            if ip:
                return ip
    except OSError:
        pass
    return lan_ip()


def launch_event(ctx, ip, token_file, foreground):
    """Step 7 on the setup page. The token file's path stays in the server; the token is read only when
    the keyed page asks for the professor link, and never becomes an event. The link is always the box's own
    kiosk listener: the edge refuses /prof?token= over the network (review 2026-11-09), so it opens only in
    the box's browser, where the setup page runs."""
    local = ip == "127.0.0.1"
    p = current_ports(ctx)
    events.launch("" if local else station_ports.student_url(ip, p), station_ports.kiosk_url(p), token_file=token_file,
                  prof_base="http://127.0.0.1:%d/prof?token=" % p["SF_KIOSK_PORT"], foreground=foreground)
    events.step("launch", "done")


def supervisor_pid_file(env):
    return os.path.join(env["XDG_RUNTIME_DIR"], "sprintforge", "supervisor.pid")


def phase_launch(ctx, verified):
    ctx.header("LAUNCH")
    kiosk = ["--kiosk"] if ctx.opts.kiosk else []
    if ctx.dry:
        if ctx.opts.no_systemd:
            ctx.dry_note("keep the services running in the foreground until Ctrl-C, after printing the links%s"
                         % (" and opening the kiosk browser" if kiosk else ""))
        else:
            ctx.dry_note("run: sprintforge start%s   (prints the student and professor links)"
                         % (" --kiosk" if kiosk else ""))
        events.step("launch", "skipped", note="dry run")
        return
    events.step("launch", "working")
    events.activity("Starting SprintForge")
    if ctx.opts.no_systemd:
        sup, env = verified
        with open(env["SF_PROF_TOKEN_FILE"], "r") as fh:
            token = fh.read().strip()
        ip = lan_ip()
        print_urls(ip, token, current_ports(ctx))
        launch_event(ctx, ip, env["SF_PROF_TOKEN_FILE"], foreground=True)
        pid_file = supervisor_pid_file(env)
        with open(pid_file, "w") as fh:
            fh.write("%d\n" % os.getpid())
        if kiosk:
            subprocess.call([inst.tool_python(ctx), sfctl_path(ctx), "kiosk"], env=env, cwd=ctx.paths.app_current)
        ctx.report.step("launch", "foreground", "running")
        ctx.report.finish("pending" if ctx.pending else "ok", app_version=ctx.state.get("plan", {}).get("app_version"),
                          pending=[p["step"] for p in ctx.pending])
        print_pending(ctx)
        end_ok(ctx, foreground=True)
        # setup's own work is done here; the supervisor then runs until Ctrl-C (and makes crash bundles)
        diag_bundle(ctx, "setup-pending" if ctx.pending else "setup-ok", 5 if ctx.pending else 0,
                    "root steps wait for the box owner: %s" % ", ".join(p["step"] for p in ctx.pending)
                    if ctx.pending else "finished; SprintForge runs in the foreground")
        out("\n  SprintForge is running in the foreground. Press Ctrl-C (or run sprintforge stop) to stop every service.")
        try:
            sup.watch()
        finally:
            if os.path.isfile(pid_file):
                os.unlink(pid_file)
            events.activity("SprintForge was stopped in the terminal window.")
        return
    # sprintforge start prints the links itself; its output carries the token, so it is not saved to the report
    rc = subprocess.call([os.path.join(ctx.paths.bin, "sfctl"), "start"] + kiosk, env=inst.sfctl_env(ctx))
    if rc != 0:
        ctx.report.step("launch", "sprintforge start", "fail", "exit %d" % rc)
        raise SetupError("sprintforge start exit %d. Check: sprintforge status" % rc)
    ctx.report.step("launch", "sprintforge start", "done")
    token_file = os.environ.get("SF_PROF_TOKEN_FILE") or os.path.join(inst.runtime_base(ctx.paths.root), "sprintforge",
                                                                       "prof-token")
    launch_event(ctx, box_ip(ctx), token_file, foreground=False)
    out("\n  Stop with: sprintforge stop   (frees the GPU; nothing starts by itself at boot)")


def print_pending(ctx):
    lines = rootsteps.owner_block(getattr(ctx, "pending", []), getattr(ctx, "notes", []))
    if not lines:
        return
    out("")
    if getattr(ctx, "pending", []):
        out("PENDING (not a failure): everything this user can do is done.")
    for line in lines:
        out(line)
    # the report copy names no user: the box owner types the team's user name himself
    user = rootsteps.user_name()
    saved = [l.replace("enable-linger " + user, "enable-linger <team user>") for l in lines]
    ctx.report.save_text("ROOT-STEPS.txt", "\n".join(saved) + "\n")


# ------------------------------------------------------------------------------ main
def lock_path(paths):
    """One lock per SF_HOME. It lives in $XDG_RUNTIME_DIR when there is one, so a run that stops at the
    plan writes nothing under SF_HOME; without a runtime dir (the Docker test) it is state/setup.lock."""
    run_dir = os.environ.get("XDG_RUNTIME_DIR")
    if run_dir and os.path.isdir(run_dir) and os.access(run_dir, os.W_OK):
        tag = hashlib.sha256(os.path.realpath(paths.root).encode("utf-8")).hexdigest()[:12]
        return os.path.join(run_dir, "sprintforge-setup-%s.lock" % tag)
    os.makedirs(paths.state, exist_ok=True)
    return paths.lock_file


def _lock(paths, dry):
    """The one-run-per-box lock (flock, held until this process ends). run() takes it before anything else: before
    State (which may move an unreadable setup.json aside), the report, the stick sync and any window, so a second
    "Launch this" while a setup is running touches nothing of the first run. Held means AlreadyRunning (exit 7)."""
    if dry:
        return None
    path = lock_path(paths)
    fh = open(path, "a")
    try:
        import fcntl
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        raise AlreadyRunning(ALREADY_RUNNING_LINE)
    except OSError as exc:
        fh.close()
        raise SetupError("Could not lock SprintForge setup/start: %s" % exc)
    fh.seek(0)
    fh.truncate()
    fh.write(str(os.getpid()))
    fh.flush()
    return fh


# ------------------------------------------------------------------------------ the setup page's end states
def report_where(ctx):
    """Where the report is, in words for the page: on the stick, or under ~/sprintforge/reports."""
    d = getattr(ctx.report, "dir", None)
    if not d:
        return None
    if ctx.stick and (d + "/").startswith(ctx.stick.rstrip("/") + "/"):
        return "%s on the stick (install.json and steps.jsonl)" % os.path.relpath(d, ctx.stick).replace(os.sep, "/")
    return "%s (install.json and steps.jsonl)" % uiplan.sf_home_display(d)


EJECT = "eject it in Files first (right-click SPRINTFORGE, then Eject)"


def end_ok(ctx, foreground=False):
    """Complete (green) or Waiting on the box owner (amber, exit 5), after a launch (contract 10g)."""
    pending = getattr(ctx, "pending", []) or []
    if foreground:
        running = ("SprintForge is installed and running in the terminal window. Keep that window open; closing it "
                   "stops SprintForge.")
    else:
        running = "SprintForge is installed and running."
    if getattr(ctx.opts, "skip_selftest", False):
        running += " The self-test was skipped (--skip-selftest)."
    elif not pending or getattr(ctx, "selftest_passed", False):
        # also under "Waiting on the box owner": a step the self-test does not need can be pending, and it passed
        running = "SprintForge passed its self-test. " + running.replace("is installed and running", "is running", 1)
    eject = "Everything is in %s, so it is safe to remove the stick: %s." % (uiplan.sf_home_display(ctx.paths.root),
                                                                          EJECT)
    if pending:
        return events.final("pending", "Waiting on the box owner",
                            running + " One system step is left for %s (step 5); SprintForge works without it."
                            % rootsteps.OWNER, report=report_where(ctx), exit_code=5, eject=eject, focus="launch")
    out("\nComplete: SprintForge is running. When the team is done, press Save to USB in the prototype, then eject "
        "the stick.")
    running += " Open a new terminal and type: sprintforge app. For exam setup: sprintforge professor."
    final = events.final("ok", "Complete", running + " When you are done, press Save to USB in the prototype, then "
                         "eject the stick.", report=report_where(ctx), exit_code=0, eject=eject, focus="launch")
    complete_touches(ctx)
    return final


def complete_touches(ctx):
    """After a Complete run, open the independent app chooser when --kiosk did not already open Student,
    and install the pixel Duke icon on the
    stick's "Launch this" for this account (gio; GNOME's metadata store, the one stated write outside SF_HOME)."""
    if ctx.dry:
        return
    try:
        if not ctx.opts.kiosk and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            env = getattr(ctx, "run_env", None) or inst.sfctl_env(ctx)
            wrapper = os.path.join(ctx.paths.bin, "sfctl")
            cmd = [wrapper, "app"] if os.path.isfile(wrapper) and not ctx.opts.no_systemd \
                else [inst.tool_python(ctx), sfctl_path(ctx), "app"]
            subprocess.Popen(cmd, env=env, cwd=ctx.paths.app_current if os.path.isdir(ctx.paths.app_current) else None,
                             stdin=subprocess.DEVNULL, start_new_session=True)
    except Exception:  # noqa: BLE001 - best effort
        pass
    set_launcher_icon(ctx)


def set_launcher_icon(ctx):
    """Copy the icon to $SF_HOME/share/sprintforge.png, then `gio set "<stick>/Launch this" metadata::custom-icon`.
    Returns True when gio said yes. Never raises."""
    try:
        src = os.path.join(PKG_DIR, ICON_NAME)
        if not os.path.isfile(src):
            return False
        share = os.path.join(ctx.paths.root, "share")
        os.makedirs(share, exist_ok=True)
        icon = os.path.join(share, ICON_NAME)
        shutil.copyfile(src, icon)
        target = os.path.join(ctx.stick, LAUNCHER_NAME) if ctx.stick else None
        gio = shutil.which("gio")
        if not (target and os.path.exists(target) and gio):
            return False
        done = subprocess.run([gio, "set", target, "metadata::custom-icon", "file://" + icon], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        return done.returncode == 0
    except Exception:  # noqa: BLE001 - best effort, silent
        return False


def saved_line(ctx):
    d = getattr(ctx.report, "dir", None)
    if d and ctx.stick and (d + "/").startswith(ctx.stick.rstrip("/") + "/"):
        return "Everything about this run is saved on the USB stick (%s)." % os.path.relpath(d, ctx.stick).replace(os.sep, "/")
    if d:     # Save logs to USB copies the run's diagnostic bundle (add_report_selftest), not the report folder
        return ("Everything about this run is saved on this box in %s. Save logs to USB on the stick copies its "
                "diagnostic bundle (logs, health check, self-test result and frames) to the stick."
                % uiplan.sf_home_display(d))
    return ""


STATION_STOPPED = "SprintForge's services were stopped again, so they do not hold the GPU."
STATION_NOT_STOPPED = ("SprintForge's services could not all be stopped (%s); run sprintforge stop so they "
                       "do not hold the GPU.")


def station_to_stop(ctx):
    """True when this run started the station under systemd (sprintforge doctor in VERIFY) and it is ending in failure:
    the user units outlive setup, so they are stopped once the bundle is written (Codex review 2026-10-15). The
    foreground supervisor stops its own services where it fails."""
    return bool(getattr(ctx, "station_started", False)) and not ctx.opts.no_systemd and not ctx.dry


def stop_station(ctx, timeout=120):
    """systemctl --user stop for the target and each unit, then confirm every one is inactive or failed.
    Returns the units not confirmed stopped ([] when all are). Never raises."""
    ctx.station_started = False
    try:
        for name in STATION_UNITS:
            qrun(["systemctl", "--user", "stop", name], timeout=timeout)
        after = unit_states(STATION_UNITS)
        if after is None:
            return ["systemctl --user did not answer"]
        still = ["%s %s" % (n, s) for n, s in zip(STATION_UNITS, after) if s not in STOPPED_STATES]
        ctx.report.step("stop", "station", "fail" if still else "done", ", ".join(still) or "stopped after a failure")
        return still
    except Exception as exc:  # noqa: BLE001 - the end state is shown whatever happens here
        return ["%s: %s" % (type(exc).__name__, exc)]


def end_stopped(ctx, rc, reason, title=STOPPED_TITLE, nothing_changed=False, state="failed", bundle=None):
    """The end of a run that did not finish (contract 10g): any failure, the self-test included, says to bring the
    stick back to Pat's laptop; a Cancel at the plan changed nothing and just says so. bundle=(kind, why[, kwargs])
    writes the diagnostic bundle (with this end state in its replay) and syncs it before the page shows the end."""
    events.fail_working(reason[:300])
    if nothing_changed:
        eject = "Nothing was changed. You can remove the stick: %s." % EJECT
        return events.final("stopped", title, reason, report=report_where(ctx), exit_code=rc, eject=eject)
    stop = station_to_stop(ctx)
    fin = {"state": state, "title": title, "reason": " ".join(p for p in (reason, STATION_STOPPED if stop else "",
                                                                           saved_line(ctx)) if p),
           "report": report_where(ctx), "exit_code": rc, "eject": EJECT_BACK}
    if bundle:
        diag_bundle(ctx, bundle[0], rc, bundle[1], final=fin, **(bundle[2] if len(bundle) > 2 else {}))
    if stop:                                 # after the bundle, so it saw the services as they were
        still = stop_station(ctx)
        if still:
            fin["reason"] = fin["reason"].replace(STATION_STOPPED, STATION_NOT_STOPPED % ", ".join(still))
        out("  %s" % (STATION_NOT_STOPPED % ", ".join(still) if still else STATION_STOPPED))
    out("\n%s. %s" % (title, saved_line(ctx)))
    return events.final(fin["state"], fin["title"], fin["reason"], report=fin["report"], exit_code=rc,
                        eject=fin["eject"])


def report_write(ctx, method, *args, **kw):
    """ctx.report.<method>(...) for an ending. When the report folder is on a stick that has gone away the write fails
    (OSError): later report writes then go to $SF_HOME/reports, once, so the ending still says what happened.
    Never raises."""
    rep = ctx.report
    for attempt in (1, 2):
        try:
            return getattr(rep, method)(*args, **kw)
        except Exception:  # noqa: BLE001 - an ending is never cut short by its own report
            if attempt == 2:
                return None
            if ctx.stick:
                prefix = ctx.stick.rstrip("/") + "/"
                rep.candidates = [c for c in rep.candidates if not (c + "/").startswith(prefix)]
            rep.dir = None
    return None


def page_meta(ctx):
    """The setup page's header: the box name and the app version from the stick's manifest."""
    version = None
    try:
        with open(manifest_path(ctx), "r", encoding="utf-8") as fh:
            version = json.load(fh).get("app_version")
    except (SetupError, OSError, ValueError, AttributeError):
        pass
    return {"box": socket.gethostname(), "app_version": version, "sfsetup": VERSION, "profile": ctx.opts.profile,
            "dry_run": bool(ctx.dry), "resume": bool(ctx.opts.resume), "preview": False}


_HANGUP = {"signal": None}                   # the signal that became the interrupt: SIGHUP or SIGTERM (None: Ctrl-C)


def interrupted_by():
    """Words for what interrupted setup, for the end text and the bundle's reason."""
    return {"SIGHUP": "the window was closed or the session ended",
            "SIGTERM": "setup was asked to stop"}.get(_HANGUP["signal"], "Ctrl-C")


def _detach_terminal():
    """After SIGHUP the terminal is gone: fds 1 and 2 go to /dev/null, so no later print (the end text, the bundle's
    progress lines) fails on a dead terminal."""
    try:
        fd = os.open(os.devnull, os.O_RDWR)
        try:
            os.dup2(fd, 1)
            os.dup2(fd, 2)
        finally:
            os.close(fd)
    except OSError:
        pass


def _after_the_first(signum, _frame):
    """Any later SIGHUP or SIGTERM: the shutdown is not cut short. A SIGHUP that follows a SIGTERM still means the
    terminal is gone, so the terminal is let go of."""
    if signum == signal.SIGHUP:
        _detach_terminal()


def _on_hangup(signum, _frame):
    """SIGHUP (a closed terminal) and SIGTERM (a logout, a kill) take the road Ctrl-C takes: a KeyboardInterrupt in the
    main thread, so the report, install.json, the diagnostic bundle and the resume hint are still written. Only the
    first one interrupts: the next ones (_after_the_first) cannot cut the shutdown short."""
    _HANGUP["signal"] = signal.Signals(signum).name
    for sig in (signal.SIGHUP, signal.SIGTERM):
        try:
            signal.signal(sig, _after_the_first)
        except (ValueError, OSError):
            pass
    if signum == signal.SIGHUP:
        _detach_terminal()
    raise KeyboardInterrupt


def install_hangup_handlers():
    """Route SIGHUP and SIGTERM to _on_hangup. Returns a function that puts the old handlers back. Only the main
    thread may set handlers: anywhere else (or without SIGHUP, as on Windows) nothing is changed."""
    old = {}
    _HANGUP["signal"] = None
    try:
        for sig in (signal.SIGHUP, signal.SIGTERM):
            old[sig] = signal.signal(sig, _on_hangup)
    except (ValueError, OSError, AttributeError):
        pass

    def restore():
        for sig, handler in old.items():
            try:
                signal.signal(sig, handler if handler is not None else signal.SIG_DFL)
            except (ValueError, OSError):
                pass
    return restore


def run(opts):
    sf_home = resolve_home(opts)
    paths = Paths(sf_home)
    restore = install_hangup_handlers()
    previous_setup_pid = os.environ.get("SF_SETUP_PID")
    try:
        lock = _lock(paths, opts.dry_run)
        if lock:
            os.environ["SF_SETUP_PID"] = str(os.getpid())
        try:
            return _run_locked(opts, sf_home, paths, lock)
        finally:
            if lock:
                lock.close()
    finally:
        if previous_setup_pid is None:
            os.environ.pop("SF_SETUP_PID", None)
        else:
            os.environ["SF_SETUP_PID"] = previous_setup_pid
        restore()


def _run_locked(opts, sf_home, paths, mutation_lock=None):
    state = State(paths.state_file, dry=opts.dry_run)
    resolve_options(opts, state)
    stick = os.path.abspath(opts.stick) if opts.stick else find_stick(state.get("stick"))
    if stick and (os.path.realpath(sf_home) + "/").startswith(os.path.realpath(stick) + "/"):
        raise SetupError("SF_HOME must not be on the stick (%s). Nothing is ever extracted on the stick." % sf_home)

    from .util import Ctx
    ctx = Ctx(opts, paths, stick)
    ctx.state = state
    ctx.report = Report(stick, paths, dry=opts.dry_run)
    ctx.pending, ctx.notes, ctx.facts = [], [], {}
    out("SprintForge setup %s  (%s, profile %s%s)" % (VERSION, utc_now(), opts.profile,
                                                     ", DRY RUN: nothing will change" if ctx.dry else ""))
    meta = page_meta(ctx)
    ctx.page_meta = meta
    window = {}
    ui = uiserver.start_for(opts, meta, out=out, info=window)
    ctx.report.install["window"] = window_record(window)        # which window opened and why (contract 10h)
    recorder = None
    if ui is None and not ctx.dry:
        # no page: keep its history anyway, so a diagnostic bundle can replay the run (prints nothing)
        recorder = events.record_only()
        events.emit("meta", **meta)
    try:
        sync_to_stick(ctx)
        return _run_bundled(ctx, opts, paths)
    finally:
        if mutation_lock:
            mutation_lock.close()  # release before the completed page lingers
        if ui:
            ui.linger()
            ui.stop()
        if recorder is not None and events.current() is recorder:
            events.uninstall()


def window_record(info):
    """install.json "window": {"kind": "gtk"|"browser"|"none", "reason": ...}, the words uiserver prints."""
    kind = info.get("kind") if info.get("kind") in ("gtk", "browser", "none") else "none"
    return {"kind": kind, "reason": str(info.get("reason") or "no setup window was started")[:300]}


# ------------------------------------------------------------------------------ field kit (contract 10f)
def sync_to_stick(ctx):
    """At the start of every run with the stick in: diagnostic bundles and tester feedback waiting on the
    box go to the stick first (marked .copied-to-stick on the box; nothing is deleted). Not in a dry run."""
    if ctx.dry or not ctx.stick:
        return None
    return diag.sync_pending(ctx.paths.root, ctx.paths.data, stick=ctx.stick, say=out)


def diag_bundle(ctx, kind, rc, reason=None, nothing_changed=False, tb=None, screens=True, final=None):
    """One diagnostic bundle per run (diag.py): on the box first, then on the stick. Never raises and never
    changes the run's exit code or messages. Not in a dry run, and not twice. `final` is the end state the page is
    about to show: the bundle's replay ends with it, though the bundle is written (and synced) before it."""
    if ctx.dry or getattr(ctx, "diag_done", False):
        return None
    ctx.diag_done = True
    try:
        history = events.history()
        if final:
            last = history[-1] if history else {"seq": 0, "t": 0}
            history = history + [dict(final, type="final", seq=int(last.get("seq") or 0) + 1, t=last.get("t") or 0)]
        light = kind == "setup-ok"
        out("")
        out("  Saving a diagnostic bundle for the laptop%s ..." % ("" if light else " (about a minute at most)"))
        report = getattr(ctx, "report", None)
        version = (report.install.get("app_version") if report else None) or \
            ((ctx.state.get("plan") or {}).get("app_version") if getattr(ctx, "state", None) else None)
        res = diag.make_bundle(kind, ctx.paths.root, reason=reason, exit_code=rc, phase=getattr(ctx, "phase", None),
                               app_version=version, profile=ctx.opts.profile, stick=ctx.stick, search_stick=False,
                               data_dir=ctx.paths.data, events_list=history,
                               meta=getattr(ctx, "page_meta", None), report_dir=getattr(report, "dir", None),
                               light=light, screens=screens and not light, box_first=not nothing_changed,
                               traceback_text=tb)
        add_report_selftest(ctx, res)
        if kind != "setup-ok" and hasattr(os, "sync"):
            os.sync()                        # on the stick before the page shows the end (contract 10g)
        if res.get("on_stick"):
            out("  Diagnostic bundle on the stick: reports/diag/%s" % res["name"])
        elif res.get("bundle"):
            out("  Diagnostic bundle on the box: %s (it goes to the stick at the next run with the stick in)"
                % uiplan.sf_home_display(res["bundle"]))
        else:
            out("  No diagnostic bundle could be written (%s)." % (res.get("error") or "no writable place"))
        return res
    except (Exception, KeyboardInterrupt):  # noqa: BLE001 - a bundle never breaks the run's ending
        return None


SELFTEST_FRAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.jpg$")     # what diag's allowlist takes in selftest/


def add_report_selftest(ctx, res):
    """When the run report is on the box (no writable stick), the bundle is what "Save logs to USB" carries to the
    laptop, so the report's selftest.json and selftest/*.jpg go into it, and its summary.json lists them (Codex
    review 2026-10-15). A report on the stick already holds them. Never raises."""
    try:
        rdir = getattr(getattr(ctx, "report", None), "dir", None)
        bundle = (res or {}).get("bundle")
        if not rdir or not bundle or not os.path.isdir(bundle):
            return []
        if ctx.stick:
            report_path = os.path.normcase(os.path.abspath(rdir))
            stick_path = os.path.normcase(os.path.abspath(ctx.stick))
            try:
                if os.path.commonpath((report_path, stick_path)) == stick_path:
                    return []
            except ValueError:  # separate Windows drives
                pass
        names = []
        if os.path.isfile(os.path.join(rdir, "selftest.json")):
            names.append("selftest.json")
        frames = os.path.join(rdir, "selftest")
        if os.path.isdir(frames):
            names += ["selftest/" + n for n in sorted(os.listdir(frames))
                      if SELFTEST_FRAME.match(n) and os.path.isfile(os.path.join(frames, n))]
        added = []
        for dest in [bundle] + ([res["on_stick"]] if res.get("on_stick") and res["on_stick"] != bundle else []):
            for rel in names:
                target = os.path.join(dest, *rel.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copyfile(os.path.join(rdir, *rel.split("/")), target)
            summary = os.path.join(dest, "summary.json")
            if names and os.path.isfile(summary):
                with open(summary, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                diag.cap_bundle(dest, data.setdefault("skipped", []))
                data["files"] = sorted(rel for rel in set(data.get("files") or []) | set(names)
                                       if os.path.isfile(os.path.join(dest, *rel.split("/"))))
                tmp = summary + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write(json.dumps(data, indent=2, sort_keys=True) + "\n")
                os.replace(tmp, summary)
            added = names
        return added
    except Exception:  # noqa: BLE001 - a bundle never breaks the run's ending
        return []


def _run_bundled(ctx, opts, paths):
    """_run, then the run's diagnostic bundle. Exit codes, messages and exceptions are exactly _run's."""
    ctx.phase, ctx.diag_outcome = "start", None
    try:
        rc = _run(ctx, opts, paths)
    except KeyboardInterrupt:
        diag_bundle(ctx, "setup-failed", 1, "Interrupted (%s) during %s" % (interrupted_by(), ctx.phase), screens=False)
        raise
    except Exception as exc:
        reason = "Unexpected error during %s: %s: %s" % (ctx.phase, type(exc).__name__, exc)
        tb = traceback.format_exc()
        # the traceback stays in the report; the person only sees one line (main)
        report_write(ctx, "event", "error", message=reason, traceback=tb)
        report_write(ctx, "finish", "failed", error=ctx.report.scrub(reason))
        try:
            end_stopped(ctx, 1, reason, bundle=("setup-failed", reason, {"tb": tb}))
        except Exception:  # noqa: BLE001 - the original error is what matters
            diag_bundle(ctx, "setup-failed", 1, reason)
        raise
    if ctx.diag_outcome == "skip" or ctx.dry:
        return rc
    if rc == 0:
        diag_bundle(ctx, "setup-ok", rc, "finished")
    else:
        diag_bundle(ctx, "setup-pending", rc, "root steps wait for the box owner: %s"
                    % ", ".join(p["step"] for p in getattr(ctx, "pending", []) or []))
    return rc


STICK_IO_ERRNOS = tuple(getattr(errno, name) for name in ("EIO", "ENODEV", "ENXIO", "ESHUTDOWN", "ENOMEDIUM",
                                                          "EREMOTEIO", "ESTALE") if hasattr(errno, name))


def stick_stopped_answering(ctx, exc):
    """True when an OSError during INSTALL is the stick going away: it can no longer be read as ours (unplugged, or
    its mount is stale), or an I/O error names a file on it (or no file at all). A full disk or a permission error
    on the box is not the stick's fault and stays what it is."""
    if not ctx.stick:
        return False
    if not is_our_stick(ctx.stick):
        return True
    name = str(getattr(exc, "filename", None) or "")
    return exc.errno in STICK_IO_ERRNOS and (not name or (name + "/").startswith(ctx.stick.rstrip("/") + "/"))


def install_guarded(ctx, f, m, needed, mpath):
    """phase_install, with a vanished stick told as what it is: the copy reads from the stick (stage.py), and its
    OSError would otherwise end as a Python error name."""
    try:
        phase_install(ctx, f, m, needed, mpath)
    except OSError as exc:
        if stick_stopped_answering(ctx, exc):
            raise SetupError("The stick stopped answering. Plug it in again and run: %s" % again_cmd(ctx.paths)) from exc
        raise


def _run(ctx, opts, paths):
    ctx.report.install.update({"sfsetup": VERSION, "options": {k: getattr(opts, k) for k in PERSISTED},
                               "resume": bool(opts.resume), "dry_run": bool(opts.dry_run)})
    try:
        ctx.phase = "probe"
        f = phase_probe(ctx)
        if opts.until == "probe":
            return _stopped(ctx, "probe")
        ctx.phase = "plan"
        m, needed, mpath = phase_plan(ctx, f)
        ctx.report.install.update({"app_version": m["app_version"], "commits": m.get("commits")})
        if opts.until == "plan":
            return _stopped(ctx, "plan")
        ctx.phase = "install"
        install_guarded(ctx, f, m, needed, mpath)
        if opts.until == "install":
            return _stopped(ctx, "install")
        ctx.phase = "verify"
        verified = phase_verify(ctx)
        if opts.until == "verify":
            if verified and verified[0]:
                verified[0].stop_all()
            return _stopped(ctx, "verify")
        ctx.phase = "selftest"
        phase_selftest(ctx, verified)
        ctx.phase = "launch"
        phase_launch(ctx, verified)
        if ctx.dry:
            out("\nDry run finished. Nothing was changed.")
            print_pending(ctx)
            events.final("dry", "Dry run finished", "This was the plan and a list of what setup would do. Nothing "
                         "was changed on this box.", exit_code=0,
                         eject="Nothing was changed. You can remove the stick: %s." % EJECT, focus="plan")
            return 0
        if opts.no_systemd:              # the foreground launch already wrote the report and the block
            return 5 if ctx.pending else 0
        ctx.report.finish("pending" if ctx.pending else "ok", pending=[p["step"] for p in ctx.pending])
        print_pending(ctx)
        out("\nSetup finished%s. Report: %s" % (" with root steps PENDING (see above)" if ctx.pending else "",
                                                ctx.report.dir or "-"))
        end_ok(ctx)
        return 5 if ctx.pending else 0
    except Pending as exc:
        ctx.report.finish("pending", reason=ctx.report.scrub(str(exc)), pending=[p["step"] for p in ctx.pending])
        out("\n%s" % exc)
        print_pending(ctx)
        out("SprintForge is installed; VERIFY and LAUNCH wait for the step above. Report: %s" % (ctx.report.dir or "-"))
        events.skip_waiting(("health", "selftest", "launch"), "waits for the box owner's step")
        diag_bundle(ctx, "setup-pending", 5, str(exc))
        events.final("pending", "Waiting on the box owner",
                     "%s Everything else is installed. After %s runs the commands in step 5, log in as the team and "
                     "run: %s" % (exc, rootsteps.OWNER, rootsteps.RESUME), report=report_where(ctx), exit_code=5,
                     eject="Everything is in %s, so it is safe to remove the stick: %s. The resume does not need it."
                           % (uiplan.sf_home_display(paths.root), EJECT), focus="owner")
        return 5
    except StopBeforeVerify as exc:
        ctx.report.finish("reboot-needed" if exc.reboot else "blocked", reason=str(exc))
        out("\n%s" % exc)
        print_pending(ctx)
        if exc.reboot:
            # `sudo reboot` only for a team that has sudo; a team without it restarts from the desktop power menu
            restart = "sudo reboot" if getattr(ctx, "root_sudo", None) in ("no-prompt", "password") \
                else rootsteps.REBOOT_NO_SUDO
            out("REBOOT NEEDED. With the box owner's OK:\n"
                "    eject the stick from the desktop (if it is still in)\n"
                "    %s\n"
                "Then log in again and run:\n"
                "    %s" % (restart, resume_cmd(paths)))
            events.skip_waiting(("health", "selftest", "launch"), "after the restart")
            diag_bundle(ctx, "setup-failed", 3, "reboot needed: %s" % exc)
            events.final("pending", "Waiting on the box owner: a restart is needed",
                         "%s With %s's OK, restart the box, log in as the team and run: %s"
                         % (exc, rootsteps.OWNER, resume_cmd(paths)), report=report_where(ctx), exit_code=3,
                         eject="Eject the stick before the restart: %s." % EJECT, focus="owner")
            return 3
        out("Setup stopped before VERIFY. Report this to the box owner (report: %s)." % (ctx.report.dir or "-"))
        events.skip_waiting(("health", "selftest", "launch"), "stopped before the health check")
        end_stopped(ctx, 1, "%s Report this to %s." % (exc, rootsteps.OWNER),
                    bundle=("setup-failed", "stopped before VERIFY: %s" % exc))
        return 1
    except UserAbort as exc:
        ctx.diag_outcome = "skip"            # a person said no: not a failure, nothing was changed
        ctx.report.finish("stopped-at-plan")
        out("\n%s" % exc)
        cancelled = "Nothing was changed" in str(exc)
        end_stopped(ctx, 4, "Cancel was chosen at the plan. Nothing was changed." if cancelled else str(exc),
                    title="Stopped", nothing_changed=True)
        return 4
    except KeyboardInterrupt:
        report_write(ctx, "finish", "interrupted")
        # the resume command only once the SSD copy of sfsetup exists; in PROBE and PLAN nothing is installed yet
        if os.path.exists(paths.sfsetup):
            carry_on = "Finished steps are kept; continue with: %s" % resume_cmd(paths)
        else:
            carry_on = "Run setup again from the stick: bash <stick>/setup.sh"
        end_stopped(ctx, 1, "Interrupted (%s). %s" % (interrupted_by(), carry_on),
                    bundle=("setup-failed", "Interrupted (%s) during %s" % (interrupted_by(), getattr(ctx, "phase", "?")),
                            {"screens": False}))
        raise
    except SelftestFailed as exc:
        ctx.report.event("error", message=str(exc))
        ctx.report.finish("selftest-failed", error=ctx.report.scrub(str(exc)))
        out("\nSELF-TEST FAILED: %s" % exc)
        have = bool(ctx.report.dir) and os.path.isfile(os.path.join(ctx.report.dir, "selftest.json"))   # absent when it could not run
        out("SprintForge is installed, but it did not pass its own short exam.%s"
            % (" The self-test result and its frames are in the report (selftest.json, selftest/)." if have else ""))
        anyway = selftest_anyway(paths)
        out(anyway)
        events.skip_waiting(("launch",), "the self-test did not pass")
        end_stopped(ctx, 6, "The self-test failed: %s. %s" % (exc, anyway), state="selftest-failed",
                    bundle=("selftest-failed", str(exc)))
        return 6
    except PortsTaken as exc:
        ctx.report.event("error", message=str(exc))
        ctx.report.finish("refused-ports", error=ctx.report.scrub(str(exc)))
        out("\nREFUSED (nothing was changed):\n  %s" % exc)
        if ctx.report.dir:
            out("Report: %s" % ctx.report.dir)
        end_stopped(ctx, 1, "A port SprintForge needs is taken, so nothing was installed. %s" % exc,
                    title=NOTHING_CHANGED_TITLE,
                    bundle=("setup-failed", "refused, port taken: %s" % exc, {"nothing_changed": True}))
        return 1
    except BudgetRefused as exc:
        ctx.report.event("error", message=str(exc))
        ctx.report.finish("refused-space", error=ctx.report.scrub(str(exc)))
        out("\nREFUSED (nothing was changed):\n  %s" % exc)
        if ctx.report.dir:
            out("Report: %s" % ctx.report.dir)
        # nothing was changed: the bundle goes straight to the stick when it can, like the report
        end_stopped(ctx, 1, "Not enough space, so nothing was installed. %s" % str(exc).replace("\n  ", " "),
                    title=NOTHING_CHANGED_TITLE,
                    bundle=("setup-failed", "refused, not enough space: %s" % exc, {"nothing_changed": True}))
        return 1
    except SetupError as exc:
        report_write(ctx, "event", "error", message=str(exc))
        report_write(ctx, "finish", "failed", error=ctx.report.scrub(str(exc)))
        out("\nFAILED: %s" % exc)
        if os.path.exists(paths.sfsetup):
            again = resume_cmd(paths)
            out("Fix that, then run:  %s" % again)
        else:
            again = "bash <stick>/setup.sh"
            out("Fix that, then run setup again:  %s" % again)
        if ctx.report.dir:
            out("Report: %s" % ctx.report.dir)
        end_stopped(ctx, 1, "%s Fix that, then run: %s" % (exc, again), bundle=("setup-failed", str(exc)))
        return 1


def resume_cmd(paths):
    return tilde(paths.sfsetup) + " resume"


def again_cmd(paths):
    """What to run to carry on: the SSD copy's resume once it exists, else setup from the stick again (nothing
    is installed yet in PROBE and PLAN, and the copy is the last thing install_self writes)."""
    return resume_cmd(paths) if os.path.exists(paths.sfsetup) else "bash <stick>/setup.sh"


def selftest_anyway(paths):
    """The end text of a failed self-test (exit 6): SprintForge is installed; how to run it anyway, how to redo setup
    without the test. Both commands exist: `sprintforge start --kiosk` and `sfsetup resume --skip-selftest`."""
    return ("SprintForge is installed. To run it anyway: %s . To redo setup without the test: %s --skip-selftest"
            % (sfctl_say(paths, "start --kiosk"), resume_cmd(paths)))


def _stopped(ctx, phase):
    ctx.diag_outcome = "skip"                # --until: a deliberate partial run (tests, Docker), not an ending
    pending = getattr(ctx, "pending", [])
    ctx.report.finish("stopped-after-" + phase, pending=[p["step"] for p in pending])
    print_pending(ctx)
    out("\nStopped after %s (--until). Continue with: %s" % (phase.upper(), resume_cmd(ctx.paths)))
    events.final("partial", "Paused after the %s phase" % phase,
                 "Stopped here as asked (--until %s). Continue with: %s" % (phase, resume_cmd(ctx.paths)),
                 report=report_where(ctx), exit_code=5 if pending else 0,
                 eject="To remove the stick: %s." % EJECT)
    return 5 if pending else 0


def main(argv=None):
    opts = build_parser().parse_args(argv)
    if opts.command == "version":
        print(VERSION)
        return 0
    if opts.command == "collect":       # works on a broken or half-done install; never raises
        return diag.collect_main(opts)
    if opts.ui_preview:
        return preview.main(opts, find_stick=find_stick)
    try:
        if opts.command == "ollama-preload":
            return preload.main(resolve_home(opts), model=opts.model)
        return run(opts)
    except AlreadyRunning:
        print(ALREADY_RUNNING_LINE)
        return EXIT_ALREADY_RUNNING
    except SetupError as exc:
        print("FAILED: %s" % exc)
        return 1
    except KeyboardInterrupt:
        again = main_again_cmd(opts)
        print("\nInterrupted (%s). %s (finished steps are kept)." % (
            interrupted_by(), ("Run %s to continue" % again) if again.endswith(" resume")
            else "Run setup again from the stick: %s" % again))
        return 1
    except Exception as exc:  # noqa: BLE001 - never a raw traceback; the bundle and the report hold it
        print("FAILED: %s: %s. Finished steps are kept; run: %s" % (type(exc).__name__, exc, main_again_cmd(opts)))
        return 1


def main_again_cmd(opts):
    """again_cmd for main(), which has no paths yet when the failure came before them: the stick's setup.sh then."""
    try:
        return again_cmd(Paths(resolve_home(opts)))
    except Exception:  # noqa: BLE001
        return "bash <stick>/setup.sh"
