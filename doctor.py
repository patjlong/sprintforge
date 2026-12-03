#!/usr/bin/env python3
"""Check what the SprintForge prototype needs on this machine and print what is missing.

    python doctor.py            (any Python 3.9 or newer; standard library only)
    python doctor.py --hash     (also checks model file SHA256 sums; slower)

Read only: it installs, downloads, starts and stops nothing. It only asks local ports and
Ollama for their status, and each configured assist host for /health.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WIN = sys.platform == "win32"
BIN = "Scripts" if WIN else "bin"
EXE = ".exe" if WIN else ""
GATEWAY_PY = ROOT / "gateway-venv" / BIN / f"python{EXE}"
BACKEND_PY = ROOT / "upstream" / ".venv" / BIN / f"python{EXE}"
PORTS = {38100: "gateway", 38110: "lip-sync backend", 38111: "web page", 38120: "retrieval agent"}
HASHES = {
    "models/kokoro/kokoro-v1.0.int8.onnx": "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb",
    "models/kokoro/voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
    "upstream/models/wav2lip.pth": "b22d7ac86295df667644b17254dc71250c2600b89e20403e90e58812450bc173",
}

results: list[tuple[str, str, str]] = []  # (level, item, detail)


def set_root(root: Path) -> None:
    global ROOT, GATEWAY_PY, BACKEND_PY
    ROOT = root
    GATEWAY_PY = ROOT / "gateway-venv" / BIN / f"python{EXE}"
    BACKEND_PY = ROOT / "upstream" / ".venv" / BIN / f"python{EXE}"


def report(level: str, item: str, detail: str = "") -> None:
    results.append((level, item, detail))
    print(f"[{level:4}] {item}" + (f": {detail}" if detail else ""))


def run(cmd: list[str], timeout: float = 60) -> tuple[int, str]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return done.returncode, (done.stdout + done.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, str(exc)


def http_json(url: str, timeout: float = 3, headers: dict[str, str] | None = None) -> dict | None:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception:
        return None


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def hf_cached(repo: str) -> bool:
    home = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
    hub = Path(os.environ.get("HF_HUB_CACHE", home / "hub"))
    snapshots = hub / ("models--" + repo.replace("/", "--")) / "snapshots"
    return snapshots.is_dir() and any(snapshots.iterdir())


def check_tools() -> None:
    print("\nTools")
    for name, hint in (("uv", "https://docs.astral.sh/uv/"), ("node", "Node.js 20 LTS or newer"), ("npm", "comes with Node.js"),
                       ("ollama", "https://ollama.com/download")):
        path = shutil.which(name)
        if not path:
            report("MISS", name, f"not on PATH ({hint})")
            continue
        code, out = run([path, "--version"], 20)
        report("OK" if code == 0 else "WARN", name, out.splitlines()[0] if out else path)
    smi = shutil.which("nvidia-smi")
    if not smi:
        report("MISS", "NVIDIA GPU", "nvidia-smi not found; lip-sync and the student-view voice need an NVIDIA GPU and driver")
    else:
        code, out = run([smi, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"], 20)
        report("OK" if code == 0 and out else "WARN", "NVIDIA GPU", out or "nvidia-smi returned nothing")


def check_envs() -> None:
    print("\nPython environments and web dependencies")
    if not GATEWAY_PY.exists():
        report("MISS", "gateway-venv", "run the setup script")
    else:
        code, out = run([str(GATEWAY_PY), "-c", "import faster_whisper, kokoro_onnx, onnxruntime, numpy, PIL, pypdf; print('imports ok')"])
        report("OK" if code == 0 else "MISS", "gateway-venv packages", out.splitlines()[-1] if out else "")
    if not BACKEND_PY.exists():
        report("MISS", "upstream/.venv", "run the setup script")
    else:
        code, out = run([str(BACKEND_PY), "-c", "import torch, aiortc, cv2; print('torch', torch.__version__, 'cuda', torch.cuda.is_available())"], 180)
        last = out.splitlines()[-1] if out else ""
        if code != 0:
            report("MISS", "upstream/.venv packages", last)
        else:
            report("OK" if "cuda True" in last else "WARN", "upstream/.venv packages", last + ("" if "cuda True" in last else " (torch sees no CUDA GPU)"))
    vite = ROOT / "upstream" / "web" / "node_modules" / "vite" / "bin" / "vite.js"
    report("OK" if vite.exists() else "MISS", "web dependencies (node_modules)", "" if vite.exists() else "run npm ci in upstream/web (the setup script does this)")


def check_models(do_hash: bool) -> None:
    print("\nModels")
    for rel, label in (("models/kokoro/kokoro-v1.0.int8.onnx", "Kokoro voice model"), ("models/kokoro/voices-v1.0.bin", "Kokoro voices"),
                       ("upstream/models/wav2lip.pth", "Wav2Lip weights")):
        path = ROOT / rel
        if not path.exists():
            report("MISS", label, f"{rel} not found")
            continue
        detail = f"{rel}, {path.stat().st_size / 1e6:.0f} MB"
        if do_hash:
            ok = sha256(path) == HASHES[rel]
            report("OK" if ok else "WARN", label, detail + (", SHA256 matches" if ok else ", SHA256 differs from the tested file"))
        else:
            report("OK", label, detail)
    report("OK" if hf_cached("Systran/faster-whisper-base.en") else "MISS", "faster-whisper base.en", "Hugging Face cache, Systran/faster-whisper-base.en")
    report("OK" if hf_cached("openai/whisper-base") else "INFO", "backend fallback Whisper (optional)", "openai/whisper-base in the Hugging Face cache")
    torch_home = Path(os.environ.get("TORCH_HOME", Path.home() / ".cache" / "torch"))
    s3fd = torch_home / "hub" / "checkpoints" / "s3fd-619a316812.pth"
    report("OK" if s3fd.exists() else "INFO", "S3FD face detector (for building lip-sync avatars)", str(s3fd) if s3fd.exists() else "downloads on first avatar build")
    config = (ROOT / "upstream" / "config" / "config_poc.yaml").read_text(encoding="utf-8")
    match = re.search(r"(?m)^\s*avatar_id:\s*(\S+)", config)
    avatar = match.group(1) if match else ""
    folder = ROOT / "upstream" / "data" / "avatars" / avatar
    report("OK" if (folder / "coords.pkl").exists() else "MISS", f"default lip-sync avatar '{avatar}'",
           f"upstream/data/avatars/{avatar}" + ("" if (folder / "coords.pkl").exists() else " not found"))


def check_ollama(sources: dict) -> None:
    print("\nOllama")
    tags = http_json("http://127.0.0.1:11434/api/tags")
    if tags is None:
        report("MISS", "Ollama server", "nothing answers on 127.0.0.1:11434")
        return
    names = {m.get("name", "") for m in tags.get("models", [])}
    report("OK", "Ollama server", f"{len(names)} models")
    report("OK" if "llama3.2:latest" in names else "MISS", "llama3.2", "" if "llama3.2:latest" in names else "run: ollama pull llama3.2")
    if sources.get("retrieval", {}).get("enabled"):
        found = any(n.startswith("nomic-embed-text") for n in names)
        report("OK" if found else "MISS", "nomic-embed-text (retrieval is on)", "" if found else "run: ollama pull nomic-embed-text")


def check_ports() -> None:
    print("\nPorts")
    for port, name in PORTS.items():
        if not port_in_use(port):
            report("OK", f"{port} {name}", "free")
            continue
        health = http_json(f"http://127.0.0.1:{port}/health", 2) if port != 38111 else None
        service = (health or {}).get("service")
        detail = f"in use by {service}" if service else ("in use (answers /health)" if health else "in use")
        report("INFO", f"{port} {name}", detail + " (fine if SprintForge is running)")


def check_assist(sources: dict) -> None:
    hosts = sources.get("assist", {}).get("hosts", [])
    print("\nAssist hosts")
    if not hosts:
        report("INFO", "assist hosts", "none configured (optional; everything runs on this machine)")
        return
    for host in hosts:
        name = str(host.get("name", host.get("url")))
        token_file = Path(str(host.get("token_file", ""))).expanduser() if host.get("token_file") else None
        if token_file and not token_file.exists():
            report("MISS", f"assist host {name}", f"token file {token_file} not found (the host is skipped)")
            continue
        headers = {"Authorization": "Bearer " + token_file.read_text(encoding="utf-8").strip()} if token_file else {}
        health = http_json(str(host.get("url", "")).rstrip("/") + "/health", 3, headers)
        report("OK" if health else "WARN", f"assist host {name}", "answers /health" if health else f"no answer from {host.get('url')}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the SprintForge prototype setup on this machine.")
    parser.add_argument("--hash", action="store_true", help="also compare model files against the tested SHA256 sums")
    parser.add_argument("--root", help="check another copy of the prototype instead of this folder")
    args = parser.parse_args()
    if args.root:
        set_root(Path(args.root).expanduser().resolve())
    print(f"SprintForge doctor, folder: {ROOT}")
    try:
        sources = json.loads((ROOT / "config" / "sources.json").read_text(encoding="utf-8"))
        report("OK", "config/sources.json", "parsed")
    except (OSError, json.JSONDecodeError) as exc:
        sources = {}
        report("MISS", "config/sources.json", str(exc))
    check_tools()
    check_envs()
    check_models(args.hash)
    check_ollama(sources)
    check_ports()
    check_assist(sources)
    missing = [item for level, item, _ in results if level == "MISS"]
    print("\nSummary")
    if missing:
        print("Missing: " + "; ".join(missing))
        print("See README.md. Most of these are fixed by running the setup script again.")
        return 1
    print("Everything the prototype needs was found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
