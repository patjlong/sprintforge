"""Profile choice at ARM for the box: measure the GPU and the services, pick P0-P3, write governor.json.

    python controller/governor.py [--apply] [--profile P2] [--dry-run] [--wait 300]

Called by `sfctl start` and `sfctl arm`; there is no governor unit (deploy/ubuntu/CONTRACT.md 10b, plan
"Memory fitting"). Not a mid-exam tier juggler: it runs once before a session.

It never writes P3 just because the services are still starting (contract 10e): it first waits for
gateway /health and backend /health (--wait seconds, default 300, polled every 5 s). If they never come
up it exits 3, leaves any earlier governor.json as it was, and says to run sfctl arm once the services
are up. Only a profile the operator forces (--profile) skips that wait.

Measures:
  - VRAM: NVML through nvidia-ml-py when it imports, else `nvidia-smi --query-gpu=memory.total,memory.used`.
    Whole-GPU numbers only (on WSL the per-process list is empty anyway).
  - Ollama /api/ps at the models.json URL: is the live model resident with size_vram == size.
  - backend /health (ready), gateway /health (ok), sf-tts /health (the flagged Qwen3-TTS upgrade).
  - the backend's live avatar: model.type in upstream/config/config_box.yaml, the file sf-backend runs
    with (wav2lip is the floor, musetalk the flagged switch). The backend takes its model from that
    file, so the governor reads it and never tries to switch it.
Then picks the first profile of the table whose parts are healthy and whose estimated VRAM fits, and
writes governor.json atomically to SF_GOVERNOR_JSON, else $XDG_RUNTIME_DIR/sprintforge/governor.json,
plus a copy in $SF_HOME/state/. With --apply it may also load the live model into Ollama, start sf-tts
(only once `sfctl doctor` has passed it, per $SF_HOME/state/doctor.json) when the profile uses Qwen3-TTS,
and stop sf-tts when it does not. Without --apply it changes nothing but the json.

The Ollama URL is read straight from config/models.json (plus config/models.box.json on every box-like
profile, box and laptop8g, then SF_OLLAMA_URL), the same order controller/ollama_client.py applies.
Stdlib only, so it runs under any python3 on the box. Nothing here logs student content.

Internal secret (contract section 9, box-like profiles only): http_json() adds X-SF-Internal with the
secret from SF_INTERNAL_SECRET_FILE (default $XDG_RUNTIME_DIR/sprintforge/internal-secret) to every call
to the gateway or the backend except GET /health. sfctl, its doctor, bench and arm, and the edge use the
same helpers. The secret is never printed or logged.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]

# VRAM need per component in MiB. ESTIMATES from the plan's memory-fit section, to be replaced by the
# measured peaks from `sfctl bench` (M2); state/bench.json "peaks_mib" overrides any key here.
VRAM_MIB = {
    "avatar:musetalk": 8960,                        # live MuseTalk 1.5: 8.9 GiB measured on the class server 2026-11-10
    "avatar:wav2lip": 1536,                         # Wav2Lip256 fp16, about 1.5 GiB
    "avatar:clips": 0,                              # pre-rendered clips: nothing new on the GPU
    "tts:qwen3_tts": 2867,                          # Qwen3-TTS 0.6B sidecar, about 2.8 GiB
    "tts:kokoro": 0,                                # Kokoro ONNX runs on the CPU
    "llm:qwen3:4b-instruct-2507-q4_K_M": 3686,      # about 3.6 GiB
    "llm:llama3.2:latest": 2662,                    # about 2.6 GiB
    "llm:llama3.2:3b": 2662,
    "llm:other": 4096,                              # any tag not listed
    "overhead": 820,                                # context and display, about 0.8 GiB
}
RESERVE_MIB = 1536          # M2 pass bar: at least 1.5 GiB free at peak
M1_MIN_FPS = 25.0           # live MuseTalk only when the bench measured at least this

# The plan's table. "live" in llm means models.json live_model (P2 may fall back to fallback_model).
PROFILES = {
    "P0": {"live_avatar": "musetalk", "tts": "qwen3_tts", "llm": "live", "script_mode": False},
    "P1": {"live_avatar": "wav2lip", "tts": "qwen3_tts", "llm": "live", "script_mode": False},
    "P2": {"live_avatar": "wav2lip", "tts": "kokoro", "llm": "live", "script_mode": False},
    "P3": {"live_avatar": "clips", "tts": "kokoro", "llm": None, "script_mode": True},
}

# contract section 5 defaults when config/models.json is missing; fallback_model defaults to live_model
MODEL_DEFAULTS = {"ollama_url": "http://127.0.0.1:11434", "live_model": "llama3.2:latest", "think": False}
SERVICE_DEFAULTS = {"backend": "http://127.0.0.1:38110", "gateway": "http://127.0.0.1:38100", "tts": "http://127.0.0.1:38130"}
BACKEND_CONFIG = Path("upstream") / "config" / "config_box.yaml"   # sf-backend's --config (deploy/ubuntu/systemd)
DOCTOR_TTS_CHECK = "tts sidecar"   # the `sfctl doctor` check whose PASS lets --apply start sf-tts
TTS_START_WAIT_S = 180
READY_WAIT_S = 300.0               # how long ARM waits for gateway and backend /health (contract 10e)
READY_POLL_S = 5.0
EXIT_NOT_READY = 3
NOT_READY_HINT = "run sfctl arm once the services are up"
BOX_LIKE = ("box", "laptop8g")
INTERNAL_HEADER = "X-SF-Internal"  # contract section 9; the same name as sf_paths.INTERNAL_HEADER

_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # local probes never go through a proxy


# ------------------------------------------------------------------------------------ config
def profile_name() -> str:
    return os.environ.get("SF_PROFILE", "").strip().lower() or "laptop"   # same rule as sf_paths.profile()


def box_like() -> bool:
    """box and laptop8g (the Docker pre-box test): models.box.json and the internal secret apply."""
    return profile_name() in BOX_LIKE


def internal_secret_file() -> Path | None:
    """SF_INTERNAL_SECRET_FILE, else $XDG_RUNTIME_DIR/sprintforge/internal-secret (the rule of
    sf_paths.internal_secret_path()), else None."""
    raw = os.environ.get("SF_INTERNAL_SECRET_FILE", "").strip()
    if raw:
        return Path(raw).expanduser()
    runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    return Path(runtime) / "sprintforge" / "internal-secret" if runtime else None


def internal_secret() -> str:
    """The secret on box-like profiles, '' on the laptop or when the file is missing, unreadable or empty."""
    if not box_like():
        return ""
    path = internal_secret_file()
    try:
        return path.read_text(encoding="utf-8").strip() if path else ""
    except (OSError, UnicodeDecodeError):
        return ""


def needs_internal(url: str, method: str = "GET") -> bool:
    """True for a call to the gateway or the backend (SF_GATEWAY_URL, SF_BACKEND_URL) that is not GET /health."""
    target = urllib.parse.urlsplit(url)
    for base in (service_urls()["gateway"], service_urls()["backend"]):
        known = urllib.parse.urlsplit(base)
        prefix = known.path.rstrip("/")
        if (target.scheme, target.netloc.lower()) == (known.scheme, known.netloc.lower()) and \
                (target.path == prefix or target.path.startswith(prefix + "/")):
            rest = target.path[len(prefix):] or "/"
            return not (method.upper() in ("GET", "HEAD") and rest.rstrip("/") == "/health")
    return False


def have_systemd() -> bool:
    """False under sfsetup's foreground supervisor (SF_NO_SYSTEMD=1, the Docker test) or without systemctl."""
    return os.environ.get("SF_NO_SYSTEMD", "").strip() != "1" and shutil.which("systemctl") is not None


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def models_config(root: Path = ROOT) -> dict[str, Any]:
    """The registry as controller/ollama_client.py reads it: models.json (or SF_MODELS_JSON), then
    models.box.json next to it on every box-like profile (box, laptop8g), then SF_OLLAMA_URL. A missing
    models.json uses the contract defaults, so the governor still probes something sensible."""
    raw = os.environ.get("SF_MODELS_JSON", "").strip()
    path = Path(raw).expanduser() if raw else Path(root) / "config" / "models.json"
    config = {**MODEL_DEFAULTS, **(read_json(path) or {})}
    if box_like():
        config.update(read_json(path.with_name("models.box.json")) or {})
    url = os.environ.get("SF_OLLAMA_URL", "").strip()
    if url:
        config["ollama_url"] = url
    config["ollama_url"] = str(config["ollama_url"]).rstrip("/")
    config["fallback_model"] = config.get("fallback_model") or config["live_model"]
    return config


def service_urls() -> dict[str, str]:
    return {"backend": (os.environ.get("SF_BACKEND_URL") or SERVICE_DEFAULTS["backend"]).rstrip("/"),
            "gateway": (os.environ.get("SF_GATEWAY_URL") or SERVICE_DEFAULTS["gateway"]).rstrip("/"),
            "tts": (os.environ.get("SF_TTS_URL") or SERVICE_DEFAULTS["tts"]).rstrip("/")}


def output_path() -> Path | None:
    if os.environ.get("SF_GOVERNOR_JSON", "").strip():
        return Path(os.environ["SF_GOVERNOR_JSON"].strip()).expanduser()
    if os.environ.get("XDG_RUNTIME_DIR"):
        return Path(os.environ["XDG_RUNTIME_DIR"]) / "sprintforge" / "governor.json"
    return None


def state_json(name: str) -> dict[str, Any]:
    """$SF_HOME/state/<name>, or {} when it is missing or SF_HOME is unset."""
    home = os.environ.get("SF_HOME")
    return (read_json(Path(home) / "state" / name) or {}) if home else {}


def bench_state() -> dict[str, Any]:
    """$SF_HOME/state/bench.json from `sfctl bench`: m1_musetalk_fps and peaks_mib, when measured."""
    return state_json("bench.json")


def doctor_passed(check: str) -> bool:
    """True when the last `sfctl doctor` (state/doctor.json) reported PASS for this check."""
    for row in state_json("doctor.json").get("results") or []:
        if isinstance(row, dict) and row.get("check") == check:
            return row.get("result") == "PASS"
    return False


def backend_avatar(root: Path = ROOT) -> str:
    """model.type in sf-backend's config_box.yaml (a tiny scan, no yaml package). wav2lip when unreadable."""
    try:
        text = (Path(root) / BACKEND_CONFIG).read_text(encoding="utf-8")
    except OSError:
        return "wav2lip"
    in_model = False
    for line in text.splitlines():
        bare = line.split("#", 1)[0].rstrip()
        if not bare.strip():
            continue
        if not line[0].isspace():
            in_model = bare == "model:"
            continue
        match = re.match(r"\s+type:\s*['\"]?([A-Za-z0-9_]+)", bare)
        if in_model and match:
            return match.group(1).lower()
    return "wav2lip"


# ------------------------------------------------------------------------------------ measuring
def http_json(url: str, method: str = "GET", body: dict | None = None, timeout: float = 2.0) -> tuple[int, Any]:
    """(status, parsed JSON or None). Status 0 when nothing answered. On box-like profiles a call to the
    gateway or the backend other than GET /health carries X-SF-Internal (never to Ollama or anything else)."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    if box_like() and needs_internal(url, method):
        secret = internal_secret()
        if secret:
            headers[INTERNAL_HEADER] = secret
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with _NO_PROXY.open(request, timeout=timeout) as response:
            raw, status = response.read(), response.status
    except urllib.error.HTTPError as exc:
        raw, status = exc.read(), exc.code
    except (OSError, ValueError):
        return 0, None
    try:
        return status, json.loads(raw.decode("utf-8") or "null")
    except ValueError:
        return status, None


def measure_gpu() -> dict[str, Any]:
    """{total_mib, used_mib, source}; total and used are None when no GPU tool answers."""
    try:
        import pynvml  # nvidia-ml-py
        pynvml.nvmlInit()
        try:
            info = pynvml.nvmlDeviceGetMemoryInfo(pynvml.nvmlDeviceGetHandleByIndex(0))
            return {"total_mib": int(info.total // 1048576), "used_mib": int(info.used // 1048576), "source": "nvml"}
        finally:
            pynvml.nvmlShutdown()
    except Exception:
        pass
    tool = shutil.which("nvidia-smi")
    if tool:
        try:
            out = subprocess.run([tool, "--query-gpu=memory.total,memory.used", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10).stdout
            parsed = parse_nvidia_smi(out)
            if parsed:
                return {**parsed, "source": "nvidia-smi"}
        except (OSError, subprocess.SubprocessError):
            pass
    return {"total_mib": None, "used_mib": None, "source": "none"}


def parse_nvidia_smi(text: str) -> dict[str, int] | None:
    """First GPU of `nvidia-smi --query-gpu=memory.total,memory.used --format=csv,noheader,nounits`."""
    for line in text.splitlines():
        numbers = re.findall(r"\d+", line)
        if len(numbers) >= 2:
            return {"total_mib": int(numbers[0]), "used_mib": int(numbers[1])}
    return None


def ollama_ps(url: str) -> dict[str, Any]:
    status, data = http_json(url + "/api/ps")
    if status != 200 or not isinstance(data, dict):
        return {"up": False, "models": []}
    models = []
    for row in data.get("models") or []:
        models.append({"name": str(row.get("name") or row.get("model") or ""), "size": int(row.get("size") or 0),
                       "size_vram": int(row.get("size_vram") or 0), "expires_at": str(row.get("expires_at") or "")})
    return {"up": True, "models": models}


def backend_ok(url: str) -> bool:
    status, data = http_json(url + "/health")
    return status == 200 and isinstance(data, dict) and bool(data.get("ready", data.get("code") == 0))


def gateway_ok(url: str) -> bool:
    status, data = http_json(url + "/health")
    return status == 200 and isinstance(data, dict) and data.get("ok") is True


def tts_ok(url: str) -> bool:
    status, _ = http_json(url + "/health")
    return status == 200


def measure(config: dict[str, Any], root: Path = ROOT) -> dict[str, Any]:
    urls = service_urls()
    bench = bench_state()
    return {"gpu": measure_gpu(), "ollama": ollama_ps(config["ollama_url"]), "backend_ok": backend_ok(urls["backend"]),
            "gateway_ok": gateway_ok(urls["gateway"]), "tts_qwen_ok": tts_ok(urls["tts"]),
            "tts_qwen_passed": doctor_passed(DOCTOR_TTS_CHECK), "current_avatar": backend_avatar(root),
            "m1_musetalk_fps": bench.get("m1_musetalk_fps"), "peaks_mib": bench.get("peaks_mib") or {}}


# ------------------------------------------------------------------------------------ choosing
def _resident(facts: dict[str, Any], model: str | None) -> dict[str, Any] | None:
    for row in facts["ollama"]["models"]:
        if model and row["name"] == model:
            return row
    return None


def _full_gpu(row: dict[str, Any] | None) -> bool:
    return bool(row) and row["size"] > 0 and row["size_vram"] == row["size"]


def _table(facts: dict[str, Any]) -> dict[str, int]:
    peaks = {k: int(v) for k, v in (facts.get("peaks_mib") or {}).items() if isinstance(v, (int, float))}
    return {**VRAM_MIB, **peaks}


def need_mib(avatar: str, tts: str, llm: str | None, facts: dict[str, Any]) -> int:
    table = _table(facts)
    total = table.get(f"avatar:{avatar}", 0) + table.get(f"tts:{tts}", 0)
    if llm:
        row = _resident(facts, llm)
        total += row["size_vram"] // 1048576 if row else table.get(f"llm:{llm}", table["llm:other"])
        total += table["overhead"]
    return total


def choose(facts: dict[str, Any], config: dict[str, Any], forced: str | None = None,
           start_tts: bool = False) -> dict[str, Any]:
    """Pick the profile. facts is what measure() returns; returns the governor.json body without utc.
    start_tts: sf-tts may be started for this choice (--apply, and doctor has passed it)."""
    gpu = facts["gpu"]
    live, fallback = config.get("live_model"), config.get("fallback_model")
    avatar = facts.get("current_avatar") or "wav2lip"
    live_row = _resident(facts, live)
    ollama_full = _full_gpu(live_row)
    measured = {"vram_total_mib": gpu.get("total_mib") or 0,
                "vram_free_mib": max(0, (gpu.get("total_mib") or 0) - (gpu.get("used_mib") or 0)),
                "ollama_full_gpu": ollama_full, "vram_source": gpu.get("source"), "backend_ok": facts["backend_ok"],
                "backend_avatar": avatar, "gateway_ok": facts["gateway_ok"], "tts_qwen_ok": facts["tts_qwen_ok"],
                "ollama_up": facts["ollama"]["up"]}

    def result(name: str, reason: str, llm: str | None = None, live_avatar: str | None = None) -> dict[str, Any]:
        row = PROFILES[name]
        return {"schema": 1, "profile": name, "live_avatar": live_avatar or row["live_avatar"], "tts": row["tts"],
                "llm": llm if row["llm"] else None, "script_mode": row["script_mode"], "reason": reason, "measured": measured}

    if forced:
        llm = live if PROFILES[forced]["llm"] else None
        # P2 is Kokoro with whichever live avatar the backend runs (see the loop below)
        return result(forced, f"forced by the operator ({forced})", llm,
                      "musetalk" if forced == "P2" and avatar == "musetalk" else None)
    if not facts["gateway_ok"]:
        return result("P3", "gateway /health does not answer ok; the exam cannot start until it does")
    if not facts["backend_ok"]:
        return result("P3", "backend /health is not ready; script mode with clips or still image")

    # which live model can answer from the GPU right now
    llm = None
    if ollama_full:
        llm = live
    elif fallback and fallback != live and _full_gpu(_resident(facts, fallback)):
        llm = fallback
    if llm is None:
        why = ("Ollama does not answer" if not facts["ollama"]["up"] else
               f"{live} is not resident" if live_row is None else f"{live} is not fully on the GPU (size_vram < size)")
        return result("P3", f"no live model: {why}")

    # budget: total minus what other processes hold minus the reserve. Ours is the resident Ollama models
    # (measured) plus the estimates for the running backend avatar and a running sf-tts.
    budget = None
    if gpu.get("total_mib") and gpu.get("used_mib") is not None:
        table = _table(facts)
        ours = sum(row["size_vram"] for row in facts["ollama"]["models"]) // 1048576
        ours += table.get(f"avatar:{avatar}", 0)
        ours += table["tts:qwen3_tts"] if facts["tts_qwen_ok"] else 0
        foreign = max(0, gpu["used_mib"] - ours)
        budget = gpu["total_mib"] - foreign - RESERVE_MIB
        measured["foreign_mib"] = foreign
        measured["budget_mib"] = budget

    qwen_tts = facts["tts_qwen_ok"] or (start_tts and facts.get("tts_qwen_passed"))
    fps = facts.get("m1_musetalk_fps")
    skipped = []
    for name in ("P0", "P1", "P2"):
        row = PROFILES[name]
        model = llm if name == "P2" else live
        if name != "P2" and llm != live:
            skipped.append(f"{name}: needs {live} on the GPU")
            continue
        # 2026-11-10: P2 (Kokoro) runs with whichever live avatar the backend loaded, so a box whose
        # config_box.yaml says musetalk is live without Qwen3-TTS. Only P0 keeps the bench gate: no bench client
        # exists yet, so P2 with MuseTalk is the operator's choice, made by setting model.type.
        row_avatar = "musetalk" if name == "P2" and avatar == "musetalk" else row["live_avatar"]
        if row_avatar != avatar:
            skipped.append(f"{name}: the backend runs {avatar} (model.type in config_box.yaml)")
            continue
        if row["tts"] == "qwen3_tts" and not qwen_tts:
            skipped.append(f"{name}: sf-tts not answering" + ("" if facts.get("tts_qwen_passed") else ", not passed by sfctl doctor"))
            continue
        if name == "P2" and row_avatar == "musetalk" and isinstance(fps, (int, float)) and fps < M1_MIN_FPS:
            skipped.append(f"{name}: live MuseTalk benched below {M1_MIN_FPS:.0f} fps")
            continue
        if name == "P0" and not (isinstance(fps, (int, float)) and fps >= M1_MIN_FPS):
            skipped.append(f"{name}: live MuseTalk not benched at {M1_MIN_FPS:.0f} fps")
            continue
        need = need_mib(row_avatar, row["tts"], model, facts)
        if budget is not None and need > budget:
            skipped.append(f"{name}: needs {need} MiB, budget {budget} MiB")
            continue
        fit = f"needs about {need} MiB of {budget} MiB budget" if budget is not None else "VRAM not measured"
        return result(name, f"{name} fits: {fit}" + (f" ({'; '.join(skipped)})" if skipped else ""), model,
                      row_avatar)
    return result("P3", "nothing live fits: " + "; ".join(skipped))


# ------------------------------------------------------------------------------------ writing and applying
def write_atomic(path: Path, body: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(body, handle, indent=1)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _systemctl(*args: str) -> bool:
    if not have_systemd():
        return False
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=120).returncode == 0


def preload(config: dict[str, Any]) -> None:
    """Load the live model without a keep_alive (the unit's OLLAMA_KEEP_ALIVE=-1 applies)."""
    http_json(config["ollama_url"] + "/api/generate", "POST", {"model": config["live_model"], "prompt": "", "stream": False},
              timeout=180)


def wait_until(check: Callable[[], bool], seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while True:
        if check():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(2)


def apply(choice: dict[str, Any], facts: dict[str, Any]) -> list[str]:
    """Bring sf-tts in line with the choice (start it for Qwen3-TTS, stop it otherwise). Updates
    facts["tts_qwen_ok"]. Returns what was done, one line each."""
    done = []
    url = service_urls()["tts"]
    if choice["tts"] == "qwen3_tts" and not facts["tts_qwen_ok"]:
        ok = _systemctl("start", "sf-tts.service") and wait_until(lambda: tts_ok(url), TTS_START_WAIT_S)
        facts["tts_qwen_ok"] = ok
        done.append("started sf-tts: " + ("answering" if ok else "NOT answering"))
    elif choice["tts"] != "qwen3_tts" and facts["tts_qwen_ok"]:
        ok = _systemctl("stop", "sf-tts.service")
        facts["tts_qwen_ok"] = not ok
        done.append("stopped sf-tts (this profile uses Kokoro): " + ("ok" if ok else "failed"))
    return done


def wait_ready(seconds: float = READY_WAIT_S, poll_s: float = READY_POLL_S,
               note: Callable[[bool, bool], None] | None = None) -> tuple[bool, bool]:
    """Poll gateway /health (ok) and backend /health (ready) every poll_s until both answer or seconds
    pass. Returns (gateway, backend). note(gateway, backend) is called about every 15 s while waiting."""
    urls = service_urls()
    deadline, last_note = time.monotonic() + max(0.0, seconds), time.monotonic()
    while True:
        gateway, backend = gateway_ok(urls["gateway"]), backend_ok(urls["backend"])
        left = deadline - time.monotonic()
        if (gateway and backend) or left <= 0:
            return gateway, backend
        if note and time.monotonic() - last_note >= 15:
            note(gateway, backend)
            last_note = time.monotonic()
        time.sleep(min(poll_s, left))


def not_ready(facts: dict[str, Any], waited_s: float) -> dict[str, Any]:
    """What run() returns instead of a profile when the services never came up. Nothing is written."""
    down = [name for name, ok in (("gateway /health", facts["gateway_ok"]), ("backend /health", facts["backend_ok"]))
            if not ok]
    return {"armed": False, "profile": None, "hint": NOT_READY_HINT,
            "reason": f"{' and '.join(down)} not ready after {waited_s:.0f} s; governor.json left as it was",
            "measured": {"gateway_ok": facts["gateway_ok"], "backend_ok": facts["backend_ok"]}}


def run(apply_changes: bool = False, forced: str | None = None, dry_run: bool = False, root: Path = ROOT,
        wait_s: float = READY_WAIT_S, poll_s: float = READY_POLL_S,
        note: Callable[[bool, bool], None] | None = None) -> tuple[int, dict]:
    """Measure, choose, write. Unless a profile is forced, it first waits up to wait_s for gateway and
    backend /health; if they never answer it returns (EXIT_NOT_READY, not_ready(...)) and writes nothing,
    so a starting service never turns into a P3 (contract 10e)."""
    config = models_config(root)
    facts = measure(config, root)
    deadline, last_note = time.monotonic() + max(0.0, wait_s), time.monotonic()
    while not forced and not (facts["gateway_ok"] and facts["backend_ok"]):
        left = deadline - time.monotonic()
        if left <= 0:
            return EXIT_NOT_READY, not_ready(facts, wait_s)
        if note and time.monotonic() - last_note >= 15:
            note(facts["gateway_ok"], facts["backend_ok"])
            last_note = time.monotonic()
        time.sleep(min(poll_s, left))
        facts = measure(config, root)
    actions = []
    if apply_changes and facts["ollama"]["up"] and _resident(facts, config.get("live_model")) is None:
        preload(config)
        facts["ollama"] = ollama_ps(config["ollama_url"])
        actions.append(f"loaded {config.get('live_model')} into Ollama")
    start_tts = apply_changes and have_systemd()
    choice = choose(facts, config, forced, start_tts)
    if apply_changes:
        actions += apply(choice, facts)
        if choice["tts"] == "qwen3_tts" and not facts["tts_qwen_ok"] and not forced:
            choice = choose(facts, config, None, start_tts=False)
            choice["reason"] += " (sf-tts did not answer after the start)"
    choice["utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if actions:
        choice["actions"] = actions
    if not dry_run:
        target = output_path()
        if target is None:
            print("box-only: set SF_GOVERNOR_JSON or XDG_RUNTIME_DIR (or use --dry-run)", file=sys.stderr)
            return 2, choice
        write_atomic(target, choice)
        if os.environ.get("SF_HOME"):
            write_atomic(Path(os.environ["SF_HOME"]) / "state" / "governor.json", choice)
    return (0 if facts["gateway_ok"] else 1), choice


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pick the SprintForge profile (P0-P3) before a session.")
    parser.add_argument("--apply", action="store_true", help="also load the model and start or stop sf-tts to match")
    parser.add_argument("--profile", choices=sorted(PROFILES), help="force a profile (rehearsal, the server administrator's plan B)")
    parser.add_argument("--dry-run", action="store_true", help="print the choice, write nothing")
    parser.add_argument("--wait", type=float, default=READY_WAIT_S,
                        help=f"seconds to wait for gateway and backend /health (default {READY_WAIT_S:.0f})")
    args = parser.parse_args(argv)
    code, choice = run(args.apply, args.profile, args.dry_run, wait_s=args.wait,
                       note=lambda g, b: print(f"  waiting: gateway {'up' if g else 'down'}, "
                                               f"backend {'ready' if b else 'loading'}", flush=True))
    if choice.get("armed") is False:
        print(f"governor not armed: {choice['reason']}")
        print(f"  {choice['hint']} (or sfctl arm --profile P3 for script mode)")
        return code
    m = choice["measured"]
    print(f"profile {choice['profile']}: avatar {choice['live_avatar']}, tts {choice['tts']}, llm {choice['llm'] or 'none'}"
          f"{', script mode' if choice['script_mode'] else ''}")
    print(f"  reason: {choice['reason']}")
    print(f"  VRAM {m['vram_total_mib']} MiB total, {m['vram_free_mib']} MiB free ({m['vram_source']}); "
          f"Ollama full GPU: {m['ollama_full_gpu']}; backend avatar {m['backend_avatar']}")
    for line in choice.get("actions", []):
        print(f"  did: {line}")
    if args.dry_run:
        print(json.dumps(choice, indent=1))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
