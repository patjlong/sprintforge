"""Build demo JSON from published samples; reuse only matching synthetic speech.

The caller verifies the complete baseline archive before invoking this module.
Baseline courses, materials, drafts and session records are never copied.
"""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import shutil

BANKS = ("sample-oral-exam", "sample-interview")
AVATARS = ("duke-dog-pixel", "duke-dog", "shadow", "prof_duke")


def sample_data(root):
    banks = {}
    for name in BANKS:
        bank = json.loads((root / "config/question-banks" / (name + ".json")).read_text(encoding="utf-8"))
        if bank.get("id") != name or bank.get("sample") is not True:
            raise ValueError("published sample bank identity or sample flag changed: " + name)
        banks[name] = bank
    courses = json.loads((root / "config/courses.json").read_text(encoding="utf-8"))
    kept = []
    for course in courses.get("courses", []):
        if course.get("sample") is not True:
            continue
        exams = [dict(e) for e in course.get("exams", []) if e.get("bank_id") in banks]
        if exams:
            kept.append({k: course[k] for k in ("id", "title", "code", "sample") if k in course} | {"exams": exams})
    if not kept:
        raise ValueError("no approved sample course")
    return banks, {"courses": kept}


def build(root: Path, baseline: Path, target: Path, builder_module, strip_banned):
    banks, courses = sample_data(root)
    old = json.loads((baseline / "manifest.json").read_text(encoding="utf-8"))
    target.mkdir(parents=True)
    builder_module.configure(root, target, 38190)
    builder = builder_module.Builder(target, list(AVATARS), False, 0)
    builder.banks, builder.session_details, builder.avatar_files = banks, [], {}
    builder.fixtures = {name: {} for name in (
        "bank", "materials", "markdown", "draft_settings", "drafts", "session", "export", "demo_drafts")}

    def copy_file(source, rel):
        # No copied subtree, links, or arbitrary metadata-selected paths.
        for part in [source, *source.parents]:
            if part.is_symlink() or getattr(part.lstat(), "st_file_attributes", 0) & 0x400:
                raise ValueError("linked synthetic asset refused")
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        return "/demo/" + rel

    def baseline_audio(url, voice_key, filename):
        if not isinstance(url, str) or not url.startswith("/demo/"):
            raise ValueError("invalid baseline audio URL")
        rel = url[len("/demo/"):]
        path = PurePosixPath(rel)
        if path.parent.as_posix() != "audio/" + voice_key or path.stem != filename or path.suffix not in (".wav", ".ogg"):
            raise ValueError("unexpected baseline audio path")
        return copy_file(baseline / rel, rel)

    presets = json.loads((root / "config/avatars.json").read_text(encoding="utf-8"))
    avatars = []
    for avatar_id in AVATARS:
        original = next((a for a in presets["avatars"] if a["id"] == avatar_id), None)
        if not original:
            continue
        avatar = {k: original[k] for k in (
            "id", "name", "kind", "render", "voice", "voice_kokoro", "speed", "pitch",
            "backend_avatar_id", "status", "disclosure", "synthetic") if k in original}
        avatar["description"] = strip_banned(original.get("description", ""))
        # These paths are fixed by the reviewed source contract, not baseline metadata.
        image_paths = {"duke-dog": "duke-dog.jpg", "shadow": "shadow.svg",
                       "duke-dog-pixel": "duke-dog-pixel/preview.png", "prof_duke": "prof_duke.jpg"}
        source = root / "config/avatars" / image_paths[avatar_id]
        if not source.is_file():
            continue
        image = copy_file(source, "avatars/" + avatar_id + "/image" + source.suffix)
        entry = {"kind": avatar.get("kind", "preset"), "render": avatar.get("render", "static"), "image": image}
        avatar["image_url"] = image
        if avatar_id == "duke-dog-pixel":
            entry["pixel"] = {}
            for key, name in (("json", "pixel.json"), ("sheet", "sheet.png"), ("preview", "preview.png")):
                entry["pixel"][key] = copy_file(root / "config/avatars/duke-dog-pixel" / name,
                                               "avatars/duke-dog-pixel/pixel/" + name)
            avatar["pixel_url"] = entry["pixel"]["json"]
        if avatar_id == "duke-dog":
            entry["puppet_rig"] = "/avatars/duke-dog-puppet/"
            avatar["puppet_url"] = entry["puppet_rig"]
        avatars.append(avatar)
        builder.avatar_files[avatar_id] = entry
    if not avatars:
        raise ValueError("no reviewed synthetic avatar source assets")
    course = courses["courses"][0]
    exam = course["exams"][0]
    bank = banks[exam["bank_id"]]
    mode = {"id": exam.get("mode", "oral_exam"), "label": "Practice oral exam", "ready": True}
    setup = {"course": {k: course[k] for k in ("id", "title", "code") if k in course},
             "exam": {k: exam[k] for k in ("id", "title", "bank_id")},
             "mode": mode, "questions": min(3, len(bank["questions"])), "sample": True,
             "question_order": "bank", "time_limit_seconds": None, "avatar": avatars[0]}
    config = {"course_id": course["id"], "exam_id": exam["id"], "avatar_id": avatars[0]["id"],
              "question_order": "bank", "questions": setup["questions"], "max_follow_ups": None}
    builder.top = {"setup": setup, "config": config, "avatars": {"avatars": avatars}}
    script = builder.build_script()
    script["notes"] = ["Generated from the published invented sample banks and current interview templates. No session text is reused."]
    for name, bank_data in banks.items():
        builder.fixtures["bank"][name] = builder.write_json("fixtures/bank/" + name + ".json", bank_data)
    tops = {"courses": courses, "avatars": builder.top["avatars"], "setup": setup, "config": config,
            "sessions": {"sessions": []}, "modes": {"modes": [
                {"id": "oral_exam", "label": "Oral exam", "ready": True},
                {"id": "interview", "label": "Interview", "ready": True}]},
            "banks": {"banks": [{"id": k, "title": b["title"], "sample": True,
                                  "questions": len(b["questions"]), "mode": b["mode"]} for k, b in banks.items()]}}
    for name, data in tops.items():
        builder.fixtures[name] = builder.write_json("fixtures/" + name + ".json", data)
    builder.fixtures["demo_script"] = builder.write_json("fixtures/demo-script.json", script)

    # Compare every retained clip to fresh source text. Nothing trusts a broad
    # "no sessions" note as authority to publish all baseline demo files.
    old_script_path = baseline / "fixtures/demo-script.json"
    old_lines = json.loads(old_script_path.read_text(encoding="utf-8")).get("lines", {}) if old_script_path.is_file() else {}
    voices, avatar_voice = builder.voice_table()
    audio, previews, previews_by_avatar = {}, {}, {}
    for voice_key, voice in voices.items():
        audio[voice_key] = {}
        old_voice = old.get("voices", {}).get(voice_key, {})
        if any(old_voice.get(k) != voice[k] for k in ("voice", "speed", "pitch")):
            continue
        for line_key, line in script["lines"].items():
            clip = old.get("audio", {}).get(voice_key, {}).get(line_key)
            if clip and old_lines.get(line_key, {}).get("text") == line["text"]:
                audio[voice_key][line_key] = {"url": baseline_audio(clip["url"], voice_key, line_key),
                                            "seconds": clip.get("seconds")}
        for avatar in avatars:
            if avatar_voice[avatar["id"]] != voice_key:
                continue
            text = builder_module.PREVIEW_TEXT.format(name=avatar["name"])
            clip = old.get("previews_by_avatar", {}).get(avatar["id"], {})
            if clip.get("text") != text or clip.get("voice_key") != voice_key:
                continue
            url = baseline_audio(clip["url"], voice_key, "preview-" + avatar["id"])
            previews_by_avatar[avatar["id"]] = {"url": url, "text": text, "voice_key": voice_key,
                                              "seconds": clip.get("seconds")}
            previews.setdefault(voice_key, url)
    manifest = {"version": 1, "synthetic_schema": 1, "fixtures": builder.fixtures, "avatars": builder.avatar_files,
                "voices": {k: {a: b for a, b in v.items() if a != "avatars"} for k, v in voices.items()},
                "voice_avatars": {k: v["avatars"] for k, v in voices.items()}, "avatar_voice": avatar_voice,
                "audio": audio, "previews": previews, "previews_by_avatar": previews_by_avatar,
                "notes": ["Generated from the published invented samples only. No baseline course, material, draft or session JSON is copied.",
                          "Synthetic audio is reused only when its source text and voice settings match. Changed lines may have no demo audio."]}
    builder.write_json("manifest.json", manifest)
    return manifest
