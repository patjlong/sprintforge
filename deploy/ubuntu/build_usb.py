#!/usr/bin/env python3
"""SprintForge USB builder, laptop side (Sprint 2, plan "Build pipeline on the laptop"), added 2026-10-13.

Builds the SPRINTFORGE stick image under deploy/ubuntu/build/stick/ and copies it to the stick.
The layout, manifest and dist rules are binding in deploy/ubuntu/CONTRACT.md (sections 2, 10c, 10d, 10e).
Runs on Windows with Python 3.12 (py -3.12). No step needs Docker (updated 2026-10-14: Docker Desktop is
not usable on the laptop); the Dockerfiles in docker/ stay as optional references only.

Steps, each with --dry-run (prints the plan, writes nothing, never touches the stick):
  export     copy only allowlisted dev-tree files (export_allowlist.txt) into build/export/sprintforge-<ver>/,
             scrub them, and tar them to payload/app/sprintforge-<ver>.tar (the dry run scrubs the sources)
  scrub      scan the staged export (dist included), the app tar and the stick-root files for private markers
  dist       build the web dist into the export (deploy/ubuntu/build_dist.py --out), scrub it, re-tar
  tools      copy python-build-standalone 3.11 and uv from the download staging tree into payload/tools,
             each checked against its published sha256 list
  wheels     a hashed lock per venv with uv when uv is on PATH (uv pip compile for CPython 3.11,
             x86_64-manylinux_2_28), then host pip downloads binary wheels for that target
             (pip download --only-binary=:all: --platform manylinux_2_28_x86_64 and every older manylinux tag
             --python-version 3.11 --implementation cp); the few pure-python sdists PyPI has no wheel for are
             built into py3-none-any wheels on the laptop
  models     copy local weights (kokoro, wav2lip, s3fd, faster-whisper) and the staged downloads (MuseTalk,
             sd-vae, whisper-tiny, Parakeet, Qwen3-TTS) into payload/models, symlinks resolved, each staged
             file checked against the Hugging Face etag recorded at download
  ollama     copy Ollama manifests + blobs (sha256-checked, never keys); re-pack the runtime .tar.zst to .tar.gz
             (zstandard, zstd, the Windows bsdtar, or WSL Ubuntu-24.04 when it has zstd)
  avatars    copy the prepared Professor Duke avatars (upstream/data/avatars/prof_duke*) into payload/avatars;
             skipped with a message while the persona and prep work has not produced them
  clips      copy the pre-rendered Duke bank clips ($SF_CLIPS_DIR or runtime/clips) into payload/clips; skipped
             with a message while there are none
  manifest   hash every payload file, split files over 3.9 GiB, write setup/manifest.json (with the installed
             size estimate per tier against the 40 GB budget, contract 10e) and setup/SHA256SUMS
  stick      check the image (ASCII names, LF, case collisions, sizes) and the stick label, then copy it;
             reports which stick-root files (probe, START-HERE, the "Launch this" and "Save logs to USB" launchers,
             the drive icon files) differ from deploy/ubuntu/stick; old launcher names found at the stick root
             (SprintForge-Setup, SprintForge-Collect) are moved into _old/ on the stick, never deleted
  verify     re-hash every file on the stick against SHA256SUMS (eject and re-insert first)
  downloads  print the download table: staged, already in the image, or still pending (needs Pat's yes)
  estimate   print the payload and installed-size estimate per tier from what is built or staged now
  all        export, dist, scrub, tools, wheels, models, ollama, avatars, clips, manifest, stick, verify

The approved downloads are read from the staging tree (--stage-dir, SF_STAGE_DIR, default <dev root>/../sf-stage)
as download_manifest.json lists them; nothing is re-fetched. Nothing here downloads on its own (the wheels
step is the one place that reaches PyPI and download.pytorch.org, and only when run without --dry-run),
commits or deletes source files. The only removals are of this tool's own outputs under the build folder
(a re-staged export, a re-packed tar, stale parts); stale wheels and app tars are moved aside, not deleted.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.parse
import zipfile
from pathlib import Path
from typing import Callable, Iterable

HERE = Path(__file__).resolve().parent                  # deploy/ubuntu
DEV_ROOT = HERE.parents[1]
UPSTREAM = DEV_ROOT / "upstream"
sys.dont_write_bytecode = True  # no __pycache__ next to the builder
sys.path.insert(0, str(HERE))
import scrub  # noqa: E402  (same folder)

DEFAULT_BUILD = HERE / "build"                          # gitignored (root .gitignore: deploy/ubuntu/build/)
ALLOWLIST = HERE / "export_allowlist.txt"
DOWNLOAD_MANIFEST = HERE / "download_manifest.json"
REQUIREMENTS = HERE / "requirements"
STICK_SRC = HERE / "stick"                              # START-HERE.txt, setup.sh, probe.sh, probe.py, launchers
# the double-click programs at the stick root, both built from stick/launcher/sprintforge-setup.c (its header has
# the gcc lines): "Launch this", and "Save logs to USB" (-DSF_COLLECT) for diagnostic bundles (contract 10f, 10g).
# The names carry spaces; that is fine on exFAT and passes the ASCII check.
STICK_LAUNCHERS = ("Launch this", "Save logs to USB", "Update SprintForge")
# the names these launchers had before 2026-10-15; found at the root of a stick, they move into _old/ (never deleted)
STICK_OBSOLETE = ("SprintForge-Setup", "SprintForge-Collect")
STICK_OLD_DIR = "_old"
SFSETUP_SRC = HERE / "sfsetup"                          # copied to setup/sfsetup/ when it exists
BUILD_DIST = HERE / "build_dist.py"                     # owned by another stage (CONTRACT.md 10d)
SCRUB_EXCEPTIONS = HERE / "scrub_exceptions.txt"

LABEL = "SPRINTFORGE"
DEFAULT_TARGET = "D:\\"
GIB = 1024 ** 3
SPLIT_AT = int(3.9 * GIB)                               # files above this are split (contract 10c)
PART_SIZE = SPLIT_AT
FAT32_MAX = 4 * GIB - 1
CHUNK = 8 * 1024 * 1024
VERSION_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}-\d+$")
PART_RE = re.compile(r"\.part\d{3}$")
LF_SUFFIXES = {".sh", ".py", ".txt", ".service", ".target"}
EOL_NORMALIZE = LF_SUFFIXES | {".json", ".yaml", ".yml"}  # the root .gitattributes 'text eol=lf' set
LF_SKIP_PREFIXES = ("payload/models/", "payload/wheels/", "payload/ollama/", "payload/avatars/", "payload/clips/")
FAT_BAD_CHARS = set('<>:"\\|?*')

PYPI_INDEX = "https://pypi.org/simple"
CU128_INDEX = "https://download.pytorch.org/whl/cu128"
OLLAMA_VERSION = "0.40.3"
# Wheels target glibc 2.28: the box runs Ubuntu 26.04 (contract 10e, glibc 2.4x) and the jammy test env 2.35;
# torch 2.9.1+cu128 itself is tagged manylinux_2_28.
MANYLINUX = "2_28"
# pip 25 widens only manylinux2014 and manylinux2010 to older tags (pip/_internal/utils/compatibility_tags.py,
# _get_custom_platforms, checked 2026-10-14), so a lone --platform manylinux_2_28_x86_64 would reject the many
# wheels tagged manylinux_2_17 (numpy 1.26, PyYAML, ...). Every older glibc tag is passed explicitly.
PIP_PLATFORMS = [f"manylinux_{MANYLINUX}_x86_64"] + [f"manylinux_2_{m}_x86_64" for m in range(27, 4, -1)] + [
    "manylinux2014_x86_64", "manylinux2010_x86_64", "manylinux1_x86_64"]
# Pure-python packages PyPI ships only as an sdist. They are built into py3-none-any wheels on the laptop.
# antlr4-python3-runtime 4.9.3 is pinned by omegaconf 2.3 (the laptop's uv cache built it from its sdist).
SDIST_BUILD = {"antlr4-python3-runtime": "4.9.3",
               "sox": "1.5.0"}  # pysox, pulled in by qwen-tts-hf (tts venv); PyPI has only the source, pure python
WSL_DISTRO = "Ubuntu-24.04"                             # zstd fallback for the Ollama re-pack
# The approved downloads (2026-10-13) sit here as fetched; download_manifest.json 'staged' maps them.
SF_STAGE = Path(os.environ.get("SF_STAGE_DIR") or DEV_ROOT.parent / "sf-stage")
HF_META = Path(".cache") / "huggingface" / "download"   # what huggingface_hub records next to a local_dir fetch
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
VENVS = {
    "backend": {"tier": "floor", "extra_index": CU128_INDEX},
    "gateway": {"tier": "floor", "extra_index": None},
    "tts": {"tier": "upgrade", "extra_index": CU128_INDEX},
}
OLLAMA_MODELS = {"llama3.2:latest": "floor", "qwen3:4b-instruct-2507-q4_K_M": "upgrade"}
KIND_ORDER = ["tool", "wheelhouse", "ollama-runtime", "ollama-model", "model", "avatar", "clips", "app"]

HF_HUB = Path(os.environ.get("HF_HUB_CACHE")
              or Path(os.environ.get("HF_HOME", str(Path.home() / ".cache" / "huggingface"))) / "hub")
TORCH_HUB = Path(os.environ.get("TORCH_HOME", str(Path.home() / ".cache" / "torch"))) / "hub"
OLLAMA_STORE = Path(os.environ.get("OLLAMA_MODELS", str(Path.home() / ".ollama" / "models")))

# Weights already on the laptop. 'dest' is the stick folder, 'target' the folder under $SF_HOME.
LOCAL_MODELS = [
    {"item": "model-kokoro-onnx", "tier": "floor", "src": DEV_ROOT / "models" / "kokoro" / "kokoro-v1.0.int8.onnx",
     "dest": "payload/models/kokoro/", "target": "models/kokoro",
     "url": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx"},
    {"item": "model-kokoro-voices", "tier": "floor", "src": DEV_ROOT / "models" / "kokoro" / "voices-v1.0.bin",
     "dest": "payload/models/kokoro/", "target": "models/kokoro",
     "url": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"},
    {"item": "model-wav2lip", "tier": "floor", "src": UPSTREAM / "models" / "wav2lip.pth",
     "dest": "payload/models/upstream/", "target": "models/upstream", "url": None},
    # S3FD face detection is only used by avatar prep (custom lip-sync builds, hidden on the box), not at runtime
    {"item": "model-s3fd", "tier": "upgrade", "src": TORCH_HUB / "checkpoints" / "s3fd-619a316812.pth",
     "dest": "payload/models/torch/hub/checkpoints/", "target": "home/.cache/torch/hub/checkpoints",
     "url": "https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth"},
    {"item": "model-faster-whisper-base-en", "tier": "floor", "hf_repo": "Systran/faster-whisper-base.en"},
    {"item": "model-faster-whisper-small-en", "tier": "floor", "hf_repo": "Systran/faster-whisper-small.en"},
]
for _m in LOCAL_MODELS:
    if "hf_repo" in _m:
        _d = "models--" + _m["hf_repo"].replace("/", "--")
        _m.update(dest=f"payload/models/hf/hub/{_d}/", target=f"home/.cache/huggingface/hub/{_d}", url=None)

# Prepared avatars (MuseTalk and Wav2Lip prep output, plan "Professor Duke" step 4) and pre-rendered bank clips
# (contract section 7). Only the synthetic Duke persona ever goes on the stick.
AVATARS_SRC = UPSTREAM / "data" / "avatars"
AVATAR_ALLOW = ["prof_duke*"]
CLIPS_SRC = Path(os.environ.get("SF_CLIPS_DIR") or DEV_ROOT / "runtime" / "clips")
CLIP_ID_RE = re.compile(r"^[0-9a-f]{20}$")              # sha256(engine|voice|model|text)[:20], contract 7
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

# Installed footprint (contract 10e): 80 GB quota per team for everything, at most 40 GB installed.
INSTALL_BUDGET = 40 * 10 ** 9                           # decimal GB, the stricter reading of "40 GB"
VENV_BASE = 25 * 1024 ** 2                              # a uv venv before any wheel (links, activate scripts)
# Used only where nothing is built or staged yet (dry run, before the wheels step). Payload is the wheel
# download, installed is the unpacked venv. Calibrated on public wheel sizes for torch 2.9.1+cu128 and its
# nvidia-* runtime wheels, and on the laptop's own backend venv (torch 2.5 cu124 on Windows, 5.3 GB measured
# 2026-10-14). Replaced by measured numbers as soon as the wheelhouse exists.
ASSUMED = {
    "wheels-backend": {"payload": 4.3e9, "installed": 7.4e9, "shared_with_tts": 6.2e9},
    "wheels-gateway": {"payload": 0.35e9, "installed": 0.9e9},
    "wheels-tts": {"payload": 4.0e9, "installed": 6.9e9},
    "ollama-model-qwen3-4b-instruct-2507-q4_K_M": {"payload": 2.5e9, "installed": 2.5e9},
    "avatar-prof_duke": {"payload": 0.6e9, "installed": 0.6e9},
    "avatar-prof_duke_musetalk": {"payload": 0.8e9, "installed": 0.8e9},
    "clips-am_michael": {"payload": 0.3e9, "installed": 0.3e9},
    "clips-aiden": {"payload": 0.3e9, "installed": 0.3e9},
    "dist": {"payload": 15e6, "installed": 15e6},
    "ollama-runtime-gz-ratio": {"payload": 1.25},
}

# Built-in deny list for the export. The allowlist cannot override it. Matched ignoring case.
DENY = [
    "**/*.ps1", "**/*.ps1.*", "**/*.bat", "**/*.cmd", "**/*.lnk", "**/*.bak", "**/*.bak-*",
    "**/config_poc.yaml",
    "runtime/**", "sessions/**", "assets/**", "archive/**", "model-download/**", "models/**",
    "gateway-venv/**", "vendor/**", "deploy/mini/**", "deploy/persona/**", "deploy/ubuntu/build/**",
    "**/avatar-selection.json", "**/avatar-candidates.json", "**/instance.json", "**/persona-cards.json",
    "config/sources.json", "config/retrieval-laptop.json", "controller/tests/**",
    "upstream/.venv/**", "upstream/web/node_modules/**", "upstream/web/public/demo/**",
    "upstream/data/**", "upstream/models/**", "upstream/logs/**", "upstream/ssl_certs/**",
    "**/pat_*", "**/pat_*/**", "**/*pat_avatar*", "**/*pat_avatar*/**",
    "**/*jaxon*", "**/*jaxon*/**",
    "**/*blocklist*.json", "**/brainstorm*.json",
    "**/__pycache__/**", "**/*.pyc", "**/*.egg-info/**", "**/.git/**", "**/node_modules/**",
    "**/*.key", "**/*.pem", "**/*.crt", "**/*.p12", "**/id_ed25519*", "**/.env", "**/.env.*", "**/*.log",
]


# ---------------------------------------------------------------------------------------------- helpers
def say(step: str, message: str) -> None:
    print(f"[{step}] {message}", flush=True)


longpath = scrub.longpath  # \\?\ form on Windows: build trees can sit under long folders


def show(p: Path) -> str:
    s = str(p)
    return s[4:] if s.startswith("\\\\?\\") else s


def human(n: int) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024
    return f"{n} B"


def glob_to_regex(pattern: str) -> re.Pattern:
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z", re.I)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def copy_hashed(src: Path, dst: Path) -> str:
    """Copies src (symlinks followed) to dst through a temp name and returns the sha256 of what was read."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".sfcopy-tmp")
    h = hashlib.sha256()
    with src.open("rb") as fin, tmp.open("wb") as fout:
        while chunk := fin.read(CHUNK):
            h.update(chunk)
            fout.write(chunk)
        fout.flush()
        os.fsync(fout.fileno())
    os.replace(tmp, dst)
    return h.hexdigest()


def _has_module(name: str) -> bool:
    import importlib.util
    return importlib.util.find_spec(name) is not None


def walk_files(root: Path) -> Iterable[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            yield Path(dirpath) / name


def _git(repo: Path, *args: str, timeout: int = 120) -> subprocess.CompletedProcess | None:
    """A read-only git call (no optional locks, so not even the index stat cache is rewritten)."""
    try:
        return subprocess.run(["git", "--no-optional-locks", "-C", str(repo), *args], capture_output=True, text=True,
                              timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def git_state(repo: Path) -> dict:
    """What a repo holds right now: HEAD (None before the first commit), branch, and counts of staged,
    changed-but-unstaged and untracked paths. Uncommitted work is fine (Pat runs the commits)."""
    state = {"head": None, "branch": None, "staged": 0, "changed": 0, "untracked": 0, "readable": False}
    rev = _git(repo, "rev-parse", "--verify", "-q", "HEAD")
    if rev is not None and rev.returncode == 0 and rev.stdout.strip():
        state["head"] = rev.stdout.strip()
    branch = _git(repo, "symbolic-ref", "--short", "-q", "HEAD")
    if branch is not None and branch.returncode == 0:
        state["branch"] = branch.stdout.strip() or None
    status = _git(repo, "status", "--porcelain=v1", "--untracked-files=normal")
    if status is not None and status.returncode == 0:
        state["readable"] = True
        for line in status.stdout.splitlines():
            if line.startswith("??"):
                state["untracked"] += 1
                continue
            if line[:1] not in (" ", "?"):
                state["staged"] += 1
            if line[1:2] not in (" ", ""):
                state["changed"] += 1
    return state


def git_rev(repo: Path, state: dict | None = None) -> str:
    """One string for manifest.commits: '<sha>' or '<sha>+dirty', or 'uncommitted (...)' before the first
    commit, with the branch and the counts so the record still says which working tree was built."""
    s = state or git_state(repo)
    if not s["readable"]:
        return "uncommitted (git state not readable)"
    counts = f"{s['staged']} staged, {s['changed']} changed, {s['untracked']} untracked"
    branch = f"branch {s['branch']}; " if s["branch"] else ""
    if s["head"]:
        dirty = s["staged"] or s["changed"] or s["untracked"]
        return s["head"] + (f"+dirty ({branch}{counts})" if dirty else "")
    return f"uncommitted (no commit yet; {branch}{counts})"


def commits() -> dict[str, str]:
    return {"root": git_rev(DEV_ROOT), "upstream": git_rev(UPSTREAM)}


def git_record() -> dict:
    """The full git state of both repos, for BUILD-INFO.json and manifest.json (extra keys, ignored by setup)."""
    return {"root": git_state(DEV_ROOT), "upstream": git_state(UPSTREAM)}


def load_download_manifest() -> list[dict]:
    return json.loads(DOWNLOAD_MANIFEST.read_text(encoding="utf-8"))["artifacts"]


# ---------------------------------------------------------------------------------------------- staged downloads
def git_blob_sha1(path: Path) -> str:
    """The id git (and so Hugging Face, as the etag of a non-LFS file) gives a file's content."""
    h = hashlib.sha1(f"blob {path.stat().st_size}\0".encode())
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def hf_meta(repo_dir: Path, rel: str) -> tuple[str, str] | None:
    """(revision, etag) huggingface_hub recorded for one file of a local_dir download, or None."""
    try:
        lines = (repo_dir / HF_META / (rel + ".metadata")).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    return (lines[0].strip(), lines[1].strip().strip('"').lower()) if len(lines) >= 2 else None


def read_sums_file(path: Path) -> dict[str, str]:
    """{file name: sha256} from a published 'sha256  name' list (sha256sum, SHA256SUMS or a .sha256 file)."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 2 and SHA256_RE.match(parts[0].lower()):
            out[parts[-1].lstrip("*").removeprefix("./")] = parts[0].lower()
    return out


def staged_files(art: dict, stage_root: Path) -> tuple[list[dict], str | None] | None:
    """The fetched files of one artifact in the staging tree, or None when it was not fetched.
    Returns ([{"src", "rel" (path under the destination), "size", "sha256" or None, "gitsha1" or None}],
    revision or None). Raises FileNotFoundError when a listed file or its checksum record is missing."""
    st = art.get("staged")
    if not st:
        return None
    repo = stage_root / st["dir"]
    if not repo.is_dir():
        raise FileNotFoundError(f"{art['id']}: {show(repo)} is not there")
    base = st.get("base", "").strip("/")
    globs, exclude = st.get("files") or ["*"], st.get("exclude") or []
    sums = read_sums_file(stage_root / st["sums"]) if st.get("sums") else None
    one = art.get("sha256") if len(globs) == 1 and not any(c in globs[0] for c in "*?[") else None
    found, revisions, hit = [], set(), set()
    for f in walk_files(repo):
        rel = f.relative_to(repo).as_posix()
        if rel.startswith(".cache/") or any(fnmatch.fnmatchcase(rel, g) for g in exclude):
            continue
        matched = [g for g in globs if fnmatch.fnmatchcase(rel, g)]
        if not matched:
            continue
        hit.update(matched)
        if base and not rel.startswith(base + "/"):
            raise FileNotFoundError(f"{art['id']}: {rel} is outside base {base}/")
        entry = {"src": f, "rel": rel[len(base) + 1:] if base else rel, "size": f.stat().st_size,
                 "sha256": one, "gitsha1": None}
        meta = hf_meta(repo, rel)
        if meta:
            revisions.add(meta[0])
            if SHA256_RE.match(meta[1]):
                if one and one != meta[1]:
                    raise FileNotFoundError(f"{art['id']}: download_manifest sha256 differs from the Hugging Face etag")
                entry["sha256"] = meta[1]
            elif SHA1_RE.match(meta[1]):
                entry["gitsha1"] = meta[1]
        if sums is not None:
            name = st.get("sums_name") or f.name
            if name not in sums:
                raise FileNotFoundError(f"{art['id']}: {name} is not in {st['sums']}")
            if entry["sha256"] and entry["sha256"] != sums[name]:
                raise FileNotFoundError(f"{art['id']}: download_manifest sha256 differs from {st['sums']}")
            entry["sha256"] = sums[name]
        found.append(entry)
    missing = [g for g in globs if g not in hit]
    if missing:
        raise FileNotFoundError(f"{art['id']}: nothing in {show(repo)} matches {missing}")
    revision = revisions.pop() if len(revisions) == 1 else None
    if st.get("hf_cache"):
        if revision is None:
            raise FileNotFoundError(f"{art['id']}: one Hugging Face revision is needed for the cache layout, "
                                    f"found {sorted(revisions) or 'none'}")
        for e in found:
            e["rel"] = f"snapshots/{revision}/{e['rel']}"
    return found, revision


def artifact_status(ctx: "Ctx", art: dict) -> str:
    """'image' (already in the stick image), 'staged', 'vendored' (a dev: artifact already in the tree)
    or 'PENDING' (not fetched: needs Pat's yes); 'not needed' when download_manifest says so."""
    if (art.get("fetched") or {}).get("status") == "not-needed":
        return "not needed"
    dest = art.get("destination", "")
    if art.get("kind") == "ollama-model":
        tag = art["source"]["tag"]
        if ollama_manifest_path(ctx.image / "payload" / "ollama" / "models", tag).is_file():
            return "image"
        return "staged" if ollama_manifest_path(ctx.build / "ollama-models", tag).is_file() else "PENDING"
    if dest.startswith("payload/"):
        p = ctx.image / dest
        if (p.is_dir() and any(p.iterdir())) or p.is_file():
            return "image"
    elif dest.startswith("dev:"):
        p = DEV_ROOT / dest.split(":", 1)[1]
        names = [Path(n).name for n in (art.get("source", {}).get("files") or []) if Path(n).suffix == ".py"]
        if p.is_dir() and names and all((p / n).is_file() for n in names):
            return "vendored"
    try:
        return "staged" if staged_files(art, ctx.fetched) is not None else "PENDING"
    except FileNotFoundError:
        return "PENDING"


def place_staged(ctx: "Ctx", art: dict, step: str) -> tuple[int, int]:
    """Copies one staged artifact into the image, each file checked against its recorded hash.
    Writes refs/main for a Hugging Face cache layout. Returns (files copied, files kept)."""
    files, revision = staged_files(art, ctx.fetched)
    results = [place(ctx, e["src"], art["destination"] + e["rel"], e["sha256"], e["gitsha1"]) for e in files]
    if art["staged"].get("hf_cache"):
        ref = ctx.image / art["destination"] / "refs" / "main"
        ref.parent.mkdir(parents=True, exist_ok=True)
        ref.write_text(revision, encoding="utf-8", newline="\n")
    unchecked = [e["rel"] for e in files if not e["sha256"] and not e["gitsha1"]]
    if unchecked:
        say(step, f"note: {art['id']}: no recorded hash for {unchecked}; copied as fetched")
    return results.count("copied"), results.count("kept")


class Ctx:
    def __init__(self, args: argparse.Namespace) -> None:
        self.dry = bool(getattr(args, "dry_run", False))
        self.build = longpath(Path(getattr(args, "build_dir", None) or DEFAULT_BUILD))
        self.target = longpath(Path(getattr(args, "target", None) or DEFAULT_TARGET))
        self.target_name = show(self.target)  # as typed, for messages and the label check
        self.yes = bool(getattr(args, "yes", False))
        self.force = bool(getattr(args, "force", False))
        self.version = resolve_version(self.build, getattr(args, "version", None), getattr(args, "cmd", ""))
        self.image = self.build / "stick"
        self.payload = self.image / "payload"
        self.stage = self.build / "export" / f"sprintforge-{self.version}"
        self.export_record = self.build / "export" / f"sprintforge-{self.version}.json"
        self.app_tar = self.payload / "app" / f"sprintforge-{self.version}.tar"
        self.split_at = int(getattr(args, "split_bytes", None) or SPLIT_AT)
        self.fetched = Path(getattr(args, "stage_dir", None) or SF_STAGE)  # the download staging tree
        self.avatars_src = Path(getattr(args, "avatars_dir", None) or AVATARS_SRC)
        self.clips_src = Path(getattr(args, "clips_dir", None) or CLIPS_SRC)
        self.dist_from = getattr(args, "dist_from", None)  # a dist build_dist.py already wrote; still scrubbed here


def resolve_version(build: Path, given: str | None, cmd: str) -> str:
    if given:
        if not VERSION_RE.match(given):
            raise SystemExit(f"version {given!r} must look like 2026.10.17-1")
        return given
    today = dt.date.today().strftime("%Y.%m.%d")
    try:
        saved = json.loads((build / "state.json").read_text(encoding="utf-8")).get("version", "")
    except (OSError, ValueError):
        saved = ""
    if saved and (cmd not in ("export", "all") or saved.startswith(today)):
        return saved
    return f"{today}-1"


def save_state(ctx: Ctx) -> None:
    ctx.build.mkdir(parents=True, exist_ok=True)
    (ctx.build / "state.json").write_text(json.dumps({"version": ctx.version}, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------------------------- export
def read_allowlist(path: Path = ALLOWLIST) -> tuple[list[re.Pattern], list[re.Pattern], list[str]]:
    includes, excludes, raw = [], [], []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        raw.append(line)
        (excludes if line.startswith("!") else includes).append(glob_to_regex(line.lstrip("!").strip()))
    return includes, excludes, raw


DENY_RE = [glob_to_regex(p) for p in DENY]


def denied(rel: str) -> bool:
    return any(p.match(rel) for p in DENY_RE)


def select_export(dev_root: Path = DEV_ROOT, allowlist: Path = ALLOWLIST) -> tuple[list[str], dict]:
    """Returns the sorted dev-root-relative files to export and a report of what was left out and why."""
    includes, excludes, raw = read_allowlist(allowlist)
    tops = sorted({r.lstrip("!").split("/", 1)[0] for r in raw if not r.startswith("!")})
    picked: list[str] = []
    report = {"denied": [], "excluded": 0, "links": []}
    for top in tops:
        base = longpath(dev_root) / top
        if not base.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            rel_dir = Path(dirpath).relative_to(longpath(dev_root)).as_posix()
            dirnames[:] = sorted(d for d in dirnames if not denied(f"{rel_dir}/{d}/__probe__"))
            for name in sorted(filenames):
                rel = f"{rel_dir}/{name}"
                if not any(p.match(rel) for p in includes):
                    continue
                if any(p.match(rel) for p in excludes):
                    report["excluded"] += 1
                    continue
                if denied(rel):
                    report["denied"].append(rel)
                    continue
                if (longpath(dev_root) / rel).is_symlink():
                    report["links"].append(rel)
                    continue
                picked.append(rel)
    return sorted(picked), report


def text_problems(rel: str, data: bytes) -> list[str]:
    problems = []
    if not rel.isascii():
        problems.append(f"{rel}: non-ASCII file name")
    if Path(rel).suffix.lower() in LF_SUFFIXES and b"\r\n" in data:
        problems.append(f"{rel}: CRLF line endings (LF required)")
    return problems


def run_scrub(paths: list[Path], names_only: list[Path] = ()) -> list:
    exceptions = scrub.load_exceptions(SCRUB_EXCEPTIONS)
    return scrub.scan_paths(paths, exceptions, names_only)


def preview_scrub(files: list[str], dev_root: Path = DEV_ROOT) -> list:
    """Read-only scrub of the selected dev-tree files under their export paths (the export dry run).
    Text that export would turn from CRLF into LF scans the same either way."""
    exceptions = scrub.load_exceptions(SCRUB_EXCEPTIONS)
    found = []
    for rel in files:
        src = longpath(dev_root) / rel
        size = src.stat().st_size
        with src.open("rb") as fh:
            data = fh.read(scrub.BINARY_SCAN_LIMIT + 1)
        found += scrub.scan_blob(rel, data, exceptions, size)
    return found


def print_findings(step: str, findings: list, limit: int = 200) -> None:
    for f in findings[:limit]:
        print("  " + f.render())
    if len(findings) > limit:
        print(f"  ... and {len(findings) - limit} more")
    say(step, f"scrub: {len(findings)} finding(s) {scrub.summarize(findings)}")


def pack_app(stage: Path, tar_path: Path, mtime: int = 0) -> int:
    """Writes a link-free tar of the staged release with fixed owners, modes and mtime, so the same
    content gives the same tar bytes. Members have no top folder (setup extracts into app/<version>)."""
    tar_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tar_path.with_name(tar_path.name + ".tmp")
    count = 0
    with tarfile.open(tmp, "w", format=tarfile.PAX_FORMAT) as tar:
        for f in walk_files(stage):
            rel = f.relative_to(stage).as_posix()
            info = tar.gettarinfo(str(f), arcname=rel)
            if not info.isfile():
                raise SystemExit(f"export: {rel} is not a regular file")
            with f.open("rb") as fh:
                head = fh.read(2)
            info.mode = 0o755 if (f.suffix == ".sh" or head == b"#!") else 0o644
            info.uid = info.gid = 0
            info.mtime = mtime
            info.uname = info.gname = ""
            with f.open("rb") as fh:
                tar.addfile(info, fh)
            count += 1
    os.replace(tmp, tar_path)
    return count


def retire_stale_app_tars(ctx: Ctx) -> None:
    folder = ctx.payload / "app"
    if not folder.exists():
        return
    for f in folder.iterdir():
        if f.is_file() and f.name != ctx.app_tar.name:
            dest = ctx.build / "old-app" / f.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(f, dest)
            say("export", f"moved an older app tar out of the image: {f.name} -> build/old-app/")


def pack_and_check(ctx: Ctx, step: str) -> int:
    """Packs the staged release into the app tar, then scrubs the tar itself (assert on the artifact)."""
    retire_stale_app_tars(ctx)
    version_day = dt.datetime.strptime(ctx.version.split("-")[0], "%Y.%m.%d").replace(tzinfo=dt.timezone.utc)
    count = pack_app(ctx.stage, ctx.app_tar, int(version_day.timestamp()))
    findings = run_scrub([ctx.app_tar])
    if findings:
        print_findings(step, findings)
        bad = ctx.app_tar.with_name(ctx.app_tar.name + ".rejected")
        os.replace(ctx.app_tar, bad)
        say(step, f"FAIL: the packed tar has private markers; moved it to {bad.name}, it will not go on the stick")
        return 1
    say(step, f"packed {count} files into {ctx.app_tar.relative_to(ctx.build)} ({human(ctx.app_tar.stat().st_size)}), tar scrub clean")
    return 0


def step_export(ctx: Ctx) -> int:
    files, report = select_export()
    tops: dict[str, int] = {}
    for rel in files:
        tops[rel.split("/", 1)[0]] = tops.get(rel.split("/", 1)[0], 0) + 1
    say("export", f"{len(files)} allowlisted files {tops}; {report['excluded']} excluded by the allowlist, "
                  f"{len(report['denied'])} matched an include but hit the built-in deny list")
    for rel in report["denied"][:20]:
        print(f"  denied: {rel}")
    for rel in report["links"]:
        print(f"  skipped link: {rel}")
    if ctx.dry:
        findings = preview_scrub(files)
        say("export", f"dry run: would stage into {show(ctx.stage)}, scrub it, write BUILD-INFO.json and tar it to "
                      f"{ctx.app_tar.relative_to(ctx.build)}")
        if findings:
            print_findings("export", findings, limit=30)
            say("export", "dry run: the real export would FAIL on the finding(s) above until the sources are fixed or "
                          "a reviewed line is added to deploy/ubuntu/scrub_exceptions.txt")
        else:
            say("export", f"dry run: scrub preview of the {len(files)} selected source file(s) is clean")
        return 0
    if ctx.stage.exists():
        if not ctx.export_record.exists():
            raise SystemExit(f"export: {show(ctx.stage)} exists but was not made by this tool; move it away first")
        shutil.rmtree(ctx.stage)
    problems: list[str] = []
    normalized = 0
    for rel in files:
        data = (longpath(DEV_ROOT) / rel).read_bytes()
        # The working tree can hold CRLF copies of files git stores as LF (.gitattributes text eol=lf);
        # the export carries what a clean checkout would.
        if Path(rel).suffix.lower() in EOL_NORMALIZE and b"\r\n" in data and b"\0" not in data[:8192]:
            data = data.replace(b"\r\n", b"\n")
            normalized += 1
        problems += text_problems(rel, data)
        dst = ctx.stage / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
    git = git_record()
    info = {"app_version": ctx.version, "built_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "commits": {k: git_rev(None, v) for k, v in git.items()}, "git": git, "profile_default": "box"}
    (ctx.stage / "BUILD-INFO.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    ctx.export_record.write_text(json.dumps({"version": ctx.version, "files": files}, indent=2) + "\n", encoding="utf-8")
    save_state(ctx)
    say("export", f"staged {len(files)} files in {show(ctx.stage)} ({normalized} CRLF text file(s) written as LF)")
    if problems:
        for p in problems:
            print("  " + p)
        say("export", f"FAIL: {len(problems)} name or line-ending problem(s); not packed")
        return 1
    findings = run_scrub([ctx.stage])
    if findings:
        print_findings("export", findings)
        say("export", "FAIL: the staged export has private markers; not packed (fix the sources or add a reviewed "
                      "line to deploy/ubuntu/scrub_exceptions.txt)")
        return 1
    return pack_and_check(ctx, "export")


# ---------------------------------------------------------------------------------------------- scrub, dist
def step_scrub(ctx: Ctx) -> int:
    # stick-root sources are reported under the names they get on the stick
    targets = [t for t in (ctx.stage, ctx.app_tar, (STICK_SRC, ""), (SFSETUP_SRC, "setup/sfsetup/"))
               if (t[0] if isinstance(t, tuple) else t).exists()]
    names = [ctx.payload] if ctx.payload.exists() else []
    if ctx.dry:
        shown = [show(t[0] if isinstance(t, tuple) else t) for t in targets]
        say("scrub", f"dry run: would scan {', '.join(shown) or '(nothing staged yet)'}"
                     f" and check payload file names; exceptions file: "
                     f"{SCRUB_EXCEPTIONS.name + ' (present)' if SCRUB_EXCEPTIONS.exists() else 'none yet'}")
        return 0
    if not ctx.stage.exists():
        say("scrub", "FAIL: nothing staged; run export first")
        return 1
    # bytecode caches that test runs leave next to the stick-root sources never ship (stick_root_sources skips them)
    findings = [f for f in run_scrub(targets, names)
                if "__pycache__/" not in f.path.replace("\\", "/") and not f.path.endswith(".pyc")]
    if findings:
        print_findings("scrub", findings)
        return 1
    say("scrub", f"clean: {', '.join((t[0] if isinstance(t, tuple) else t).name for t in targets)} and payload names")
    return 0


def step_dist(ctx: Ctx) -> int:
    out = ctx.stage / "dist"
    cmd = [sys.executable, str(BUILD_DIST), "--out", show(out), "--persona", "prof_duke"]
    if ctx.dry:
        state = "present" if BUILD_DIST.exists() else "NOT WRITTEN YET (another stage owns it)"
        say("dist", f"dry run: would run {' '.join(cmd)}  [build_dist.py {state}], assert dist/index.html, "
                    "scrub dist, re-pack the app tar")
        return 0
    if not BUILD_DIST.exists():
        say("dist", "FAIL: deploy/ubuntu/build_dist.py does not exist yet (CONTRACT.md 10d, another stage)")
        return 1
    if not ctx.stage.exists():
        say("dist", "FAIL: nothing staged; run export first")
        return 1
    if out.exists():
        shutil.rmtree(out)  # our own previous dist inside our own staging folder
    if ctx.dist_from:
        # reuse a dist build_dist.py already wrote (it takes about 10 minutes); the same scrub and pack run below
        src = Path(ctx.dist_from)
        if not (src / "index.html").is_file():
            say("dist", f"FAIL: --dist-from {show(src)} has no index.html")
            return 1
        say("dist", f"copying the dist build_dist.py wrote at {show(src)} (not rebuilt)")
        shutil.copytree(src, out)
    else:
        say("dist", "running " + " ".join(cmd))
        result = subprocess.run(cmd, cwd=str(DEV_ROOT))
        if result.returncode != 0:
            say("dist", f"FAIL: build_dist.py exited {result.returncode}")
            return 1
    if not (out / "index.html").is_file():
        say("dist", "FAIL: build_dist.py exited 0 but dist/index.html is missing")
        return 1
    findings = run_scrub([(out, "dist/")])
    if findings:
        print_findings("dist", findings)
        return 1
    return pack_and_check(ctx, "dist")


# ---------------------------------------------------------------------------------------------- wheels
def index_args(venv: str) -> list[str]:
    extra = VENVS[venv]["extra_index"]
    return ["--index-url", PYPI_INDEX] + (["--extra-index-url", extra] if extra else [])


def find_uv() -> str | None:
    """uv on this machine's PATH (the Windows uv locks for the Linux target; the staged Linux uv is for the box)."""
    return shutil.which("uv")


def compile_cmd(uv: str, venv: str, req: Path, lock: Path) -> list[str]:
    """uv pip compile for the box: CPython 3.11, linux x86_64 glibc 2.28, hashed pins, no header (it would
    carry this laptop's paths)."""
    return [uv, "pip", "compile", str(req), "-o", str(lock), "--python-version", "3.11",
            "--python-platform", f"x86_64-manylinux_{MANYLINUX}", "--generate-hashes", "--no-header",
            "--index-strategy", "unsafe-best-match", *index_args(venv)]


def pip_download_cmd(venv: str, req: Path, dest: Path, from_lock: bool, find_links: Path | None = None) -> list[str]:
    """Host pip downloads binary wheels for the box. From a uv lock: --no-deps --require-hashes (the lock is
    the resolution). Without uv: pip resolves the .in itself for the target platform, and --find-links offers
    the pure-python wheels built from sdists."""
    cmd = [sys.executable, "-m", "pip", "download", "--only-binary=:all:"]
    for plat in PIP_PLATFORMS:
        cmd += ["--platform", plat]
    cmd += ["--python-version", "3.11", "--implementation", "cp", "-r", str(req), "-d", str(dest), *index_args(venv),
            "--disable-pip-version-check", "--no-input", "--progress-bar", "off"]
    if from_lock:
        cmd += ["--no-deps", "--require-hashes"]
    if find_links is not None:
        cmd += ["--find-links", str(find_links)]
    return cmd


def sdist_cmd(req: Path, sdist_dir: Path, from_lock: bool) -> list[str]:
    """Fetches the sdists of the pure-python packages PyPI has no wheel for (hash-checked when from the lock)."""
    cmd = [sys.executable, "-m", "pip", "download", "--no-deps", "--no-binary=:all:", "-r", str(req), "-d",
           str(sdist_dir), "--index-url", PYPI_INDEX, "--disable-pip-version-check", "--no-input", "--progress-bar", "off"]
    return cmd + (["--require-hashes"] if from_lock else [])


def build_wheel_cmd(sdist: Path, out: Path) -> list[str]:
    return [sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", str(out), str(sdist),
            "--disable-pip-version-check", "--no-input", "--progress-bar", "off"]


def norm_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


SDIST_NAMES = {norm_name(n) for n in SDIST_BUILD}


def split_lock(lock_text: str) -> tuple[str, str]:
    """(binary part, sdist part) of a hashed uv lock: the SDIST_BUILD packages, with their hash and comment
    lines, go to the second part, so the binary download keeps --only-binary=:all: and --require-hashes."""
    binary, sdist, current = [], [], None
    for line in lock_text.splitlines():
        if line and not line.startswith((" ", "#", "-")):
            name = re.split(r"[=<>!~ ;\[]", line, maxsplit=1)[0]
            current = sdist if norm_name(name) in SDIST_NAMES else binary
        (current if current is not None else binary).append(line)
    return "\n".join(binary) + "\n", ("\n".join(sdist) + "\n") if sdist else ""


def wheel_tags(filename: str) -> tuple[str, str, str, str, str] | None:
    """(name, version, python tag, abi tag, platform tag) of a wheel file name, or None."""
    if not filename.endswith(".whl"):
        return None
    parts = filename[:-4].split("-")
    if len(parts) < 5:
        return None
    return parts[0], parts[1], parts[-3], parts[-2], parts[-1]


def _python_ok(py: str, abi: str) -> bool:
    for tag in py.split("."):
        if tag in ("py3", "py311", "cp311", "py2"):
            return True
        m = re.fullmatch(r"cp3(\d+)", tag)
        if m and abi == "abi3" and int(m.group(1)) <= 11:
            return True
    return False


def wheel_problems(names: list[str]) -> list[str]:
    """Wheels that cannot install on the box: another OS or arch, a glibc newer than 2.28, or another Python."""
    ok_plats = set(PIP_PLATFORMS) | {"any"}
    problems = []
    for n in names:
        tags = wheel_tags(n)
        if tags is None:
            problems.append(f"{n}: not a wheel file name")
            continue
        _, _, py, abi, plat = tags
        if not any(p in ok_plats for p in plat.split(".")):
            problems.append(f"{n}: platform {plat} does not run on the box (manylinux_{MANYLINUX} x86_64 or older, or any)")
        if not _python_ok(py, abi):
            problems.append(f"{n}: python tag {py}-{abi} is not CPython 3.11")
    return problems


def pins_from_wheels(names: list[str]) -> str:
    """name==version per wheel: the box requirements when pip resolved without a uv lock."""
    out = sorted({f"{t[0]}=={t[1]}" for t in map(wheel_tags, names) if t}, key=str.lower)
    return "\n".join(out) + "\n"


def box_requirements(lock_text: str) -> str:
    """Strips hashes and comments from a uv lock: name==version lines for the offline install on the box
    (wheels built from sdists cannot match the sdist hashes, and SHA256SUMS already covers every wheel).
    It is the only *.txt in a wheelhouse, so sfsetup picks it as the item's lock. The hashed lock stays
    in build/locks/ as the record of what was resolved."""
    out = []
    for line in lock_text.splitlines():
        if not line or line.startswith((" ", "#", "-")):
            continue
        out.append(line.rstrip(" \\"))
    return "\n".join(out) + "\n"


def _pin_keys(pins: str) -> set[tuple[str, str]]:
    keys = set()
    for line in pins.splitlines():
        name, _, version = line.split(";")[0].strip().partition("==")
        if name:
            keys.add((re.sub(r"[-_.]+", "_", name.split("[")[0]).lower(), version.strip().lower()))
    return keys


def _wheel_key(w: str) -> tuple[str, str] | None:
    return (re.sub(r"[-_.]+", "_", w.split("-")[0]).lower(), w.split("-")[1].lower()) if w.count("-") >= 4 else None


def missing_wheels(pins: str, wheel_names: list[str]) -> list[str]:
    """Pins (name==version) with no wheel file of that name and version (assert on the artifact)."""
    have = {_wheel_key(w) for w in wheel_names}
    out = []
    for line in pins.splitlines():
        keys = _pin_keys(line)
        if keys and not keys <= have:
            out.append(line.strip())
    return out


def stray_wheels(pins: str, wheel_names: list[str]) -> list[str]:
    """Wheels no pin names (left from an earlier build); they would otherwise ride on the stick."""
    wanted = _pin_keys(pins)
    return [w for w in wheel_names if _wheel_key(w) is not None and _wheel_key(w) not in wanted]


def shown_arg(a: str) -> str:
    return show(Path(a)) if a.startswith("\\\\?\\") else a


def run_cmd(step: str, cmd: list[str]) -> int:
    say(step, "running " + " ".join(shown_arg(a) for a in cmd[:9]) + (" ..." if len(cmd) > 9 else ""))
    try:
        return subprocess.run(cmd).returncode
    except OSError as exc:
        say(step, f"could not start {cmd[0]}: {exc}")
        return 1


def wheels_plan(ctx: Ctx, uv: str | None) -> list[tuple[str, str, list[str]]]:
    """Every command of the wheels step in order, as (venv or 'all', what, argv), with the real paths."""
    locks, sdists, built = ctx.build / "locks", ctx.build / "sdists", ctx.build / "sdist-wheels"
    plan = []
    if not uv:  # pip mode: the pure-python sdists are built once and offered to every venv
        plan.append(("all", "sdists", sdist_cmd(locks / "sdist-pins.txt", sdists, False)))
        plan += [("all", "build", build_wheel_cmd(sdists / f"{n}-{v}.tar.gz", built)) for n, v in SDIST_BUILD.items()]
    for venv in VENVS:
        req, dest = REQUIREMENTS / f"{venv}.in", ctx.payload / "wheels" / venv
        if uv:
            plan.append((venv, "lock", compile_cmd(uv, venv, req, locks / f"{venv}.txt")))
            plan.append((venv, "split", [f"(lock lines for {', '.join(SDIST_BUILD)} -> {venv}.sdist.txt, "
                                         f"the rest -> {venv}.binary.txt)"]))
            plan.append((venv, "sdists", sdist_cmd(locks / f"{venv}.sdist.txt", sdists / venv, True)
                         + ["(only when the lock has one)"]))
            plan.append((venv, "build", build_wheel_cmd(sdists / venv / "<sdist>", built / venv)))
            plan.append((venv, "download", pip_download_cmd(venv, locks / f"{venv}.binary.txt", dest, True)))
        else:
            plan.append((venv, "download", pip_download_cmd(venv, req, dest, False, find_links=built)))
    return plan


def build_sdists(step: str, req: Path, sdists: Path, built: Path, pins: dict[str, str], from_lock: bool) -> list[Path]:
    """Fetches and builds the pure-python sdists into wheels. Returns the wheels, or raises SystemExit."""
    sdists.mkdir(parents=True, exist_ok=True)
    built.mkdir(parents=True, exist_ok=True)
    if run_cmd(step, sdist_cmd(req, sdists, from_lock)) != 0:
        raise SystemExit(f"wheels: could not fetch the sdists {pins}")
    out = []
    for name, version in pins.items():
        stem = re.sub(r"[-_.]+", "[-_.]", name)
        hits = [p for p in sdists.iterdir() if re.match(rf"(?i){stem}-{re.escape(version)}\.(tar\.gz|zip)$", p.name)]
        if not hits:
            raise SystemExit(f"wheels: no sdist for {name}=={version} in {show(sdists)}")
        if run_cmd(step, build_wheel_cmd(hits[0], built)) != 0:
            raise SystemExit(f"wheels: building {hits[0].name} failed")
        made = [p for p in built.glob("*.whl") if norm_name(wheel_tags(p.name)[0]) == norm_name(name)]
        if not made:
            raise SystemExit(f"wheels: pip wheel left no wheel for {name}")
        impure = [p.name for p in made if not p.name.endswith("-none-any.whl")]
        if impure:
            raise SystemExit(f"wheels: {impure} is not pure python, so a laptop build would not run on the box")
        out += made
    return out


def step_wheels(ctx: Ctx) -> int:
    uv = find_uv()
    uv_version = ""
    if uv:
        try:
            uv_version = subprocess.run([uv, "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            uv = None
    how = (f"lock with {uv_version or 'uv'}, then host pip downloads the locked wheels (--no-deps --require-hashes)"
           if uv else "uv is not on PATH: host pip resolves each .in for the target itself, and the box lock is "
                      "written from the downloaded wheel names")
    if ctx.dry:
        say("wheels", f"dry run (nothing runs; this step is the one that reaches PyPI and download.pytorch.org): {how}")
        say("wheels", f"target CPython 3.11 (cp311) linux x86_64, manylinux_{MANYLINUX} plus every older manylinux tag "
                      f"(pip 25 does not widen them itself); pure-python sdists built on the laptop: {SDIST_BUILD}")
        older = " ".join(f"--platform {p}" for p in PIP_PLATFORMS[1:])
        for venv, what, cmd in wheels_plan(ctx, uv):
            text = " ".join(shown_arg(a) for a in cmd).replace(older, f"--platform <{len(PIP_PLATFORMS) - 1} older tags>")
            print(f"  [{venv}] {what:<8} {text}")
        say("wheels", "then per venv: write payload/wheels/<venv>/requirements.txt (pins without hashes), check every "
                      "pin has a wheel and every wheel runs on the box, move stray wheels to build/old-wheels/")
        return 0
    say("wheels", how)
    locks, sdists, built = ctx.build / "locks", ctx.build / "sdists", ctx.build / "sdist-wheels"
    locks.mkdir(parents=True, exist_ok=True)
    if not uv:
        pins_file = locks / "sdist-pins.txt"
        pins_file.write_text("".join(f"{n}=={v}\n" for n, v in SDIST_BUILD.items()), encoding="utf-8", newline="\n")
        build_sdists("wheels", pins_file, sdists, built, dict(SDIST_BUILD), False)
    for venv in VENVS:
        req, dest = REQUIREMENTS / f"{venv}.in", ctx.payload / "wheels" / venv
        dest.mkdir(parents=True, exist_ok=True)
        lock_text = None
        if uv:
            lock = locks / f"{venv}.txt"
            if run_cmd("wheels", compile_cmd(uv, venv, req, lock)) != 0 or not lock.is_file():
                say("wheels", f"FAIL: {venv}: uv pip compile failed")
                return 1
            lock_text = lock.read_text(encoding="utf-8")
            binary, sdist = split_lock(lock_text)
            (locks / f"{venv}.binary.txt").write_text(binary, encoding="utf-8", newline="\n")
            (locks / f"{venv}.sdist.txt").write_text(sdist, encoding="utf-8", newline="\n")
            pins = {}
            for line in box_requirements(sdist).splitlines():
                name, _, version = line.split(";")[0].strip().partition("==")
                if name:
                    pins[name] = version.strip()
            if pins:
                for whl in build_sdists("wheels", locks / f"{venv}.sdist.txt", sdists / venv, built / venv, pins, True):
                    shutil.copyfile(whl, dest / whl.name)
            code = run_cmd("wheels", pip_download_cmd(venv, locks / f"{venv}.binary.txt", dest, True))
        else:
            # without a lock the pins are read off the wheel names, so an earlier build's wheels move aside first
            # (pip's own cache serves the ones that are still wanted)
            old = sorted(dest.glob("*.whl"))
            for whl in old:
                moved = ctx.build / "old-wheels" / venv / whl.name
                moved.parent.mkdir(parents=True, exist_ok=True)
                os.replace(whl, moved)
            if old:
                say("wheels", f"{venv}: moved {len(old)} earlier wheel(s) to build/old-wheels/{venv}/ before resolving")
            code = run_cmd("wheels", pip_download_cmd(venv, req, dest, False, find_links=built))
        if code != 0:
            say("wheels", f"FAIL: {venv}: pip download failed (a package with no manylinux_{MANYLINUX}-or-older wheel "
                          "needs an SDIST_BUILD entry when it is pure python, or another pin)")
            return 1
        names = sorted(p.name for p in dest.glob("*.whl"))
        pins_text = box_requirements(lock_text) if lock_text is not None else pins_from_wheels(names)
        stray = stray_wheels(pins_text, names)
        for name in stray:
            moved = ctx.build / "old-wheels" / venv / name
            moved.parent.mkdir(parents=True, exist_ok=True)
            os.replace(dest / name, moved)
        if stray:
            say("wheels", f"{venv}: moved {len(stray)} wheel(s) no pin names to build/old-wheels/{venv}/")
            names = sorted(p.name for p in dest.glob("*.whl"))
        problems = wheel_problems(names) + [f"no wheel for {m}" for m in missing_wheels(pins_text, names)]
        problems += [f"extra lock-like file {p.name}" for p in dest.iterdir()
                     if p.suffix in (".txt", ".lock") and p.name != "requirements.txt"]
        if problems:
            for line in problems:
                print("  " + line)
            say("wheels", f"FAIL: {venv}: the wheelhouse would not install offline on the box")
            return 1
        (dest / "requirements.txt").write_text(pins_text, encoding="utf-8", newline="\n")
        total = sum((dest / n).stat().st_size for n in names)
        say("wheels", f"{venv}: {len(names)} wheels, {human(total)}, one for every pin, all cp311 manylinux_{MANYLINUX}-or-older")
    return 0


# ---------------------------------------------------------------------------------------------- models
def hf_snapshot_files(repo: str, hub: Path = HF_HUB) -> tuple[str, list[tuple[Path, str]]]:
    """(revision, [(resolved source file, path relative to the repo folder)]) from a local HF cache."""
    base = hub / ("models--" + repo.replace("/", "--"))
    rev = (base / "refs" / "main").read_text(encoding="utf-8").strip()
    snap = base / "snapshots" / rev
    files = []
    for f in walk_files(snap):
        files.append((f.resolve(), f"snapshots/{rev}/{f.relative_to(snap).as_posix()}"))
    if not files:
        raise FileNotFoundError(f"empty snapshot {snap}")
    return rev, files


def model_copies(spec: dict) -> list[tuple[Path, str]]:
    """[(source, stick path)] for one LOCAL_MODELS entry."""
    if "hf_repo" in spec:
        _, files = hf_snapshot_files(spec["hf_repo"])
        return [(src, spec["dest"] + rel) for src, rel in files]
    return [(spec["src"], spec["dest"] + spec["src"].name)]


def place(ctx: Ctx, src: Path, stick_rel: str, expect_sha: str | None = None, expect_git: str | None = None) -> str:
    """Copies one file into the image unless an identical one is there. Returns 'copied' or 'kept'.
    expect_sha / expect_git (a git blob sha1, the etag of a small Hugging Face file) are checked on what
    lands in the image; a mismatch stops the build."""
    dst = ctx.image / stick_rel
    size = src.stat().st_size
    if dst.exists() and dst.stat().st_size == size and not ctx.force:
        if expect_sha:
            if sha256_file(dst) == expect_sha:
                return "kept"
        elif expect_git:
            if git_blob_sha1(dst) == expect_git:
                return "kept"
        else:
            return "kept"
    got = copy_hashed(src, dst)
    if expect_sha and got != expect_sha:
        raise SystemExit(f"{src} hashed {got}, expected {expect_sha}")
    if expect_git and git_blob_sha1(dst) != expect_git:
        raise SystemExit(f"{src} does not match its recorded git blob id {expect_git}")
    if sha256_file(dst) != got:
        raise SystemExit(f"copy of {src.name} does not match its source after writing")
    return "copied"


def staged_for(kind: str) -> list[dict]:
    """download_manifest artifacts of one kind that land on the stick (destination payload/...)."""
    return [a for a in load_download_manifest()
            if a["kind"] == kind and a.get("item") and a.get("destination", "").startswith("payload/")]


def run_staged(ctx: Ctx, step: str, kind: str) -> tuple[int, int]:
    """Copies (or, in a dry run, lists) every staged artifact of one kind. Returns (floor failures, pending)."""
    failures = pending = 0
    for art in staged_for(kind):
        try:
            got = staged_files(art, ctx.fetched)
        except FileNotFoundError as exc:
            say(step, f"FAIL {art['id']}: {exc}")
            failures += 1
            continue
        if got is None:
            say(step, f"pending download (needs Pat's yes): {art['id']} [{art['tier']}] {art['size']} -> {art['destination']}")
            pending += 1
            failures += art["tier"] == "floor"
            continue
        files, revision = got
        total = sum(e["size"] for e in files)
        rev = f" @ {revision[:12]}" if revision else ""
        if ctx.dry:
            checked = sum(bool(e["sha256"] or e["gitsha1"]) for e in files)
            say(step, f"dry run: {art['id']} ({art['tier']}){rev}: {len(files)} staged file(s), {human(total)}, "
                      f"{checked} with a recorded hash -> {art['destination']}  (target $SF_HOME/{art['target']})")
            continue
        copied, kept = place_staged(ctx, art, step)
        say(step, f"{art['id']}{rev}: {copied} copied, {kept} already there, {human(total)}, hashes match")
    return failures, pending


def step_tools(ctx: Ctx) -> int:
    say("tools", f"download staging tree: {show(ctx.fetched)}" + ("" if ctx.fetched.is_dir() else " (MISSING)"))
    failures, _ = run_staged(ctx, "tools", "tool")
    if failures and not ctx.dry:
        say("tools", f"FAIL: {failures} floor tool(s) missing or not matching their published sha256")
        return 1
    return 0


def step_models(ctx: Ctx) -> int:
    failures = 0
    for spec in LOCAL_MODELS:
        try:
            copies = model_copies(spec)
        except (OSError, FileNotFoundError) as exc:
            say("models", f"MISSING {spec['item']}: {exc}")
            failures += 1
            continue
        missing = [str(s) for s, _ in copies if not s.is_file()]
        if missing:
            say("models", f"MISSING {spec['item']}: {missing}")
            failures += 1
            continue
        total = sum(s.stat().st_size for s, _ in copies)
        if ctx.dry:
            say("models", f"dry run: {spec['item']} ({spec['tier']}): {len(copies)} file(s), {human(total)} "
                          f"-> {spec['dest']}  (target $SF_HOME/{spec['target']})")
            continue
        results = [place(ctx, src, rel) for src, rel in copies]
        if "hf_repo" in spec:  # refs/main so the HF cache layout resolves offline
            rev, _ = hf_snapshot_files(spec["hf_repo"])
            ref = ctx.image / spec["dest"] / "refs" / "main"
            ref.parent.mkdir(parents=True, exist_ok=True)
            ref.write_text(rev, encoding="utf-8", newline="\n")
        say("models", f"{spec['item']}: {results.count('copied')} copied, {results.count('kept')} already there, {human(total)}")
    staged_failures, _ = run_staged(ctx, "models", "model")
    failures += staged_failures
    if failures and not ctx.dry:
        say("models", f"FAIL: {failures} local model(s) missing")
        return 1
    return 0


# ---------------------------------------------------------------------------------------------- ollama
def ollama_manifest_path(store: Path, tag: str) -> Path:
    name, _, ver = tag.partition(":")
    return store / "manifests" / "registry.ollama.ai" / "library" / name / (ver or "latest")


def ollama_digests(manifest: dict) -> list[str]:
    layers = [manifest["config"]] + list(manifest.get("layers", []))
    return [layer["digest"].split(":", 1)[1] for layer in layers]


def zstd_tar() -> str | None:
    """A bsdtar that reads zstd (Windows 10/11 ship one as System32\\tar.exe), or None."""
    candidates = [Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"] if os.name == "nt" else []
    candidates += [Path(p) for p in (shutil.which("bsdtar"), shutil.which("tar")) if p]
    for exe in candidates:
        try:
            out = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        if "bsdtar" in out and "libzstd" in out:
            return str(exe)
    return None


def tar_names(names: Iterable[str]) -> set[str]:
    return {n.removeprefix("./").rstrip("/") for n in names if n not in (".", "./")}


def to_wsl(path: Path) -> str:
    """C:\\a\\b -> /mnt/c/a/b (a WSL drvfs path)."""
    s = show(path)
    m = re.match(r"^([A-Za-z]):[\\/]?(.*)$", s)
    if not m:
        raise SystemExit(f"{s} is not on a drive letter WSL can see")
    return f"/mnt/{m.group(1).lower()}/" + m.group(2).replace("\\", "/")


def wsl_has_zstd() -> bool:
    """WSL Ubuntu-24.04 can stream zstd (tar --zstd calls the same zstd binary, so it is the one test)."""
    if os.name != "nt":
        return False
    try:
        return subprocess.run(["wsl.exe", "-d", WSL_DISTRO, "--exec", "sh", "-c", "command -v zstd"],
                              capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _stdlib_zstd():
    try:
        from compression import zstd  # Python 3.14+
        return zstd
    except ImportError:
        return None


def repack_method() -> str | None:
    """How this machine can read the .tar.zst, in order of preference (no Docker)."""
    if _has_module("zstandard"):
        return "zstandard"
    if _stdlib_zstd() is not None:
        return "compression.zstd"
    if shutil.which("zstd"):
        return "zstd"
    if zstd_tar():
        return "bsdtar"
    if wsl_has_zstd():
        return "wsl"
    return None


def repack_zst(src: Path, dst: Path, method: str | None = None) -> str:
    """Re-compresses an Ollama .tar.zst as .tar.gz and returns the method used. zstandard, compression.zstd,
    zstd and WSL keep the tar stream as it is; bsdtar copies the entries (links and modes included) into a
    fresh pax stream. Either way the result is read back in full (gzip CRC) and its member list must
    equal the original's."""
    method = method or repack_method()
    tmp = dst.with_name(dst.name + ".tmp")
    dst.parent.mkdir(parents=True, exist_ok=True)
    bsdtar = zstd_tar() if method == "bsdtar" else None
    if method == "zstandard":
        import zstandard  # type: ignore
        with src.open("rb") as fin, gzip.open(tmp, "wb", compresslevel=6) as fout:
            shutil.copyfileobj(zstandard.ZstdDecompressor().stream_reader(fin), fout, CHUNK)
    elif method == "compression.zstd":
        zstd = _stdlib_zstd()
        with zstd.open(src, "rb") as fin, gzip.open(tmp, "wb", compresslevel=6) as fout:
            shutil.copyfileobj(fin, fout, CHUNK)
    elif method == "zstd":
        with (gzip.open(tmp, "wb", compresslevel=6) as fout,
              subprocess.Popen(["zstd", "-dc", show(src)], stdout=subprocess.PIPE) as proc):
            shutil.copyfileobj(proc.stdout, fout, CHUNK)
        if proc.returncode != 0:
            raise SystemExit("zstd failed")
    elif method == "bsdtar" and bsdtar:
        with (gzip.open(tmp, "wb", compresslevel=6) as fout,
              subprocess.Popen([bsdtar, "-cf", "-", "--format", "pax", "@" + show(src)], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL) as proc):
            shutil.copyfileobj(proc.stdout, fout, CHUNK)
        if proc.returncode != 0:
            raise SystemExit("bsdtar re-pack failed")
    elif method == "wsl":
        cmd = ["wsl.exe", "-d", WSL_DISTRO, "--exec", "sh", "-c", 'zstd -dc "$1" | gzip -6 > "$2"', "sh",
               to_wsl(src), to_wsl(tmp)]
        if subprocess.run(cmd).returncode != 0:
            raise SystemExit(f"WSL {WSL_DISTRO} re-pack failed")
    else:
        raise SystemExit("no way to read .tar.zst here: no zstandard module, no Python 3.14 compression.zstd, no zstd, "
                         f"no zstd-capable bsdtar, and WSL {WSL_DISTRO} has no zstd (installing one is a download "
                         "that needs Pat's yes)")
    try:
        with gzip.open(tmp, "rb") as fh:  # assert on the artifact: the whole gzip stream reads back (CRC checked)
            while fh.read(CHUNK):
                pass
        with tarfile.open(tmp, "r:gz") as tar:
            names = tar_names(tar.getnames())
        if "bin/ollama" not in names:
            raise SystemExit("re-packed Ollama tar has no bin/ollama")
        lister = bsdtar or zstd_tar()
        if lister:  # an independent pass over the original
            listed = subprocess.run([lister, "-tf", show(src)], capture_output=True, text=True)
            if listed.returncode != 0 or tar_names(listed.stdout.splitlines()) != names:
                raise SystemExit("re-packed Ollama tar does not list the same members as the original")
    except BaseException:
        tmp.unlink(missing_ok=True)  # our own half-checked output
        raise
    os.replace(tmp, dst)
    return method


def ollama_runtime_source(ctx: Ctx) -> tuple[Path, str | None] | None:
    """(the v0.40.3 .tar.zst, its published sha256) from the staging tree, else from build/downloads."""
    art = next((a for a in load_download_manifest() if a["id"] == "ollama-runtime"), None)
    try:
        got = staged_files(art, ctx.fetched) if art else None
    except FileNotFoundError as exc:
        say("ollama", f"staged runtime unusable: {exc}")
        got = None
    if got:
        return got[0][0]["src"], got[0][0]["sha256"]
    legacy = ctx.build / "downloads" / "ollama" / "ollama-linux-amd64.tar.zst"
    return (legacy, art.get("sha256") if art else None) if legacy.exists() else None


def step_ollama(ctx: Ctx) -> int:
    stores = [ctx.build / "ollama-models", OLLAMA_STORE]
    out = ctx.payload / "ollama" / "models"
    failures = 0
    for tag, tier in OLLAMA_MODELS.items():
        store = next((s for s in stores if ollama_manifest_path(s, tag).is_file()), None)
        if store is None:
            say("ollama", f"pending {tag} [{tier}]: not in {show(stores[0])} or the laptop store "
                          f"(ollama pull with the v{OLLAMA_VERSION} binary, needs Pat's yes)")
            failures += tier == "floor"
            continue
        mpath = ollama_manifest_path(store, tag)
        digests = ollama_digests(json.loads(mpath.read_text(encoding="utf-8")))
        blobs = [store / "blobs" / f"sha256-{d}" for d in digests]
        missing = [b.name for b in blobs if not b.is_file()]
        if missing:
            say("ollama", f"FAIL {tag}: blobs missing in {store}: {missing}")
            failures += 1
            continue
        total = sum(b.stat().st_size for b in blobs)
        rel_manifest = "payload/ollama/models/" + mpath.relative_to(store).as_posix()
        if ctx.dry:
            say("ollama", f"dry run: {tag} [{tier}] from {'build store' if store == stores[0] else 'laptop store'}: "
                          f"manifest + {len(blobs)} blobs, {human(total)}, each blob sha256-checked")
            continue
        for d, blob in zip(digests, blobs):  # blobs before manifests, as setup installs them
            place(ctx, blob, f"payload/ollama/models/blobs/sha256-{d}", expect_sha=d)
        place(ctx, mpath, rel_manifest)
        say("ollama", f"{tag}: manifest + {len(blobs)} blobs, {human(total)}")
    if not ctx.dry and out.exists():
        keys = [p for p in walk_files(ctx.payload / "ollama") if p.name.lower().startswith("id_ed25519")]
        if keys:
            raise SystemExit(f"ollama: key files in the image, stop: {keys}")
    runtime = ollama_runtime_source(ctx)
    gz = ctx.payload / "ollama" / "runtime" / "ollama-linux-amd64.tar.gz"
    if runtime is None:
        say("ollama", f"pending runtime: Ollama v{OLLAMA_VERSION} ollama-linux-amd64.tar.zst is neither staged in "
                      f"{show(ctx.fetched)} nor in build/downloads/ollama/ (download needs Pat's yes)")
        failures += not ctx.dry
    else:
        zst, want = runtime
        how = repack_method()
        if ctx.dry:
            say("ollama", f"dry run: would check {zst.name} ({human(zst.stat().st_size)}) against sha256 "
                          f"{(want or 'none recorded')[:16]}..., re-pack it with "
                          f"{how or 'NOTHING (no zstd reader here, see repack_zst)'} to {gz.relative_to(ctx.image)}, "
                          "read the gzip back in full and compare its member list with the original")
        elif ctx.force or not gz.exists() or gz.stat().st_mtime < zst.stat().st_mtime:
            if want and sha256_file(zst) != want:
                raise SystemExit(f"ollama: {zst} does not match its published sha256 {want}")
            how = repack_zst(zst, gz, how)
            say("ollama", f"re-packed runtime with {how} to {gz.relative_to(ctx.image)} ({human(gz.stat().st_size)}), "
                          "members match the original")
        else:
            say("ollama", f"runtime already re-packed ({gz.relative_to(ctx.image)} is newer than {zst.name}; --force redoes it)")
    if failures and not ctx.dry:
        say("ollama", f"FAIL: {failures} floor item(s) missing")
        return 1
    return 0


# ---------------------------------------------------------------------------------------------- avatars, clips
def avatar_sources(src_root: Path) -> list[Path]:
    """Prepared avatar folders allowed on the stick: only prof_duke*, never Pat's or a custom build."""
    if not src_root.is_dir():
        return []
    out = []
    for d in sorted(p for p in src_root.iterdir() if p.is_dir()):
        # the allow globs pick the persona; the private-marker name check is a second lock on the same door
        if any(fnmatch.fnmatchcase(d.name, g) for g in AVATAR_ALLOW) and not scrub.scan_name(d.name, [], False):
            out.append(d)
    return out


def avatar_tier(name: str) -> str:
    """The Wav2Lip-prepared Duke is the floor; a MuseTalk-prepared one (named *musetalk*) only serves the live
    MuseTalk upgrade (config_box.yaml switches to it after sfctl doctor passes)."""
    low = name.lower()
    return "upgrade" if ("musetalk" in low or low.endswith("_mt")) else "floor"  # prof_duke_mt is the MuseTalk prep


def avatar_problems(folder: Path) -> list[str]:
    """A prepared avatar must look like Wav2Lip or MuseTalk prep output and carry nothing private."""
    problems = []
    if not SAFE_NAME_RE.match(folder.name):
        problems.append(f"{folder.name}: folder name is not a plain ASCII id")
    if not (folder / "full_imgs").is_dir():
        problems.append(f"{folder.name}: no full_imgs/ (not a prepared avatar)")
    if not any((folder / n).exists() for n in ("coords.pkl", "latents.pt", "mask_coords.pkl")):
        problems.append(f"{folder.name}: no coords.pkl, latents.pt or mask_coords.pkl (prep did not finish)")
    findings = run_scrub([folder])
    problems += [f"{folder.name}/{f.path}:{f.where}: {f.term}" for f in findings]
    return problems


def tree_files(folder: Path) -> list[tuple[Path, str]]:
    return [(f, f.relative_to(folder).as_posix()) for f in walk_files(folder)]


def copy_tree_into_image(ctx: Ctx, folder: Path, stick_prefix: str) -> tuple[int, int]:
    results = [place(ctx, f, stick_prefix + rel) for f, rel in tree_files(folder)]
    return results.count("copied"), results.count("kept")


def step_avatars(ctx: Ctx) -> int:
    sources = avatar_sources(ctx.avatars_src)
    if not sources:
        say("avatars", f"skipped: no prepared Professor Duke avatar yet ({show(ctx.avatars_src)}/"
                       f"{'|'.join(AVATAR_ALLOW)} is missing). The persona pick and the MuseTalk/Wav2Lip prep make it on "
                       "the laptop (plan 'Professor Duke' steps 1-4); until then the stick has no avatar item, and the "
                       "box backend (config_box.yaml avatar_id prof_duke) cannot start the floor avatar.")
        return 0
    failures = 0
    for folder in sources:
        files = tree_files(folder)
        total = sum(f.stat().st_size for f, _ in files)
        problems = avatar_problems(folder)
        if problems:
            for p in problems[:20]:
                print("  " + p)
            say("avatars", f"FAIL {folder.name}: {len(problems)} problem(s); not copied")
            failures += 1
            continue
        dest = f"payload/avatars/{folder.name}/"
        if (folder / "latents.pt").exists() and avatar_tier(folder.name) == "floor":
            say("avatars", f"note: {folder.name} looks MuseTalk-prepared (latents.pt) but ships as floor; name it "
                           f"{folder.name}_musetalk to mark it as the live MuseTalk upgrade")
        if ctx.dry:
            say("avatars", f"dry run: {folder.name} ({avatar_tier(folder.name)}): {len(files)} file(s), {human(total)} -> {dest} "
                           f"(target $SF_HOME/data/upstream/avatars/{folder.name}, read by the backend as "
                           f"upstream/data/avatars/{folder.name})")
            continue
        copied, kept = copy_tree_into_image(ctx, folder, dest)
        say("avatars", f"{folder.name}: {copied} copied, {kept} already there, {human(total)}")
    return 1 if failures and not ctx.dry else 0


def clip_sources(src_root: Path) -> tuple[list[tuple[str, Path]], list[str]]:
    """([(voice, clip folder)], skipped notes) for clips of the Duke persona only (meta.json avatar_id prof_duke*)."""
    clips, notes = [], []
    if not src_root.is_dir():
        return clips, notes
    for voice_dir in sorted(p for p in src_root.iterdir() if p.is_dir()):
        if not SAFE_NAME_RE.match(voice_dir.name):
            notes.append(f"{voice_dir.name}: voice folder name is not a plain ASCII id")
            continue
        for clip in sorted(p for p in voice_dir.iterdir() if p.is_dir()):
            if not CLIP_ID_RE.match(clip.name) and clip.name != "filler-okay":  # contract 6: the one literal id
                notes.append(f"{voice_dir.name}/{clip.name}: not a clip id (20 hex characters)")
                continue
            try:
                meta = json.loads((clip / "meta.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                notes.append(f"{voice_dir.name}/{clip.name}: no readable meta.json (unfinished render)")
                continue
            avatar = str(meta.get("avatar_id") or "")
            if not any(fnmatch.fnmatchcase(avatar, g) for g in AVATAR_ALLOW):
                notes.append(f"{voice_dir.name}/{clip.name}: avatar_id {avatar or '(none)'} is not the Duke persona")
                continue
            if not (clip / "audio16k.wav").is_file() or not ((clip / "frames").is_dir() or (clip / "video.mp4").is_file()):
                notes.append(f"{voice_dir.name}/{clip.name}: needs audio16k.wav plus frames/ or video.mp4 (contract 6)")
                continue
            clips.append((voice_dir.name, clip))
    return clips, notes


def step_clips(ctx: Ctx) -> int:
    clips, notes = clip_sources(ctx.clips_src)
    for n in notes[:20]:
        print(f"  left out: {n}")
    if not clips:
        say("clips", f"skipped: no pre-rendered Duke bank clips in {show(ctx.clips_src)} yet (made on the laptop after "
                     "the Duke pick, plan 'Professor Duke' step 5). Without them every bank line is spoken live.")
        return 0
    by_voice: dict[str, list[Path]] = {}
    for voice, clip in clips:
        by_voice.setdefault(voice, []).append(clip)
    failures = 0
    for voice, folders in by_voice.items():
        findings = run_scrub(folders)
        if findings:
            print_findings("clips", findings, limit=20)
            say("clips", f"FAIL {voice}: private markers in the clips; not copied")
            failures += 1
            continue
        files = [(f, f"{c.name}/{rel}") for c in folders for f, rel in tree_files(c)]
        total = sum(f.stat().st_size for f, _ in files)
        tier = "floor" if re.match(r"^[ab][mf]_", voice) else "upgrade"
        if ctx.dry:
            say("clips", f"dry run: {voice} ({tier}): {len(folders)} clip(s), {len(files)} file(s), {human(total)} -> "
                         f"payload/clips/{voice}/ (target $SF_HOME/data/clips/{voice})")
            continue
        results = [place(ctx, f, f"payload/clips/{voice}/{rel}") for f, rel in files]
        say("clips", f"{voice}: {len(folders)} clip(s), {results.count('copied')} file(s) copied, "
                     f"{results.count('kept')} already there, {human(total)}")
    return 1 if failures and not ctx.dry else 0


# ---------------------------------------------------------------------------------------------- manifest
def item_rules(version: str) -> list[dict]:
    """Prefix rules that map a stick path to its manifest item. The longest prefix wins; a rule with
    'names' only takes those file names."""
    rules = []
    for spec in LOCAL_MODELS:
        names = None if "hf_repo" in spec else [spec["src"].name]
        hf = None
        if "hf_repo" in spec:
            try:
                rev, _ = hf_snapshot_files(spec["hf_repo"])
            except Exception:  # noqa: BLE001 - no local cache: no per-file fallback, the stick copy still works
                rev = None
            hf = {"repo": spec["hf_repo"], "rev": rev, "base": "", "cache": True} if rev else None
        rules.append({"prefix": spec["dest"], "names": names, "id": spec["item"], "kind": "model",
                      "tier": spec["tier"], "target": spec["target"], "hf": hf,
                      "fallback": {"url": spec["url"]} if spec.get("url") else None})
    for art in load_download_manifest():
        dest = art.get("destination", "")
        if not dest.startswith("payload/") or not art.get("item") or art["kind"] == "ollama-model":
            continue
        prefix, name = (dest, None) if dest.endswith("/") else (dest.rsplit("/", 1)[0] + "/", dest.rsplit("/", 1)[1])
        base = ((art.get("staged") or {}).get("base") or "").strip("/")
        files = [f[len(base) + 1:] if base and f.startswith(base + "/") else f
                 for f in (art.get("source", {}).get("files") or []) if not any(c in f for c in "*?[(")]
        # a Hugging Face cache layout puts files under snapshots/<revision>/: the item takes its whole folder
        names = [name] if name else (None if "/hub/models--" in dest else (files or None))
        if art["kind"] == "wheelhouse":
            continue  # wheels come from VENVS below
        # A url fallback must hash like the stick file (sfsetup checks), so the re-packed Ollama tar has none.
        url = art.get("url") if (names and len(names) == 1
                                 and urllib.parse.unquote(art.get("url", "")).endswith("/" + names[0])) else None
        # Hugging Face files also get a per-file url at the pinned revision (sfsetup prefers it for a
        # missing or damaged file and checks the same sha256), so a whole model folder can come from the internet.
        src = art.get("source") or {}
        rev = str(src.get("revision") or "")
        hf = None
        if src.get("type") == "hf" and re.fullmatch(r"[0-9a-f]{40}", rev):
            hf = {"repo": src["repo"], "rev": rev, "base": base,
                  "cache": bool((art.get("staged") or {}).get("hf_cache")) or "/hub/models--" in dest}
        rules.append({"prefix": prefix, "names": names, "id": art["item"], "kind": art["kind"], "tier": art["tier"],
                      "target": art.get("target"), "hf": hf,
                      "fallback": {"url": url, "sha256": art.get("sha256")} if url else None})
    for venv, cfg in VENVS.items():
        rules.append({"prefix": f"payload/wheels/{venv}/", "names": None, "id": f"wheels-{venv}", "kind": "wheelhouse",
                      "tier": cfg["tier"], "target": f"venvs/{venv}",
                      "fallback": {"index_url": cfg["extra_index"] or PYPI_INDEX}})
    rules.append({"prefix": "payload/app/", "names": [f"sprintforge-{version}.tar"], "id": "app", "kind": "app",
                  "tier": "floor", "target": f"app/{version}", "fallback": None})
    return rules


def hf_file_url(hf: dict, sub: str) -> str | None:
    """https://huggingface.co/<repo>/resolve/<revision>/<path in repo> for one stick file, or None.
    A Hugging Face cache layout keeps the repo files under snapshots/<revision>/; refs/ and blobs/ have no url."""
    if hf.get("cache"):
        m = re.match(r"(?:.*/)?snapshots/[^/]+/(.+)$", sub)
        if not m:
            return None
        path = m.group(1)
    else:
        path = f"{hf['base']}/{sub}" if hf.get("base") else sub
    return f"https://huggingface.co/{hf['repo']}/resolve/{hf['rev']}/{urllib.parse.quote(path)}"


def classify(rel: str, rules: list[dict]) -> dict | None:
    best = None
    for r in rules:
        if not rel.startswith(r["prefix"]):
            continue
        if r["names"] is not None and rel[len(r["prefix"]):] not in r["names"]:
            continue
        key = (len(r["prefix"]), r["names"] is not None)
        if best is None or key > best[0]:
            best = (key, r)
    if best:
        return best[1]
    m = re.match(r"payload/avatars/([^/]+)/", rel)
    if m:
        return {"prefix": f"payload/avatars/{m.group(1)}/", "id": f"avatar-{m.group(1)}", "kind": "avatar",
                "tier": avatar_tier(m.group(1)), "target": f"data/upstream/avatars/{m.group(1)}", "fallback": None}
    m = re.match(r"payload/clips/([^/]+)/", rel)
    if m:
        voice = m.group(1)
        tier = "floor" if re.match(r"^[ab][mf]_", voice) else "upgrade"  # Kokoro voices are the floor
        return {"prefix": f"payload/clips/{voice}/", "id": f"clips-{voice}", "kind": "clips", "tier": tier,
                "target": f"data/clips/{voice}", "fallback": None}
    return None


class HashCache:
    """sha256 by (size, mtime) so a re-run does not re-read 20 GB. verify never uses it."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def sha(self, f: Path) -> str:
        st = f.stat()
        key = str(f)
        hit = self.data.get(key)
        if hit and hit[0] == st.st_size and hit[1] == st.st_mtime_ns:
            return hit[2]
        digest = sha256_file(f)
        self.data[key] = [st.st_size, st.st_mtime_ns, digest]
        return digest

    def memo(self, f: Path, kind: str, fn: Callable[[Path], object]):
        """Any per-file value (an unpacked size), recomputed only when the file's size or mtime changes."""
        st = f.stat()
        key = f"{kind}|{f}"
        hit = self.data.get(key)
        if hit and hit[0] == st.st_size and hit[1] == st.st_mtime_ns:
            return hit[2]
        value = fn(f)
        self.data[key] = [st.st_size, st.st_mtime_ns, value]
        return value

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data), encoding="utf-8")


def split_file(path: Path, image: Path, part_size: int) -> list[dict]:
    """Writes path.part000.. next to the file (the whole file stays in the build image, only the parts are
    listed for the stick) and returns their records."""
    size = path.stat().st_size
    count = (size + part_size - 1) // part_size
    parts = []
    with path.open("rb") as src:
        for i in range(count):
            part = path.with_name(f"{path.name}.part{i:03d}")
            want = min(part_size, size - i * part_size)
            h = hashlib.sha256()
            tmp = part.with_name(part.name + ".tmp")
            with tmp.open("wb") as dst:
                left = want
                while left:
                    chunk = src.read(min(CHUNK, left))
                    if not chunk:
                        raise SystemExit(f"short read while splitting {path}")
                    h.update(chunk)
                    dst.write(chunk)
                    left -= len(chunk)
            os.replace(tmp, part)
            parts.append({"path": part.relative_to(image).as_posix(), "size": want, "sha256": h.hexdigest()})
    return parts


def rejoin(parts: list[Path], out: Path) -> str:
    """Concatenates parts in order into out and returns the whole-file sha256 (what setup does on the box)."""
    h = hashlib.sha256()
    with out.open("wb") as dst:
        for p in parts:
            with p.open("rb") as src:
                while chunk := src.read(CHUNK):
                    h.update(chunk)
                    dst.write(chunk)
    return h.hexdigest()


def assemble_root(ctx: Ctx) -> list[str]:
    """Copies the stick-root files (START-HERE.txt, setup.sh, probe.*) and setup/sfsetup into the image, and
    moves image-root files the sources no longer have to build/old-root/ (so a removed module cannot ride along)."""
    copied = []
    for f, rel in stick_root_sources():  # sfsetup/ wins over a copy kept under stick/setup/
        dst = ctx.image / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, dst)
        copied.append(rel)
    keep = set(copied) | {"setup/manifest.json", "setup/SHA256SUMS", "setup.sh"}
    if ctx.image.exists():
        for f in list(walk_files(ctx.image)):
            rel = f.relative_to(ctx.image).as_posix()
            if rel.startswith(("payload/", "reports/")) or rel in keep:
                continue
            moved = ctx.build / "old-root" / rel
            moved.parent.mkdir(parents=True, exist_ok=True)
            os.replace(f, moved)
            say("manifest", f"moved a stick-root file the sources no longer have to build/old-root/: {rel}")
    loose = HERE / "setup.sh"  # in case setup.sh lives next to this file instead of under stick/
    if loose.is_file() and not (STICK_SRC / "setup.sh").exists():
        shutil.copyfile(loose, ctx.image / "setup.sh")
        copied.append("setup.sh")
    (ctx.image / "reports").mkdir(parents=True, exist_ok=True)
    return copied


def build_manifest(image: Path, version: str, commit_map: dict, split_at: int = SPLIT_AT,
                   part_size: int | None = None, cache: HashCache | None = None,
                   git: dict | None = None) -> tuple[dict, list[tuple[str, str]]]:
    """Hashes the payload, splits big files, writes setup/manifest.json and setup/SHA256SUMS.
    The manifest also carries installed_bytes per item and install_estimate per tier (contract 10e), which
    setup can check against the team's budget before it writes anything; setup's validator ignores extra keys.
    Returns (manifest, [(sha256, physical stick path)])."""
    part_size = part_size or split_at
    cache = cache or HashCache(image.parent / "hash-cache.json")
    rules = item_rules(version)
    payload = image / "payload"
    items: dict[str, dict] = {}
    physical: dict[str, str] = {}
    unclassified = []
    files = [f for f in walk_files(payload) if not PART_RE.search(f.name) and not f.name.endswith((".tmp", ".sfcopy-tmp", ".rejected"))] \
        if payload.exists() else []
    # Ollama models: one item per manifest, holding the manifest and the blobs it names
    owned: set[str] = set()
    for f in files:
        rel = f.relative_to(image).as_posix()
        if not rel.startswith("payload/ollama/models/manifests/"):
            continue
        parts = rel.split("/")
        tag = f"{parts[-2]}:{parts[-1]}"
        item_id = "ollama-model-" + re.sub(r"[^A-Za-z0-9._-]+", "-", f"{parts[-2]}-{parts[-1]}")
        item = items.setdefault(item_id, {"id": item_id, "kind": "ollama-model", "tier": OLLAMA_MODELS.get(tag, "upgrade"),
                                          "target": "ollama/models", "files": [],
                                          "network_fallback": {"ollama_pull": tag}})
        blob_rels = [f"payload/ollama/models/blobs/sha256-{d}" for d in ollama_digests(json.loads(f.read_text(encoding="utf-8")))]
        for b in blob_rels:
            if not (image / b).is_file():
                raise SystemExit(f"manifest: {rel} names a blob that is not in the image: {b}")
        item["_rels"] = item.get("_rels", []) + blob_rels + [rel]
        owned.update(blob_rels + [rel])
    for f in files:
        rel = f.relative_to(image).as_posix()
        if rel.startswith("payload/ollama/models/"):
            if rel not in owned:
                unclassified.append(rel + " (blob no Ollama manifest names)")
            continue
        rule = classify(rel, rules)
        if rule is None:
            unclassified.append(rel)
            continue
        item = items.setdefault(rule["id"], {"id": rule["id"], "kind": rule["kind"], "tier": rule["tier"],
                                             "target": rule["target"], "files": [], "network_fallback": rule["fallback"]})
        item.setdefault("_rels", []).append(rel)
        if rule.get("hf"):
            item.setdefault("_hf", {})[rel] = hf_file_url(rule["hf"], rel[len(rule["prefix"]):])
    if unclassified:
        raise SystemExit("manifest: files in the payload that no item rule claims (fix the rules or move them out):\n  "
                         + "\n  ".join(unclassified))
    for item in items.values():
        hf_urls = item.pop("_hf", {})
        for rel in item.pop("_rels"):
            f = image / rel
            entry = {"path": rel, "size": f.stat().st_size, "sha256": cache.sha(f)}
            if hf_urls.get(rel):
                entry["url"] = hf_urls[rel]
            if entry["size"] > split_at:
                entry["parts"] = split_file(f, image, part_size)
                for p in entry["parts"]:
                    physical[p["path"]] = p["sha256"]
            else:
                physical[rel] = entry["sha256"]
            item["files"].append(entry)
        fb = item.get("network_fallback")
        if fb and "url" in fb:  # a url fallback is only valid for a one-file item, with that file's sha256
            if len(item["files"]) == 1 and fb.get("sha256") in (None, item["files"][0]["sha256"]):
                item["network_fallback"] = {"url": fb["url"], "sha256": item["files"][0]["sha256"]}
            else:
                item["network_fallback"] = None
    ordered = sorted(items.values(), key=lambda i: (KIND_ORDER.index(i["kind"]) if i["kind"] in KIND_ORDER else 99, i["id"]))
    estimate = install_estimate(ordered, image, cache)
    manifest = {"schema": 1, "app_version": version,
                "built_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "commits": commit_map, "items": ordered, "install_estimate": estimate}
    if git is not None:
        manifest["git"] = git
    setup = image / "setup"
    setup.mkdir(parents=True, exist_ok=True)
    (setup / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    for f in walk_files(image):
        rel = f.relative_to(image).as_posix()
        if rel.startswith(("payload/", "reports/")) or rel == "setup/SHA256SUMS":
            continue
        physical[rel] = sha256_file(f)
    lines = sorted(((sha, rel) for rel, sha in physical.items()), key=lambda x: x[1])
    (setup / "SHA256SUMS").write_text("".join(f"{sha}  {rel}\n" for sha, rel in lines), encoding="utf-8", newline="\n")
    cache.save()
    return manifest, lines


def step_manifest(ctx: Ctx) -> int:
    if ctx.dry:
        payload_files = [f for f in walk_files(ctx.payload) if not PART_RE.search(f.name)] if ctx.payload.exists() else []
        big = [f for f in payload_files if f.stat().st_size > ctx.split_at]
        say("manifest", f"dry run: would copy the stick-root files from {STICK_SRC.name}/"
                        f"{' and sfsetup/' if SFSETUP_SRC.exists() else ' (sfsetup/ not written yet)'}, hash "
                        f"{len(payload_files)} payload file(s) ({human(sum(f.stat().st_size for f in payload_files))}), "
                        f"split {len(big)} file(s) over {human(ctx.split_at)}, write setup/manifest.json (with "
                        "installed_bytes per item and install_estimate per tier) and setup/SHA256SUMS")
        say("manifest", f"commits that would be recorded: {commits()}")
        say("manifest", "size plan from what is built, staged or assumed right now:")
        est = show_plan_estimate(ctx, "manifest")
        if est["floor"]["installed_bytes"] > INSTALL_BUDGET:
            say("manifest", "dry run: the real manifest step would FAIL, the floor alone is over the 40 GB budget")
        return 0
    copied = assemble_root(ctx)
    say("manifest", f"stick root: {len(copied)} file(s) from deploy/ubuntu/stick and sfsetup" + ("" if SFSETUP_SRC.exists() else
                    "; deploy/ubuntu/sfsetup/ does not exist yet, so setup/sfsetup/ is empty"))
    git = git_record()
    manifest, lines = build_manifest(ctx.image, ctx.version, {k: git_rev(None, v) for k, v in git.items()}, ctx.split_at,
                                     cache=HashCache(ctx.build / "hash-cache.json"), git=git)
    total = sum((ctx.image / rel).stat().st_size for _, rel in lines)
    split = [f["path"] for i in manifest["items"] for f in i["files"] if "parts" in f]
    say("manifest", f"{len(manifest['items'])} item(s), {len(lines)} physical file(s), {human(total)}; split: {split or 'none'}")
    for item in manifest["items"]:
        print(f"  {item['id']:<44} {item['kind']:<15} {item['tier']:<8} {len(item['files']):5d} file(s) "
              f"stick {item_bytes(item) / 1e9:6.2f} GB  installed {item['installed_bytes'] / 1e9:6.2f} GB")
    say("manifest", f"commits: {manifest['commits']}")
    est = manifest["install_estimate"]
    print_estimate("manifest", est)
    for path in sorted(UNREADABLE):
        say("manifest", f"note: could not open {path} to size it unpacked; its stick size was counted instead")
    if not est["fits"]["floor"]:
        say("manifest", "FAIL: the floor alone is over the 40 GB installed budget (contract 10e); the stick would not "
                        "install. Drop items or raise the budget with Pat.")
        return 1
    if not est["fits"]["all"]:
        say("manifest", "WARNING: floor + upgrades are over the 40 GB budget; setup must install the floor only")
    return 0


def item_bytes(item: dict) -> int:
    return sum(f["size"] for f in item["files"])


ARCHIVE_SUFFIXES = (".tar", ".tar.gz", ".tgz")


UNREADABLE: set[str] = set()   # archives the estimate could not open (their stick size is used instead)


def unpacked_bytes(path: Path) -> int:
    """What one stick file takes once installed: a tar's regular members, a wheel's files plus one .pyc per
    .py (the venv compiles them on first import), otherwise the file itself. An archive that cannot be read
    counts at its own size and is listed in UNREADABLE (the copy steps and sha256 checks own its integrity)."""
    name = path.name.lower()
    try:
        if name.endswith(".whl"):
            with zipfile.ZipFile(path) as z:
                infos = [i for i in z.infolist() if not i.is_dir()]
            return sum(i.file_size for i in infos) + sum(i.file_size for i in infos if i.filename.endswith(".py"))
        if name.endswith(ARCHIVE_SUFFIXES):
            total = 0
            with tarfile.open(path, "r:*") as tar:
                for member in tar:
                    if member.isfile():
                        total += member.size
            return total
    except (tarfile.TarError, zipfile.BadZipFile, EOFError, OSError, ValueError):
        UNREADABLE.add(show(path))
    return path.stat().st_size


def item_installed_bytes(item: dict, image: Path, cache: HashCache) -> int:
    """The installed size of one manifest item on its own: archives and wheels unpacked, the wheelhouse's
    requirements.txt left on the stick, plus an empty venv."""
    total = 0
    for f in item["files"]:
        p = image / f["path"]
        if item["kind"] == "wheelhouse" and not p.name.endswith(".whl"):
            continue
        if p.name.endswith(".whl") or p.name.lower().endswith(ARCHIVE_SUFFIXES):
            total += int(cache.memo(p, "unpacked", unpacked_bytes))
        else:
            total += f["size"]
    return total + (VENV_BASE if item["kind"] == "wheelhouse" else 0)


ESTIMATE_NOTE = ("installed_bytes is the size once unpacked on the box ($SF_HOME): venvs from the wheels' unpacked "
                 "files plus a .pyc per .py, archives from their members, everything else as copied. 'installed_bytes' "
                 "per tier counts a wheel shared by two venvs (torch and the CUDA wheels in backend and tts) once, "
                 "which holds while uv installs both venvs from one cache on the same filesystem (sfsetup sets "
                 "UV_CACHE_DIR under $SF_HOME/home/.cache/uv; uv hardlinks on Linux by default); "
                 "'installed_bytes_no_dedupe' is the copy-mode worst case. data/ growth (sessions) comes on top.")


def install_estimate(items: list[dict], image: Path, cache: HashCache) -> dict:
    """Sets installed_bytes on every item and returns the per-tier totals against INSTALL_BUDGET (contract 10e)."""
    wheel_bytes: dict[str, int] = {}
    owners: dict[str, list[str]] = {}
    for it in items:
        it["installed_bytes"] = item_installed_bytes(it, image, cache)
        if it["kind"] != "wheelhouse":
            continue
        for f in it["files"]:
            name = f["path"].rsplit("/", 1)[-1]
            if name.endswith(".whl"):
                wheel_bytes[name] = int(cache.memo(image / f["path"], "unpacked", unpacked_bytes))
                owners.setdefault(name, []).append(it["id"])

    def totals(tiers: set[str]) -> dict:
        chosen = [it for it in items if it["tier"] in tiers]
        ids = {it["id"] for it in chosen}
        raw = sum(it["installed_bytes"] for it in chosen)
        shared = sum(b * (sum(o in ids for o in owners[n]) - 1) for n, b in wheel_bytes.items()
                     if sum(o in ids for o in owners[n]) > 1)
        return {"items": len(chosen), "payload_bytes": sum(f["size"] for it in chosen for f in it["files"]),
                "installed_bytes": raw - shared, "installed_bytes_no_dedupe": raw}

    # shared_bytes on a wheelhouse: the part of it an earlier venv (floor first) already installed, which uv's
    # hardlinks from one cache make free. setup's budget sums installed_bytes in full (the safe number) and
    # may subtract shared_bytes when it keeps the uv cache.
    rank = {it["id"]: (it["tier"] != "floor", it["id"]) for it in items}
    for it in items:
        if it["kind"] == "wheelhouse":
            it["shared_bytes"] = sum(b for n, b in wheel_bytes.items()
                                     if it["id"] in owners[n] and min(owners[n], key=rank.get) != it["id"])
    floor, everything = totals({"floor"}), totals({"floor", "upgrade"})
    return {"schema": 1, "budget_bytes": INSTALL_BUDGET, "floor": floor, "all": everything,
            "fits": {"floor": floor["installed_bytes"] <= INSTALL_BUDGET,
                     "all": everything["installed_bytes"] <= INSTALL_BUDGET,
                     "all_no_dedupe": everything["installed_bytes_no_dedupe"] <= INSTALL_BUDGET},
            "note": ESTIMATE_NOTE}


def print_estimate(step: str, est: dict) -> None:
    gb = lambda n: f"{n / 1e9:6.2f} GB"  # noqa: E731
    budget = est["budget_bytes"]
    for label, key in (("floor", "floor"), ("floor + upgrades", "all")):
        t = est[key]
        say(step, f"{label:<17} {t['items']:3d} item(s)  stick {gb(t['payload_bytes'])}  installed {gb(t['installed_bytes'])}"
                  f" ({gb(t['installed_bytes_no_dedupe']).strip()} without venv dedupe)  budget {gb(budget).strip()}: "
                  + ("fits" if t["installed_bytes"] <= budget else "OVER"))


# ---------------------------------------------------------------------------------------------- estimate (plan)
def zst_unpacked_bytes(path: Path) -> int | None:
    """Sum of a .tar.zst's member sizes through a zstd-capable bsdtar listing, or None without one."""
    lister = zstd_tar()
    if not lister:
        return None
    listed = subprocess.run([lister, "-tvf", show(path)], capture_output=True, text=True, timeout=600)
    if listed.returncode != 0:
        return None
    total = 0
    for line in listed.stdout.splitlines():
        cols = line.split()
        if line.startswith("-") and len(cols) >= 5 and cols[4].isdigit():
            total += int(cols[4])
    return total


def plan_rows(ctx: Ctx) -> tuple[list[dict], int]:
    """One row per stick item from what exists now: measured from the image when built, else from the staged
    and local sources, else ASSUMED (marked). Returns ([{'id','tier','payload','installed','basis'}], bytes of
    wheels the backend and tts venvs share)."""
    rows: list[dict] = []
    cache = HashCache(ctx.build / "hash-cache.json")  # read only here: a plan never saves it

    def add(item_id, tier, payload, installed, basis):
        rows.append({"id": item_id, "tier": tier, "payload": int(payload), "installed": int(installed), "basis": basis})

    def assumed(item_id, tier, why):
        a = ASSUMED[item_id]
        add(item_id, tier, a["payload"], a["installed"], f"ASSUMED ({why})")

    # app: the export plus dist
    if ctx.app_tar.is_file():
        add("app", "floor", ctx.app_tar.stat().st_size, cache.memo(ctx.app_tar, "unpacked", unpacked_bytes), "built")
    else:
        files, _ = select_export()
        sizes = [(longpath(DEV_ROOT) / r).stat().st_size for r in files]
        tar_bytes = sum(-(-s // 512) * 512 + 512 for s in sizes) + 10240
        dist = ASSUMED["dist"]["installed"]
        add("app", "floor", tar_bytes + dist, sum(sizes) + dist, f"{len(files)} export files measured + dist assumed")
    # tools
    for art in staged_for("tool"):
        try:
            got = staged_files(art, ctx.fetched)
        except FileNotFoundError:
            got = None
        if not got:
            add(art["item"], art["tier"], 0, 0, "PENDING download")
            continue
        src = got[0][0]["src"]
        add(art["item"], art["tier"], src.stat().st_size, cache.memo(src, "unpacked", unpacked_bytes), "staged")
    # wheelhouses
    built: dict[str, dict[str, Path]] = {}
    for venv, cfg in VENVS.items():
        wheel_dir = ctx.payload / "wheels" / venv
        wheels = sorted(wheel_dir.glob("*.whl")) if wheel_dir.is_dir() else []
        built[venv] = {w.name: w for w in wheels}
        if wheels:
            add(f"wheels-{venv}", cfg["tier"], sum(w.stat().st_size for w in wheels),
                sum(cache.memo(w, "unpacked", unpacked_bytes) for w in wheels) + VENV_BASE, "built")
        else:
            assumed(f"wheels-{venv}", cfg["tier"], "wheelhouse not downloaded yet")
    # models: local caches and staged downloads
    for spec in LOCAL_MODELS:
        try:
            size = sum(s.stat().st_size for s, _ in model_copies(spec))
            add(spec["item"], spec["tier"], size, size, "laptop cache")
        except (OSError, FileNotFoundError):
            add(spec["item"], spec["tier"], 0, 0, "MISSING on the laptop")
    seen: dict[str, dict] = {}
    for art in staged_for("model"):
        try:
            got = staged_files(art, ctx.fetched)
        except FileNotFoundError:
            got = None
        size = sum(e["size"] for e in got[0]) if got else 0
        row = seen.get(art["item"])
        if row:
            row["payload"] += size
            row["installed"] += size
            continue
        add(art["item"], art["tier"], size, size, "staged" if got else "PENDING download")
        seen[art["item"]] = rows[-1]
    # ollama
    for tag, tier in OLLAMA_MODELS.items():
        item_id = "ollama-model-" + re.sub(r"[^A-Za-z0-9._-]+", "-", tag.replace(":", "-"))
        store = next((s for s in (ctx.build / "ollama-models", OLLAMA_STORE) if ollama_manifest_path(s, tag).is_file()), None)
        if store is None:
            if item_id in ASSUMED:
                assumed(item_id, tier, "not pulled yet, needs Pat's yes")
            else:
                add(item_id, tier, 0, 0, "PENDING")
            continue
        mpath = ollama_manifest_path(store, tag)
        blobs = [store / "blobs" / f"sha256-{d}" for d in ollama_digests(json.loads(mpath.read_text(encoding="utf-8")))]
        size = sum(b.stat().st_size for b in blobs if b.is_file()) + mpath.stat().st_size
        add(item_id, tier, size, size, "laptop store" if store == OLLAMA_STORE else "build store")
    gz = ctx.payload / "ollama" / "runtime" / "ollama-linux-amd64.tar.gz"
    runtime = ollama_runtime_source(ctx)
    if gz.is_file():
        add("ollama-runtime", "floor", gz.stat().st_size, cache.memo(gz, "unpacked", unpacked_bytes), "built")
    elif runtime:
        zst = runtime[0]
        unpacked = zst_unpacked_bytes(zst)
        add("ollama-runtime", "floor", zst.stat().st_size * ASSUMED["ollama-runtime-gz-ratio"]["payload"],
            unpacked if unpacked is not None else 2.1 * GIB,
            "staged .tar.zst; .tar.gz size ASSUMED 1.25x" + ("" if unpacked is not None else ", unpacked ASSUMED"))
    else:
        add("ollama-runtime", "floor", 0, 0, "PENDING download")
    # avatars and clips
    avatars = avatar_sources(ctx.avatars_src)
    for folder in avatars:
        size = sum(f.stat().st_size for f, _ in tree_files(folder))
        add(f"avatar-{folder.name}", avatar_tier(folder.name), size, size, "prepared on the laptop")
    if not avatars:
        assumed("avatar-prof_duke", "floor", "Wav2Lip prep of the Duke loop not made yet")
        assumed("avatar-prof_duke_musetalk", "upgrade", "MuseTalk prep not made yet")
    clips, _ = clip_sources(ctx.clips_src)
    voices: dict[str, int] = {}
    for voice, clip in clips:
        voices[voice] = voices.get(voice, 0) + sum(f.stat().st_size for f, _ in tree_files(clip))
    for voice, size in voices.items():
        add(f"clips-{voice}", "floor" if re.match(r"^[ab][mf]_", voice) else "upgrade", size, size, "rendered")
    if not voices:
        assumed("clips-am_michael", "floor", "Kokoro bank clips not rendered yet")
        assumed("clips-aiden", "upgrade", "Qwen3-TTS re-render not made yet")
    if built["backend"] and built["tts"]:
        common = set(built["backend"]) & set(built["tts"])
        shared = sum(int(cache.memo(built["tts"][n], "unpacked", unpacked_bytes)) for n in common)
    else:
        shared = int(ASSUMED["wheels-backend"]["shared_with_tts"])
    return rows, shared


def plan_estimate(rows: list[dict], shared: int) -> dict:
    def totals(tiers):
        chosen = [r for r in rows if r["tier"] in tiers]
        raw = sum(r["installed"] for r in chosen)
        dedupe = shared if "upgrade" in tiers else 0
        return {"items": len(chosen), "payload_bytes": sum(r["payload"] for r in chosen),
                "installed_bytes": raw - dedupe, "installed_bytes_no_dedupe": raw}

    return {"schema": 1, "budget_bytes": INSTALL_BUDGET, "floor": totals({"floor"}),
            "all": totals({"floor", "upgrade"}), "note": ESTIMATE_NOTE}


def show_plan_estimate(ctx: Ctx, step: str) -> dict:
    rows, shared = plan_rows(ctx)
    for r in sorted(rows, key=lambda r: (r["tier"] != "floor", r["id"])):
        print(f"  {r['id']:<46} {r['tier']:<8} stick {r['payload'] / 1e9:6.2f} GB  installed {r['installed'] / 1e9:6.2f} GB"
              f"  {r['basis']}")
    est = plan_estimate(rows, shared)
    print_estimate(step, est)
    return est


def step_estimate(ctx: Ctx) -> int:
    say("estimate", "payload (stick) and installed size per item, from what is built, staged or assumed right now:")
    est = show_plan_estimate(ctx, "estimate")
    stick = 57 * 10 ** 9
    say("estimate", f"the whole payload is {est['all']['payload_bytes'] / 1e9:.2f} GB of the {stick / 1e9:.0f} GB stick")
    return 0


# ---------------------------------------------------------------------------------------------- stick, verify
def read_sums(path: Path) -> list[tuple[str, str]]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            sha, rel = line.split("  ", 1)
            out.append((sha, rel))
    return out


def image_problems(image: Path, rels: list[str]) -> list[str]:
    """FAT32 and box rules for the files that go on the stick."""
    problems = []
    seen: dict[str, str] = {}
    for rel in rels:
        f = image / rel
        if not rel.isascii():
            problems.append(f"{rel}: non-ASCII name")
        for seg in rel.split("/"):
            if any(c in FAT_BAD_CHARS or ord(c) < 32 for c in seg) or seg.endswith((".", " ")) or len(seg) > 255:
                problems.append(f"{rel}: name not allowed on FAT32 ({seg!r})")
        low = rel.lower()
        if low in seen and seen[low] != rel:
            problems.append(f"{rel}: case collision with {seen[low]}")
        seen[low] = rel
        if f.is_symlink():
            problems.append(f"{rel}: symlink (FAT32 cannot hold links)")
            continue
        if not f.is_file():
            problems.append(f"{rel}: missing from the image")
            continue
        if f.stat().st_size > FAT32_MAX:
            problems.append(f"{rel}: {human(f.stat().st_size)} is over the FAT32 file limit")
        if Path(rel).suffix.lower() in LF_SUFFIXES and not rel.startswith(LF_SKIP_PREFIXES) and b"\r\n" in f.read_bytes():
            problems.append(f"{rel}: CRLF line endings (LF required)")
        # tarballs travel packed: nothing may sit unpacked where only archives belong
        if rel.startswith(("payload/app/", "payload/tools/", "payload/ollama/runtime/")) and \
                not rel.endswith((".tar", ".tar.gz", ".tgz")) and not PART_RE.search(rel):
            problems.append(f"{rel}: only archives belong here (tarballs are never written extracted)")
    return problems


def volume_info(root: Path) -> tuple[str, str] | None:
    """(label, filesystem) of a Windows drive root, or None when it is not one."""
    drive = str(root)
    if os.name != "nt" or not re.fullmatch(r"[A-Za-z]:\\?", drive):
        return None
    import ctypes
    label = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(261)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(drive[0] + ":\\"), label, 261, None, None,
                                                      None, fs, 261)
    if not ok:
        raise SystemExit(f"{drive} is not readable (is the stick in?)")
    return label.value, fs.value


def check_target(ctx: Ctx, step: str) -> int:
    if not ctx.target.exists():
        say(step, f"FAIL: {ctx.target_name} does not exist (is the stick in?)")
        return 1
    info = volume_info(Path(ctx.target_name))
    if info is None:
        say(step, f"{ctx.target_name} is a folder, not a drive root: label check skipped")
        return 0
    label, fs = info
    if label.upper() != LABEL:
        say(step, f"FAIL: {ctx.target_name} is labeled {label!r}, not {LABEL}. If this is the right stick, label it first "
                  f"(File Explorer > Rename, or: label {ctx.target_name[0]}: {LABEL}) and run again.")
        return 1
    if fs.upper() != "EXFAT":
        # exFAT since 2026-10-14 (Pat): the Ubuntu desktop mounts it with every file executable, so the
        # "Launch this" and "Save logs to USB" launchers run on double-click. On FAT32 the desktop marks only
        # .exe/.bat executable.
        say(step, f"FAIL: {ctx.target_name} is {fs}; the stick must be exFAT so Launch this and Save logs to USB "
                  f"run on double-click "
                  f"(reformat it as exFAT with the label {LABEL})")
        return 1
    return 0


def stick_root_sources() -> list[tuple[Path, str]]:
    """(source file, stick path) for the stick-root files kept in deploy/ubuntu/stick and setup/sfsetup."""
    out = []
    for base, prefix in [(STICK_SRC, "")] + ([(SFSETUP_SRC, "setup/sfsetup/")] if SFSETUP_SRC.exists() else []):
        if not base.exists():
            continue
        for f in walk_files(base):
            rel = f.relative_to(base).as_posix()
            if base == STICK_SRC and rel.startswith("setup/") and SFSETUP_SRC.exists():
                continue
            if rel.startswith("reports/") or "__pycache__" in rel or f.suffix == ".pyc":
                continue
            if base == STICK_SRC and STICK_OLD_DIR in rel.split("/")[:-1]:  # launcher/_old/ keeps retired binaries
                continue
            out.append((f, prefix + rel))
    return out


def obsolete_root_files(target: Path) -> list[str]:
    """The old launcher names (STICK_OBSOLETE) that sit at the root of the stick. Read only."""
    return [name for name in STICK_OBSOLETE if (target / name).is_file()]


def retire_obsolete_root_files(target: Path) -> list[tuple[str, str]]:
    """Moves each obsolete root file (the old launcher names) into <target>/_old/. Never deletes: when
    _old/<name> already exists the file gets a numeric suffix (<name>.1, <name>.2, ...). Touches nothing else,
    reports/ included. Returns [(name, where it went relative to the stick root)]."""
    moved = []
    for name in obsolete_root_files(target):
        old = target / STICK_OLD_DIR
        old.mkdir(exist_ok=True)
        dst, n = old / name, 0
        while dst.exists():
            n += 1
            dst = old / f"{name}.{n}"
        os.replace(target / name, dst)
        moved.append((name, f"{STICK_OLD_DIR}/{dst.name}"))
    return moved


def stick_root_report(ctx: Ctx) -> tuple[list[str], list[str]]:
    """(problems in the stick-root sources, notes on how the stick's current root files compare). Read only:
    the probe stick written on 2026-10-13 already carries START-HERE.txt and the probe files, and they must stay
    what deploy/ubuntu/stick holds."""
    sources = stick_root_sources()
    problems = []
    for f, rel in sources:
        data = f.read_bytes()
        if not rel.isascii():
            problems.append(f"{rel}: non-ASCII name")
        if Path(rel).suffix.lower() in LF_SUFFIXES and b"\r\n" in data:
            problems.append(f"{rel}: CRLF line endings (LF required)")
        if Path(rel).suffix.lower() in (".txt", ".sh", ".py") and not data.isascii():
            problems.append(f"{rel}: non-ASCII text (the box console and FAT32 tools expect plain ASCII)")
        if rel in STICK_LAUNCHERS and not data.startswith(b"ELF"):
            problems.append(f"{rel}: not a Linux program (ELF); rebuild it from stick/launcher/sprintforge-setup.c")
    shipped = {rel for _f, rel in sources}
    for name in STICK_LAUNCHERS:
        if name not in shipped:
            problems.append(f"{name}: missing from deploy/ubuntu/stick; build it from stick/launcher/sprintforge-setup.c "
                            "(the gcc lines are in its header)")
    notes = []
    root_names = sorted(rel for _f, rel in sources if "/" not in rel)
    notes.append(f"stick root will hold {len(root_names)} file(s): {', '.join(root_names)}")
    if not ctx.target.exists():
        notes.append(f"{ctx.target_name} is not there (stick not inserted): the root files will be written fresh")
        return problems, notes
    for name in obsolete_root_files(ctx.target):
        notes.append(f"obsolete on the stick (will be moved into {STICK_OLD_DIR}/, never deleted): {name}")
    same = 0
    for f, rel in sources:
        on_stick = ctx.target / rel
        if not on_stick.is_file():
            notes.append(f"not on the stick yet (will be written): {rel}")
        elif sha256_file(on_stick) != sha256_file(f):
            notes.append(f"differs from deploy/ubuntu/stick (will be refreshed): {rel}")
        else:
            same += 1
    notes.append(f"{same} of {len(sources)} stick-root file(s) on {ctx.target_name} already match deploy/ubuntu/stick; "
                 f"reports/ on the stick is never touched, and {STICK_OLD_DIR}/ is only ever added to")
    return problems, notes


def step_stick(ctx: Ctx) -> int:
    sums_path = ctx.image / "setup" / "SHA256SUMS"
    root_problems, root_notes = stick_root_report(ctx)
    for line in root_problems:
        print("  " + line)
    for line in root_notes:
        print("  " + line)
    if ctx.dry:
        if root_problems:
            say("stick", f"dry run: the real stick step would FAIL on {len(root_problems)} stick-root problem(s) above")
        if sums_path.exists():
            lines = read_sums(sums_path)
            total = sum((ctx.image / r).stat().st_size for _, r in lines if (ctx.image / r).exists())
            say("stick", f"dry run: would check {len(lines)} file(s) ({human(total)}) for ASCII names, FAT32 names, "
                         f"case collisions, LF endings and sizes, then copy them to {ctx.target_name} after checking "
                         f"the label {LABEL} (the stick is not touched in a dry run)")
        else:
            say("stick", f"dry run: no setup/SHA256SUMS in the image yet (manifest has not run); would check and copy "
                         f"the image to {ctx.target_name} after checking the label {LABEL} (the stick is not touched)")
        return 0
    if root_problems:
        say("stick", f"FAIL: {len(root_problems)} problem(s) in deploy/ubuntu/stick or sfsetup; nothing copied")
        return 1
    if not sums_path.exists():
        say("stick", "FAIL: run manifest first (no setup/SHA256SUMS in the image)")
        return 1
    lines = read_sums(sums_path)
    rels = [r for _, r in lines] + ["setup/SHA256SUMS"]
    problems = image_problems(ctx.image, rels)
    if problems:
        for p in problems:
            print("  " + p)
        say("stick", f"FAIL: {len(problems)} image problem(s); nothing copied")
        return 1
    if check_target(ctx, "stick"):
        return 1
    for name, where in retire_obsolete_root_files(ctx.target):
        say("stick", f"moved the obsolete {name} to {where} on the stick (nothing deleted)")
    need = sum((ctx.image / r).stat().st_size for r in rels)
    free = shutil.disk_usage(ctx.target).free
    have = sum((ctx.target / r).stat().st_size for r in rels if (ctx.target / r).is_file())
    if need - have > free:
        say("stick", f"FAIL: needs {human(need - have)} more, {human(free)} free on {ctx.target_name}")
        return 1
    copied = kept = 0
    for rel in rels:
        src, dst = ctx.image / rel, ctx.target / rel
        if dst.is_file() and dst.stat().st_size == src.stat().st_size and not ctx.force and rel.startswith("payload/"):
            kept += 1  # same size: verify re-hashes it anyway
            continue
        copy_hashed(src, dst)
        copied += 1
    listed = {r.lower() for r in rels}
    stale = [p.relative_to(ctx.target).as_posix() for p in walk_files(ctx.target)
             if not p.relative_to(ctx.target).as_posix().lower().startswith(("reports/", "system volume information/",
                                                                              STICK_OLD_DIR + "/"))
             and p.relative_to(ctx.target).as_posix().lower() not in listed]
    for rel in stale[:20]:
        print(f"  not in this build (left in place): {rel}")
    say("stick", f"copied {copied}, kept {kept} same-size file(s); {len(stale)} older file(s) left in place")
    say("stick", "next: eject the stick, pull it out, put it back in, then run: py -3.12 deploy/ubuntu/build_usb.py verify")
    return 0


def hash_parts(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in paths:
        with p.open("rb") as fh:
            while chunk := fh.read(CHUNK):
                h.update(chunk)
    return h.hexdigest()


def verify_tree(root: Path, expected_sums: bytes | None = None) -> tuple[int, int, list[str]]:
    """Re-hashes every file SHA256SUMS lists under root, then rejoins split files against manifest.json.
    Returns (files checked, bytes read, problems)."""
    sums_path = root / "setup" / "SHA256SUMS"
    if not sums_path.is_file():
        return 0, 0, ["setup/SHA256SUMS is missing"]
    problems = []
    if expected_sums is not None and sums_path.read_bytes() != expected_sums:
        problems.append("setup/SHA256SUMS differs from the build image's copy")
    checked = read_bytes = 0
    for sha, rel in read_sums(sums_path):
        f = root / rel
        if not f.is_file():
            problems.append(f"missing: {rel}")
            continue
        got = sha256_file(f)
        checked += 1
        read_bytes += f.stat().st_size
        if got != sha:
            problems.append(f"MISMATCH: {rel}")
    manifest_path = root / "setup" / "manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for item in manifest.get("items", []):
            for entry in item.get("files", []):
                if "parts" in entry:
                    paths = [root / p["path"] for p in entry["parts"]]
                    if all(p.is_file() for p in paths) and hash_parts(paths) != entry["sha256"]:
                        problems.append(f"MISMATCH after rejoin: {entry['path']}")
    else:
        problems.append("setup/manifest.json is missing")
    return checked, read_bytes, problems


def step_verify(ctx: Ctx) -> int:
    if ctx.dry:
        say("verify", f"dry run: would ask you to eject and re-insert the stick (so nothing is read from the page "
                      f"cache), check the label {LABEL}, then re-hash every file setup/SHA256SUMS lists on {ctx.target_name} and "
                      "rejoin split files against manifest.json; exits non-zero on any mismatch")
        return 0
    print("Eject the stick (taskbar > Safely Remove), pull it out, and put it back in. This makes the re-hash read")
    print("the stick itself instead of what Windows still has cached from the copy.")
    if not ctx.yes:
        input("Press Enter once the stick is back in... ")
    if check_target(ctx, "verify"):
        return 1
    image_sums = ctx.image / "setup" / "SHA256SUMS"
    checked, nbytes, problems = verify_tree(ctx.target, image_sums.read_bytes() if image_sums.exists() else None)
    for p in problems[:50]:
        print("  " + p)
    if problems:
        say("verify", f"FAIL: {len(problems)} problem(s) after re-hashing {checked} file(s). Run stick again with "
                      "--force (a same-size bad copy is otherwise kept), then eject, re-insert and verify.")
        return 1
    say("verify", f"OK: {checked} file(s), {human(nbytes)} re-hashed from {ctx.target_name}, all match")
    return 0


# ---------------------------------------------------------------------------------------------- downloads
def step_downloads(ctx: Ctx) -> int:
    arts = load_download_manifest()
    say("downloads", f"staging tree: {show(ctx.fetched)}")
    print(f"{'id':<30} {'tier':<8} {'size':<38} {'license':<28} status")
    statuses = {}
    for a in arts:
        statuses[a["id"]] = artifact_status(ctx, a)
        print(f"{a['id']:<30} {a['tier']:<8} {a['size'][:37]:<38} {a['license'][:27]:<28} {statuses[a['id']]}")
        print(f"    {a['url']}  ->  {a['destination']}")
    pending = [i for i, s in statuses.items() if s == "PENDING"]
    say("downloads", f"{len(pending)} of {len(arts)} still pending {pending}; nothing is fetched by this tool, "
                     "each pending one needs Pat's yes")
    return 0


# ---------------------------------------------------------------------------------------------- main
STEPS: dict[str, Callable[[Ctx], int]] = {
    "export": step_export, "dist": step_dist, "scrub": step_scrub, "tools": step_tools, "wheels": step_wheels,
    "models": step_models, "ollama": step_ollama, "avatars": step_avatars, "clips": step_clips,
    "manifest": step_manifest, "stick": step_stick, "verify": step_verify, "downloads": step_downloads,
    "estimate": step_estimate,
}
CHAIN = ["export", "dist", "scrub", "tools", "wheels", "models", "ollama", "avatars", "clips", "manifest", "stick",
         "verify"]


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--dry-run", action="store_true", help="print the plan; write nothing; never touch the stick")
    common.add_argument("--version", help="release version like 2026.10.17-1 (default: today's, or the last export's)")
    common.add_argument("--build-dir", type=Path, help=f"build folder (default {DEFAULT_BUILD})")
    common.add_argument("--target", type=Path, help=f"stick root for stick/verify (default {DEFAULT_TARGET})")
    common.add_argument("--yes", action="store_true", help="verify: do not wait for Enter after re-inserting")
    common.add_argument("--force", action="store_true", help="re-copy files even when an identical size is there")
    common.add_argument("--stage-dir", type=Path, help=f"download staging tree (default SF_STAGE_DIR or {SF_STAGE})")
    common.add_argument("--avatars-dir", type=Path, help=f"prepared avatars to take prof_duke* from (default {AVATARS_SRC})")
    common.add_argument("--clips-dir", type=Path, help="pre-rendered clip cache (default SF_CLIPS_DIR or runtime/clips)")
    common.add_argument("--dist-from", type=Path,
                        help="dist: copy this folder (written by build_dist.py --out) instead of rebuilding; still scrubbed")
    common.add_argument("--split-bytes", type=int, help=argparse.SUPPRESS)  # tests only
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in [*STEPS, "all"]:
        sub.add_parser(name, parents=[common])
    args = parser.parse_args(argv)
    ctx = Ctx(args)
    say("build", f"version {ctx.version}; build folder {show(ctx.build)}; dry run: {ctx.dry}")
    if args.cmd != "all":
        return STEPS[args.cmd](ctx)
    for name in CHAIN:
        code = STEPS[name](ctx)
        if code != 0:
            say("all", f"stopped at {name} (exit {code})")
            return code
    say("all", "dry run complete: nothing was written and the stick was not touched" if ctx.dry else "all steps passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
