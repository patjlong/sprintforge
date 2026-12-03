"""SprintForge catalog: courses and their exams, assessment modes, avatars, and course materials.

Where things live, on purpose:
- config/        shareable prototype data: sample courses, preset avatars (Duke Dog, silhouette).
- runtime/       this laptop only, never packaged, never synced: custom avatars built from a real
                 person's photo and voice, uploaded exam backgrounds, and uploaded course materials. Both are Tier 1 in the team's
                 DATA-HANDLING.md (a professor's likeness and voice, client course content).

Used by: gateway.py (one Catalog, also handed to interview.py and materials_routes.py) and
test_materials_md.py. build_avatar starts the avatar builders as hidden background processes with
upstream/.venv python, by exact path: controller/make_pixel_avatar.py (render "pixel"),
controller/make_sprite_avatar.py ("sprite") and controller/make_idle_avatar.py --detect (lip sync),
each logging to runtime/avatars/<id>/build.log, so those file names must never change.
Writes: config/courses.json, runtime/avatars/<id>/ (avatar.json, the photo and voice files, build.log,
and pixel/ or sprite/ from the builders; make_idle_avatar.py writes upstream/data/avatars/ instead) and
runtime/materials/<course>/<exam>/ (the original file, its Markdown under md/, index.json).
Those are the development folder's paths; with SF_DATA_DIR set (the box) the same files live in the
data folder instead (sf_paths.py, 2026-10-13). On the box profiles, custom lip-sync avatars are
neither listed nor built: Professor Duke is prepared ahead of time, and the box never runs the
lip-sync avatar builder. A preset whose picture is not in place yet shows the silhouette.

Professor Duke (config/avatars.json, render "lipsync" with a backend_avatar_id) is offered only where his
lip-sync avatar can run: on the box profiles, or when upstream/data/avatars/<backend_avatar_id> exists in this
folder. Elsewhere he is not listed, cannot be chosen for an exam, and avatar() does not find him (2026-10-14).
On the box profiles the image route serves only a generated preview or a preset's picture, never the photo a
custom avatar was made from (the student page can ask for any avatar's image).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import shutil
import sqlite3
import stat
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import materials_md  # uploads become Markdown beside the original, for drafting questions
import question_rules  # which bank questions a student can be asked (the count shown beside each exam)
import sf_paths  # where the mutable files live (the dev tree's runtime/ or SF_DATA_DIR)
import store

MODES = [
    {"id": "oral_exam", "label": "Oral exam", "ready": True},
    {"id": "interview", "label": "Interview", "ready": True},
    # 25 face-down cards on a table: the student flips any card, answers it and one follow-up (interview.py)
    {"id": "index_cards", "label": "Index cards", "ready": True},
    {"id": "quiz", "label": "Quiz", "ready": False},
    {"id": "interactive_material", "label": "Interactive material", "ready": False},
    {"id": "user_analysis", "label": "User analysis", "ready": False},
]
MODE_IDS = {mode["id"] for mode in MODES}
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
MATERIAL_TYPES = {".pdf": "PDF", ".ppt": "PowerPoint", ".pptx": "PowerPoint", ".doc": "Word", ".docx": "Word",
                  ".xlsx": "Excel", ".xls": "Excel", ".csv": "CSV", ".md": "Markdown", ".txt": "Text"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".svg": "image/svg+xml"}
# the only files a sprite pack serves, by the name the student view asks for
SPRITE_FILES = {"sheet": ("sheet.png", "image/png"), "json": ("sprite.json", "application/json; charset=utf-8"),
                "preview": ("preview.png", "image/png")}
# the only files a pixel-art avatar serves (sheet, pixel.json with frames and moves, 6x preview)
PIXEL_FILES = {"sheet": ("sheet.png", "image/png"), "json": ("pixel.json", "application/json; charset=utf-8"),
               "preview": ("preview.png", "image/png")}
PIXEL_STYLES = ("gb", "tiny")
PIXEL_HAIR = ("short", "short_curly", "medium", "long", "curly", "buzz", "bun", "bald")
# every other pixel option: name -> allowed values ("auto" or empty always means: follow the photo)
PIXEL_CHOICES = {
    "glasses_shape": ("rect", "round"),
    "facial_hair": ("none", "stubble", "mustache", "beard", "goatee"),
    "brows": ("thin", "medium", "thick"),
    "face": ("oval", "round", "square", "long", "heart"),
    "collar": ("collar", "polo", "vneck", "crew"),
    "jacket": ("on", "off"),
    "tie": ("on", "off"),
    "sleeves": ("short", "long"),
    "pants_type": ("jeans", "khakis", "slacks"),
}
PIXEL_COLORS = ("skin", "hair", "shirt", "eye", "brow", "beard", "frame", "jacket", "tie", "pants", "shoes")
PIXEL_UI_COLORS = ("skin", "hair", "shirt")  # the three the Adjust panel sends; the rest come from feedback
HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
LIPSYNC_OFF = ("Lip-sync avatars are prepared ahead of time on this machine. Use Professor Duke, "
               "or make a pixel or sprite avatar.")
SILHOUETTE = Path("config") / "avatars" / "shadow.svg"   # shown for a preset whose picture is not in place yet


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:48]
    return slug or "item"



def backdrop_key_enabled() -> bool:
    """The station switch for the browser background key (upstream/web/src/sprintforge/backdropKey.js).

    SF_BACKDROP_KEY=0 (or off, false, no) in ~/sprintforge/env turns it off for every student page after a
    restart: the stage shows the examiner in the old soft oval. It rides on the background object the pages
    already get (setup and the background list), so no route is added. A page can still override it with
    ?key=on or ?key=off."""
    return os.environ.get("SF_BACKDROP_KEY", "").strip().lower() not in ("0", "off", "false", "no")

class Catalog:
    def __init__(self, root: Path, log: Callable[[str, dict], None]) -> None:
        self.root = root
        self.log = log
        found = sf_paths.resolve(root)
        self.courses_path = found.courses
        self.presets_path = root / "config" / "avatars.json"
        self.bank_dir = found.banks
        self.custom_dir = found.avatars
        self.materials_dir = found.materials
        self.bg_presets_path = root / "config" / "backgrounds.json"
        self.bg_custom_dir = (found.data_dir if found.data_dir is not None else root / "runtime") / "backgrounds"
        for folder in (self.custom_dir, self.materials_dir, self.bg_custom_dir):
            folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.course_db: Path | None = None
        self.builds: dict[str, subprocess.Popen] = {}
        self.build_started: dict[str, float] = {}
        self.moves_cache: dict[str, tuple[float, dict[str, str]]] = {}
        self.backend_capabilities: Callable[[], dict] | None = None

    # ------------------------------------------------------------------ courses and exams
    def _read_courses(self) -> list[dict[str, Any]]:
        try:
            return json.loads(self.courses_path.read_text(encoding="utf-8")).get("courses", [])
        except (OSError, json.JSONDecodeError):
            return []

    def _write_courses(self, courses: list[dict[str, Any]]) -> None:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.courses_path.parent, delete=False) as fp:
            temporary = Path(fp.name)
            try:
                json.dump({"courses": courses}, fp, indent=2, ensure_ascii=False)
                fp.flush()
                os.fsync(fp.fileno())
            except BaseException:
                fp.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            os.replace(temporary, self.courses_path)
        finally:
            temporary.unlink(missing_ok=True)
        if self.course_db is not None:
            self._sync_course_db(courses)

    def _sync_course_db(self, courses: list[dict[str, Any]]) -> None:
        try:
            store.sync_courses(self.course_db, courses)
        except sqlite3.Error as exc:
            # JSON already holds the saved catalog. The next save or startup replays it.
            self.log("course_database_sync_pending", {"error_type": type(exc).__name__})

    def attach_course_db(self, path: Path) -> None:
        with self.lock:
            self.course_db = path
            store.sync_courses(path, self._read_courses())

    def _bank_counts(self, bank_id: str) -> tuple[int, int]:
        try:
            questions = json.loads((self.bank_dir / f"{bank_id}.json").read_text(encoding="utf-8")).get("questions", [])
        except (OSError, json.JSONDecodeError):
            return 0, 0
        return len(questions), sum(1 for q in questions if question_rules.usable(q))

    def courses(self) -> list[dict[str, Any]]:
        rows = []
        for course in self._read_courses():
            exams = []
            for exam in course.get("exams", []):
                total, visible = self._bank_counts(exam.get("bank_id", ""))
                exams.append({**exam, "questions": total, "visible_questions": visible,
                              "materials": len(self.materials(course["id"], exam["id"]))})
            rows.append({**course, "exams": exams})
        return rows

    def find_exam(self, course_id: str, exam_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        for course in self._read_courses():
            if course["id"] == course_id:
                for exam in course.get("exams", []):
                    if exam["id"] == exam_id:
                        return course, exam
        raise ValueError("That course or exam does not exist.")

    def course(self, course_id: str) -> dict[str, Any] | None:
        """The stored course record (with its "owner", when a professor account made it), or None."""
        return next((c for c in self._read_courses() if c.get("id") == course_id), None)

    def save_course(self, data: dict[str, Any], owner: int | None = None,
                    may_change: Callable[[dict[str, Any]], bool] | None = None) -> dict[str, Any]:
        """owner: the professor account recorded on a NEW course. may_change(existing): whether this caller may
        change a course that exists (ownership.py). Without an explicit id the id comes from the title; when that
        id is another professor's course, the new course gets a free one (cs-101-2, cs-101-3, ...), so a title
        another professor used is neither refused nor revealed. With an explicit id of another professor's course
        the refusal raises ownership.NotYours (404, like a missing course)."""
        with self.lock:
            courses = self._read_courses()
            explicit = bool(data.get("id"))
            course_id = str(data.get("id") or slugify(data.get("title", ""))).lower()
            if not SLUG.fullmatch(course_id):
                raise ValueError("Course id must be lowercase letters, digits and dashes.")
            title = str(data.get("title", "")).strip()[:120] or course_id
            existing = next((c for c in courses if c["id"] == course_id), None)
            if existing and may_change is not None and not may_change(existing):
                if explicit:
                    import ownership
                    raise ownership.NotYours(ownership.NOT_FOUND)
                course_id, existing = self._free_course_id(courses, course_id, may_change)
            if existing:
                existing.update({"title": title, "code": str(data.get("code", existing.get("code", ""))).strip()[:24]})
            else:
                existing = {"id": course_id, "title": title, "code": str(data.get("code", "")).strip()[:24], "sample": False, "exams": [],
                            **({"owner": owner} if owner is not None else {})}
                courses.append(existing)
            self._write_courses(courses)
            return existing

    @staticmethod
    def _free_course_id(courses: list[dict[str, Any]], base: str,
                        may_change: Callable[[dict[str, Any]], bool]) -> tuple[str, dict[str, Any] | None]:
        """(id, existing) for a title whose id is taken by another professor: base-2, base-3, ... within SLUG's 48
        characters. A numbered id this caller already made from the same title is the same course again (an
        update, as Add course with the same title is for one's own course); any other taken id is skipped."""
        by_id = {c["id"]: c for c in courses}
        for n in range(2, 10000):
            suffix = f"-{n}"
            candidate = base[:48 - len(suffix)].rstrip("-") + suffix
            found = by_id.get(candidate)
            if found is None:
                return candidate, None
            if may_change(found) and slugify(found.get("title", "")) == base:
                return candidate, found
        raise ValueError("No free course id is left for that title. Pick a different title.")

    def save_exam(self, course_id: str, data: dict[str, Any], new_bank: Callable[..., None],
                  may_change: Callable[[dict[str, Any]], bool] | None = None) -> dict[str, Any]:
        """A new exam's bank is created with the course's owner (ownership.py). may_change(course): whether this
        caller may add to or change the course; a refusal looks like a missing course."""
        with self.lock:
            courses = self._read_courses()
            course = next((c for c in courses if c["id"] == course_id), None)
            if course is not None and may_change is not None and not may_change(course):
                course = None
            if course is None:
                raise ValueError("That course does not exist.")
            exam_id = str(data.get("id") or slugify(data.get("title", ""))).lower()
            if not SLUG.fullmatch(exam_id):
                raise ValueError("Exam id must be lowercase letters, digits and dashes.")
            mode = data.get("mode") if data.get("mode") in MODE_IDS else "oral_exam"
            title = str(data.get("title", "")).strip()[:120] or exam_id
            exam = next((e for e in course.get("exams", []) if e["id"] == exam_id), None)
            if exam:
                exam.update({"title": title, "mode": mode})
            else:
                bank_id = self._exam_bank_id(courses, f"{course_id}--{exam_id}"[:64], course.get("owner"))
                if course.get("owner") is not None:
                    new_bank(bank_id, title, mode, owner=course["owner"])
                else:
                    new_bank(bank_id, title, mode)
                exam = {"id": exam_id, "title": title, "mode": mode, "bank_id": bank_id}
                course.setdefault("exams", []).append(exam)
            self._write_courses(courses)
            return exam

    def set_exam_open(self, course_id: str, exam_id: str, open_to_students: Any,
                      may_change: Callable[[dict[str, Any]], bool] | None = None) -> dict[str, Any]:
        """The Exams tab's "Open to students" switch (2026-11-11): writes "open_to_students" on one exam in
        courses.json. GET /interview/exams already honors it; an exam without the field stays open. A course of
        another professor answers like a missing one (ownership.NotYours, 404)."""
        if not isinstance(open_to_students, bool):
            raise ValueError("Say whether the exam is open to students (true or false).")
        with self.lock:
            courses = self._read_courses()
            course = next((c for c in courses if c.get("id") == course_id), None)
            if course is None or (may_change is not None and not may_change(course)):
                import ownership
                raise ownership.NotYours(ownership.NOT_FOUND)
            exam = next((e for e in course.get("exams", []) if e.get("id") == exam_id), None)
            if exam is None:
                raise ValueError("That exam does not exist.")
            exam["open_to_students"] = open_to_students
            self._write_courses(courses)
            self.log("exam_open_changed", {"course": course_id, "exam": exam_id, "open": open_to_students})
            return exam

    def _exam_bank_id(self, courses: list[dict[str, Any]], base: str, owner: Any) -> str:
        """The bank id for a NEW exam. base is course--exam cut to 64 characters, which two different exams can
        spell (course a--b with exam c and course a with exam b--c; long ids cut at 64). base is used when no exam
        has it and its bank file is absent or is a left-over bank of this course's owner. Otherwise the exam gets
        base-2, base-3, ...: the first id no exam has and no file uses, so it never takes over another bank."""
        used = {exam.get("bank_id") for course in courses for exam in course.get("exams", [])}
        if base not in used:
            try:
                kept = json.loads((self.bank_dir / f"{base}.json").read_text(encoding="utf-8")).get("owner")
            except FileNotFoundError:
                return base
            except (OSError, ValueError, AttributeError):
                kept = object()                                      # unreadable: nobody's to reuse
            if kept == owner:
                return base
        for n in range(2, 10000):
            suffix = f"-{n}"
            candidate = base[:64 - len(suffix)].rstrip("-") + suffix
            if candidate not in used and not (self.bank_dir / f"{candidate}.json").exists():
                return candidate
        raise ValueError("No free question bank id is left for that exam. Pick a different exam id.")

    # ------------------------------------------------------------------ avatars
    def _all_presets(self) -> list[dict[str, Any]]:
        try:
            return json.loads(self.presets_path.read_text(encoding="utf-8")).get("avatars", [])
        except (OSError, json.JSONDecodeError):
            return []

    def preset_offered(self, preset: dict[str, Any]) -> bool:
        """A lip-sync preset (Professor Duke) needs his avatar folder in the backend: always on the box profiles,
        elsewhere only when upstream/data/avatars/<backend_avatar_id> is here. Every other preset is always offered."""
        backend_id = str(preset.get("backend_avatar_id") or "")
        if sf_paths.box_like() and preset.get("render") == "lipsync" and self.backend_capabilities is not None:
            caps = self.backend_capabilities()
            return bool(caps.get("ready")) and backend_id in caps.get("loadable_avatars", [])
        if preset.get("render") != "lipsync" or not backend_id or sf_paths.box_like():
            return True
        return bool(sf_paths.VOICE_ID.fullmatch(backend_id)) and (self.root / "upstream" / "data" / "avatars" / backend_id).is_dir()

    def _read_presets(self) -> list[dict[str, Any]]:
        """The presets this machine offers (see preset_offered)."""
        return [preset for preset in self._all_presets() if self.preset_offered(preset)]

    def _custom(self) -> list[dict[str, Any]]:
        rows = []
        for path in sorted(self.custom_dir.glob("*/avatar.json")):
            try:
                avatar = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if sf_paths.box_like() and avatar.get("render", "lipsync") == "lipsync":
                continue  # the box never builds lip-sync avatars, so it never lists one
            rows.append(avatar)
        return rows

    def avatars(self) -> list[dict[str, Any]]:
        rows = []
        for avatar in self._read_presets() + self._custom():
            build = self.builds.get(avatar["id"])
            if build is not None and build.poll() is not None:
                self._finish_build(avatar["id"], build.returncode)
                avatar = self.avatar(avatar["id"])
            public = {key: value for key, value in avatar.items() if key not in ("consent_text", "sprite_build", "pixel_build")}
            public["image_url"] = f"/gw/catalog/avatar/image?id={avatar['id']}"
            public["cutout"] = self.has_cutout(avatar)
            if avatar.get("render") == "sprite":
                spec = self._sprite_path(avatar, "json")
                version = int(spec.stat().st_mtime) if spec and spec.exists() else 0
                public["image_url"] += f"&v={version}"
                public["sprite_url"] = f"/gw/catalog/avatar/sprite?id={avatar['id']}&file=json&v={version}"
                public["sprite_version"] = version
            elif avatar.get("render") == "pixel":
                spec = self._pixel_path(avatar, "json")
                version = int(spec.stat().st_mtime) if spec and spec.exists() else 0
                public["image_url"] += f"&v={version}"
                public["pixel_url"] = f"/gw/catalog/avatar/pixel?id={avatar['id']}&file=json&v={version}"
                public["pixel_version"] = version
                public["pixel"] = self._pixel_summary(spec)
            rows.append(public)
        return rows

    def has_cutout(self, avatar: dict[str, Any]) -> bool:
        """True when the avatar draws on a transparent background, so an exam background shows around it.

        Pixel and sprite avatars are drawn on transparent sheets. A puppet rig has a cut-out set when its
        puppet.json lists files_cutout (controller/make_puppet_cutout.py). A preset still marked
        "cutout": true in config/avatars.json is drawn see-through (the Guest examiner silhouette, 2026-11-11:
        its own purple box was cut into an oval over the room). Uploaded photos and lip-sync video keep their
        own background; the student view blends their edges (and keys a flat studio wall out of the video).
        """
        render = avatar.get("render")
        if render in ("pixel", "sprite"):
            return True
        if render == "static":
            return avatar.get("kind") == "preset" and avatar.get("cutout") is True
        if render == "puppet":
            rig = self.root / "upstream" / "web" / "public" / "avatars" / f"{avatar['id']}-puppet" / "puppet.json"
            try:
                return bool(json.loads(rig.read_text(encoding="utf-8")).get("files_cutout"))
            except (OSError, json.JSONDecodeError):
                return False
        return False

    # ------------------------------------------------------------------ exam backgrounds
    # The picture behind the examiner in the student view, like a Zoom or Teams background. Same shape as
    # avatars: presets in config/backgrounds.json, uploads in runtime/backgrounds/<id>/background.json + .jpg.
    def _read_background_presets(self) -> list[dict[str, Any]]:
        try:
            return json.loads(self.bg_presets_path.read_text(encoding="utf-8")).get("backgrounds", [])
        except (OSError, json.JSONDecodeError):
            return []

    def _custom_backgrounds(self) -> list[dict[str, Any]]:
        rows = []
        for path in sorted(self.bg_custom_dir.glob("*/background.json")):
            try:
                rows.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        return rows

    def _background_path(self, background: dict[str, Any]) -> Path:
        if background.get("kind") == "preset":
            return self.root / background["image"]
        return self.bg_custom_dir / background["id"] / background.get("file", "background.jpg")

    def _background_row(self, background: dict[str, Any]) -> dict[str, Any]:
        path = self._background_path(background)
        version = int(path.stat().st_mtime) if path.exists() else 0
        return {**background, "image_url": f"/gw/catalog/background/image?id={background['id']}&v={version}",
                "key": backdrop_key_enabled()}

    def backgrounds(self) -> list[dict[str, Any]]:
        return [self._background_row(b) for b in self._read_background_presets() + self._custom_backgrounds()]

    def background(self, background_id: str) -> dict[str, Any]:
        for background in self._read_background_presets():
            if background["id"] == background_id:
                return background
        path = self.bg_custom_dir / str(background_id) / "background.json"
        if SLUG.fullmatch(background_id or "") and path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        raise ValueError("That background does not exist.")

    def background_public(self, background_id: str | None) -> dict[str, Any] | None:
        """The background for the student view: id, name, image URL and "key" (whether the browser may key a flat
        studio wall out of the examiner, see backdrop_key_enabled), or None for the plain stage."""
        if background_id in (None, "", "none"):
            return None
        try:
            row = self._background_row(self.background(str(background_id)))
        except ValueError:
            return None  # a deleted upload falls back to the plain stage instead of breaking the exam
        return {"id": row["id"], "name": row["name"], "image_url": row["image_url"], "key": row["key"]}

    def background_image(self, background_id: str) -> tuple[bytes, str]:
        path = self._background_path(self.background(background_id))
        return path.read_bytes(), IMAGE_TYPES.get(path.suffix.lower(), "application/octet-stream")

    def create_background(self, name: str, data: bytes) -> dict[str, Any]:
        """Save an uploaded picture as a background. Any phone format becomes an upright JPEG, at most 2560 px."""
        if not data:
            raise ValueError("Choose an image to upload.")
        if len(data) > 20_000_000:
            raise ValueError("That image is too large (20 MB limit).")
        image = normalize_photo(data, longest=2560)
        name = str(name or "").strip()[:60] or "My background"
        with self.lock:
            base = slugify(name) or "background"
            background_id, n = base, 2
            while (self.bg_custom_dir / background_id).exists() or any(p["id"] == background_id for p in self._read_background_presets()):
                background_id, n = f"{base}-{n}", n + 1
            folder = self.bg_custom_dir / background_id
            folder.mkdir(parents=True)
            (folder / "background.jpg").write_bytes(image)
            background = {"id": background_id, "name": name, "kind": "custom", "file": "background.jpg", "created": now()}
            sf_paths.atomic_write_text(folder / "background.json", json.dumps(background, indent=2))
        self.log("background_created", {"background": background_id})
        return self._background_row(background)

    def delete_background(self, background_id: str) -> dict[str, Any]:
        with self.lock:
            if any(b["id"] == background_id for b in self._read_background_presets()):
                raise ValueError("Premade backgrounds cannot be deleted.")
            if not SLUG.fullmatch(background_id or ""):
                raise ValueError("Invalid background ID.")
            folder = (self.bg_custom_dir / background_id).resolve()
            if folder.parent != self.bg_custom_dir.resolve() or not (folder / "background.json").exists():
                raise ValueError("That background does not exist.")
            self._remove_avatar_folder(folder)
        self.log("background_deleted", {"background": background_id})
        return {"deleted": background_id}

    # ------------------------------------------------------------------ pixel-art avatars
    def _pixel_dir(self, avatar: dict[str, Any]) -> Path:
        if avatar.get("kind") == "preset":
            folder = (self.root / avatar.get("pixel_dir", "")).resolve()
            allowed = (self.root / "config").resolve()
        else:
            folder = (self.custom_dir / avatar["id"] / "pixel").resolve()
            allowed = (self.custom_dir / avatar["id"]).resolve()
        if avatar.get("render") != "pixel" or folder == allowed or not folder.is_relative_to(allowed):
            raise ValueError("That avatar has no pixel art.")
        return folder

    def _pixel_path(self, avatar: dict[str, Any], file: str) -> Path | None:
        try:
            return self._pixel_dir(avatar) / PIXEL_FILES[file][0]
        except ValueError:
            return None

    def pixel_file(self, avatar_id: str, file: str) -> tuple[bytes, str]:
        """One file of a pixel avatar. Only sheet, json and preview, only from that avatar's own pixel folder."""
        if file not in PIXEL_FILES:
            raise ValueError("Unknown pixel file.")
        folder = self._pixel_dir(self.avatar(avatar_id))
        path = (folder / PIXEL_FILES[file][0]).resolve()
        if path.parent != folder or not path.is_file():
            raise FileNotFoundError(file)
        return path.read_bytes(), PIXEL_FILES[file][1]

    def pixel_moves(self, avatar_id: str) -> dict[str, str]:
        """The avatar's move library as {name: plain-English description}, for the move router."""
        path = self._pixel_path(self.avatar(avatar_id), "json")
        if path is None or not path.is_file():
            return {}
        mtime = path.stat().st_mtime
        cached = self.moves_cache.get(str(path))
        if cached and cached[0] == mtime:
            return cached[1]
        spec = json.loads(path.read_text(encoding="utf-8"))
        moves = {name: str(move.get("description", name)) for name, move in (spec.get("moves") or {}).items()}
        self.moves_cache[str(path)] = (mtime, moves)
        return moves

    @staticmethod
    def _pixel_summary(spec_path: Path | None) -> dict[str, Any] | None:
        """What the professor's rebuild controls show: style, hair, glasses and the colors in use."""
        try:
            spec = json.loads(spec_path.read_text(encoding="utf-8")) if spec_path else None
        except (OSError, json.JSONDecodeError):
            spec = None
        if not spec:
            return None
        likeness = spec.get("likeness") or {}
        colors = {**(likeness.get("measured") or {}), **((likeness.get("overrides") or {}).get("colors") or {})}
        return {"style": spec.get("style"), "template": spec.get("template"), "hair_style": likeness.get("hair_style"),
                "hair_guess": likeness.get("hair_guess"), "glasses": bool(likeness.get("glasses")), "colors": colors,
                "palette_size": spec.get("palette_size"), "look": likeness.get("look") or {},
                "glasses_detected": likeness.get("glasses_detected")}

    @staticmethod
    def _pixel_options(data: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
        """Validated rebuild overrides. Empty values mean: go back to what the photo suggests."""
        options = dict(current or {})
        if "style" in data:
            if data["style"] not in PIXEL_STYLES:
                raise ValueError("Style must be gb or tiny.")
            options["style"] = data["style"]
        if "hair" in data:
            if data["hair"] in (None, "", "auto"):
                options.pop("hair", None)
            elif data["hair"] in PIXEL_HAIR:
                options["hair"] = data["hair"]
            else:
                raise ValueError("Unknown hair style.")
        if "glasses" in data:
            if data["glasses"] in (None, "", "auto"):
                options.pop("glasses", None)
            elif data["glasses"] in ("on", "off", True, False):
                options["glasses"] = "on" if data["glasses"] in ("on", True) else "off"
            else:
                raise ValueError("Glasses must be on or off.")
        for key, allowed in PIXEL_CHOICES.items():
            if key not in data:
                continue
            value = data[key]
            if value in (None, "", "auto"):
                options.pop(key, None)
            elif value in allowed:
                options[key] = value
            else:
                raise ValueError(f"{key.replace('_', ' ').capitalize()} must be one of: {', '.join(allowed)} (or auto).")
        if "colors" in data:
            # the Adjust panel only knows skin, hair and shirt; colors set from feedback (eyes, pants, frames...)
            # survive a panel rebuild unless the new data names them
            colors = {k: v for k, v in (options.get("colors") or {}).items() if k not in PIXEL_UI_COLORS and k in PIXEL_COLORS}
            for key, value in (data.get("colors") or {}).items():
                if key not in PIXEL_COLORS:
                    raise ValueError("Colors can be " + ", ".join(PIXEL_COLORS) + ".")
                if value in (None, ""):
                    colors.pop(key, None)
                    continue
                if not HEX_COLOR.fullmatch(str(value)):
                    raise ValueError("Colors must look like #aabbcc.")
                colors[key] = str(value).lower()
            options["colors"] = colors
        return options

    def _sprite_dir(self, avatar: dict[str, Any]) -> Path:
        if avatar.get("kind") == "preset":
            folder = (self.root / avatar.get("sprite_dir", "")).resolve()
            allowed = (self.root / "config").resolve()
        else:
            folder = (self.custom_dir / avatar["id"] / "sprite").resolve()
            allowed = (self.custom_dir / avatar["id"]).resolve()
        if not avatar.get("render") == "sprite" or folder == allowed or not folder.is_relative_to(allowed):
            raise ValueError("That avatar has no sprite.")
        return folder

    def _sprite_path(self, avatar: dict[str, Any], file: str) -> Path | None:
        try:
            folder = self._sprite_dir(avatar)
        except ValueError:
            return None
        return folder / SPRITE_FILES[file][0]

    def sprite_file(self, avatar_id: str, file: str) -> tuple[bytes, str]:
        """One file of a sprite pack. Only the fixed names above, only from that avatar's own sprite folder."""
        if file not in SPRITE_FILES:
            raise ValueError("Unknown sprite file.")
        avatar = self.avatar(avatar_id)
        folder = self._sprite_dir(avatar)
        path = (folder / SPRITE_FILES[file][0]).resolve()
        if path.parent != folder or not path.is_file():
            raise FileNotFoundError(file)
        return path.read_bytes(), SPRITE_FILES[file][1]

    def avatar(self, avatar_id: str) -> dict[str, Any]:
        for avatar in self._read_presets():
            if avatar["id"] == avatar_id:
                return avatar
        path = self.custom_dir / avatar_id / "avatar.json"
        if SLUG.fullmatch(avatar_id or "") and path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        raise ValueError("That avatar does not exist.")

    def avatar_image(self, avatar_id: str) -> tuple[bytes, str]:
        avatar = self.avatar(avatar_id)
        preview = (self._sprite_path(avatar, "preview") if avatar.get("render") == "sprite"
                   else self._pixel_path(avatar, "preview") if avatar.get("render") == "pixel" else None)
        if preview is not None and preview.is_file():
            path = preview  # sprite and pixel avatars show their drawn preview, not the source photo
        elif avatar.get("kind") == "preset":
            path = self.root / avatar["image"]
            if not path.is_file() and (self.root / SILHOUETTE).is_file():
                path = self.root / SILHOUETTE  # a persona whose picture has not been chosen yet
        elif sf_paths.box_like():
            # the box shares one student-facing route: a custom avatar's uploaded photo (a real person's likeness)
            # is never served there, only the preview the builder drew
            raise FileNotFoundError(avatar_id)
        else:
            path = self.custom_dir / avatar_id / avatar.get("files", {}).get("photo", "photo.jpg")
        return path.read_bytes(), IMAGE_TYPES.get(path.suffix.lower(), "application/octet-stream")

    def create_avatar(self, data: dict[str, Any]) -> dict[str, Any]:
        if not data.get("consent"):
            raise ValueError("The person in the avatar has to consent before it is created.")
        name = str(data.get("name", "")).strip()[:60]
        if not name:
            raise ValueError("Give the avatar a name.")
        if sf_paths.box_like() and data.get("kind") not in ("sprite", "pixel"):
            raise ValueError(LIPSYNC_OFF)
        with self.lock:
            base = slugify(name)
            avatar_id, n = base, 2
            while (self.custom_dir / avatar_id).exists() or any(p["id"] == avatar_id for p in self._all_presets()):  # a hidden preset's id is taken too
                avatar_id, n = f"{base}-{n}", n + 1
            folder = self.custom_dir / avatar_id
            folder.mkdir(parents=True)
            sprite = data.get("kind") == "sprite"  # a 2D drawn sprite made from the photo instead of a lip-sync video avatar
            pixel = data.get("kind") == "pixel"    # a retro pixel-art game character, drawn from templates
            render = "pixel" if pixel else "sprite" if sprite else "lipsync"
            avatar = {"id": avatar_id, "name": name, "kind": "custom", "render": render,
                      "backend_avatar_id": None if (sprite or pixel) else f"custom-{avatar_id}",
                      "voice": str(data.get("voice") or "am_michael"), "speed": 1.0, "pitch": 1.0,
                      "voice_clone": "placeholder: the voice sample is saved; until cloning is built the avatar uses the stand-in voice",
                      "status": "draft", "created": now(), "files": {},
                      "consent": {"likeness_and_voice": True, "at": now(), "note": "Placeholder wording until the team's instructor consent form (Form A) is approved."}}
            if pixel:
                avatar["pixel_options"] = self._pixel_options({"style": data.get("style") or "gb"}, {})
            sf_paths.atomic_write_text(folder / "avatar.json", json.dumps(avatar, indent=2))
        self.log("avatar_created", {"avatar": avatar_id})
        return avatar

    def delete_avatar(self, avatar_id: str) -> dict[str, Any]:
        with self.lock:
            if any(a['id'] == avatar_id for a in self._read_presets()):
                raise ValueError('Premade avatars cannot be deleted.')
            if not SLUG.fullmatch(avatar_id or ''):
                raise ValueError('Invalid avatar ID.')
            metadata = self.custom_dir / avatar_id / 'avatar.json'
            avatar = self.avatar(avatar_id) if metadata.exists() else {'kind': 'custom'}
            if avatar.get('kind') != 'custom':
                raise ValueError('Only created avatars can be deleted.')
            process = self.builds.get(avatar_id)
            if process is not None:
                if process.poll() is None:
                    raise ValueError('Wait for the avatar build to finish before deleting it.')
                self._finish_build(avatar_id, process.returncode)
            folder = (self.custom_dir / avatar_id).resolve()
            if folder.parent != self.custom_dir.resolve():
                raise ValueError('Invalid avatar folder.')
            backend_root = (self.root / 'upstream' / 'data' / 'avatars').resolve()
            backend = backend_root / ('custom-' + avatar_id)
            if backend.resolve().parent != backend_root:
                raise ValueError('Invalid generated avatar folder.')
            if backend.exists():
                self._remove_avatar_folder(backend)
            if folder.exists():
                self._remove_avatar_folder(folder)
            self.moves_cache.pop(avatar_id, None)
            self.build_started.pop(avatar_id, None)
        self.log('avatar_deleted', {'avatar': avatar_id})
        return {'deleted': avatar_id}

    @staticmethod
    def _remove_avatar_folder(folder: Path) -> None:
        def retry_readonly(function, path, exc):
            if not isinstance(exc, PermissionError):
                raise exc
                # Windows or a sync client may mark asset files or directories read-only.
            target = Path(path)
            target.chmod(target.stat().st_mode | stat.S_IWRITE | stat.S_IREAD | (stat.S_IXUSR if target.is_dir() else 0))
            function(path)
        try:
            shutil.rmtree(folder, onerror=lambda function, path, info: retry_readonly(function, path, info[1]))
        except PermissionError as exc:
            raise ValueError('The system is blocking avatar deletion. Close programs using this avatar and retry. If it continues, check the folder permissions or your sync app.') from exc

    def _save_avatar(self, avatar: dict[str, Any]) -> None:
        sf_paths.atomic_write_text(self.custom_dir / avatar["id"] / "avatar.json", json.dumps(avatar, indent=2))

    def store_avatar_file(self, avatar_id: str, part: str, data: bytes, content_type: str) -> dict[str, Any]:
        avatar = self.avatar(avatar_id)
        if avatar.get("kind") != "custom":
            raise ValueError("Preset avatars cannot be changed.")
        if part == "photo":
            if len(data) > 15_000_000:
                raise ValueError("That photo is too large (15 MB limit).")
            data = normalize_photo(data)  # any phone format (HEIC, PNG, WebP, rotated JPEG) becomes an upright JPEG
            suffix = ".jpg"
        elif part == "voice":
            if len(data) > 25_000_000:
                raise ValueError("That recording is too large (25 MB limit).")
            suffix = ".ogg" if "ogg" in content_type else ".webm"
        else:
            raise ValueError("Unknown upload.")
        name = f"{part}{suffix}"
        (self.custom_dir / avatar_id / name).write_bytes(data)
        avatar.setdefault("files", {})[part] = name
        self._save_avatar(avatar)
        return avatar

    def build_avatar(self, avatar_id: str, python: Path, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
        """Turn the professor's photo into an avatar in the background (face found automatically).

        Pixel avatars take `overrides` on a rebuild: style, hair, glasses, the PIXEL_CHOICES options (facial hair,
        brows, face, collar, jacket, tie, sleeves, pants type, glasses shape) and the PIXEL_COLORS colors.
        """
        avatar = self.avatar(avatar_id)
        if avatar.get("kind") != "custom":
            raise ValueError("Preset avatars cannot be rebuilt here.")
        if sf_paths.box_like() and avatar.get("render", "lipsync") not in ("sprite", "pixel"):
            raise ValueError(LIPSYNC_OFF)
        photo = avatar.get("files", {}).get("photo")
        if not photo:
            raise ValueError("Add a photo first.")
        with self.lock:
            if avatar_id in self.builds and self.builds[avatar_id].poll() is None:
                return avatar
            if avatar.get("render") == "pixel":
                avatar["pixel_options"] = self._pixel_options(overrides or {}, avatar.get("pixel_options") or {})
            log = open(self.custom_dir / avatar_id / "build.log", "w", encoding="utf-8")
            if avatar.get("render") == "pixel":
                options = avatar["pixel_options"]
                command = [str(python), str(self.root / "controller" / "make_pixel_avatar.py"), "--image", str(self.custom_dir / avatar_id / photo),
                           "--avatar-id", avatar_id, "--out", str(self.custom_dir / avatar_id / "pixel"), "--style", options.get("style", "gb")]
                if options.get("hair"):
                    command += ["--hair", options["hair"]]
                if options.get("glasses"):
                    command += ["--glasses", options["glasses"]]
                for key in PIXEL_CHOICES:
                    if options.get(key):
                        command += ["--" + key.replace("_", "-"), options[key]]
                if options.get("colors"):
                    command += ["--colors", ",".join(f"{key}={value}" for key, value in sorted(options["colors"].items()))]
            elif avatar.get("render") == "sprite":
                command = [str(python), str(self.root / "controller" / "make_sprite_avatar.py"), "--image", str(self.custom_dir / avatar_id / photo),
                           "--avatar-id", avatar_id, "--out", str(self.custom_dir / avatar_id / "sprite")]
            else:
                command = [str(python), str(self.root / "controller" / "make_idle_avatar.py"), "--image", str(self.custom_dir / avatar_id / photo),
                           "--detect", "--avatar-id", avatar["backend_avatar_id"]]
            process = subprocess.Popen(command, cwd=str(self.root), stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            log.close()  # the child keeps its own handle
            self.builds[avatar_id] = process
            self.build_started[avatar_id] = time.time()
            avatar["status"] = "building"
            self._save_avatar(avatar)
        self.log("avatar_build_started", {"avatar": avatar_id})
        return avatar

    def _finish_build(self, avatar_id: str, returncode: int) -> None:
        with self.lock:
            self.builds.pop(avatar_id, None)
            avatar = self.avatar(avatar_id)
            log = (self.custom_dir / avatar_id / "build.log").read_text(encoding="utf-8", errors="ignore")
            spec = self._sprite_path(avatar, "json") if avatar.get("render") == "sprite" else None
            if returncode == 0 and spec is not None and not (spec.is_file() and spec.with_name("sheet.png").is_file()):
                returncode = -1  # the builder said it worked but left no sprite pack: that is a failure
                log += "\nThe sprite builder finished without writing sheet.png and sprite.json."
            if returncode == 0 and avatar.get("render") == "pixel" and not self._pixel_pack_ok(avatar, self.build_started.get(avatar_id, 0.0)):
                returncode = -1  # exit code 0 is not enough: the three files must exist, be fresh and parse
                log += "\nThe pixel builder finished without writing a fresh sheet.png, pixel.json and preview.png."
            self.build_started.pop(avatar_id, None)
            if returncode == 0:
                avatar["status"] = "ready"
                avatar.pop("error", None)
            else:
                avatar["status"] = "failed"
                lines = [line for line in log.strip().splitlines() if line.strip()]
                avatar["error"] = (lines[-1] if lines else "The build failed.")[:240]
            self._save_avatar(avatar)
        self.log("avatar_build_finished", {"avatar": avatar_id, "ok": returncode == 0})

    def _pixel_pack_ok(self, avatar: dict[str, Any], started: float) -> bool:
        paths = [self._pixel_path(avatar, file) for file in PIXEL_FILES]
        if any(path is None or not path.is_file() for path in paths):
            return False
        if started and any(path.stat().st_mtime < started - 1 for path in paths):
            return False  # left over from an earlier build
        try:
            spec = json.loads(paths[1].read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        return bool(spec.get("frames")) and bool(spec.get("moves")) and paths[0].stat().st_size > 0

    # ------------------------------------------------------------------ course materials
    def _material_folder(self, course_id: str, exam_id: str) -> Path:
        if not (SLUG.fullmatch(course_id or "") and SLUG.fullmatch(exam_id or "")):
            raise ValueError("bad course or exam id")
        return self.materials_dir / course_id / exam_id

    def materials(self, course_id: str, exam_id: str) -> list[dict[str, Any]]:
        try:
            folder = self._material_folder(course_id, exam_id)
        except ValueError:
            return []
        index = folder / "index.json"
        try:
            rows = json.loads(index.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        # files stored before the converter existed (or whose .md went missing) convert on first listing
        return materials_md.ensure_index(folder, rows, self.lock)

    def store_material(self, course_id: str, exam_id: str, filename: str, data: bytes) -> dict[str, Any]:
        self.find_exam(course_id, exam_id)
        suffix = Path(filename).suffix.lower()
        if suffix not in MATERIAL_TYPES:
            raise ValueError("Upload a Word, PowerPoint, Excel, PDF, CSV, Markdown or text file.")
        if len(data) > 60_000_000:
            raise ValueError("That file is too large (60 MB limit).")
        folder = self._material_folder(course_id, exam_id)
        folder.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(filename).name)[:120]
        (folder / safe).write_bytes(data)
        markdown = materials_md.convert_and_save(folder, safe, data)  # md/<name>.md beside the original, outside the lock
        with self.lock:
            rows = [row for row in self.materials(course_id, exam_id) if row["name"] != safe]
            row = {"name": safe, "kind": MATERIAL_TYPES[suffix], "bytes": len(data), "uploaded": now(),
                   "status": markdown["label"], "markdown": markdown}
            rows.append(row)
            sf_paths.atomic_write_text(folder / "index.json", json.dumps(rows, indent=2))
        self.log("material_stored", {"course": course_id, "exam": exam_id, "kind": row["kind"], "bytes": len(data)})
        return row


def normalize_photo(data: bytes, longest: int = 2048) -> bytes:
    """Decode an uploaded photo in any common format and return an upright JPEG.

    iPhones upload HEIC and store the rotation as an EXIF tag. OpenCV reads neither, which broke
    every avatar build from a phone photo (2026-09-29). Pillow plus pillow-heif decodes HEIC, and
    exif_transpose applies the rotation. Large photos are scaled down; builders never need more.
    """
    import io
    from PIL import Image, ImageOps
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
    except ImportError:
        pass
    try:
        image = Image.open(io.BytesIO(data))
        image = ImageOps.exif_transpose(image)
    except Exception as exc:
        raise ValueError("That photo could not be opened. Use a JPEG, PNG or iPhone (HEIC) photo.") from exc
    image = image.convert("RGB")
    if max(image.size) > longest:
        image.thumbnail((longest, longest))
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=92)
    return out.getvalue()
