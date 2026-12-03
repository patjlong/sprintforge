"""INSTALL (j): the only steps that need root. The team profile may have no sudo (contract 10e): the
instructor is present at installs and pre-installs the foundational software. So:

- A step that is already satisfied is skipped and never needs sudo.
- Setup never runs sudo by default (2026-10-19). Only with --use-sudo, and when sudo works for this user,
  setup runs the step itself, printed right before it runs, after an apt simulation that must show no
  removal and no kernel image.
- Otherwise the step becomes PENDING: setup prints a short "Ask the server administrator or IT to run:" block with
  the exact commands and carries on with everything that does not depend on it. Only a missing GPU
  driver stops the run before VERIFY; the run then ends PENDING, not FAILED.

Steps, in order:
  1. NVIDIA driver, only if no working 570+ driver exists. The branch comes from `ubuntu-drivers list`
     on the running release (never a hard-coded release): the desktop flavour (-open) when the box
     has a desktop, else the headless --gpgpu flavour (-server-open) plus its nvidia-utils.
  2. apt packages zstd sox build-essential (none of them is needed by the floor).
  3. linger, opt-in (--with-optional-root-steps): `loginctl enable-linger` for the team itself when polkit
     allows it, else sudo. By default it stays off: SprintForge stops when the team logs out, which frees
     the GPU for other teams.
  4. ufw rules for the edge's HTTPS port and the WebRTC UDP range, only if the firewall is on (LAN laptops need
     them): 8600/tcp and 8601:8698/udp on the box (team range, 2026-11-09), 8443/tcp and 50000:50199/udp on laptop8g.
  5. a reboot, only after a driver install, and only with the box owner's OK.
Setup only adds: it never removes packages, never changes swap, and never turns ufw on or off.
"""
import getpass
import os
import re

from . import events
from . import ports as station_ports
from .util import SetupError, qrun

OWNER = "the server administrator or IT"
MIN_DRIVER_MAJOR = 570
BASE_PACKAGES = ["zstd", "sox", "build-essential"]
UFW_RULES = [("8443/tcp", "SprintForge edge HTTPS"), ("50000:50199/udp", "SprintForge WebRTC media")]   # laptop8g


def ufw_rules(profile=None):
    """[(rule, comment)] for the profile's edge port and UDP range (ports.for_profile)."""
    p = station_ports.for_profile(profile)
    return [("%d/tcp" % p["SF_EDGE_PORT"], "SprintForge edge HTTPS"),
            ("%d:%d/udp" % (p["SF_UDP_MIN"], p["SF_UDP_MAX"]), "SprintForge WebRTC media")]
APT_LOCK = "DPkg::Lock::Timeout=600"
APT_ENV = {"LC_ALL": "C", "LANG": "C"}
RESUME = "~/sprintforge/tools/sfsetup resume"
NVIDIA_PROC_VERSION = "/proc/driver/nvidia/version"      # exists while the NVIDIA kernel module is loaded
LINGER_OFF = "Linger is off: SprintForge stops when the team logs out, which frees the GPU for other teams."
# a team without sudo cannot type `sudo reboot`; the desktop's own power menu needs no password (2026-10-19)
REBOOT_NO_SUDO = "Restart the box from the desktop power menu (top right), or ask the server administrator"
NO_GPU_ANSWERS = ("The NVIDIA module is loaded but no GPU answers. On an RTX PRO 2000 (Blackwell) this usually means "
                  "the closed driver flavour; ask IT for the -open flavour (for example nvidia-driver-580-open).")
SECURE_BOOT_BLOCKS = "Secure Boot blocks the NVIDIA module; ask IT to enroll its key"


# ------------------------------------------------------------------------------ apt simulation
def parse_apt_sim(text):
    """Read `apt-get -s install ...` output. ok is False on any Remv/Purg line, any
    'Inst linux-image' line, or an apt error line."""
    res = {"install": [], "upgrade": [], "remove": [], "kernel_images": [], "errors": []}
    for raw in (text or "").splitlines():
        line = raw.strip()
        parts = line.split()
        if line.startswith("Inst ") and len(parts) > 1:
            pkg = parts[1]
            if len(parts) > 2 and parts[2].startswith("["):
                res["upgrade"].append(pkg)
            else:
                res["install"].append(pkg)
            if pkg.startswith("linux-image"):
                res["kernel_images"].append(pkg)
        elif (line.startswith("Remv ") or line.startswith("Purg ")) and len(parts) > 1:
            res["remove"].append(parts[1])
        elif line.startswith("E: "):
            res["errors"].append(line)
    reasons = []
    if res["remove"]:
        reasons.append("it would remove %s" % ", ".join(res["remove"]))
    if res["kernel_images"]:
        reasons.append("it would install a kernel image (%s)" % ", ".join(res["kernel_images"]))
    if res["errors"]:
        reasons.append("apt reported: %s" % " | ".join(res["errors"][:3]))
    res["ok"] = not reasons
    res["reasons"] = reasons
    return res


def simulate(ctx, args, label):
    """Unprivileged dry run of an install. Returns the parsed simulation; sim["ok"] says if it is safe."""
    env = dict(os.environ)
    env.update(APT_ENV)
    rc, out, err = ctx.run(["apt-get", "-s", "install"] + list(args), capture=True, check=False,
                           readonly=True, env=env, show=not ctx.dry)
    sim = parse_apt_sim(out + "\n" + err)
    if rc != 0 and sim["ok"]:
        sim["ok"] = False
        sim["reasons"].append("apt-get -s exited %s" % rc)
    summary = "%d new, %d upgraded, %d removed" % (len(sim["install"]), len(sim["upgrade"]), len(sim["remove"]))
    ctx.say("  simulation for %s: %s (%s)" % (label, "OK" if sim["ok"] else "NOT SAFE: " + "; ".join(sim["reasons"]),
                                              summary))
    return sim


# ------------------------------------------------------------------------------ driver decision
_DRV_PKG = re.compile(r"^(nvidia-headless-no-dkms|nvidia-driver|linux-modules-nvidia|nvidia-utils|"
                      r"libnvidia-compute|nvidia-dkms)-(\d+)")
_LIST_LINE = re.compile(r"^(nvidia-driver-(\d+)(-server)?(-open)?)\b")
_PROVIDED = re.compile(r"kernel modules provided by ([A-Za-z0-9.+-]+)")


def nvidia_module_loaded():
    """True while /proc/driver/nvidia/version exists: the kernel module is loaded (whether or not a GPU answers)."""
    return os.path.exists(NVIDIA_PROC_VERSION)


def secure_boot_on(f):
    """The probe's `mokutil --sb-state` text says Secure Boot is enabled."""
    return "secureboot enabled" in str(f.get("secure_boot") or "").lower()


def decide_driver(f, no_driver=False):
    """The driver decision table. Returns (action, reason); action is one of
    skip | ok | stop | reboot | install."""
    if no_driver:
        return "skip", "--no-driver given: the driver step is left out"
    major = f.get("driver_major")
    if f.get("nvidia_smi_ok") and major and major >= MIN_DRIVER_MAJOR:
        return "ok", "NVIDIA driver %s works (570 or newer), nothing to do" % f.get("driver_version")
    if f.get("nvidia_cuda_apt_repo"):
        return "stop", ("NVIDIA's own CUDA apt repo is configured (%s). IT owns this driver: report it, "
                        "do not install over it." % ", ".join(f["nvidia_cuda_apt_repo"]))
    if f.get("runfile_install"):
        return "stop", "The driver was installed from NVIDIA's .run file. Report it to IT; apt must not touch it."
    if f.get("nvidia_smi_ok") and major and major < MIN_DRIVER_MAJOR:
        return "stop", ("Driver %s works but is older than 570 (no Blackwell support). Replacing it removes "
                        "packages, which setup never does. Ask IT to upgrade it." % f.get("driver_version"))
    pending = []
    for name in f.get("driver_packages") or []:
        m = _DRV_PKG.match(name)
        if m and int(m.group(2)) >= MIN_DRIVER_MAJOR:
            pending.append(name)
    if pending:
        # nvidia-smi fails although a driver package is installed: a restart only helps when the module is not
        # loaded and nothing blocks it from loading (2026-10-19)
        if nvidia_module_loaded():
            return "stop", NO_GPU_ANSWERS
        if secure_boot_on(f) and f.get("dkms_nvidia"):
            return "stop", SECURE_BOOT_BLOCKS
        return "reboot", ("Driver packages are installed (%s) but the driver is not loaded yet. A reboot "
                          "(box owner's OK) loads it." % ", ".join(pending[:4]))
    if f.get("dkms_nvidia"):
        return "stop", "A DKMS-built NVIDIA module is present but not working. Report it to IT before any install."
    if not f.get("gpu_present"):
        return "stop", "No NVIDIA GPU was found on the PCI bus (lspci). Check the box before any driver work."
    return "install", "No working NVIDIA driver. Install one from Ubuntu for this release (Canonical-signed modules, no DKMS)."


def best_branch(lines, server):
    """(branch, modules package) of the newest 570+ open-module driver in `ubuntu-drivers list` output.
    server=True wants the -server-open flavour (headless --gpgpu), else the desktop -open flavour."""
    best = (None, None)
    for line in lines or []:
        m = _LIST_LINE.match(line.strip())
        if not m or not m.group(4) or bool(m.group(3)) != bool(server):
            continue
        branch = int(m.group(2))
        if branch < MIN_DRIVER_MAJOR or (best[0] and branch <= best[0]):
            continue
        pm = _PROVIDED.search(line)
        best = (branch, pm.group(1) if pm else None)
    return best


def driver_plan(f):
    """The commands for this box and release. Desktop boxes get the desktop driver (it also drives the
    display); a headless box gets --gpgpu plus nvidia-utils. sim_pkgs is empty when the branch or its
    prebuilt signed modules are unknown: setup then never runs the install itself."""
    desktop = bool(f.get("desktop_installed"))
    lines = f.get("ubuntu_drivers_desktop") if desktop else f.get("ubuntu_drivers_gpgpu")
    branch, modules = best_branch(lines, server=not desktop)
    plan = {"desktop": desktop, "branch": branch, "modules": modules}
    if desktop:
        plan["spec"] = "nvidia:%d-open" % branch if branch else None
        plan["list"] = ["ubuntu-drivers", "list"]
        plan["install"] = ["ubuntu-drivers", "install"] + ([plan["spec"]] if branch else [])
        plan["extra"] = []
        plan["sim_pkgs"] = (["nvidia-driver-%d-open" % branch, modules] if branch and modules else [])
    else:
        plan["spec"] = "nvidia:%d-server-open" % branch if branch else None
        plan["list"] = ["ubuntu-drivers", "list", "--gpgpu"]
        plan["install"] = ["ubuntu-drivers", "install", "--gpgpu"] + ([plan["spec"]] if branch else [])
        plan["extra"] = [["apt-get", "install", "-y", "--no-install-recommends", "nvidia-utils-%d-server" % branch]] \
            if branch else []
        plan["sim_pkgs"] = (["nvidia-headless-no-dkms-%d-server-open" % branch, "nvidia-utils-%d-server" % branch, modules]
                            if branch and modules else [])
    return plan


def driver_owner_commands(plan, team_sudo=False):
    """The driver commands for the box owner. The last line is the restart: `sudo reboot` only for a team that has
    sudo, else the desktop power menu (a team without sudo cannot type it)."""
    out = ["sudo " + " ".join(plan["install"])]
    if plan["extra"]:
        out += ["sudo " + " ".join(cmd) for cmd in plan["extra"]]
    elif not plan["desktop"] and not plan["branch"]:
        out.append("sudo apt-get install -y nvidia-utils-<branch>-server   (the branch ubuntu-drivers picked)")
    out.append("sudo reboot" if team_sudo else REBOOT_NO_SUDO)
    return out


# ------------------------------------------------------------------------------ checks
def user_name():
    return os.environ.get("USER") or getpass.getuser()


def missing_packages(pkgs):
    if not pkgs:
        return []
    rc, out, _ = qrun(["dpkg-query", "-W", "-f=${Package} ${Status}\n"] + list(pkgs))
    if rc is None:
        return list(pkgs)
    have = {l.split()[0] for l in out.splitlines() if l.strip().endswith("install ok installed")}
    return [p for p in pkgs if p not in have]


def linger_on():
    rc, out, _ = qrun(["loginctl", "show-user", user_name(), "-p", "Linger"])
    if rc is None:
        return None
    return out.strip() == "Linger=yes"


def ufw_service_active():
    rc, out, _ = qrun(["systemctl", "is-active", "ufw"])
    return rc is not None and out.strip() == "active"


def firewall_on(f):
    """The probe's read of /etc/ufw/ufw.conf (ENABLED=yes); the unit state only when that is unreadable."""
    conf = f.get("ufw_enabled")
    if conf is not None:
        return bool(conf)
    return ufw_service_active()


def ufw_missing_rules(status_text, rules=None):
    """Rules (default UFW_RULES) that `ufw status` does not show yet. Returns None if ufw is inactive."""
    if "Status: active" not in (status_text or ""):
        return None
    have = {l.split()[0] for l in status_text.splitlines() if l.strip() and not l.startswith(("Status", "To", "--"))}
    return [(rule, why) for rule, why in (UFW_RULES if rules is None else rules) if rule not in have]


def can_sudo():
    """'no-prompt' when sudo works without a prompt, 'password' when the user is in an admin group (sudo
    will ask for the team password), 'none' otherwise."""
    rc, _, _ = qrun(["sudo", "-n", "true"], timeout=10)
    if rc == 0:
        return "no-prompt"
    if rc is None:
        return "none"
    _, groups, _ = qrun(["id", "-nG"])
    return "password" if set(groups.split()) & {"sudo", "admin", "wheel"} else "none"


def sudo_mode(opts):
    return "off" if getattr(opts, "no_sudo", False) else can_sudo()


def optional_root_steps_wanted(opts):
    """The apt packages, linger through sudo and the ufw rules for LAN laptops are not needed by the floor or by
    the box's own screen. A first install leaves them alone (no password prompt, no apt on a shared box, no step
    for the box owner) unless --with-optional-root-steps asks for them (2026-10-19)."""
    return bool(getattr(opts, "with_optional_root_steps", False))


def assess(f, opts):
    """Read-only look at every root step. Used by PLAN, and again by INSTALL right before acting."""
    action, reason = decide_driver(f, no_driver=opts.no_driver)
    return {
        "packages": list(BASE_PACKAGES),
        "missing_packages": missing_packages(BASE_PACKAGES),
        "linger": None if opts.no_systemd else linger_on(),
        "linger_self": f.get("linger_self") or "unknown",
        "firewall_on": firewall_on(f),
        "driver": (action, reason),
        "driver_plan": driver_plan(f) if action == "install" else None,
        "sudo": sudo_mode(opts),
    }


def describe(a, opts):
    """The ROOT STEPS list for the plan, as printable lines."""
    lines = []
    sudo = a["sudo"]
    who = {"no-prompt": "setup runs it with sudo", "password": "setup runs it with sudo (asks for the team password)",
           "none": "PENDING: no sudo here, setup prints the commands for %s" % OWNER,
           "off": "PENDING: setup does not run sudo (the default), it prints the commands for %s" % OWNER}[sudo]
    action, reason = a["driver"]
    if action == "install":
        plan = a["driver_plan"]
        lines.append("  1. NVIDIA driver: INSTALL (%s) - %s" % (plan["spec"] or "the driver ubuntu-drivers picks", who))
        for cmd in driver_owner_commands(plan, team_sudo=sudo in ("no-prompt", "password")):
            lines.append("       " + cmd)
        if plan["sim_pkgs"] and sudo in ("no-prompt", "password"):
            lines.append("       (first: apt-get -s install %s, no root; any Remv or Inst linux-image stops it)"
                         % " ".join(plan["sim_pkgs"]))
    elif action == "stop":
        lines.append("  1. NVIDIA driver: PENDING for IT - %s" % reason)
    elif action == "reboot":
        lines.append("  1. NVIDIA driver: REBOOT needed - %s" % reason)
    else:
        lines.append("  1. NVIDIA driver: %s - %s" % (action.upper(), reason))
    if a["missing_packages"] and not optional_root_steps_wanted(opts):
        lines.append("  2. apt packages: OPTIONAL, not installed today - %s (no sudo, nothing for %s now)"
                     % (" ".join(a["missing_packages"]), OWNER))
        lines.append("       none of them is needed by the floor; only later upgrades use them (--with-optional-root-steps)")
    elif a["missing_packages"]:
        have = [p for p in a["packages"] if p not in a["missing_packages"]]
        lines.append("  2. apt packages: ADD %s - %s%s" % (" ".join(a["missing_packages"]), who,
                                                          ("   (already there: %s)" % " ".join(have)) if have else ""))
        lines.append("       none of them is needed by the floor; the install goes on without them")
    else:
        lines.append("  2. apt packages: SKIP - %s already installed" % " ".join(a["packages"]))
    if opts.no_systemd:
        lines.append("  3. linger: SKIP - --no-systemd (foreground supervisor, no user services)")
    elif a["linger"]:
        lines.append("  3. linger: SKIP - already on for $USER")
    elif not optional_root_steps_wanted(opts):
        lines.append("  3. linger: OPTIONAL, not today - %s (--with-optional-root-steps turns it on)" % LINGER_OFF)
    elif a["linger_self"] == "yes":
        lines.append("  3. linger: ADD - loginctl enable-linger (the team may do this itself, no sudo)")
    else:
        lines.append("  3. linger: OPTIONAL - without it SprintForge runs while the team is logged in%s"
                     % ("; setup tries sudo" if sudo in ("no-prompt", "password") else ""))
    if a["firewall_on"]:
        named = " and ".join(r for r, _ in ufw_rules(getattr(opts, "profile", None)))
        if optional_root_steps_wanted(opts):
            lines.append("  4. ufw: the firewall is on; rules %s for LAN laptops - %s" % (named, who))
        else:
            lines.append("  4. ufw: OPTIONAL, not today - the firewall is on; only laptops on the room network need "
                         "%s (the box's own screen works without them)" % named)
    else:
        lines.append("  4. ufw: SKIP - the firewall is off (setup never turns it on)")
    lines.append("  5. reboot: %s" % ("after step 1, only with the box owner's OK" if action == "install"
                                      else ("needed now: " + reason) if action == "reboot" else "not needed"))
    return lines


def owner_block(pending, notes=()):
    """The printable 'Ask the server administrator or IT to run:' block for the steps this user could not run."""
    if not pending and not notes:
        return []
    out = []
    if pending:
        out.append("Ask %s to run:" % OWNER)
        for step in pending:
            out.append("  # %s" % step["why"])
            for cmd in step["commands"]:
                out.append("    " + cmd)
        out.append("Then, logged in as the team, run:  %s" % RESUME)
    for note in notes:
        out.append(note)
    return out


# ------------------------------------------------------------------------------ apply
def _apt_conf(ctx):
    path = os.path.join(ctx.paths.state, "apt-sfsetup.conf")
    ctx.mkdir(ctx.paths.state, 0o700)
    ctx.write(path, '// sfsetup: same as apt-get --no-remove, and wait for the dpkg lock\n'
                    'APT::Get::Remove "false";\nDPkg::Lock::Timeout "600";\n', 0o644, what="apt options for the driver step")
    return path


def verify_driver_install(kernel):
    """After ubuntu-drivers: the module must be Canonical-signed and nothing NVIDIA may be DKMS-built."""
    problems = []
    rc, out, _ = qrun(["dpkg-query", "-W", "-f=${Package} ${Status}\n", "nvidia-dkms-*"])
    dkms_pkgs = [l.split()[0] for l in out.splitlines() if l.strip().endswith("install ok installed")] if rc == 0 else []
    if dkms_pkgs:
        problems.append("DKMS packages were installed: %s" % ", ".join(dkms_pkgs))
    rc, out, _ = qrun(["dkms", "status"])
    if rc == 0 and "nvidia" in out.lower():
        problems.append("dkms status lists an NVIDIA module")
    rc, out, err = qrun(["modinfo", "-k", kernel, "-F", "signer", "nvidia"])
    if rc != 0:
        problems.append("modinfo found no nvidia module for kernel %s (%s)" % (kernel, (err or "")[:120]))
    elif "canonical" not in out.lower():
        problems.append("the nvidia module is not Canonical-signed (signer: %r)" % out[:80])
    return problems


def _pkg_step(pkgs, why):
    return {"step": "apt-packages", "blocks_verify": False, "why": why,
            "commands": ["sudo apt-get update",
                         "sudo apt-get install -y --no-install-recommends " + " ".join(pkgs)]}


def _ufw_step(why, rules=None):
    return {"step": "ufw", "blocks_verify": False, "why": why,
            "commands": ["sudo ufw allow %s comment '%s'" % (rule, note) for rule, note in (rules or UFW_RULES)]}


def run_root(ctx, f, opts):
    """Apply what can be applied. Returns {"driver", "driver_reason", "reboot_needed", "pending", "notes", "sudo"}:
    pending lists the steps for the box owner (each with its exact commands and whether it blocks
    VERIFY); notes are short optional remarks (linger); sudo is the mode used (off, none, password, no-prompt)."""
    rep = ctx.report
    a = assess(f, opts)
    action, reason = a["driver"]
    result = {"driver": action, "driver_reason": reason, "reboot_needed": False, "pending": [], "notes": [],
              "sudo": a["sudo"]}
    pend = result["pending"]
    use_sudo = a["sudo"] in ("no-prompt", "password")
    want_pkgs = want_opt = optional_root_steps_wanted(opts)
    if use_sudo and a["sudo"] == "password" and not ctx.dry and ((a["missing_packages"] and want_pkgs)
                                                                or action == "install"):
        ctx.say("  sudo will ask for the team password for the root steps below.")
        events.activity("Waiting for the team password in the terminal window (sudo asks for it)")

    def sudo_run(argv, **kw):
        return ctx.run(argv, sudo=True, **kw)

    # 2. apt packages (none of them is needed by the floor)
    pkgs = a["missing_packages"]
    why_pkgs = "apt packages %s (not needed by the floor; build-essential is for a flagged upgrade)" % " ".join(pkgs)
    test_rig = opts.profile == "laptop8g"       # the Docker pre-box test has no box owner to hand steps to
    if not pkgs:
        rep.step("install", "root:apt-packages", "skip", "already installed")
    elif not want_pkgs:
        result["notes"].append("Optional apt packages not installed today: %s. SprintForge runs without them; only "
                               "later upgrades use them (--with-optional-root-steps)." % " ".join(pkgs))
        rep.step("install", "root:apt-packages", "skip", "optional, not needed by the floor: " + " ".join(pkgs))
    elif test_rig and not use_sudo:
        result["notes"].append("laptop8g test: %s are not installed; the floor runs without them." % " ".join(pkgs))
        rep.step("install", "root:apt-packages", "skip", "laptop8g test, not needed by the floor")
    elif not use_sudo:
        pend.append(_pkg_step(pkgs, why_pkgs))
        rep.step("install", "root:apt-packages", "pending", " ".join(pkgs))
    elif ctx.no_network:
        pend.append(_pkg_step(pkgs, why_pkgs + "; --no-network is set"))
        rep.step("install", "root:apt-packages", "pending", "--no-network")
    else:
        try:
            ctx.say("  Refreshing the apt package lists first (this adds nothing).")
            sudo_run(["apt-get", "update", "-o", APT_LOCK])
            sim = simulate(ctx, ["--no-install-recommends"] + pkgs, "apt packages")
            if not sim["ok"] and not ctx.dry:
                raise SetupError("the apt simulation is not safe: " + "; ".join(sim["reasons"]))
            sudo_run(["apt-get", "install", "-y", "-o", APT_LOCK, "--no-install-recommends", "--no-remove"] + pkgs)
            still = [] if ctx.dry else missing_packages(pkgs)
            if still:
                raise SetupError("apt finished but these are still missing: %s" % " ".join(still))
            rep.step("install", "root:apt-packages", "done" if not ctx.dry else "dry-run", " ".join(pkgs))
        except SetupError as exc:
            pend.append(_pkg_step(pkgs, why_pkgs + "; setup's own try failed: %s" % str(exc)[:200]))
            rep.step("install", "root:apt-packages", "pending", str(exc)[:200])

    # 3. linger (opt-in with --with-optional-root-steps, never pending)
    if opts.no_systemd:
        rep.step("install", "root:linger", "skip", "--no-systemd")
    elif a["linger"]:
        rep.step("install", "root:linger", "skip", "already on")
    elif not want_opt:
        result["notes"].append(LINGER_OFF)
        rep.step("install", "root:linger", "skip", "off by default: SprintForge stops when the team logs out")
    else:
        done = False
        if a["linger_self"] != "no":
            rc, _, _ = ctx.run(["loginctl", "--no-ask-password", "enable-linger"], check=False, capture=True)
            done = ctx.dry or (rc == 0 and bool(linger_on()))
        if not done and use_sudo and (a["sudo"] == "no-prompt" or want_opt):     # never a password prompt for it
            rc, _, _ = ctx.run(["loginctl", "enable-linger", user_name()], sudo=True, check=False)
            done = ctx.dry or (rc == 0 and bool(linger_on()))
        if done:
            rep.step("install", "root:linger", "done" if not ctx.dry else "dry-run")
        else:
            result["notes"].append("Linger is off, which is fine: SprintForge runs while the team is logged in on "
                                   "the box (start it with ~/sprintforge/bin/sfctl start). Optional, for %s:  "
                                   "sudo loginctl enable-linger %s" % (OWNER, user_name()))
            rep.step("install", "root:linger", "skip", "not possible without an admin; services run while logged in")

    # 4. ufw (only rules, only if the firewall is already on)
    why_ufw = "firewall rules for laptops on the LAN (the box's own browser works without them)"
    rules = ufw_rules(opts.profile)
    if not a["firewall_on"]:
        rep.step("install", "root:ufw", "skip", "firewall off")
    elif not want_opt:
        result["notes"].append("The box firewall is on. Laptops on the room network need two rules later (%s); the "
                               "box's own screen works without them. For %s:  %s"
                               % (" and ".join(r for r, _ in rules), OWNER,
                                  " && ".join("sudo ufw allow %s" % r for r, _ in rules)))
        rep.step("install", "root:ufw", "skip", "optional: only LAN laptops need the rules")
    elif not use_sudo:
        pend.append(_ufw_step(why_ufw, rules))
        rep.step("install", "root:ufw", "pending", "no sudo")
    elif ctx.dry:
        ctx.dry_note("run: sudo ufw status, then add any missing rule of %s" % ", ".join(r for r, _ in rules))
    else:
        try:
            _, out, _ = sudo_run(["ufw", "status"], capture=True)
            missing = ufw_missing_rules(out, rules)
            if missing is None:
                rep.step("install", "root:ufw", "skip", "firewall inactive (setup never turns it on)")
            else:
                for rule, why in missing:
                    sudo_run(["ufw", "allow", rule, "comment", why])
                _, out, _ = sudo_run(["ufw", "status"], capture=True)
                left = ufw_missing_rules(out, rules) or []
                if left:
                    raise SetupError("rules still missing after adding them: %s" % ", ".join(r for r, _ in left))
                rep.step("install", "root:ufw", "done" if missing else "skip",
                         ("added " + ", ".join(r for r, _ in missing)) if missing else "rules already there")
        except SetupError as exc:
            pend.append(_ufw_step(why_ufw + "; setup's own try failed: %s" % str(exc)[:200], rules))
            rep.step("install", "root:ufw", "pending", str(exc)[:200])

    # 1. driver (last, so a reboot never interrupts the file installs)
    why_drv = "NVIDIA driver: SprintForge cannot use the GPU until it works"
    if action in ("ok", "skip"):
        rep.step("install", "root:driver", action, reason)
    elif action == "stop":
        pend.append({"step": "driver", "blocks_verify": True, "why": why_drv + ". " + reason,
                     "commands": ["(report to IT: %s)" % reason]})
        result["driver"] = "pending"
        rep.step("install", "root:driver", "pending", reason)
    elif action == "reboot":
        if use_sudo:
            result["reboot_needed"] = True
            rep.step("install", "root:driver", "reboot", reason)
        else:
            pend.append({"step": "driver", "blocks_verify": True, "why": why_drv + ". " + reason,
                         "commands": [REBOOT_NO_SUDO]})
            result["driver"] = "pending"
            rep.step("install", "root:driver", "pending", "reboot needed")
    else:
        plan = a["driver_plan"]
        cmds = driver_owner_commands(plan, team_sudo=use_sudo)
        if not use_sudo or not plan["sim_pkgs"] or ctx.no_network:
            note = ("no sudo here" if not use_sudo else "--no-network is set" if ctx.no_network else
                    "ubuntu-drivers named no prebuilt signed modules for this release, so setup will not run it itself")
            pend.append({"step": "driver", "blocks_verify": True, "why": "%s (%s)" % (why_drv, note), "commands": cmds})
            result["driver"] = "pending"
            rep.step("install", "root:driver", "pending", note)
        else:
            try:
                kernel = f.get("kernel") or os.uname().release
                sim = simulate(ctx, plan["sim_pkgs"], "the NVIDIA driver")
                if not sim["ok"] and not ctx.dry:
                    raise SetupError("the apt simulation is not safe: " + "; ".join(sim["reasons"]))
                conf = _apt_conf(ctx)
                sudo_run(["apt-get", "update", "-o", APT_LOCK])
                sudo_run(["env", "APT_CONFIG=%s" % conf] + plan["install"])
                for extra in plan["extra"]:
                    sudo_run(["env", "APT_CONFIG=%s" % conf] + extra)
                problems = [] if ctx.dry else verify_driver_install(kernel)
                if problems:
                    rep.step("install", "root:driver", "fail", "; ".join(problems))
                    raise SetupError("the install finished but does not pass the check (%s); do not reboot yet"
                                     % "; ".join(problems))
                rep.step("install", "root:driver", "done" if not ctx.dry else "dry-run", plan["spec"] or "recommended")
                result["driver"] = "installed"
                result["reboot_needed"] = not ctx.dry
            except SetupError as exc:
                pend.append({"step": "driver", "blocks_verify": True,
                             "why": "%s; setup's own try stopped: %s" % (why_drv, str(exc)[:240]),
                             "commands": ["(report to IT first: %s)" % str(exc)[:160]] + cmds})
                result["driver"] = "pending"
                rep.step("install", "root:driver", "pending", str(exc)[:200])
    return result
