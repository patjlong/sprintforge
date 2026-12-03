"""Plain-language text for the setup page: friendly item names, the plan, the box check, the root steps
and the health check rows. Everything here is read-only and turns setup's own data into words for
a professor and teammates who are not engineers. Nothing here decides anything."""
import os
import re
from urllib.parse import urlsplit

from . import budget
from . import manifest as mf
from . import rootsteps

# ------------------------------------------------------------------------------ manifest items
FRIENDLY = {
    "app": ("The SprintForge app", "The exam app itself: the web page, the exam engine and its settings."),
    "tool-python": ("Python runtime", "The programming language SprintForge is written in, a private copy."),
    "tool-uv": ("Package installer", "uv, the tool that builds the Python environments from the stick."),
    "wheels-backend": ("Avatar engine packages", "PyTorch and the lip-sync code that animate the avatar."),
    "wheels-gateway": ("Exam engine packages", "The code for the voice, speech recognition and the exam flow."),
    "wheels-tts": ("Upgraded voice packages", "Optional: the code for the more natural upgrade voice."),
    "ollama-runtime": ("Ollama", "The program that runs the language model on this box."),
    "model-kokoro-onnx": ("AI voice", "Kokoro, the voice that speaks the professor's questions."),
    "model-kokoro-voices": ("AI voice styles", "The voice styles Kokoro can use, Professor Duke's included."),
    "model-wav2lip": ("Avatar lip-sync models", "Wav2Lip: moves the avatar's lips in time with the voice."),
    "model-s3fd": ("Face finder", "Optional: finds a face when someone builds a new avatar."),
    "model-faster-whisper-base-en": ("Speech recognition", "Whisper (base): turns the student's spoken answers into text."),
    "model-faster-whisper-small-en": ("Speech recognition, larger", "Whisper (small): the more accurate version."),
    "model-musetalk-v15": ("Avatar lip-sync models, upgrade", "Optional: MuseTalk, smoother lip-sync."),
    "model-sd-vae": ("Avatar image decoder", "Optional: part of the MuseTalk upgrade."),
    "model-musetalk-whisper": ("Avatar audio features", "Optional: part of the MuseTalk upgrade."),
    "model-qwen3-tts": ("Upgraded AI voice", "Optional: Qwen3-TTS, a more natural voice."),
    "model-parakeet-v2": ("Speech recognition, upgrade", "Optional: Parakeet, a faster speech-to-text model."),
    "model-silero-vad": ("Speech detection", "Silero VAD: notices when the student starts and stops talking."),
    "avatar-prof_duke": ("Professor Duke avatar", "The face of the AI examiner (a made-up person)."),
    "avatar-prof_duke_musetalk": ("Professor Duke avatar, upgrade", "Optional: Professor Duke for MuseTalk."),
}
KIND_NAMES = {
    "tool": ("Tool", "A program setup needs."),
    "wheelhouse": ("Python packages", "Code libraries for one of SprintForge's parts."),
    "ollama-runtime": ("Ollama", "The program that runs the language model on this box."),
    "ollama-model": ("Language model", "The AI model that writes the follow-up questions."),
    "model": ("AI model files", "Weights for one of SprintForge's AI parts."),
    "avatar": ("Avatar", "A prepared avatar face."),
    "clips": ("Ready-made spoken lines", "Exam lines spoken in advance, so they play instantly."),
    "app": ("The SprintForge app", "The exam app itself."),
}
VENV_PURPOSE = {"backend": "the avatar engine", "gateway": "the exam engine (voice and speech)",
                "tts": "the upgraded voice"}
HOSTS = (("huggingface.co", "Hugging Face"), ("hf.co", "Hugging Face"), ("github.com", "GitHub"),
         ("githubusercontent.com", "GitHub"), ("pythonhosted.org", "PyPI"), ("pypi.org", "PyPI"),
         ("pytorch.org", "PyTorch"), ("ollama.com", "Ollama's library"), ("ollama.ai", "Ollama's library"))


def item_name(item):
    """(name, one plain line) for a manifest item."""
    iid = item.get("id", "")
    if iid in FRIENDLY:
        return FRIENDLY[iid]
    kind = item.get("kind", "")
    if kind == "ollama-model":
        tag = iid[len("ollama-model-"):] if iid.startswith("ollama-model-") else iid
        low = tag.lower()
        if low.startswith("llama3.2"):
            return "Language model (Llama 3.2)", "The AI model that writes the follow-up questions."
        if low.startswith("qwen3"):
            return "Language model (Qwen3), upgrade", "Optional: a stronger model for the follow-up questions."
        return "Language model (%s)" % tag, KIND_NAMES["ollama-model"][1]
    if kind == "wheelhouse":
        venv = item.get("target", "").rsplit("/", 1)[-1]
        return "Python packages for %s" % VENV_PURPOSE.get(venv, venv), KIND_NAMES["wheelhouse"][1]
    if kind == "avatar":
        who = iid[len("avatar-"):] if iid.startswith("avatar-") else iid
        return ("Professor Duke avatar" if who.startswith("prof_duke") else "Avatar %s" % who), KIND_NAMES["avatar"][1]
    if kind == "clips":
        voice = iid[len("clips-"):] if iid.startswith("clips-") else iid
        return "Ready-made spoken lines (voice %s)" % voice, KIND_NAMES["clips"][1]
    base = KIND_NAMES.get(kind, ("Files", "Part of SprintForge."))
    return "%s: %s" % (base[0], iid), base[1]


def host_name(url):
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        host = ""
    for suffix, name in HOSTS:
        if host == suffix or host.endswith("." + suffix):
            return name
    return host or "the internet"


def source_info(label):
    """flow.source_label() -> (code, plain text) for the plan table."""
    label = label or ""
    if label == "stick":
        return "stick", "From the stick"
    if label.startswith("network: "):
        alt = label[len("network: "):]
        where = "Ollama's library" if alt.startswith("ollama pull") else host_name(alt)
        return "internet", "From the internet (%s)" % where
    if label.startswith("stick + network: "):
        alt = label[len("stick + network: "):]
        where = "Ollama's library" if alt.startswith("ollama pull") else host_name(alt)
        return "mixed", "From the stick, the rest from %s" % where
    if label.startswith("MISSING"):
        return "missing", "Missing from the stick"
    return "stick", "From the stick"


ACTION_WORDS = {"ADD": ("add", "Add"), "UPDATE": ("update", "Update"), "KEEP": ("keep", "Already there"),
                "SKIP": ("skip", "Skipped (optional upgrade)")}


def setup_steps(needed, opts):
    """The Set up the software sub-steps this run will show, in order."""
    out = []
    for it in needed:
        if it["kind"] == "wheelhouse":
            out.append({"id": venv_sub_id(it), "label": venv_label(it)})
    if any(it["kind"] == "ollama-runtime" for it in needed):
        out.append({"id": "ollama", "label": OLLAMA_LABEL})
    if any(it["kind"] == "app" for it in needed):
        out.append({"id": "app", "label": APP_LABEL})
    out.append({"id": "env", "label": ENV_LABEL})
    out.append({"id": "units", "label": units_label(opts)})
    out.append({"id": "tls", "label": TLS_LABEL})
    return out


OLLAMA_LABEL = "Ollama, the program that runs the language model, unpacked and tested"
APP_LABEL = "The SprintForge app unpacked, with its avatar and model folders linked"
ENV_LABEL = "Settings file for the background services"
TLS_LABEL = "Security certificate (HTTPS) for laptops on the room network"
# step 7 of 8, between the health check and the start (contract 10g)
SELFTEST_TITLE = "Self-test"
SELFTEST_PLAIN = ("A short exam runs by itself with no one watching: the avatar speaks, answers are typed in, "
                  "the voice and video are measured.")


def units_label(opts):
    if getattr(opts, "no_systemd", False):
        return "Services prepared to run in this terminal (test mode, no background services)"
    return "Background services registered (they start with SprintForge, not at boot)"


def venv_sub_id(item):
    return "venv:" + item["target"]


def venv_label(item):
    venv = item["target"].rsplit("/", 1)[-1]
    return "Python environment for %s" % VENV_PURPOSE.get(venv, venv)


# ------------------------------------------------------------------------------ PLAN
def root_rows(a, opts):
    """The root steps of rootsteps.assess() as rows a non-engineer can read:
    {key, title, state (done|off|setup|owner|optional), reason, commands}."""
    sudo = a["sudo"]
    owner = sudo in ("none", "off")
    who = "owner" if owner else "setup"
    rows = []
    action, reason = a["driver"]
    title = "Graphics card driver (NVIDIA)"
    if action == "ok":
        rows.append({"key": "driver", "title": title, "state": "done", "reason": "Already works. Nothing to do.",
                     "commands": []})
    elif action == "skip":
        rows.append({"key": "driver", "title": title, "state": "off",
                     "reason": "Left out on purpose for this run (--no-driver).", "commands": []})
    elif action == "install":
        plan = a["driver_plan"]
        rows.append({"key": "driver", "title": title, "state": who,
                     "reason": "SprintForge needs it to use the graphics card. It is Ubuntu's own signed driver; "
                               "a restart follows, only with the box owner's OK.",
                     "commands": rootsteps.driver_owner_commands(plan)})
    elif action == "reboot":
        rows.append({"key": "driver", "title": title, "state": "owner",
                     "reason": "The driver is installed but needs a restart of the box to start working.",
                     "commands": [rootsteps.REBOOT_NO_SUDO + "   (only with the server administrator's OK)"]})
    else:
        rows.append({"key": "driver", "title": title, "state": "owner",
                     "reason": "This needs IT before anything is installed: " + reason, "commands": []})
    pkgs = a["missing_packages"]
    if pkgs:
        rows.append({"key": "packages", "title": "Small system tools (%s)" % ", ".join(pkgs), "state": who,
                     "reason": "Helpers for optional upgrades. SprintForge's basic setup runs without them.",
                     "commands": ["sudo apt-get update",
                                  "sudo apt-get install -y --no-install-recommends " + " ".join(pkgs)]})
    else:
        rows.append({"key": "packages", "title": "Small system tools (%s)" % ", ".join(a["packages"]),
                     "state": "done", "reason": "Already installed.", "commands": []})
    title = "Keep running after logout (linger)"
    if opts.no_systemd:
        rows.append({"key": "linger", "title": title, "state": "off", "reason": "Not used in this test mode.",
                     "commands": []})
    elif a["linger"]:
        rows.append({"key": "linger", "title": title, "state": "done", "reason": "Already on.", "commands": []})
    elif a["linger_self"] == "yes":
        rows.append({"key": "linger", "title": title, "state": "setup",
                     "reason": "Lets SprintForge keep running after the team logs out. The team may turn this "
                               "on itself; it changes one system setting for this user.",
                     "commands": ["loginctl enable-linger"]})
    else:
        rows.append({"key": "linger", "title": title, "state": "setup" if not owner else "optional",
                     "reason": "Optional. Without it SprintForge runs while the team is logged in, which is fine.",
                     "commands": ["sudo loginctl enable-linger <team user>"]})
    title = "Firewall openings for laptops"
    if a["firewall_on"]:
        rows.append({"key": "ufw", "title": title, "state": who,
                     "reason": "The firewall is on. Two openings let laptops on the room network reach "
                               "SprintForge. This screen works without them.",
                     "commands": ["sudo ufw allow %s comment '%s'" % (r, n) for r, n in rootsteps.UFW_RULES]})
    else:
        rows.append({"key": "ufw", "title": title, "state": "done",
                     "reason": "The firewall is off, so there is nothing to open. Setup never turns it on.",
                     "commands": []})
    return rows


def outside_changes(rows):
    return [r for r in rows if r["state"] in ("setup", "owner")]


def sf_home_display(root):
    home = os.path.expanduser("~")
    if home not in ("", "/") and (root == home or root.startswith(home + "/")):
        return "~" + root[len(home):]
    return root


def plan_event(m, rows, needed, labels, b, space, sf_now, add, a, opts, root, dry, approval, approved_utc=None):
    """The data the plan panel draws. rows are flow's (action, item, target, note) tuples; labels maps
    item id -> source_label() text for the items that are added or updated."""
    items = []
    for what, it, _tgt, note in rows:
        name, line = item_name(it)
        code, text = ACTION_WORDS.get(what, ("add", what.title()))
        src_code, src_text = source_info(labels.get(it["id"], "stick")) if what in ("ADD", "UPDATE") else ("", "")
        items.append({"id": it["id"], "name": name, "what": line, "action": code, "action_text": text,
                      "bytes": mf.item_bytes(it), "tier": it["tier"], "source": src_code, "source_text": src_text,
                      "kind": it["kind"]})
    root_list = root_rows(a, opts)
    outside = outside_changes(root_list)
    return {
        "app_version": m.get("app_version"), "built_utc": m.get("built_utc"),
        "sf_home": sf_home_display(root),
        "items": items,
        "counts": {"add": sum(1 for r in rows if r[0] in ("ADD", "UPDATE")),
                   "keep": sum(1 for r in rows if r[0] == "KEEP"), "skip": sum(1 for r in rows if r[0] == "SKIP")},
        "stick_bytes": sum(mf.item_bytes(it) for it in needed),
        "space": {"limit": b["limit"], "used_now": space.get("used") or 0, "add": add, "sf_home_now": sf_now or 0,
                  "footprint_after": b["footprint_after"], "left_after": b["left_after"],
                  "reserve": budget.RECORDINGS_RESERVE_BYTES, "budget": budget.FOOTPRINT_BUDGET_BYTES,
                  "has_quota": bool(space.get("has_quota")), "ok": bool(b["ok"]), "problems": b.get("problems") or []},
        "root": root_list,
        "outside": [r["title"] for r in outside],
        "sudo": a["sudo"],
        "owner_needed": [r["title"] for r in root_list if r["state"] == "owner"],
        "setup_steps": setup_steps(needed, opts),
        "dry": bool(dry), "approval": approval, "approved_utc": approved_utc,
    }


# ------------------------------------------------------------------------------ PROBE
PROBE_SECTIONS = {
    "os": "Ubuntu version", "cpu_ram": "Processor and memory", "disk": "Disk space and the team's quota",
    "gpu": "Graphics card (GPU) and its driver", "network": "Network", "ports": "Network ports",
    "tools": "Team account (sudo, linger)", "desktop": "Desktop and browser",
}


def probe_rows(f, probe, space, no_network):
    """Five plain rows for the Check this box panel: {key, label, value, state (ok|warn|info)}."""
    rows = [{"key": "os", "label": PROBE_SECTIONS["os"], "value": "%s on a 64-bit PC" % (f.get("os_pretty") or "Ubuntu"),
             "state": "ok"}]
    smi = ((probe or {}).get("gpu") or {}).get("nvidia_smi") or {}
    name = smi.get("name") or "NVIDIA card"
    major = f.get("driver_major")
    if f.get("nvidia_smi_ok") and major and major >= rootsteps.MIN_DRIVER_MAJOR:
        rows.append({"key": "gpu", "label": PROBE_SECTIONS["gpu"], "state": "ok",
                     "value": "%s, driver %s works" % (name, f.get("driver_version"))})
    elif f.get("nvidia_smi_ok"):
        rows.append({"key": "gpu", "label": PROBE_SECTIONS["gpu"], "state": "warn",
                     "value": "%s, driver %s is older than 570; IT needs to update it" % (name, f.get("driver_version"))})
    elif f.get("gpu_present"):
        rows.append({"key": "gpu", "label": PROBE_SECTIONS["gpu"], "state": "warn",
                     "value": "NVIDIA card found, its driver is not working yet. The plan lists the step for the "
                              "box owner."})
    else:
        rows.append({"key": "gpu", "label": PROBE_SECTIONS["gpu"], "state": "warn",
                     "value": "No NVIDIA card was found on this machine."})
    limit, used = space.get("limit") or budget.QUOTA_BYTES, space.get("used") or 0
    left = limit - used
    rows.append({"key": "disk", "label": PROBE_SECTIONS["disk"],
                 "state": "ok" if left >= budget.RECORDINGS_RESERVE_BYTES else "warn",
                 "value": "%s used of %s, %s left%s" % (budget.gb(used), budget.gb(limit), budget.gb(left),
                                                       "" if space.get("has_quota") else
                                                       " (no quota is set here; setup counts the instructor's 80 GB)")})
    if no_network:
        rows.append({"key": "network", "label": PROBE_SECTIONS["network"], "state": "info",
                     "value": "Not checked (--no-network). Everything comes from the stick."})
    elif f.get("internet_ok"):
        rows.append({"key": "network", "label": PROBE_SECTIONS["network"], "state": "ok",
                     "value": "Internet reachable. It is only used if a file on the stick is damaged."})
    else:
        rows.append({"key": "network", "label": PROBE_SECTIONS["network"], "state": "info",
                     "value": "No internet. That is fine: everything comes from the stick."})
    if f.get("desktop_installed"):
        rows.append({"key": "desktop", "label": PROBE_SECTIONS["desktop"], "state": "ok",
                     "value": "Desktop found: the exam can open on this screen."})
    else:
        rows.append({"key": "desktop", "label": PROBE_SECTIONS["desktop"], "state": "info",
                     "value": "No desktop found: students use laptops on the room network."})
    return rows


# ------------------------------------------------------------------------------ VERIFY (sfctl doctor)
CHECKS = {
    "units installed": ("Background services", "SprintForge's services are registered with Ubuntu."),
    "gpu": ("Graphics card (GPU)", "The NVIDIA card and its driver answer."),
    "torch sm_120": ("AI toolkit on the GPU", "PyTorch can use this graphics card."),
    "ollama": ("Language model server", "Ollama answers on SprintForge's private port."),
    "ollama residency": ("Language model kept ready", "The model stays loaded on the GPU, so answers start fast."),
    "backend /health": ("Avatar and lip-sync engine", "The engine that animates the avatar is up."),
    "gateway /health": ("Voice and speech recognition", "The exam engine speaks and turns answers into text."),
    "tts sidecar": ("Upgraded voice (optional)", "The standard voice works without it."),
    "edge": ("Web page", "The exam page answers for laptops and this screen."),
    "tls": ("Security certificate", "HTTPS for laptops on the room network."),
    "footprint": ("Space SprintForge takes", "It must stay inside its 40 GB budget."),
    "quota": ("Team disk space", "Room left in the team's 80 GB, recordings included."),
}
_DOCTOR = re.compile(r"^(PASS|WARN|FAIL|SKIP)  (\S.*)$")
RESULT_STATE = {"PASS": "ok", "WARN": "warn", "FAIL": "fail", "SKIP": "skip"}


def check_title(name):
    if name in CHECKS:
        return CHECKS[name]
    if name.startswith("model "):
        return "Language model answers (%s)" % name[len("model "):], "The model replies to a short test question."
    return name, ""


def parse_doctor_line(line):
    """One `sfctl doctor` row ("PASS  gpu                    RTX ...") -> {result, name, reason}, else None.
    The doctor prints the name padded to 22 characters, then one space, then the reason."""
    m = _DOCTOR.match(line.rstrip())
    if not m:
        return None
    rest = m.group(2)
    head = rest[:22]
    if len(rest) <= 22:
        name, reason = rest.strip(), ""
    elif head.endswith(" ") and rest[22:23] == " ":
        name, reason = head.strip(), rest[23:].strip()
    elif head.endswith(" "):
        name, reason = head.strip(), rest[22:].strip()
    else:
        cut = rest.find(" ", 22)
        name, reason = (rest, "") if cut < 0 else (rest[:cut], rest[cut + 1:].strip())
    return {"result": m.group(1), "name": name, "reason": reason}


OWNER_PLAIN = {
    "driver": ("Install or fix the graphics card driver",
               "SprintForge cannot use the graphics card until the NVIDIA driver works."),
    "apt-packages": ("Add three small system tools",
                     "Helpers for optional upgrades. SprintForge's basic setup runs without them."),
    "ufw": ("Open the firewall for laptops on the room network",
            "Lets student laptops reach SprintForge. This screen works without it."),
}


def owner_event(pending, notes, resume, sudo_steps=None):
    """Step 5 data: what the box owner runs (from rootsteps' pending list) and the resume line. Each row has
    a plain title and reason; setup's own wording stays as the detail line."""
    rows = []
    for p in pending:
        title, plain = OWNER_PLAIN.get(p["step"], (p["step"], ""))
        rows.append({"step": p["step"], "title": title, "plain": plain, "why": p["why"],
                     "commands": list(p["commands"]), "blocks": bool(p.get("blocks_verify"))})
    return {"pending": rows, "notes": list(notes or []), "resume": resume, "sudo_ran": list(sudo_steps or []),
            "owner": rootsteps.OWNER}
