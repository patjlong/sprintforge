#!/usr/bin/env python3
"""Build the web dist/ for the Ubuntu box (box contract section 10d), added 2026-10-13.

Run it on the laptop, which has Node and the web node_modules (the box has no Node):

    py -3.12 deploy/ubuntu/build_dist.py --out <dir> [--persona prof_duke] [--root <tree>]

What it does, in order:
1. Copies upstream/web (from --root when it has one, else from this tree) into a temporary build folder without
   node_modules, dist and public/demo, and with public/avatars cut down to the Duke assets (duke-dog-puppet,
   duke-dog-pixel, prof_duke*, shadow). node_modules is linked to the laptop's install: nothing is installed.
2. Stages a throwaway capture tree from an allowlist of --root: controller/*.py, the sample config (avatars.json
   cut down to the personas, sources.json with every remote helper off), an empty runtime/ and a link to the
   laptop's models/. It runs controller/build_demo_fixtures.py on that tree with the gateway venv's Python:
   Duke personas only, no session records, N invented sample sessions, written into public/demo of the build
   folder. When prof_duke is not in config/avatars.json yet, the demo falls back to the duke-dog pixel and
   puppet avatars and the shadow silhouette, and the run says so. Sentences of an avatar description that name a
   word kept out of UI text (BANNED_UI_WORDS) are left out of that copy of avatars.json.
3. Runs `npm run build` there with CONFIG_FILE=config_poc.yaml and VITE_SF_BOX=1 (no brainstorm console).
4. Scans the built files, names and contents, with deploy/ubuntu/scrub.py (the same terms as the export scrub
   test), checks that no file of the laptop's public/demo came along, that the brainstorm console (contract 10d)
   and the words kept out of UI text are not in the output. Any finding fails the build before --out is touched.
5. Copies the result to --out and scans it again there, so the check is on the artifact itself. A finding there
   removes the copy again, so a flagged dist is never left at --out.

Exit 0 when the dist is written and clean, 1 when a build step or a check fails, 2 for bad arguments or a
missing tool. Nothing here downloads anything, and the laptop's own upstream/web is never changed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = HERE.parents[1]                       # the development tree this script lives in (tools come from here)
DEFAULT_PERSONA = "prof_duke"
FALLBACK_PERSONAS = ["duke-dog-pixel", "duke-dog", "shadow"]  # the Duke assets that exist today, in order of preference
DUKE_PUBLIC_AVATARS = {"duke-dog-puppet", "duke-dog-pixel", "shadow"}  # plus anything named after the persona
FIXTURE_PORT = 38190                         # the fixture builder's throwaway gateway port
SAMPLE_SESSIONS = 3
CONFIG_FILE = "config_poc.yaml"
# the dev tree's own demo avatars that must never reach a box build (also caught by the scrub terms)
PRIVATE_DEMO_IDS = ("pat-long", "patrick-long", "jaxon-dart")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# contract 10d: the brainstorm console is excluded; none of these may appear in a file name or in the contents
CONSOLE_MARKERS = (b"#/brainstorm", b"scrum dawg avatar brainstorm", b"bootstrap")
BANNED_UI_WORDS = ("KODA", "DAWG OS", "Claude", "Codex")  # same list as controller/build_demo_fixtures.py (used if it will not import)
TEXT_SUFFIXES = {".js", ".css", ".html", ".json", ".txt", ".svg", ".map"}

sys.path.insert(0, str(HERE))
try:
    import scrub  # noqa: E402  (deploy/ubuntu/scrub.py: the one list of private markers)
except ImportError:  # the gate still runs, on the plan's own list of markers
    scrub = None
    FALLBACK_TERMS = [re.compile(p, re.I) for p in (r"patrick[-_ ]long", r"pat_avatar", r"pat-long", r"jaxon",
                                                     r"\b[a-z]:(?:\\\\|\\|/)users(?:\\\\|\\|/)", r"onedrive", r"\.koda",
                                                     r"100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}",
                                                     r"pat-avatar-brainstorm", r"brain vault")]


try:  # the fixture builder's own list of words kept out of UI text, so the two cannot drift apart
    sys.path.insert(0, str(HOME / "controller"))
    from build_demo_fixtures import BANNED_UI_WORDS  # noqa: E402,F811
except (ImportError, SyntaxError):
    pass
finally:
    if sys.path and sys.path[0] == str(HOME / "controller"):
        sys.path.pop(0)


def log(text: str = "") -> None:
    print(text, flush=True)


# ------------------------------------------------------------------------------------ links (no copies of big trees)
def link_dir(target: Path, link: Path) -> None:
    """A directory junction on Windows (no admin needed), a symlink elsewhere."""
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def unlink_dir(link: Path) -> None:
    """Removes a link made by link_dir, never what it points at. A real folder with files in it is left alone."""
    if not os.path.lexists(link):
        return
    if os.name == "nt":
        os.rmdir(link)       # removes a junction; refuses a real folder that is not empty
    else:
        os.unlink(link)


# ------------------------------------------------------------------------------------ step 1: the web copy
def public_avatar_kept(name: str, persona: str) -> bool:
    stem = name.split(".", 1)[0]
    return stem in DUKE_PUBLIC_AVATARS or stem == persona or stem.startswith(persona + "-") or stem.startswith(persona + "_")


def stage_web(src_web: Path, dst_web: Path, persona: str) -> list[str]:
    """Copies the web source without node_modules, dist and public/demo, with public/avatars cut to Duke."""
    dropped: list[str] = []
    public = (src_web / "public").resolve()

    def ignore(folder: str, names: list[str]) -> set[str]:
        here = Path(folder).resolve()
        skip = set()
        if here == src_web.resolve():
            skip |= {n for n in names if n in ("node_modules", "dist", ".vite")}
        if here == public:
            skip |= {n for n in names if n == "demo"}
        if here == public / "avatars":
            for n in names:
                if not public_avatar_kept(n, persona):
                    skip.add(n)
                    dropped.append(f"public/avatars/{n}")
        return skip

    shutil.copytree(src_web, dst_web, ignore=ignore)
    return dropped


# ------------------------------------------------------------------------------------ step 2: the capture tree and fixtures
def sanitized_sources(data: dict) -> dict:
    """sources.json with every remote helper and every path into Pat's files switched off."""
    out = dict(data)
    out["vault_root"] = ""
    out["local_roots"] = []
    out["assist"] = {**(data.get("assist") or {}), "hosts": []}
    out["mac"] = {**(data.get("mac") or {}), "enabled": False, "host": "", "fixed_queries": []}
    out["web"] = {**(data.get("web") or {}), "enabled": False}
    retrieval = dict(data.get("retrieval") or {})
    retrieval.update({"enabled": False, "endpoints": [],
                      "mini_sync": {**(retrieval.get("mini_sync") or {}), "enabled": False, "script": ""},
                      "laptop_agent": {**(retrieval.get("laptop_agent") or {}), "enabled": False, "config": "", "state_dir": ""}})
    out["retrieval"] = retrieval
    return out


def strip_banned(text: str) -> str:
    """text without the sentences that name a word kept out of UI text (BANNED_UI_WORDS)."""
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    return " ".join(s for s in sentences if not any(word.lower() in s.lower() for word in BANNED_UI_WORDS))


def stage_capture_tree(src: Path, dst: Path, personas: list[str], links: list[Path]) -> list[str]:
    """An allowlist copy of src for the throwaway gateway. Returns the personas config/avatars.json has."""
    (dst / "controller").mkdir(parents=True)
    for path in sorted((src / "controller").glob("*.py")):
        shutil.copy2(path, dst / "controller" / path.name)
    config = dst / "config"
    (config / "avatars").mkdir(parents=True)
    presets = json.loads((src / "config" / "avatars.json").read_text(encoding="utf-8"))
    kept = [avatar for avatar in presets.get("avatars", []) if avatar.get("id") in personas]
    for avatar in kept:  # the descriptions reach the Avatars tab and the demo fixtures
        text = avatar.get("description")
        if isinstance(text, str) and strip_banned(text) != text.strip():
            avatar["description"] = strip_banned(text)
            log(f"   {avatar.get('id')}: left words kept out of UI text out of the description.")
    (config / "avatars.json").write_text(json.dumps({**presets, "avatars": kept}, indent=2), encoding="utf-8")
    for avatar in kept:  # only the files the kept presets name
        for key in ("image", "pixel_dir", "sprite_dir"):
            rel = avatar.get(key)
            if not rel or not str(rel).startswith("config/avatars/"):
                continue
            source, target = src / rel, dst / rel
            if source.is_dir():
                shutil.copytree(source, target, dirs_exist_ok=True)
            elif source.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
    from synthetic_demo import sample_data
    sample_banks, sample_courses = sample_data(src)
    (config / "courses.json").write_text(json.dumps(sample_courses, indent=2), encoding="utf-8")
    (config / "question-banks").mkdir()
    for bank_id, bank in sample_banks.items():
        (config / "question-banks" / (bank_id + ".json")).write_text(json.dumps(bank, indent=2), encoding="utf-8")
    for name in ("models.json", "models.box.json"):
        if (src / "config" / name).is_file():
            shutil.copy2(src / "config" / name, config / name)
    for name in ("sources.json", "sources.box.json"):
        if (src / "config" / name).is_file():
            data = json.loads((src / "config" / name).read_text(encoding="utf-8"))
            (config / name).write_text(json.dumps(sanitized_sources(data), indent=2), encoding="utf-8")
    (dst / "runtime").mkdir()
    models = HOME / "models"
    if models.is_dir():
        link_dir(models, dst / "models")
        links.append(dst / "models")
    return [avatar["id"] for avatar in kept]


def run(command: list[str], cwd: Path, env: dict[str, str]) -> int:
    """Runs a step without a console window, its output going to this script's output."""
    try:
        out = sys.stdout.fileno()
    except (AttributeError, OSError, ValueError):
        out = None
    sys.stdout.flush()
    return subprocess.run(command, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=out,
                          stderr=subprocess.STDOUT if out is not None else None, creationflags=NO_WINDOW).returncode


def venv_python() -> Path:
    venv = HOME / "gateway-venv"
    return venv / "Scripts" / "python.exe" if os.name == "nt" else venv / "bin" / "python"


def reuse_synthetic_assets(baseline: Path, web: Path, root: Path = HOME) -> None:
    """Regenerate sample JSON and reuse matching synthetic speech, never old fixtures or compiled JS."""
    import build_demo_fixtures
    from synthetic_demo import build
    demo = baseline / "demo"
    manifest = json.loads((demo / "manifest.json").read_text(encoding="utf-8"))
    notes = " ".join(manifest.get("notes", []))
    if manifest.get("synthetic_schema") != 1 and "No session records were captured" not in notes:
        raise ValueError("baseline demo is not marked as excluding real session records")
    for path in demo.rglob("*"):
        if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
            raise ValueError("linked baseline demo asset")
    target = web / "public" / "demo"
    build(root, demo, target, build_demo_fixtures, strip_banned)
    findings = scan(target)
    if findings:
        raise ValueError("regenerated demo failed privacy scan: " + findings[0])


def clean_env(work: Path) -> dict[str, str]:
    """This environment without any SF_* setting, so the capture reads only the staged tree, with temp files
    kept inside the build folder."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("SF_")}
    tmp = work / "t"  # short: Windows paths stop at 260 characters
    tmp.mkdir(exist_ok=True)
    env.update({"TMP": str(tmp), "TEMP": str(tmp), "TMPDIR": str(tmp), "PYTHONUTF8": "1"})
    return env


# ------------------------------------------------------------------------------------ steps 4 and 5: the checks
def scan(folder: Path) -> list[str]:
    if scrub is not None:
        try:
            exceptions = scrub.load_exceptions(scrub.DEFAULT_EXCEPTIONS)
        except ValueError as exc:
            return [f"scrub exceptions file: {exc}"]
        return [finding.render() for finding in scrub.scan_paths([folder], exceptions)]
    found = []
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        rel = path.relative_to(folder).as_posix()
        text = rel + "\n" + path.read_bytes().decode("latin-1")
        found += [f"{rel}: {pattern.pattern}" for pattern in FALLBACK_TERMS if pattern.search(text)]
    return found


def demo_leaks(dist: Path) -> list[str]:
    """Files of the laptop's public/demo that are not part of a Duke-only build (name or byte-identical)."""
    problems = []
    if (dist / "demo" / "PRIVATE-README.txt").exists():
        problems.append("demo/PRIVATE-README.txt: the laptop's private demo folder came along")
    for path in dist.rglob("*"):
        rel = path.relative_to(dist).as_posix()
        if any(private in rel for private in PRIVATE_DEMO_IDS):
            problems.append(f"{rel}: named after a private demo avatar")
    private_dir = HOME / "upstream" / "web" / "public" / "demo"
    if private_dir.is_dir():
        hashes = {}  # every file of the laptop's demo that belongs to a private avatar (its pictures, packs, previews)
        for path in private_dir.rglob("*"):
            rel = path.relative_to(private_dir).as_posix()
            if path.is_file() and any(private in rel for private in PRIVATE_DEMO_IDS):
                hashes[hashlib.sha256(path.read_bytes()).hexdigest()] = rel
        for path in dist.rglob("*"):
            digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
            if digest in hashes:
                problems.append(f"{path.relative_to(dist).as_posix()}: the same bytes as the private demo/{hashes[digest]}")
    return problems


def console_leaks(dist: Path) -> list[str]:
    """Contract 10d: the brainstorm console (and the Bootstrap it needs) is not in the build, by name or content."""
    problems = []
    for path in sorted(p for p in dist.rglob("*") if p.is_file()):
        rel = path.relative_to(dist).as_posix()
        data = rel.lower().encode("utf-8") + b"\n" + path.read_bytes().lower()
        problems += [f"{rel}: the brainstorm console is in the box build ({marker.decode()})" for marker in CONSOLE_MARKERS if marker in data]
    return problems


def banned_words(dist: Path) -> list[str]:
    """Words kept out of UI text (KODA, Claude, ...) in the build's text files, the demo fixtures included."""
    problems = []
    for path in sorted(p for p in dist.rglob("*") if p.is_file() and p.suffix.lower() in TEXT_SUFFIXES):
        text = path.read_bytes().decode("utf-8", errors="replace")
        problems += [f"{path.relative_to(dist).as_posix()}: contains {word}, which is kept out of UI text" for word in BANNED_UI_WORDS if word in text]
    return problems


def summary(folder: Path) -> tuple[int, int, dict[str, int]]:
    files, total, parts = 0, 0, {}
    for path in folder.rglob("*"):
        if path.is_file():
            size = path.stat().st_size
            files += 1
            total += size
            top = path.relative_to(folder).parts
            group = "/".join(top[:2]) if len(top) > 2 else top[0]
            parts[group] = parts.get(group, 0) + size
    return files, total, parts


# ------------------------------------------------------------------------------------ main
def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Build the SprintForge web dist for the Ubuntu box (contract 10d).")
    parser.add_argument("--out", type=Path, required=True, help="where the dist goes (must be new or empty, or use --force)")
    parser.add_argument("--persona", default=DEFAULT_PERSONA, help="the box persona (default %(default)s)")
    parser.add_argument("--root", type=Path, default=HOME, help="the tree to build from (default: this development tree)")
    parser.add_argument("--synthetic-sessions", type=int, default=SAMPLE_SESSIONS, metavar="N",
                        help="invented sample sessions in the demo (default %(default)s)")
    parser.add_argument("--fixture-port", type=int, default=FIXTURE_PORT, help="the fixture capture's throwaway port")
    parser.add_argument("--work", type=Path, default=None, help="parent folder for the temporary build folder")
    parser.add_argument("--force", action="store_true", help="replace an existing dist at --out")
    parser.add_argument("--keep-work", action="store_true", help="keep the temporary build folder")
    parser.add_argument("--baseline-dist", type=Path,
                        help="verified release dist containing synthetic demo assets; skips model/venv capture")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    out = args.out.resolve()
    # an export tree (build_usb.py) carries no web source, so the web source then comes from this tree
    src_web = root / "upstream" / "web" if (root / "upstream" / "web" / "package.json").is_file() else HOME / "upstream" / "web"
    node_modules = src_web / "node_modules"
    npm = shutil.which("npm")
    python = venv_python()
    for need, ok in ((f"{src_web}", (src_web / "package.json").is_file()), (f"{node_modules}", node_modules.is_dir()),
                     ("npm on PATH", bool(npm)), (f"{python}", bool(args.baseline_dist) or python.is_file()),
                     (f"{root / 'config' / 'avatars.json'}", (root / "config" / "avatars.json").is_file())):
        if not ok:
            log(f"Missing: {need}")
            return 2
    if out == (HOME / "upstream" / "web" / "public" / "demo").resolve() or out == src_web.resolve():
        log("--out may not be the development web folder or its public/demo.")
        return 2
    if out.exists() and not out.is_dir():
        log(f"{out} exists and is not a folder.")
        return 2
    if out.exists() and any(out.iterdir()):
        if not args.force:
            log(f"{out} is not empty. Pass --force to replace a previous dist there.")
            return 2
        if not (out / "index.html").is_file():
            log(f"{out} does not look like a dist (no index.html), so --force leaves it alone.")
            return 2

    # the persona is used only once its still exists; until then the demo falls back to the Duke assets of today
    presets = json.loads((root / "config" / "avatars.json").read_text(encoding="utf-8"))
    entry = next((avatar for avatar in presets.get("avatars", []) if avatar.get("id") == args.persona), None)
    still = root / str(entry.get("image") or "") if entry else None
    if entry is None or still is None or not still.is_file():
        why = "is not in config/avatars.json yet" if entry is None else f"has no still yet ({entry.get('image') or 'no image'} is missing)"
        log(f"{args.persona} {why}, so the demo falls back to the duke-dog pixel and puppet avatars and the shadow silhouette.")
        personas = [p for p in FALLBACK_PERSONAS if p != args.persona]
    else:
        personas = list(dict.fromkeys([args.persona] + FALLBACK_PERSONAS))

    work = Path(tempfile.mkdtemp(prefix="sfd-", dir=str(args.work) if args.work else None))
    links: list[Path] = []
    started = time.monotonic()
    log(f"Build folder: {work}")
    if os.name == "nt" and len(str(work)) > 140:
        log("Warning: the build folder path is long; files deep inside it may pass the 260-character Windows limit. "
            "Use a shorter --work if a step cannot find a file.")
    try:
        # 1. the web copy
        web = work / "upstream" / "web"
        dropped = stage_web(src_web, web, args.persona)
        link_dir(node_modules, web / "node_modules")
        links.append(web / "node_modules")
        (work / "upstream" / "config").mkdir(parents=True, exist_ok=True)
        if (src_web.parent / "config" / CONFIG_FILE).is_file():  # vite.config.js reads ../config/$CONFIG_FILE
            shutil.copy2(src_web.parent / "config" / CONFIG_FILE, work / "upstream" / "config" / CONFIG_FILE)
        kept = sorted(p.name for p in (web / "public" / "avatars").iterdir()) if (web / "public" / "avatars").is_dir() else []
        log(f"1. Web source ({src_web}) copied without node_modules, dist and public/demo. "
            f"public/avatars kept: {', '.join(kept) or 'none'}"
            + (f"; dropped: {', '.join(dropped)}" if dropped else ""))

        # 2. the capture tree and the Duke-only demo fixtures
        if args.baseline_dist:
            try:
                reuse_synthetic_assets(args.baseline_dist.resolve(), web, root)
            except (OSError, ValueError) as exc:
                log(f"Baseline synthetic assets refused: {exc}")
                return 1
            log("2. Reused verified synthetic demo assets. Frontend source is compiled fresh.")
        else:
            capture = work / "capture"
            present = stage_capture_tree(root, capture, personas, links)
            log(f"2. Capture tree staged (personas in config/avatars.json: {', '.join(present) or 'none'}). Building the demo fixtures.")
            command = [str(python), str(HOME / "controller" / "build_demo_fixtures.py"), "--root", str(capture),
                       "--out", str(web / "public" / "demo"), "--port", str(args.fixture_port), "--no-sessions",
                       "--synthetic-sessions", str(max(0, args.synthetic_sessions))]
            for persona in personas:
                command += ["--persona", persona]
            code = run(command, capture, clean_env(work))
            if code != 0:
                log(f"The demo fixture build failed (exit {code}); nothing was written to {out}.")
                return 1

        # 3. vite build
        env = clean_env(work)
        env.update({"CONFIG_FILE": CONFIG_FILE, "VITE_SF_BOX": "1"})
        log("3. npm run build (CONFIG_FILE=config_poc.yaml, VITE_SF_BOX=1)")
        code = run([npm, "run", "build"], web, env)
        dist = web / "dist"
        if code != 0 or not (dist / "index.html").is_file():
            log(f"npm run build failed (exit {code}); nothing was written to {out}.")
            return 1

        # 4. checks on the staged dist
        findings = scan(dist) + demo_leaks(dist) + console_leaks(dist) + banned_words(dist)
        if findings:
            log(f"4. The scan found {len(findings)} problem(s); nothing was written to {out}:")
            for finding in findings:
                log("   " + finding)
            return 1
        log("4. Scan of the staged dist: clean (private markers, laptop demo files, brainstorm console, banned words).")

        # 5. write --out, then check the artifact itself
        if out.exists() and args.force:
            shutil.rmtree(out)
        shutil.copytree(dist, out, dirs_exist_ok=True)
        findings = scan(out) + demo_leaks(out) + console_leaks(out) + banned_words(out)
        files, total, parts = summary(out)
        if findings:
            log(f"5. The scan of {out} found {len(findings)} problem(s), so the copy there is removed again:")
            for finding in findings:
                log("   " + finding)
            shutil.rmtree(out, ignore_errors=True)
            return 1
        log(f"5. Wrote {out}: {files} files, {total / 1048576:.2f} MB, scan clean "
            f"({'deploy/ubuntu/scrub.py terms' if scrub else 'built-in terms; scrub.py was not importable'}).")
        for group, size in sorted(parts.items(), key=lambda item: -item[1])[:12]:
            log(f"   {group:<44} {size / 1024:9.1f} KB")
        log(f"Done in {time.monotonic() - started:.0f} s.")
        return 0
    finally:
        for link in links:
            try:
                unlink_dir(link)
            except OSError as exc:
                log(f"Could not remove the link {link} ({exc}); the build folder is kept.")
                args.keep_work = True
        if args.keep_work:
            log(f"Build folder kept: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
