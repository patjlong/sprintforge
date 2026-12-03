#!/usr/bin/env python3
"""Verified code-only USB updates. Python 3.12+, Git and an installed npm lockfile tree.

prepare writes a small local overlay, never the USB. apply preserves reports and
old releases, and recover restores the prior manifest and overwritten files.
No downloads, formatting, drive discovery, service start or automatic eject.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import datetime as dt
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import uuid

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import build_usb as builder
from sfsetup import manifest as manifest_rules

SUMS = "setup/SHA256SUMS"
MANIFEST = "setup/manifest.json"
JOURNAL = ".team-update.json"
LOCK = ".team-update.lock"
COMPAT = ("deploy/ubuntu/requirements/backend.in", "deploy/ubuntu/requirements/gateway.in",
          "deploy/ubuntu/requirements/tts.in", "config/models.json", "config/models.box.json",
          "deploy/ubuntu/download_manifest.json", "deploy/ubuntu/stick/launcher/sprintforge-setup.c")
SHA = re.compile(r"^[0-9a-f]{64}$")
VERSION = re.compile(r"^\d{4}\.\d{2}\.\d{2}-\d+$")
MAX_META = 8 * 1024 * 1024


class Refused(ValueError):
    pass


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")


def fingerprint(files):
    return hashlib.sha256(canonical(files)).hexdigest()


def relpath(value):
    if not isinstance(value, str) or not value or len(value) > 240:
        raise Refused("invalid relative path")
    if "\\" in value or value.startswith("/") or any(ord(c) < 32 or ord(c) > 126 for c in value):
        raise Refused("unsafe relative path: " + repr(value))
    for part in value.split("/"):
        if part in ("", ".", "..") or any(c in part for c in ':*?"<>|') or part.endswith((" ", ".")):
            raise Refused("unsafe relative path: " + value)
        if re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", part):
            raise Refused("reserved path: " + value)
    return value


def safe(root, rel="", must_exist=False):
    root = Path(root).absolute()
    path = root.joinpath(*relpath(rel).split("/")) if rel else root
    for p in [path, *path.parents]:
        if p.exists() or p.is_symlink():
            info = p.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise Refused("symlink or reparse point refused: " + str(p))
    if must_exist and not path.is_file():
        raise Refused("missing file: " + str(path))
    return path


def read_json(path):
    if path.stat().st_size > MAX_META:
        raise Refused("metadata exceeds 8 MiB")
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    atomic_bytes(path, json.dumps(data, indent=2, sort_keys=True).encode("utf-8") + b"\n")


def atomic_bytes(path, data):
    safe(path.parent)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".team-copy-" + uuid.uuid4().hex)
    with tmp.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def copy_checked(src, dst, expected):
    safe(src.parent, src.name, True)
    safe(dst.parent, dst.name)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".team-copy-" + uuid.uuid4().hex)
    with src.open("rb") as source, tmp.open("xb") as out:
        shutil.copyfileobj(source, out, 4 * 1024 * 1024)
        out.flush()
        os.fsync(out.fileno())
    if digest(tmp) != expected:
        raise Refused("copy verification failed: " + dst.name)
    os.replace(tmp, dst)
    if digest(dst) != expected:
        raise Refused("readback verification failed: " + dst.name)


def parse_sums(path):
    if path.stat().st_size > MAX_META:
        raise Refused("SHA256SUMS exceeds 8 MiB")
    out, names = {}, set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        sha, sep, rel = line.partition("  ")
        if not sep or not SHA.fullmatch(sha):
            raise Refused("invalid SHA256SUMS line")
        relpath(rel)
        if rel.lower() in names or rel.startswith(("reports/", "_old/")) or rel in (JOURNAL, LOCK):
            raise Refused("duplicate or excluded checksum path: " + rel)
        names.add(rel.lower())
        out[rel] = sha
    if not out:
        raise Refused("empty SHA256SUMS")
    return out


def checksums_bytes(sums):
    return "".join(f"{sha}  {rel}\n" for rel, sha in sorted(sums.items())).encode("ascii")


def stick_preflight(stick):
    """Read-only identification before even creating the writer lock."""
    sums = parse_sums(safe(stick, SUMS, True))
    for rel in (MANIFEST, "setup.sh"):
        if rel not in sums or digest(safe(stick, rel, True)) != sums[rel]:
            raise Refused("not a verified SprintForge stick: " + rel)
    if manifest_rules.validate(read_json(safe(stick, MANIFEST, True))):
        raise Refused("not a SprintForge manifest")


def verify(stick, allow_pending=False):
    stick = safe(stick)
    if safe(stick, JOURNAL).exists() and not allow_pending:
        raise Refused("unfinished USB update; run recover before using this stick")
    sums = parse_sums(safe(stick, SUMS, True))
    if MANIFEST not in sums or "setup.sh" not in sums:
        raise Refused("manifest or setup.sh missing from checksums")
    # Extra reports and historical releases are expected. Extra active setup code is not.
    def walk_error(exc):
        raise Refused("cannot inspect active USB files: " + str(exc))
    for folder, dirs, files in os.walk(stick, followlinks=False, onerror=walk_error):
        rel_dir = Path(folder).relative_to(stick).as_posix()
        if rel_dir == ".":
            dirs[:] = [name for name in dirs if name.lower() not in
                       ("reports", "_old", "system volume information", "$recycle.bin")]
        for name in dirs:
            safe(Path(folder), name)
        for name in files:
            rel = (Path(folder) / name).relative_to(stick).as_posix()
            safe(stick, rel, True)
            historical_app = re.fullmatch(r"payload/app/sprintforge-\d{4}\.\d{2}\.\d{2}-\d+\.tar", rel)
            own_temp = re.search(r"\.team-copy-[0-9a-f]{32}$", rel)
            if rel not in sums and rel not in (SUMS, LOCK, JOURNAL) and not historical_app and not own_temp:
                raise Refused("unchecksummed active file on USB: " + rel)
    for rel, sha in sums.items():
        path = safe(stick, rel, True)
        if digest(path) != sha:
            raise Refused("SHA256 mismatch: " + rel)
    manifest = read_json(safe(stick, MANIFEST, True))
    errors = manifest_rules.validate(manifest)
    if errors:
        raise Refused("invalid manifest: " + "; ".join(errors[:4]))
    if len([i for i in manifest["items"] if i["kind"] == "app"]) != 1:
        raise Refused("manifest must contain exactly one app item")
    seen = set()
    for item in manifest["items"]:
        relpath(item["target"])
        for entry in item["files"]:
            rel = relpath(entry["path"])
            if not rel.startswith("payload/") or rel.lower() in seen:
                raise Refused("invalid or duplicate payload entry: " + rel)
            seen.add(rel.lower())
            pieces = entry.get("parts") or [entry]
            whole = hashlib.sha256()
            size = 0
            for piece in pieces:
                part = relpath(piece["path"])
                if not part.startswith("payload/") or sums.get(part) != piece["sha256"]:
                    raise Refused("payload not covered by SHA256SUMS: " + part)
                path = safe(stick, part, True)
                if path.stat().st_size != piece["size"]:
                    raise Refused("payload size mismatch: " + part)
                size += piece["size"]
                if "parts" in entry:
                    with path.open("rb") as f:
                        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
                            whole.update(block)
            if size != entry["size"] or ("parts" in entry and whole.hexdigest() != entry["sha256"]):
                raise Refused("reassembled payload mismatch: " + rel)
    return manifest, sums


def source_revision(root, revision=None):
    def git(*args):
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
        if result.returncode:
            raise Refused("Git source check failed: " + result.stderr.strip())
        return result.stdout.strip()
    head = git("rev-parse", "--verify", "HEAD")
    if git("status", "--porcelain", "--untracked-files=all"):
        raise Refused("source must be committed and clean; commit reviewed changes before preparing an update")
    if revision and git("rev-parse", "--verify", revision + "^{commit}") != head:
        raise Refused("--revision must equal the current clean HEAD")
    return head


@contextlib.contextmanager
def usb_lock(stick):
    """An OS lock releases on process exit, including crashes. The tiny lock file is retained."""
    path = safe(stick, LOCK)
    with path.open("a+b") as f:
        if f.tell() == 0:
            f.write(b"0")
            f.flush()
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Refused("another USB update or recovery is running") from exc
        try:
            yield
        finally:
            f.seek(0)
            if os.name == "nt":
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def compatibility(root):
    files = {rel: hashlib.sha256(safe(root, rel, True).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
             for rel in COMPAT}
    return {"files": files, "fingerprint": fingerprint(files)}


def check_compatibility(root, manifest, sums):
    current = compatibility(root)
    recorded = manifest.get("team_update", {}).get("compatibility")
    if recorded is None:
        record = read_json(safe(root, "deploy/ubuntu/team-baselines.json", True))
        recorded = next((i["compatibility"] for i in record["baselines"]
                         if i["manifest_sha256"] == sums[MANIFEST]), None)
    if recorded != current:
        raise Refused("dependency/model compatibility is unknown or changed; use a reviewed full payload rebuild")
    return current


def extract_baseline(stick, manifest, dest):
    item = next(i for i in manifest["items"] if i["kind"] == "app")
    if len(item["files"]) != 1 or "parts" in item["files"][0]:
        raise Refused("code update requires one unsplit baseline app tar")
    entry = item["files"][0]
    path = safe(stick, entry["path"], True)
    if digest(path) != entry["sha256"]:
        raise Refused("baseline app changed after verification")
    with tarfile.open(path) as tar:
        members = tar.getmembers()
        if sum(m.size for m in members) > 512 * 1024 * 1024 or len(members) > 10000:
            raise Refused("baseline app archive exceeds limits")
        names = set()
        tops = {PurePosixPath(m.name).parts[0] for m in members if m.name}
        prefix = next(iter(tops)) + "/" if len(tops) == 1 and "dist" not in tops else ""
        for member in members:
            raw = member.name.rstrip("/")
            relpath(raw)
            if not (member.isfile() or member.isdir()):
                raise Refused("links and special files refused in baseline app")
            rel = raw[len(prefix):] if prefix and raw.startswith(prefix) else raw
            if not rel or rel == prefix.rstrip("/"):
                continue
            if rel.lower() in names:
                raise Refused("duplicate archive member")
            names.add(rel.lower())
            if member.isfile():
                target = safe(dest, rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as source, target.open("xb") as out:
                    shutil.copyfileobj(source, out)
    if not (dest / "dist" / "demo" / "manifest.json").is_file():
        raise Refused("baseline contains no synthetic demo assets")


def prepare(stick, out, version, revision=None):
    if not VERSION.fullmatch(version):
        raise Refused("version must be YYYY.MM.DD-N")
    head = source_revision(ROOT, revision)
    stick, out = safe(stick), safe(out)
    if out.exists() or out.is_relative_to(ROOT) or out.is_relative_to(stick) or stick.is_relative_to(out):
        raise Refused("output must be a new directory outside the source and USB")
    manifest, sums = verify(stick)
    version_key = lambda value: tuple(map(int, re.split(r"[.-]", value)))
    if (not VERSION.fullmatch(manifest["app_version"]) or
            version_key(version) <= version_key(manifest["app_version"]) or
            safe(stick, f"payload/app/sprintforge-{version}.tar").exists()):
        raise Refused("choose a new release version")
    compat = check_compatibility(ROOT, manifest, sums)
    out.mkdir(parents=True)
    overlay = out / "overlay"
    overlay.mkdir()
    # Work stays outside the repo and is automatically removed; no models are copied.
    with tempfile.TemporaryDirectory(prefix="sf-team-") as tmp:
        work = Path(tmp)
        base = work / "baseline"
        extract_baseline(stick, manifest, base)
        build = work / "build"
        for step in ("export",):
            if builder.main([step, "--version", version, "--build-dir", str(build)]):
                raise Refused("app export failed")
        export = build / "export" / ("sprintforge-" + version)
        command = [sys.executable, "-B", str(HERE / "build_dist.py"), "--root", str(ROOT),
                   "--out", str(export / "dist"), "--baseline-dist", str(base / "dist")]
        if subprocess.run(command, stdout=sys.stderr, stderr=sys.stderr).returncode:
            raise Refused("frontend build failed; run npm ci in upstream/web and retry with a new output directory")
        if builder.run_scrub([export]):
            raise Refused("runtime privacy scan failed")
        tar_rel = f"payload/app/sprintforge-{version}.tar"
        new_tar = overlay / tar_rel
        new_tar.parent.mkdir(parents=True)
        builder.pack_app(export, new_tar)
        if builder.run_scrub([new_tar]):
            raise Refused("app archive privacy scan failed")
        for src, rel in builder.stick_root_sources():
            dst = safe(overlay, rel)
            dst.parent.mkdir(parents=True, exist_ok=True)
            data = src.read_bytes()
            if src.suffix in builder.EOL_NORMALIZE:
                data = data.replace(b"\r\n", b"\n")
            dst.write_bytes(data)
        merged = copy.deepcopy(manifest)
        app = next(i for i in merged["items"] if i["kind"] == "app")
        old_app = copy.deepcopy(app)
        app["files"] = [{"path": tar_rel, "size": new_tar.stat().st_size, "sha256": digest(new_tar)}]
        app["network_fallback"] = None
        app["installed_bytes"] = sum(p.stat().st_size for p in export.rglob("*") if p.is_file())
        merged.update(app_version=version, built_utc=dt.datetime.now(dt.timezone.utc).isoformat(),
                      commits={"root": head, "upstream": head})
        merged["team_update"] = {"schema": 1, "source_revision": head, "base_manifest_sha256": sums[MANIFEST],
                                 "compatibility": compat}
        # The existing estimate is conservative except for the app size delta.
        delta = app["installed_bytes"] - old_app.get("installed_bytes", 0)
        for tier in ("floor", "all"):
            estimate = merged.get("install_estimate", {}).get(tier, {})
            if "installed_bytes" in estimate:
                estimate["installed_bytes"] += delta
                if estimate["installed_bytes"] > builder.INSTALL_BUDGET:
                    raise Refused("updated install exceeds existing footprint budget")
        write_json(overlay / MANIFEST, merged)
    # Ensure a build-time edit was not mixed into this release.
    if source_revision(ROOT, head) != head:
        raise Refused("source changed during build")
    new_sums = dict(sums)
    for entry in old_app["files"]:
        for part in entry.get("parts") or [entry]:
            new_sums.pop(part["path"], None)
    changed = {}
    for path in overlay.rglob("*"):
        if path.is_file():
            rel = path.relative_to(overlay).as_posix()
            changed[rel] = digest(path)
            new_sums[rel] = changed[rel]
    atomic_bytes(overlay / SUMS, checksums_bytes(new_sums))
    changed[SUMS] = digest(overlay / SUMS)
    package = {"schema": 1, "version": version, "source_revision": head,
               "baseline_manifest_sha256": sums[MANIFEST],
               "baseline_sums_sha256": digest(stick / SUMS), "files": changed,
               "compatibility": compat}
    write_json(out / "update.json", package)
    return {"ok": True, "package": str(out), "version": version, "source_revision": head,
            "files": len(changed), "usb_changed": False}


def load_package(package):
    package = safe(package)
    record = read_json(safe(package, "update.json", True))
    if record.get("schema") != 1 or not VERSION.fullmatch(record.get("version", "")):
        raise Refused("invalid update package")
    files = record.get("files")
    if not isinstance(files, dict) or not {MANIFEST, SUMS, "setup.sh"}.issubset(files):
        raise Refused("incomplete update overlay")
    names = set()
    for rel, sha in files.items():
        relpath(rel)
        if rel.lower() in names or rel.startswith(("reports/", "_old/")) or rel in (JOURNAL, LOCK):
            raise Refused("invalid overlay path")
        names.add(rel.lower())
        if not SHA.fullmatch(sha) or digest(safe(package / "overlay", rel, True)) != sha:
            raise Refused("update overlay hash mismatch: " + rel)
    return record


def apply(stick, package):
    stick, package = safe(stick), safe(package)
    if package.is_relative_to(stick) or stick.is_relative_to(package):
        raise Refused("update package must be on the computer, outside the USB")
    if safe(stick, JOURNAL).exists():
        raise Refused("unfinished USB update; run recover first")
    stick_preflight(stick)
    with usb_lock(stick):
        return _apply(stick, package)


def _apply(stick, package):
    record = load_package(package)
    baseline, sums = verify(stick)
    if sums[MANIFEST] != record["baseline_manifest_sha256"] or digest(stick / SUMS) != record["baseline_sums_sha256"]:
        raise Refused("package belongs to a different USB baseline")
    new = read_json(safe(package / "overlay", MANIFEST, True))
    if manifest_rules.validate(new) or new.get("app_version") != record["version"]:
        raise Refused("invalid new manifest")
    nonapp = lambda m: [i for i in m["items"] if i["kind"] != "app"]
    if nonapp(new) != nonapp(baseline):
        raise Refused("code update may not change wheel/model payloads")
    new_app = next(i for i in new["items"] if i["kind"] == "app")
    expected_tar = f"payload/app/sprintforge-{record['version']}.tar"
    if (len(new_app["files"]) != 1 or new_app["files"][0]["path"] != expected_tar or
            "parts" in new_app["files"][0] or expected_tar not in record["files"]):
        raise Refused("update must provide exactly one new unsplit app tar")
    new_sums = parse_sums(safe(package / "overlay", SUMS, True))
    old_app_paths = {piece["path"] for item in baseline["items"] if item["kind"] == "app"
                     for entry in item["files"] for piece in (entry.get("parts") or [entry])}
    expected_paths = (set(sums) - old_app_paths) | (set(record["files"]) - {SUMS})
    if set(new_sums) != expected_paths:
        raise Refused("new checksums must retain every baseline installer and non-app payload file")
    for rel, sha in new_sums.items():
        if record["files"].get(rel, sums.get(rel)) != sha:
            raise Refused("new checksum does not match overlay or baseline: " + rel)
    for rel, sha in record["files"].items():
        if rel != SUMS and new_sums.get(rel) != sha:
            raise Refused("overlay file missing from new checksums: " + rel)
        # Payload changes are limited to the one new application archive.
        if rel.startswith("payload/") and rel != f"payload/app/sprintforge-{record['version']}.tar":
            raise Refused("non-app payload mutation refused")
    for item in new["items"]:
        for entry in item["files"]:
            for piece in entry.get("parts") or [entry]:
                rel = relpath(piece["path"])
                location = package / "overlay" if rel in record["files"] else stick
                if new_sums.get(rel) != piece["sha256"] or safe(location, rel, True).stat().st_size != piece["size"]:
                    raise Refused("new manifest is not fully covered by verified files: " + rel)
    required = sum(safe(package / "overlay", rel, True).stat().st_size +
                   (safe(stick, rel).stat().st_size if safe(stick, rel).is_file() else 0)
                   for rel in record["files"])
    if shutil.disk_usage(stick).free < required + 1024 * 1024:
        raise Refused("USB needs more free space for the overlay and preserved previous files")
    tx = "_old/updates/" + uuid.uuid4().hex
    backup = safe(stick, tx)
    backup.mkdir(parents=True)
    prior = {}
    for rel in record["files"]:
        dst = safe(stick, rel)
        prior[rel] = digest(dst) if dst.is_file() else None
        if prior[rel] is not None:
            copy_checked(dst, safe(backup / "before", rel), prior[rel])
    journal = {"schema": 1, "transaction": tx, "before": prior, "after": record["files"],
               "baseline_manifest_sha256": sums[MANIFEST], "state": "applying"}
    write_json(safe(stick, JOURNAL), journal)
    # Install launch guards before any other changed code. Until they arrive the
    # old image is still intact. Publish manifest/checksums only after the code.
    guards = [r for r in ("setup.sh", "setup/sfsetup/__main__.py") if r in record["files"]]
    order = guards + sorted(r for r in record["files"] if r not in (*guards, MANIFEST, SUMS)) + [MANIFEST, SUMS]
    for rel in order:
        copy_checked(safe(package / "overlay", rel, True), safe(stick, rel), record["files"][rel])
    verified, _ = verify(stick, allow_pending=True)
    journal["state"] = "complete"
    write_json(safe(stick, JOURNAL), journal)
    os.replace(safe(stick, JOURNAL), backup / "receipt.json")
    return {"ok": True, "version": verified["app_version"], "readback_verified": True,
            "previous_release": tx, "box_install_verified": False}


def recover(stick):
    stick = safe(stick)
    # Recovery can repair damaged live metadata, so establish identity from the saved baseline.
    record = read_json(safe(stick, JOURNAL, True))
    tx = record.get("transaction", "")
    if not re.fullmatch(r"_old/updates/[0-9a-f]{32}", tx):
        raise Refused("invalid recovery journal")
    before = record.get("before", {})
    for rel in (MANIFEST, SUMS, "setup.sh"):
        if not SHA.fullmatch(before.get(rel, "") or ""):
            raise Refused("recovery lacks the previous installer")
        if digest(safe(stick, tx + "/before/" + rel, True)) != before[rel]:
            raise Refused("recovery baseline hash mismatch")
    stick_preflight(safe(stick, tx + "/before"))
    with usb_lock(stick):
        return _recover(stick)


def _recover(stick):
    path = safe(stick, JOURNAL, True)
    record = read_json(path)
    tx = record.get("transaction", "")
    if not re.fullmatch(r"_old/updates/[0-9a-f]{32}", tx) or record.get("schema") != 1:
        raise Refused("invalid recovery journal")
    prior, after = record.get("before", {}), record.get("after", {})
    if not isinstance(prior, dict) or set(prior) != set(after) or MANIFEST not in prior or SUMS not in prior:
        raise Refused("invalid recovery inventory")
    backup = safe(stick, tx)
    for rel, sha in prior.items():
        relpath(rel)
        if rel.startswith(("reports/", "_old/")) or rel in (JOURNAL, LOCK):
            raise Refused("invalid recovery path")
        if sha is not None and (not SHA.fullmatch(sha) or digest(safe(backup / "before", rel, True)) != sha):
            raise Refused("recovery backup hash mismatch: " + rel)
    guards = [r for r in ("setup/sfsetup/__main__.py", "setup.sh") if r in prior]
    order = sorted(r for r in prior if r not in (*guards, MANIFEST, SUMS)) + [MANIFEST, SUMS] + guards
    for rel in order:
        dest = safe(stick, rel)
        if dest.is_file() and digest(dest) != prior[rel]:
            # Preserve even externally modified files, never delete them to recover.
            hold = safe(backup / "recovered-files" / uuid.uuid4().hex, rel)
            hold.parent.mkdir(parents=True, exist_ok=True)
            os.replace(dest, hold)
        if prior[rel] is not None:
            copy_checked(safe(backup / "before", rel, True), dest, prior[rel])
    restored, sums = verify(stick, allow_pending=True)
    if sums[MANIFEST] != record["baseline_manifest_sha256"]:
        raise Refused("recovered manifest is not the prior release")
    record["state"] = "recovered"
    write_json(path, record)
    os.replace(path, backup / "recovery.json")
    return {"ok": True, "restored_version": restored["app_version"], "preserved_at": tx}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("verify", "prepare", "apply", "recover"):
        p = sub.add_parser(name)
        p.add_argument("--stick", required=True, type=Path)
        if name == "prepare":
            p.add_argument("--out", required=True, type=Path)
            p.add_argument("--version", required=True)
            p.add_argument("--revision")
        if name == "apply":
            p.add_argument("--package", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            if args.command == "verify":
                m, sums = verify(args.stick)
                result = {"ok": True, "version": m["app_version"], "files": len(sums),
                          "manifest_sha256": sums[MANIFEST], "box_install_verified": False}
            elif args.command == "prepare":
                result = prepare(args.stick, args.out, args.version, args.revision)
            elif args.command == "apply":
                result = apply(args.stick, args.package)
            else:
                result = recover(args.stick)
        print(json.dumps(result))
        return 0
    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError, subprocess.SubprocessError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
