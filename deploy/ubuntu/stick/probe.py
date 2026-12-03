#!/usr/bin/env python3
"""SprintForge box probe. Read-only: it changes nothing on the box.

Run from the USB stick:  bash <stick>/probe.sh   (for example /run/media/<team>/SPRINTFORGE/probe.sh)
Writes reports/<host>-<UTC time>/probe.json and probe.txt back to the stick.

Privacy rules (shared box): it records totals only. It never records other
users' names, process command lines, environments or home folders. Ports in
use are listed without the process that owns them. The quota and the home
folder usage are this team's own totals (du -s and quota, numbers only).

Any python3 >= 3.8, stdlib only, and nothing removed in 3.12 to 3.14 (no
distutils, imp, pipes, cgi). The box is Ubuntu 26.04 per the instructor
(2026-10-13); the probe reads the release instead of assuming one.
"""
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

PROBE_VERSION = "2026-11-09.1"
GPU_PCI_ID = "10de:2d30"          # RTX PRO 2000 Blackwell
MIN_DRIVER_MAJOR = 570            # first branch with Blackwell support
# the box's ports (team range 8600-8699 since 2026-11-09; 8443/8444 sit in Team7's 8400-8499): HTTPS 8600, kiosk
# 8699, then the loopback services. sfsetup replaces both with its profile's ports before it probes (probing.run_probe).
OUR_PORTS_TCP = [8600, 8699, 38100, 38110, 38111, 38120, 38130, 11535]
OUR_UDP_RANGE = (8601, 8698)
QUOTA_BYTES = 80 * 10**9          # per-team quota the instructor gave (2026-10-13), for everything
RECORDINGS_RESERVE_BYTES = 25 * 10**9   # kept free for future recordings
FOOTPRINT_BUDGET_BYTES = 40 * 10**9     # most the install itself may take (contract 10e)
BROWSERS = ["firefox", "chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "xdg-open"]
NET_TARGETS = [
    "https://pypi.org/simple/pip/",
    "https://download.pytorch.org/whl/cu128/",
    "https://huggingface.co/api/models/TMElyralab/MuseTalk",
    "https://github.com/",
    "https://ollama.com/",
]


def run(cmd, timeout=15):
    """Run a command without a shell. Returns (rc, stdout, stderr); rc=None if missing."""
    exe = shutil.which(cmd[0])
    if not exe:
        return None, "", "not found"
    try:
        p = subprocess.run([exe] + cmd[1:], capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except subprocess.TimeoutExpired:
        return -1, "", "timeout"
    except Exception as exc:  # noqa: BLE001 - a probe must never crash
        return -2, "", repr(exc)


def read(path, limit=200000):
    try:
        with open(path, "r", errors="replace") as fh:
            return fh.read(limit)
    except Exception:
        return None


def section(fn):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        return {"error": repr(exc)}


def os_release():
    rel = {}
    for line in (read("/etc/os-release") or "").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            rel[k] = v.strip().strip('"')
    return rel


def ubuntu_release_url(codename):
    """The archive's Release file for the running release (never a hard-coded one)."""
    if codename and re.match(r"^[a-z]+$", codename):
        return "http://archive.ubuntu.com/ubuntu/dists/%s/Release" % codename
    return "http://archive.ubuntu.com/ubuntu/"


def os_info():
    rel = os_release()
    rc, kernel_pkgs, _ = run(["dpkg-query", "-W", "-f=${Package} ${Version} ${Status}\\n",
                              "linux-generic*", "linux-image-generic*"])
    rc2, default_target, _ = run(["systemctl", "get-default"])
    rc3, py_path, _ = run(["python3", "--version"])
    return {
        "id": rel.get("ID"),
        "pretty_name": rel.get("PRETTY_NAME"),
        "version_id": rel.get("VERSION_ID"),
        "version_codename": rel.get("VERSION_CODENAME") or rel.get("UBUNTU_CODENAME"),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "kernel_meta_packages": [l for l in kernel_pkgs.splitlines() if "install ok installed" in l][:10]
        if rc == 0 else [],
        "systemd_default_target": default_target if rc2 == 0 else None,
        "system_python": {"probe_runs_on": platform.python_version(),
                          "python3_on_path": py_path if rc3 == 0 else None},
        "hostname": socket.gethostname(),
        "uptime_hours": round(float((read("/proc/uptime") or "0 0").split()[0]) / 3600, 1),
        "unattended_upgrades_active": run(["systemctl", "is-active", "unattended-upgrades"])[1] or None,
        "reboot_required": os.path.exists("/var/run/reboot-required"),
    }


def cpu_ram():
    info = read("/proc/cpuinfo") or ""
    model = next((l.split(":", 1)[1].strip() for l in info.splitlines() if l.startswith("model name")), None)
    flags_line = next((l for l in info.splitlines() if l.startswith("flags")), "")
    flags = set(flags_line.split(":", 1)[1].split()) if ":" in flags_line else set()
    mem = {}
    for line in (read("/proc/meminfo") or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].rstrip(":") in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
            mem[parts[0].rstrip(":")] = round(int(parts[1]) / 1024 / 1024, 1)
    return {
        "cpu_model": model,
        "logical_cpus": os.cpu_count(),
        "avx2": "avx2" in flags,
        "avx512f": "avx512f" in flags,
        "avx_vnni": "avx_vnni" in flags,
        "mem_gib": mem,
        "swappiness": (read("/proc/sys/vm/swappiness") or "").strip() or None,
    }


# ------------------------------------------------------------------------------ disk, quota, home usage
_SIZE = re.compile(r"^(\d+(?:\.\d+)?)([KMGTP]?)\*?$", re.I)
_UNITS = {"": 1024, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4, "P": 1024**5}


def parse_quota_size(text):
    """A space value from `quota -s` (1234K, 78G, 15360, 4096*) in bytes. Plain numbers are 1 KiB blocks."""
    m = _SIZE.match((text or "").strip())
    if not m:
        return None
    return int(float(m.group(1)) * _UNITS[m.group(2).upper()])


def parse_quota_output(text):
    """The first filesystem line of `quota -s -w`: {used_bytes, soft_bytes, hard_bytes, limit_bytes}.
    None when the output names no filesystem (no quota set). Only numbers are kept: the header
    line, which names the user, is never stored."""
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[0] in ("Filesystem",) or line.startswith("Disk quotas"):
            continue
        used, soft, hard = (parse_quota_size(p) for p in parts[1:4])
        if used is None or soft is None or hard is None:
            continue
        limits = [x for x in (soft, hard) if x > 0]
        return {"used_bytes": used, "soft_bytes": soft, "hard_bytes": hard,
                "limit_bytes": min(limits) if limits else None}
    return None


def quota_info(home=None):
    """This user's own quota: `quota -s -w` when the quota tool exists, else df on $HOME."""
    home = home or os.path.expanduser("~")
    res = {"tool": None, "has_quota": False, "used_bytes": None, "limit_bytes": None}
    try:
        du = shutil.disk_usage(home)
        res["df_home"] = {"free_bytes": du.free, "total_bytes": du.total}
    except Exception as exc:  # noqa: BLE001
        res["df_home"] = {"error": repr(exc)}
    rc, out, err = run(["quota", "-s", "-w"], timeout=20)
    if rc is None:
        res["tool"] = "df"
        res["note"] = "no quota tool on this box: df on the home folder only"
        return res
    res["tool"] = "quota"
    parsed = parse_quota_output(out)
    if parsed:
        res.update(parsed)
        res["has_quota"] = bool(parsed.get("limit_bytes"))
    else:
        res["note"] = "quota reports no limit for this user" if rc == 0 else "quota exit %s" % rc
    return res


def du_bytes(path, timeout=180):
    """Total bytes of a folder (du -sk, totals only). None if unknown."""
    if not os.path.isdir(path):
        return 0
    rc, out, _ = run(["du", "-sk", path], timeout=timeout)
    if rc is None or not out:
        return None
    first = out.splitlines()[-1].split()
    return int(first[0]) * 1024 if first and first[0].isdigit() else None


def disks():
    out = {}
    home = os.path.expanduser("~")
    for label, path in (("home", home), ("opt", "/opt"), ("tmp", "/tmp"), ("root", "/")):
        try:
            du = shutil.disk_usage(path)
            out[label] = {"path": path if label != "home" else "~",
                          "free_gib": round(du.free / 2**30, 1), "total_gib": round(du.total / 2**30, 1)}
        except Exception as exc:  # noqa: BLE001
            out[label] = {"error": repr(exc)}
    out["quota"] = quota_info(home)
    out["home_used_bytes"] = du_bytes(home)
    sf = os.path.join(home, "sprintforge")
    out["sprintforge_bytes"] = du_bytes(sf) if os.path.isdir(sf) else 0
    out["budget"] = {"quota_bytes": QUOTA_BYTES, "recordings_reserve_bytes": RECORDINGS_RESERVE_BYTES,
                     "footprint_budget_bytes": FOOTPRINT_BUDGET_BYTES}
    return out


def quota_left(disk):
    """(limit, used, left) in bytes for the verdict and sfsetup: the real quota when one is set,
    else the instructor's 80 GB with the home folder's du total as the usage."""
    q = disk.get("quota") or {}
    limit = q.get("limit_bytes") or QUOTA_BYTES
    used = max(q.get("used_bytes") or 0, disk.get("home_used_bytes") or 0)
    return limit, used, limit - used


# ------------------------------------------------------------------------------ GPU
def gpu():
    res = {"pci": [], "nvidia_smi": None}
    rc, out, _ = run(["lspci", "-nn"])
    if rc == 0:
        for line in out.splitlines():
            if "NVIDIA" in line or "[10de:" in line or "VGA" in line or "Display" in line:
                res["pci"].append(line)
    res["expected_gpu_present"] = any(GPU_PCI_ID in l for l in res["pci"])
    rc, out, err = run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total,memory.used,"
                        "power.limit,temperature.gpu,pstate,compute_cap", "--format=csv,noheader"])
    if rc == 0 and out:
        f = [x.strip() for x in out.splitlines()[0].split(",")]
        keys = ["name", "driver_version", "memory_total", "memory_used", "power_limit", "temp_c", "pstate", "compute_cap"]
        res["nvidia_smi"] = dict(zip(keys, f))
        try:
            res["driver_major"] = int(f[1].split(".")[0])
        except Exception:
            res["driver_major"] = None
        # VRAM used by compute processes: totals only, never PIDs or names.
        rc2, apps, _ = run(["nvidia-smi", "--query-compute-apps=used_memory", "--format=csv,noheader,nounits"])
        used = [int(x) for x in apps.split() if x.strip().isdigit()] if rc2 == 0 else []
        res["compute_processes"] = {"count": len(used), "vram_mib_total": sum(used)}
    else:
        res["nvidia_smi_error"] = err or "nvidia-smi missing"
        res["driver_major"] = None
    res["driver_ok_for_blackwell"] = bool(res.get("driver_major") and res["driver_major"] >= MIN_DRIVER_MAJOR)
    rc, pkgs, _ = run(["dpkg-query", "-W", "-f=${Package} ${Version} ${Status}\\n",
                       "nvidia-driver-*", "linux-modules-nvidia-*", "nvidia-utils-*", "cuda-drivers*", "nvidia-open*",
                       "nvidia-headless-*"])
    res["driver_packages"] = [l for l in pkgs.splitlines() if "install ok installed" in l] if rc is not None else []
    res["nvidia_cuda_apt_repo"] = sorted(f for f in os.listdir("/etc/apt/sources.list.d")
                                         if "cuda" in f.lower() or "nvidia" in f.lower()) \
        if os.path.isdir("/etc/apt/sources.list.d") else []
    res["runfile_install"] = os.path.exists("/usr/bin/nvidia-uninstall")
    rc, dk, _ = run(["dkms", "status"])
    res["dkms_status"] = dk.splitlines() if rc == 0 else None
    rc, sb, err = run(["mokutil", "--sb-state"])
    res["secure_boot"] = sb if rc == 0 else ("unknown: " + (err or "mokutil missing"))
    # the drivers this release offers, read from ubuntu-drivers itself (no release is assumed)
    rc, ud, _ = run(["ubuntu-drivers", "list", "--gpgpu"], timeout=90)
    res["ubuntu_drivers_gpgpu"] = ud.splitlines()[:20] if rc == 0 else None
    rc, ud, _ = run(["ubuntu-drivers", "list"], timeout=90)
    res["ubuntu_drivers_desktop"] = ud.splitlines()[:20] if rc == 0 else None
    res["persistenced_active"] = run(["systemctl", "is-active", "nvidia-persistenced"])[1] or None
    res["dev_nvidia"] = [d for d in sorted(os.listdir("/dev")) if d.startswith("nvidia")]
    return res


def network():
    res = {"ips": [], "default_route": None, "reach": {}}
    rc, out, _ = run(["ip", "-o", "-4", "addr", "show"])
    if rc == 0:
        for line in out.splitlines():
            m = re.search(r"^\d+:\s+(\S+)\s+inet\s+(\S+)", line)
            if m and m.group(1) != "lo":
                res["ips"].append({"iface": m.group(1), "cidr": m.group(2)})
    rc, out, _ = run(["ip", "route", "show", "default"])
    res["default_route"] = out or None
    targets = NET_TARGETS + [ubuntu_release_url(os_release().get("VERSION_CODENAME"))]
    for url in targets:
        t0 = time.time()
        try:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "sprintforge-probe"})
            with urllib.request.urlopen(req, timeout=8) as r:
                res["reach"][url] = {"ok": True, "status": r.status, "ms": int((time.time() - t0) * 1000)}
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "code", None)
            res["reach"][url] = {"ok": code is not None and code < 500, "status": code,
                                 "error": None if code else type(exc).__name__}
    res["internet_ok"] = sum(1 for v in res["reach"].values() if v["ok"]) >= 4
    proxy = {k: ("set" if os.environ.get(k) else None) for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")}
    res["proxy_env"] = {k: v for k, v in proxy.items() if v}
    return res


def ufw_conf_enabled():
    """ENABLED= from /etc/ufw/ufw.conf (world-readable). The ufw unit is 'active' even when the
    firewall is off, so this is the reliable read without root. None when unreadable."""
    text = read("/etc/ufw/ufw.conf")
    if text is None:
        return None
    m = re.search(r"^\s*ENABLED\s*=\s*(\w+)", text, re.M)
    return (m.group(1).lower() == "yes") if m else None


def ports_and_services():
    res = {}
    rc, out, _ = run(["ss", "-H", "-ltnu"])  # without root, ss shows no owning process; that is intended
    listen = []
    if rc == 0:
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5:
                proto, local = parts[0], parts[4]
                port = local.rsplit(":", 1)[-1]
                if port.isdigit():
                    listen.append((proto, int(port), local.rsplit(":", 1)[0]))
    res["listening_ports"] = sorted({"%s/%d@%s" % (p, n, a) for p, n, a in listen})
    used = {n for _, n, _ in listen}
    res["our_tcp_ports_busy"] = [p for p in OUR_PORTS_TCP if p in used]
    res["our_udp_range_busy"] = sorted(n for p, n, _ in listen if p.startswith("udp") and OUR_UDP_RANGE[0] <= n <= OUR_UDP_RANGE[1])
    res["port_11434_in_use"] = 11434 in used
    oll = {"binary": shutil.which("ollama"), "system_service": run(["systemctl", "is-active", "ollama"])[1] or None}
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/version", timeout=3) as r:
            oll["api_version_11434"] = json.loads(r.read().decode()).get("version")
    except Exception:
        oll["api_version_11434"] = None
    res["existing_ollama"] = oll
    res["docker"] = {"binary": bool(shutil.which("docker")),
                     "service": run(["systemctl", "is-active", "docker"])[1] or None}
    res["ufw_service"] = run(["systemctl", "is-active", "ufw"])[1] or None
    res["ufw_enabled"] = ufw_conf_enabled()
    return res


# ------------------------------------------------------------------------------ desktop, browsers, webcam
def desktop():
    """Whether this box has a desktop, whether this terminal is inside one, and which browsers exist.
    Reads only this session's own environment and system-wide files; never lists other sessions."""
    env = os.environ
    session_type = env.get("XDG_SESSION_TYPE") or None
    rc, target, _ = run(["systemctl", "get-default"])
    dm = run(["systemctl", "is-active", "display-manager"])[1] or None
    session_files = 0
    for d in ("/usr/share/xsessions", "/usr/share/wayland-sessions"):
        if os.path.isdir(d):
            session_files += len([n for n in os.listdir(d) if n.endswith(".desktop")])
    found = {n: bool(shutil.which(n)) for n in BROWSERS}
    snaps = {n: os.path.exists("/snap/bin/" + n) for n in ("firefox", "chromium")}
    video = sorted(d for d in os.listdir("/dev") if re.match(r"^video\d+$", d)) if os.path.isdir("/dev") else []
    cams = 0
    if os.path.isdir("/sys/class/video4linux"):
        for d in os.listdir("/sys/class/video4linux"):
            idx = read("/sys/class/video4linux/%s/index" % d)
            if (idx or "0").strip() == "0":        # each camera exposes one index-0 capture node
                cams += 1
    graphical = bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY") or session_type in ("x11", "wayland"))
    return {
        "graphical_session_here": graphical,
        "session_type": session_type,
        "current_desktop": env.get("XDG_CURRENT_DESKTOP") or None,
        "default_target": target if rc == 0 else None,
        "display_manager": dm,
        "session_files": session_files,
        "desktop_installed": bool(target == "graphical.target" or dm == "active" or session_files),
        "browsers": found,
        "snap_browsers": snaps,
        "kiosk_browser": next((n for n in ("firefox", "chromium", "chromium-browser", "google-chrome",
                                           "google-chrome-stable") if found.get(n) or snaps.get(n)), None),
        "video_nodes": len(video),
        "webcams": cams,
    }


# ------------------------------------------------------------------------------ tools, sudo, linger
def pkcheck_self(action):
    """polkit's answer for this process, read-only: yes, needs-password, no or unknown."""
    rc, _, _ = run(["pkcheck", "--action-id", action, "--process", str(os.getpid())], timeout=10)
    return {0: "yes", 1: "no", 2: "needs-password"}.get(rc, "unknown")


def tools_and_user():
    names = ["python3", "python3.11", "python3.12", "python3.13", "python3.14", "gcc", "make", "zstd", "sox",
             "ffmpeg", "curl", "git", "tar", "gzip", "openssl", "Xorg", "aplay", "arecord", "pactl", "uv", "nvcc",
             "quota", "du", "loginctl", "pkcheck", "ubuntu-drivers"]
    found = {n: bool(shutil.which(n)) for n in names}
    rc, pyv, _ = run(["python3", "--version"])
    rc_venv, _, _ = run(["python3", "-c", "import ensurepip, venv"])
    groups = run(["id", "-nG"])[1].split()
    rc_sudo, _, _ = run(["sudo", "-n", "true"], timeout=5)
    rc_ver, sudo_ver, _ = run(["sudo", "--version"], timeout=5)
    in_admin = any(g in groups for g in ("sudo", "admin", "wheel"))
    if rc_sudo is None:
        sudo_mode = "missing"
    elif rc_sudo == 0:
        sudo_mode = "no-prompt"
    elif in_admin:
        sudo_mode = "password"
    else:
        sudo_mode = "none"
    linger = run(["loginctl", "show-user", os.environ.get("USER", ""), "-p", "Linger"])[1]
    user_systemd = run(["systemctl", "--user", "is-system-running"])[1] or None
    sound = read("/proc/asound/cards")
    drm = []
    if os.path.isdir("/sys/class/drm"):
        for d in sorted(os.listdir("/sys/class/drm")):
            st = read("/sys/class/drm/%s/status" % d)
            if st:
                drm.append("%s=%s" % (d, st.strip()))
    return {
        "commands": found,
        "python3_version": pyv or None,
        "python3_venv_module": rc_venv == 0,
        "in_groups": {g: (g in groups) for g in ("sudo", "admin", "wheel", "video", "render", "audio", "docker")},
        "sudo_without_password_prompt": rc_sudo == 0,
        "sudo_mode": sudo_mode,
        "sudo_flavor": (sudo_ver.splitlines() or [""])[0][:40] if rc_ver == 0 else None,
        "linger": linger or None,
        "linger_self_enable": pkcheck_self("org.freedesktop.login1.set-self-linger"),
        "user_systemd": user_systemd,
        "sound_cards": [l.strip() for l in (sound or "").splitlines() if l.strip()][:10],
        "display_connectors": drm,
        "graphical_session_present": bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
        "existing_sprintforge": {
            "home_install": os.path.isdir(os.path.expanduser("~/sprintforge")),
            "opt_install": os.path.isdir("/opt/sprintforge"),
            "version": (read(os.path.expanduser("~/sprintforge/state/version")) or "").strip() or None,
        },
    }


def gb(n):
    return "%.1f GB" % ((n or 0) / 1e9)


def verdict(r):
    g, n, p, t = r["gpu"], r["network"], r["ports"], r["tools"]
    o, d, desk = r.get("os") or {}, r.get("disk") or {}, r.get("desktop") or {}
    items = []

    def add(ok, text):
        items.append(("OK  " if ok else "TODO") + "  " + text)

    items.append("INFO  %s (%s), system python %s" % (o.get("pretty_name"), o.get("version_codename"),
                                                     (o.get("system_python") or {}).get("probe_runs_on")))
    add(g.get("expected_gpu_present"), "GPU %s (RTX PRO 2000 Blackwell) on the PCI bus" % GPU_PCI_ID)
    if g.get("nvidia_smi"):
        add(g.get("driver_ok_for_blackwell"), "NVIDIA driver %s (need %d or newer)" % (g["nvidia_smi"]["driver_version"], MIN_DRIVER_MAJOR))
    else:
        add(False, "NVIDIA driver not working (nvidia-smi failed): ask the server administrator or IT (setup prints the commands)")
    if g.get("nvidia_cuda_apt_repo") or g.get("runfile_install"):
        add(False, "Driver came from NVIDIA's own repo or a .run file: stop and ask IT before touching it")
    add(n.get("internet_ok"), "Internet reachable from the box (PyPI, PyTorch, Hugging Face, GitHub, Ollama, Ubuntu)")
    add(not p.get("our_tcp_ports_busy"), "Our TCP ports free (busy: %s)" % (p.get("our_tcp_ports_busy") or "none"))
    add(not p.get("our_udp_range_busy"), "Our WebRTC UDP range %d-%d free" % OUR_UDP_RANGE)
    other = p.get("existing_ollama", {})
    if other.get("binary") or other.get("api_version_11434"):
        items.append("NOTE  Another Ollama exists (version %s). We run our own on 11535 and never touch it." % other.get("api_version_11434"))
    if "quota" in d:
        limit, used, left = quota_left(d)
        q = d.get("quota") or {}
        src = "quota" if q.get("has_quota") else "no quota set, using the instructor's 80 GB"
        add(left >= FOOTPRINT_BUDGET_BYTES + RECORDINGS_RESERVE_BYTES,
            "Team space: %s used of %s (%s), %s left; the install takes up to %s and %s stays free for recordings"
            % (gb(used), gb(limit), src, gb(left), gb(FOOTPRINT_BUDGET_BYTES), gb(RECORDINGS_RESERVE_BYTES)))
    add(t["commands"].get("python3"), "python3 present (%s)" % t.get("python3_version"))
    sudo = t.get("sudo_mode")
    items.append("INFO  sudo: %s" % {"no-prompt": "works without a prompt",
                                     "password": "in an admin group (sudo asks for the team password)",
                                     "none": "not available: setup lists root steps for the server administrator or IT",
                                     "missing": "not installed: setup lists root steps for the server administrator or IT"}.get(sudo, sudo))
    linger_on = (t.get("linger") or "").endswith("yes")
    items.append("INFO  Linger: %s" % ("on" if linger_on else
                                       "off; the team can turn it on itself" if t.get("linger_self_enable") == "yes" else
                                       "off (optional: services then run while the team is logged in)"))
    add(t["commands"].get("zstd"), "zstd present (not required: the stick ships .tar.gz)")
    add(t["commands"].get("gcc"), "gcc present (only needed for torch.compile, a flagged upgrade)")
    if desk:
        items.append("INFO  Desktop: %s; this terminal %s a desktop session; kiosk browser: %s; webcams: %s"
                     % ("installed" if desk.get("desktop_installed") else "not found",
                        "is in" if desk.get("graphical_session_here") else "is not in",
                        desk.get("kiosk_browser") or ("xdg-open" if (desk.get("browsers") or {}).get("xdg-open") else "none"),
                        desk.get("webcams")))
    items.append("INFO  Secure Boot: %s" % g.get("secure_boot"))
    items.append("INFO  Kernel %s, default target %s" % (o.get("kernel"), o.get("systemd_default_target")))
    items.append("INFO  Display connectors: %s" % (", ".join(t.get("display_connectors") or []) or "none found"))
    items.append("INFO  ufw: service %s, firewall %s" % (p.get("ufw_service"), {True: "on", False: "off"}.get(p.get("ufw_enabled"), "unknown")))
    return items


SECTIONS = (("os", os_info), ("cpu_ram", cpu_ram), ("disk", disks), ("gpu", gpu), ("network", network),
            ("ports", ports_and_services), ("tools", tools_and_user), ("desktop", desktop))


def main():
    stick = os.path.dirname(os.path.abspath(__file__))
    started = time.time()
    report = {"probe_version": PROBE_VERSION, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "python": sys.version.split()[0]}
    for key, fn in SECTIONS:
        print("probing %s ..." % key, flush=True)
        report[key] = section(fn)
    report["seconds"] = round(time.time() - started, 1)
    try:
        report["verdict"] = verdict(report)
    except Exception as exc:  # noqa: BLE001
        report["verdict"] = ["verdict failed: %r" % exc]

    host = re.sub(r"[^A-Za-z0-9_-]", "_", socket.gethostname())[:40] or "box"
    outdir = os.path.join(stick, "reports", "%s-%s" % (host, time.strftime("%Y%m%d-%H%M%S", time.gmtime())))
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "probe.json"), "w") as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
    lines = ["SprintForge box probe %s  (%s, %.1f s)" % (PROBE_VERSION, report["utc"], report["seconds"]), ""]
    lines += report["verdict"]
    with open(os.path.join(outdir, "probe.txt"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print("\nSaved to %s" % outdir)
    print("Nothing on the box was changed. Eject the stick from the desktop (or: sync, then unmount) before pulling it.")


if __name__ == "__main__":
    main()
