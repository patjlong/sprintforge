"""Where SprintForge reads its settings and writes its state, resolved in one place (added 2026-10-13).

The Sprint 2 box contract (deploy/ubuntu/CONTRACT.md, sections 1, 4 and 7) moves every mutable path
out of the code tree when the app runs from a release folder. The rules:

- SF_DATA_DIR unset (the development folder): exactly the paths the code has always used under the
  folder root: config/question-banks, config/courses.json, runtime/interview-sessions,
  runtime/interview-config.json, runtime/avatars, runtime/materials, runtime/tts-cache and runtime/clips.
- SF_DATA_DIR set (the Ubuntu box, the Docker pre-box test): one data folder with banks/, sessions/,
  interview-config.json, courses.json, avatars/, materials/, tts-cache/ and clips/. On first use it is
  seeded from the release's config/ samples (the question banks and courses.json). Seeding copies only
  files that are missing and runs once per data folder (marker .seeded.json), so updates and rollbacks
  never overwrite what a professor saved.
- SF_CLIPS_DIR overrides the clip cache folder in either case.

SF_PROFILE names the profile: laptop (unset), laptop8g (the Docker pre-box test) or box. is_box() is
the box alone (sources.box.json applies); box_like() is the box and the pre-box test, which share the
app behaviour: models.box.json (contract 10e), Professor Duke as the default persona, no custom
lip-sync builds, no per-request keep_alive or num_ctx, the internal secret on the gateway, and the
in-exam fallback to script mode.

Also here: the clip id of a spoken line (contract section 7), so the gateway and the clip builder
hash the same way, the backend Python used for avatar builds, the settings file the gateway reads,
where the governor writes governor.json, and where the box's internal secret file is (contract
section 9).

Used by: interview.py, catalog.py and gateway.py. Reads and writes nothing at import time.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ("laptop", "laptop8g", "box")
SEED_MARKER = ".seeded.json"
# the voice clips are made with (contract section 7: the clip id hashes engine|voice|model|text). The keys
# are the governor's tts names; the clip builder must hash with the same engine and model strings.
CLIP_ENGINE = "kokoro"
CLIP_MODEL = "kokoro-v1.0-int8"
CLIP_ENGINES = {"kokoro": (CLIP_ENGINE, CLIP_MODEL), "qwen3_tts": ("qwen3-tts", "Qwen3-TTS-12Hz-0.6B-CustomVoice")}
FILLER_CLIP = "filler-okay"           # the pre-rendered "Okay." played before a live follow-up
FILLER_LINE = "Okay."                 # what that clip says, and what is spoken live when the clip cannot play
# voice and clip ids (contract section 7): [A-Za-z0-9._-], 1 to 64 characters, no ".." and no leading dot, so an
# id is always one plain folder name. The backend (upstream/src/avatars/clips.py) accepts the same set.
CLIP_ID = re.compile(r"(?!\.)(?!.*\.\.)[A-Za-z0-9._-]{1,64}")
VOICE_ID = CLIP_ID
INTERNAL_HEADER = "X-SF-Internal"     # the header the box services check (contract section 9)

_seed_lock = threading.Lock()
_seeded: set[str] = set()


# ------------------------------------------------------------------------------------ profile
def profile() -> str:
    """laptop (the default when SF_PROFILE is unset), laptop8g or box."""
    value = os.environ.get("SF_PROFILE", "").strip().lower()
    return value or "laptop"


def is_box() -> bool:
    """The Ubuntu box itself: models.box.json and sources.box.json apply."""
    return profile() == "box"


def box_like() -> bool:
    """The box and the Docker pre-box test (laptop8g), which run the app the way the box does."""
    return profile() in ("box", "laptop8g")


# ------------------------------------------------------------------------------------ mutable state
@dataclass(frozen=True)
class DataPaths:
    data_dir: Path | None            # None: the development folder's own paths
    banks: Path
    sessions: Path
    interview_config: Path
    courses: Path
    avatars: Path                    # avatars built at runtime (the professor's own)
    materials: Path
    tts_cache: Path
    clips: Path


def data_dir() -> Path | None:
    raw = os.environ.get("SF_DATA_DIR", "").strip()
    return Path(raw).expanduser().resolve() if raw else None


def clips_dir(root: Path | None = None) -> Path:
    raw = os.environ.get("SF_CLIPS_DIR", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    data = data_dir()
    return data / "clips" if data is not None else Path(root or ROOT) / "runtime" / "clips"


def paths(root: Path | None = None) -> DataPaths:
    """Every mutable path for the folder at `root` (default: this release). Pure: creates nothing."""
    root = Path(root or ROOT)
    data = data_dir()
    if data is None:
        return DataPaths(None, root / "config" / "question-banks", root / "runtime" / "interview-sessions",
                         root / "runtime" / "interview-config.json", root / "config" / "courses.json",
                         root / "runtime" / "avatars", root / "runtime" / "materials", root / "runtime" / "tts-cache",
                         clips_dir(root))
    return DataPaths(data, data / "banks", data / "sessions", data / "interview-config.json", data / "courses.json",
                     data / "avatars", data / "materials", data / "tts-cache", clips_dir(root))


def seed(root: Path | None = None) -> list[str]:
    """Copy the release's sample banks and courses.json into SF_DATA_DIR, once, never overwriting.

    Returns the names copied (empty when SF_DATA_DIR is unset or the folder was seeded before)."""
    root = Path(root or ROOT)
    data = data_dir()
    if data is None:
        return []
    marker = data / SEED_MARKER
    if marker.exists():
        return []
    found = paths(root)
    found.banks.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    sources = [(path, found.banks / path.name) for path in sorted((root / "config" / "question-banks").glob("*.json"))]
    sources.append((root / "config" / "courses.json", found.courses))
    for source, target in sources:
        if source.is_file() and not target.exists():
            shutil.copyfile(source, target)
            copied.append(target.relative_to(data).as_posix())
    marker.write_text(json.dumps({"seeded": datetime.now(timezone.utc).isoformat(timespec="seconds"), "files": copied},
                                 indent=2), encoding="utf-8")
    return copied


def resolve(root: Path | None = None) -> DataPaths:
    """paths(), after seeding SF_DATA_DIR on its first use in this process."""
    data = data_dir()
    if data is not None and str(data) not in _seeded:
        with _seed_lock:
            if str(data) not in _seeded:
                data.mkdir(parents=True, exist_ok=True)
                seed(root)
                _seeded.add(str(data))
    return paths(root)


# ------------------------------------------------------------------------------------ writing a settings file whole
REPLACE_TRIES = 10             # Windows: how often the swap is tried while a reader holds the old file open
REPLACE_WAIT_S = 0.05
_WINDOWS = os.name == "nt"   # a name of its own, so a test can try both answers on any system


def atomic_write_text(path: Path | str, text: str, encoding: str = "utf-8") -> None:
    """Write text to path so that a crash or a full disk never leaves half a file: the text goes to a temporary
    file in the same folder, is flushed and synced to disk, and then replaces the target in one step
    (os.replace). On any error the temporary file is removed and the old file is untouched.

    Permissions are not changed: an existing file keeps its mode. A new file is private to the account that runs
    the services (the mode tempfile gives it), like the database file. The temporary name starts with a dot and
    ends in .tmp, so no folder listing that looks for *.json ever picks it up.

    Windows only (the laptop copy): the swap is refused while another thread or program holds the old file open,
    which a plain overwrite never was. That moment passes in milliseconds, so the swap is tried again for up to
    about half a second before the error is raised. Linux swaps a file that is open without complaint."""
    path = Path(path)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding=encoding, dir=path.parent, prefix=f".{path.name}.",
                                         suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "posix" and path.exists():
            os.chmod(temporary, stat.S_IMODE(path.stat().st_mode))
        for attempt in range(REPLACE_TRIES):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if not _WINDOWS or attempt == REPLACE_TRIES - 1:
                    raise
                time.sleep(REPLACE_WAIT_S)
    except BaseException:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass
        raise


# ------------------------------------------------------------------------------------ settings files and helpers
def sources_path(root: Path | None = None) -> Path:
    """config/sources.box.json on the box, config/sources.json everywhere else. When the chosen file is
    missing and the other exists (a release exported without the laptop's private sources.json), the
    other is used."""
    folder = Path(root or ROOT) / "config"
    preferred, other = ("sources.box.json", "sources.json") if is_box() else ("sources.json", "sources.box.json")
    if not (folder / preferred).is_file() and (folder / other).is_file():
        return folder / other
    return folder / preferred


def backend_python(root: Path | None = None) -> Path:
    """The backend venv's Python (it has torch for face detection): SF_BACKEND_PYTHON, else upstream/.venv."""
    raw = os.environ.get("SF_BACKEND_PYTHON", "").strip()
    if raw:
        return Path(raw).expanduser()
    venv = Path(root or ROOT) / "upstream" / ".venv"
    return venv / "Scripts" / "python.exe" if sys.platform == "win32" else venv / "bin" / "python"


def governor_path() -> Path | None:
    """Where controller/governor.py writes governor.json (contract 10b). None when nothing names a place."""
    raw = os.environ.get("SF_GOVERNOR_JSON", "").strip()
    if raw:
        return Path(raw).expanduser()
    runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    return Path(runtime) / "sprintforge" / "governor.json" if runtime else None


def internal_secret_path() -> Path | None:
    """Where sfctl writes the box's internal secret (contract section 9): SF_INTERNAL_SECRET_FILE, else
    $XDG_RUNTIME_DIR/sprintforge/internal-secret. None when nothing names a place."""
    raw = os.environ.get("SF_INTERNAL_SECRET_FILE", "").strip()
    if raw:
        return Path(raw).expanduser()
    runtime = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    return Path(runtime) / "sprintforge" / "internal-secret" if runtime else None


def read_internal_secret() -> str | None:
    """The internal secret, or None when the file is missing, unreadable or empty. The value is never logged."""
    path = internal_secret_path()
    if path is None:
        return None
    try:
        value = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return value or None


# ------------------------------------------------------------------------------------ the clip cache (contract section 7)
def normalize_clip_text(text: str) -> str:
    """NFC, whitespace collapsed, stripped."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "")).strip()


def clip_id(text: str, voice: str, engine: str = CLIP_ENGINE, model: str = CLIP_MODEL) -> str:
    """sha256(engine|voice|model|normalized text) as hex, first 20 characters."""
    key = f"{engine}|{voice}|{model}|{normalize_clip_text(text)}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]


def clip_folder(voice: str, clip: str, root: Path | None = None) -> Path | None:
    """$SF_CLIPS_DIR/<voice>/<clip>/ when that clip has a meta.json, else None."""
    if not (VOICE_ID.fullmatch(voice or "") and CLIP_ID.fullmatch(clip or "")):
        return None
    folder = clips_dir(root) / voice / clip
    return folder if (folder / "meta.json").is_file() else None
