"""The stick manifest (setup/manifest.json), contract section 10c.

{"schema":1,"app_version":"...","built_utc":"...","commits":{"root":"...","upstream":"..."},
 "items":[{"id":"...","kind":"...","tier":"floor|upgrade","target":"<path under SF_HOME>",
           "files":[{"path":"payload/...","size":0,"sha256":"...","parts":[{"path","size","sha256"}]}],
           "network_fallback":null | {"url","sha256"} | {"index_url"} | {"ollama_pull"}}]}

Optional per item (not in contract 10c yet): "installed_bytes", the measured size once installed. The
space budget (budget.py) uses it when present and estimates from the file sizes otherwise.

Placement rules on the box (target is always a folder under SF_HOME):
- tool: archives extracted to the target (tools/python for python-build-standalone, tools/uv).
- wheelhouse: a venv at target, built from the item's lock (*.txt or *.lock) and its wheels.
- ollama-runtime: the archive extracted into target (for example ollama/0.40.3).
- ollama-model: each file goes to target/<path after "ollama/models/">, blobs before manifests.
- model, avatar, clips: plain files go to target/<path below the item's base folder> (see item_base);
  archives (.tar, .tar.gz, .tgz) are extracted into target. Under data/, a file is only replaced when
  it is still exactly what an earlier install of the same item put there.
- app: the tar is extracted to app/<app_version> and app/current is flipped to it.
"""
import hashlib
import json
import os
import re

from .util import SetupError, is_archive

KINDS = ("tool", "wheelhouse", "ollama-runtime", "ollama-model", "model", "avatar", "clips", "app")
TIERS = ("floor", "upgrade")
PART_LIMIT = int(3.9 * 2**30)          # files above this ship as parts (FAT32 caps a file at 4 GiB - 1)
_SHA = re.compile(r"^[0-9a-f]{64}$")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")


def safe_rel(path):
    """True for a relative, forward-slash, ASCII path with no '..' (contract 10c)."""
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path:
        return False
    try:
        path.encode("ascii")
    except UnicodeEncodeError:
        return False
    parts = path.split("/")
    return all(p not in ("", ".", "..") for p in parts)


def _check_file(where, f, errors):
    if not isinstance(f, dict):
        errors.append("%s is not an object" % where)
        return
    if not safe_rel(f.get("path")):
        errors.append("%s.path %r must be relative, forward slashes, ASCII, no '..'" % (where, f.get("path")))
    if not isinstance(f.get("size"), int) or f.get("size") < 0:
        errors.append("%s.size must be a non-negative integer" % where)
    if not isinstance(f.get("sha256"), str) or not _SHA.match(f.get("sha256") or ""):
        errors.append("%s.sha256 must be 64 lowercase hex characters" % where)


def validate(m):
    """Return a list of problems (empty when the manifest is usable)."""
    errors = []
    if not isinstance(m, dict):
        return ["manifest is not a JSON object"]
    if m.get("schema") != 1:
        errors.append("schema must be 1 (got %r); this setup is too old or too new for the stick" % m.get("schema"))
    if not isinstance(m.get("app_version"), str) or not _ID.match(m.get("app_version") or ""):
        errors.append("app_version must be a short name of letters, digits, '.', '_' or '-'")
    items = m.get("items")
    if not isinstance(items, list):
        return errors + ["items must be a list"]
    seen = set()
    for i, it in enumerate(items):
        where = "items[%d]" % i
        if not isinstance(it, dict):
            errors.append("%s is not an object" % where)
            continue
        iid = it.get("id")
        if not isinstance(iid, str) or not _ID.match(iid):
            errors.append("%s.id %r is not a valid id" % (where, iid))
        elif iid in seen:
            errors.append("%s.id %r is used twice" % (where, iid))
        seen.add(iid)
        where = "item %r" % iid
        if it.get("kind") not in KINDS:
            errors.append("%s: kind %r is not one of %s" % (where, it.get("kind"), ", ".join(KINDS)))
        if it.get("tier") not in TIERS:
            errors.append("%s: tier %r is not floor or upgrade" % (where, it.get("tier")))
        if not safe_rel(it.get("target")):
            errors.append("%s: target %r must be a relative folder under SF_HOME" % (where, it.get("target")))
        files = it.get("files")
        if not isinstance(files, list) or not files:
            errors.append("%s: files must be a non-empty list" % where)
            files = []
        for j, f in enumerate(files):
            fw = "%s files[%d]" % (where, j)
            _check_file(fw, f, errors)
            parts = f.get("parts") if isinstance(f, dict) else None
            if parts is not None:
                if not isinstance(parts, list) or not parts:
                    errors.append("%s.parts must be a non-empty list when present" % fw)
                    continue
                for k, p in enumerate(parts):
                    _check_file("%s.parts[%d]" % (fw, k), p, errors)
                if all(isinstance(p, dict) and isinstance(p.get("size"), int) for p in parts):
                    if sum(p["size"] for p in parts) != f.get("size"):
                        errors.append("%s: the parts add up to %d bytes, not size %r"
                                      % (fw, sum(p["size"] for p in parts), f.get("size")))
        if "installed_bytes" in it and (not isinstance(it["installed_bytes"], int) or it["installed_bytes"] < 0):
            errors.append("%s: installed_bytes, when present, must be a non-negative integer" % where)
        nf = it.get("network_fallback")
        if nf is not None:
            if not isinstance(nf, dict) or not any(k in nf for k in ("url", "index_url", "ollama_pull")):
                errors.append("%s: network_fallback must be null or hold url+sha256, index_url or ollama_pull" % where)
            elif "url" in nf:
                if not str(nf["url"]).startswith(("https://", "http://", "file://")):
                    errors.append("%s: network_fallback.url must be http(s) or file" % where)
                if not _SHA.match(str(nf.get("sha256") or "")):
                    errors.append("%s: network_fallback.url needs a sha256" % where)
                elif len(files) == 1 and isinstance(files[0], dict) and nf["sha256"] != files[0].get("sha256"):
                    errors.append("%s: network_fallback.sha256 differs from the file's sha256" % where)
        if it.get("kind") == "wheelhouse" and files and not any(is_lock(f.get("path", "")) for f in files
                                                                if isinstance(f, dict)):
            errors.append("%s: a wheelhouse needs a lock file (*.txt or *.lock)" % where)
        if it.get("kind") in ("tool", "ollama-runtime", "app"):
            for f in files:
                if isinstance(f, dict) and not is_archive(f.get("path", "")):
                    errors.append("%s: %s must be a .tar, .tar.gz or .tgz" % (where, f.get("path")))
    return errors


def load(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            m = json.load(fh)
    except FileNotFoundError:
        raise SetupError("No manifest at %s. Is the stick mounted?" % path)
    except ValueError as exc:
        raise SetupError("The manifest %s is not valid JSON (%s). Rebuild the stick." % (path, exc))
    errors = validate(m)
    if errors:
        raise SetupError("The manifest %s has problems:\n    %s" % (path, "\n    ".join(errors[:20])))
    return m


def is_lock(path):
    name = path.rsplit("/", 1)[-1].lower()
    return name.endswith(".lock") or name.endswith(".txt")


def fingerprint(item):
    """Identity of an item's content: changes whenever any file, the kind or the target changes."""
    key = {"kind": item["kind"], "target": item["target"],
           "files": sorted((f["path"], f["sha256"]) for f in item["files"])}
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()


def item_bytes(item):
    return sum(f["size"] for f in item["files"])


def common_dir(paths):
    dirs = [p.rsplit("/", 1)[0] if "/" in p else "" for p in paths]
    if not dirs:
        return ""
    split = [d.split("/") if d else [] for d in dirs]
    out = []
    for group in zip(*split):
        if all(g == group[0] for g in group):
            out.append(group[0])
        else:
            break
    return "/".join(out)


def item_base(item):
    """The stick folder that maps onto the item's target. When the target's last folder name appears
    in the stick path (payload/models/silero-vad/onnx/model.onnx with target models/silero-vad), the
    base ends there, so sub-folders survive; otherwise it is the files' common folder."""
    last = item["target"].rstrip("/").rsplit("/", 1)[-1]
    first = item["files"][0]["path"].split("/")[:-1]
    if last in first:
        base = "/".join(first[:first.index(last) + 1])
        if all(f["path"].startswith(base + "/") for f in item["files"]):
            return base
    return common_dir([x["path"] for x in item["files"]])


def placement(item, f):
    """Destination of a plain (non-archive) file, relative to SF_HOME."""
    path = f["path"]
    if item["kind"] == "ollama-model" and "ollama/models/" in path:
        rel = path.split("ollama/models/", 1)[1]
    else:
        base = item_base(item)
        rel = path[len(base) + 1:] if base else path
    return item["target"] + "/" + rel


def under_data(target):
    return target == "data" or target.startswith("data/")
