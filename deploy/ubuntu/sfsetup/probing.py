"""PROBE: reuse the read-only probe (stick/probe.py) and boil it down to the facts setup needs."""
import importlib.util
import os
import sys

from . import events
from .util import SetupError, qrun

PLAIN = {"os": "the Ubuntu version", "cpu_ram": "the processor and memory", "disk": "disk space and the team's quota",
         "gpu": "the graphics card and its driver", "network": "the network", "ports": "the network ports",
         "tools": "the team account (sudo, linger)", "desktop": "the desktop and browser"}

# fallback when an older probe.py has no SECTIONS table of its own
SECTIONS = (("os", "os_info"), ("cpu_ram", "cpu_ram"), ("disk", "disks"), ("gpu", "gpu"),
            ("network", "network"), ("ports", "ports_and_services"), ("tools", "tools_and_user"),
            ("desktop", "desktop"))


def probe_candidates(stick, pkg_parent):
    """probe.py sits at the stick root, beside the SSD copy of sfsetup, or in deploy/ubuntu/stick (dev tree)."""
    out = []
    if stick:
        out.append(os.path.join(stick, "probe.py"))
    out += [os.path.join(pkg_parent, "probe.py"), os.path.join(pkg_parent, "stick", "probe.py")]
    return out


def load_probe(candidates):
    """Import probe.py without ever writing bytecode next to it (the stick stays exactly as built)."""
    for path in candidates:
        if os.path.isfile(path):
            spec = importlib.util.spec_from_file_location("sprintforge_probe", path)
            mod = importlib.util.module_from_spec(spec)
            before, sys.dont_write_bytecode = sys.dont_write_bytecode, True
            try:
                spec.loader.exec_module(mod)
            finally:
                sys.dont_write_bytecode = before
            mod.__sfsetup_path__ = path
            return mod
    raise SetupError("probe.py was not found (looked in %s)." % ", ".join(candidates))


def run_probe(mod, no_network=False, say=print, ports=None):
    """ports (ports.for_profile): the probe's busy check looks at the ports this profile will listen on, not the
    defaults in probe.py, which an older stick may still carry as 8443/8444 (2026-11-09)."""
    if ports:
        from . import ports as station_ports
        mod.OUR_PORTS_TCP = station_ports.tcp_ports(ports)
        mod.OUR_UDP_RANGE = (ports["SF_UDP_MIN"], ports["SF_UDP_MAX"])
    report = {"probe_version": getattr(mod, "PROBE_VERSION", "?"), "via": "sfsetup"}
    for key, fn in SECTIONS:
        if key == "network" and no_network:
            report[key] = {"skipped": "--no-network", "internet_ok": False, "reach": {}}
            events.emit("probe", key=key, state="done")
            continue
        if not hasattr(mod, fn):
            continue
        say("  probing %s ..." % key)
        events.emit("probe", key=key, state="working")
        events.activity("Checking this box: %s" % PLAIN.get(key, key))
        report[key] = mod.section(getattr(mod, fn))
        events.emit("probe", key=key, state="done")
    try:
        report["verdict"] = mod.verdict(report)
    except Exception as exc:  # noqa: BLE001 - the probe must never stop setup by itself
        report["verdict"] = ["verdict failed: %r" % exc]
    return report


def space(mod, disk):
    """{limit, used, left, has_quota, tool} in bytes, from the probe's own rule (quota_left)."""
    q = disk.get("quota") or {}
    if hasattr(mod, "quota_left") and "quota" in disk:
        limit, used, left = mod.quota_left(disk)
    else:                                    # an older probe: no quota section
        limit = getattr(mod, "QUOTA_BYTES", 80 * 10**9)
        used = disk.get("home_used_bytes") or 0
        left = limit - used
    return {"limit": limit, "used": used, "left": left, "has_quota": bool(q.get("has_quota")),
            "tool": q.get("tool"), "home_used": disk.get("home_used_bytes")}


def facts(probe, uname_r=None):
    """The handful of facts the plan, the budget and the root steps use."""
    g = probe.get("gpu") or {}
    o = probe.get("os") or {}
    p = probe.get("ports") or {}
    t = probe.get("tools") or {}
    d = probe.get("desktop") or {}
    smi = g.get("nvidia_smi") or None
    pkgs = g.get("driver_packages") or []
    dkms = g.get("dkms_status") or []
    return {
        "arch": o.get("arch"),
        "os_id": o.get("id"),
        "os_pretty": o.get("pretty_name"),
        "os_version": o.get("version_id"),
        "os_codename": o.get("version_codename"),
        "python": (o.get("system_python") or {}).get("probe_runs_on"),
        "kernel": uname_r or o.get("kernel"),
        "gpu_present": bool(g.get("expected_gpu_present")) or any("[10de:" in l for l in g.get("pci") or []),
        "nvidia_smi_ok": bool(smi),
        "driver_version": (smi or {}).get("driver_version"),
        "driver_major": g.get("driver_major"),
        "nvidia_cuda_apt_repo": list(g.get("nvidia_cuda_apt_repo") or []),
        "runfile_install": bool(g.get("runfile_install")),
        "driver_packages": [l.split()[0] for l in pkgs if l.strip()],
        "dkms_nvidia": any("nvidia" in l.lower() for l in dkms),
        "secure_boot": g.get("secure_boot"),
        "ubuntu_drivers_gpgpu": list(g.get("ubuntu_drivers_gpgpu") or []),
        "ubuntu_drivers_desktop": list(g.get("ubuntu_drivers_desktop") or []),
        "ufw_service": p.get("ufw_service"),
        "ufw_enabled": p.get("ufw_enabled"),
        "our_tcp_ports_busy": list(p.get("our_tcp_ports_busy") or []),
        "our_udp_range_busy": list(p.get("our_udp_range_busy") or []),
        "linger": (t.get("linger") or ""),
        "linger_self": t.get("linger_self_enable") or "unknown",
        "sudo_mode": t.get("sudo_mode"),
        "desktop_installed": bool(d.get("desktop_installed")),
        "graphical_session": bool(d.get("graphical_session_here")),
        "kiosk_browser": d.get("kiosk_browser"),
        "internet_ok": bool((probe.get("network") or {}).get("internet_ok")),
    }


def gpu_ready():
    """(ok, text): a working NVIDIA driver right now (re-checked after a reboot)."""
    rc, out, err = qrun(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"], timeout=20)
    if rc != 0 or not out:
        return False, (err or "nvidia-smi failed").splitlines()[0]
    line = out.splitlines()[0]
    try:
        major = int(line.split(",")[1].strip().split(".")[0])
    except (IndexError, ValueError):
        major = None
    return bool(major and major >= 570), line
