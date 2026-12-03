"""Payload sources: read each manifest file from the stick and write it once, verified, to its final
place under SF_HOME. There is no staging copy on the box any more (contract 10e, 80 GB quota per
team); the module keeps its old name.

- A plain file is copied from the stick straight to a temp name in its final folder while its sha256
  is computed; only a match is renamed into place, so the bytes that land are the bytes that were
  checked. Split files (parts) are rejoined the same way, straight into place.
- An archive or a wheel is verified on the stick first (sha256), then read from the stick by tar or
  uv. Only a split archive or wheel, or a network download of one, needs a transient copy, under
  $SF_HOME/tmp/<item>, which is deleted as soon as that item's step ends.
- A file that is missing or damaged on the stick falls back to its network source: a url+sha256
  download, a pip index for a wheelhouse, or an ollama pull tag. Nothing is ever written to the stick.

Resume: state["placed"] records each file written for an item that is not finished yet (sha256,
size, mtime). A resumed run skips those without reading the stick; finished items are skipped by
their fingerprint in state["installed"].
"""
import hashlib
import os
import shutil
import time
import urllib.request

from . import events
from .uiplan import host_name as _host_name
from .util import CHUNK, SetupError, human, sha256_file

SAVE_EVERY_S = 3.0          # how often the per-file records are written to setup.json mid-item


class StickMiss(Exception):
    """The stick copy of a file is missing or does not match the manifest."""


def stick_path(stick, rel):
    return os.path.join(stick, *rel.split("/"))


def on_stick(stick, f):
    """True when the file (or every part) is on the stick with the manifest's size."""
    if not stick:
        return False
    if f.get("parts"):
        return all(os.path.isfile(stick_path(stick, p["path"])) and os.path.getsize(stick_path(stick, p["path"])) == p["size"]
                   for p in f["parts"])
    src = stick_path(stick, f["path"])
    return os.path.isfile(src) and os.path.getsize(src) == f["size"]


def _stream(src, out, hashers, size_hint, label, say, done_before=0):
    done = 0
    step = max(size_hint // 10, 1) if size_hint >= 512 * 2**20 else 0
    mark = step * (done_before // step + 1) if step else 0
    with open(src, "rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block:
                break
            if out is not None:
                out.write(block)
            for h in hashers:
                h.update(block)
            done += len(block)
            events.add_bytes(len(block))          # the setup page's progress bar (a no-op without it)
            if step and done_before + done >= mark:
                say("    %s: %d%%" % (label, min(100, (done_before + done) * 100 // size_hint)))
                mark += step
    return done


def verify_on_stick(stick, f, say=print):
    """Hash the stick's copy of a whole (unsplit) file. Raises StickMiss when it is missing or wrong."""
    src = stick_path(stick, f["path"])
    if not os.path.isfile(src):
        raise StickMiss("missing on the stick: %s" % f["path"])
    events.item_note("checking on the stick")
    h = hashlib.sha256()
    n = _stream(src, None, [h], f["size"], "checking " + f["path"], say)
    if n != f["size"]:
        raise StickMiss("%s has %d bytes on the stick, the manifest says %d" % (f["path"], n, f["size"]))
    if h.hexdigest() != f["sha256"]:
        raise StickMiss("%s does not match its sha256 on the stick" % f["path"])
    return src


def copy_verified(stick, f, dest, say=print):
    """Write one manifest file from the stick to dest, hashing as it goes. Parts are concatenated in
    order straight into dest; every part and the whole are checked. Nothing is left at dest on a miss."""
    parts = f.get("parts")
    if parts:
        missing = [p["path"] for p in parts if not os.path.isfile(stick_path(stick, p["path"]))]
        if missing:
            raise StickMiss("missing part(s) on the stick: %s" % ", ".join(missing))
    elif not os.path.isfile(stick_path(stick, f["path"])):
        raise StickMiss("missing on the stick: %s" % f["path"])
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    events.item_note("copying and checking")
    tmp = dest + ".sfsetup-part"
    whole = hashlib.sha256()
    try:
        with open(tmp, "wb") as out:
            if parts:
                done = 0
                for p in parts:
                    ph = hashlib.sha256()
                    n = _stream(stick_path(stick, p["path"]), out, [ph, whole], f["size"], f["path"], say, done)
                    done += n
                    if n != p["size"] or ph.hexdigest() != p["sha256"]:
                        raise StickMiss("part %s is damaged (size or sha256 does not match)" % p["path"])
            else:
                n = _stream(stick_path(stick, f["path"]), out, [whole], f["size"], f["path"], say)
                if n != f["size"]:
                    raise StickMiss("%s has %d bytes on the stick, the manifest says %d" % (f["path"], n, f["size"]))
        if whole.hexdigest() != f["sha256"] or os.path.getsize(tmp) != f["size"]:
            raise StickMiss("%s does not match its sha256" % f["path"])
        if os.path.lexists(dest) and not os.path.isdir(dest):
            os.unlink(dest)                     # never write through an existing inode (a hard link)
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def fetch_url(url, dest, expected_sha, size=None, say=print):
    """Network fallback for one file: download to a temp name beside dest, verify sha256, then move into place."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    where = _host_name(url)
    events.item_note("downloading from %s" % where)
    tmp = dest + ".download"
    h = hashlib.sha256()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "sprintforge-setup"})
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as out:
            while True:
                block = r.read(CHUNK)
                if not block:
                    break
                out.write(block)
                h.update(block)
                events.add_bytes(len(block))
        if h.hexdigest() != expected_sha:
            raise SetupError("The download of %s does not match its sha256. Nothing was installed from it." % url)
        if size is not None and os.path.getsize(tmp) != size:
            raise SetupError("The download of %s has the wrong size." % url)
        os.replace(tmp, dest)
        events.item_note("downloaded and checked",
                         source="Downloaded from %s, checked against the stick's fingerprint" % where)
    except SetupError:
        raise
    except Exception as exc:  # noqa: BLE001 - every network failure becomes one clear message
        raise SetupError("Could not download %s (%s)." % (url, type(exc).__name__))
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def url_for(item, f):
    nf = item.get("network_fallback") or {}
    return f.get("url") or (nf.get("url") if len(item["files"]) == 1 else None)


# ------------------------------------------------------------------------------ per-file records (resume)
class Placed:
    """state["placed"][<path under SF_HOME>] = {sha256, size, mtime_ns}, saved every few seconds."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.rec = ctx.state.data.setdefault("placed", {})
        self.last = time.monotonic()

    def ok(self, key, dest, f, rehash=True):
        """True if dest already holds this file: the size+mtime record, else (when allowed) a re-hash."""
        if not os.path.isfile(dest) or os.path.islink(dest):
            return False
        st = os.stat(dest)
        if st.st_size != f["size"]:
            return False
        cached = self.rec.get(key) or {}
        if cached.get("sha256") == f["sha256"] and cached.get("size") == st.st_size \
                and cached.get("mtime_ns") == st.st_mtime_ns:
            return True
        if rehash and sha256_file(dest) == f["sha256"]:
            self.mark(key, dest, f["sha256"])
            return True
        return False

    def mark(self, key, dest, sha):
        st = os.stat(dest)
        self.rec[key] = {"sha256": sha, "size": st.st_size, "mtime_ns": st.st_mtime_ns}
        if time.monotonic() - self.last >= SAVE_EVERY_S:
            self.save()

    def save(self):
        if not self.ctx.dry:
            self.ctx.state.save()
        self.last = time.monotonic()

    def forget(self, prefix):
        """Drop the records under one item's target once the item is finished (its fingerprint covers it)."""
        for key in [k for k in self.rec if k == prefix or k.startswith(prefix + "/")]:
            del self.rec[key]


def place(ctx, item, f, dest_rel, placed, overwrite=True):
    """Put one plain manifest file at SF_HOME/dest_rel. Returns kept | copied | fetched | missing.
    'missing' means the stick has no good copy and the item's fallback is not a url (the caller
    decides: a pip index or an ollama pull)."""
    dest = ctx.paths.under(dest_rel)
    if ctx.dry:
        how = ("rejoin %d parts" % len(f["parts"])) if f.get("parts") else "copy"
        if on_stick(ctx.stick, f):
            ctx.dry_note("%s %s (%s) from the stick -> %s, verifying sha256 as it writes"
                         % (how, f["path"], human(f["size"]), dest))
            return "copied"
        url = url_for(item, f)
        ctx.say("  [dry-run] %s is MISSING on the stick; fallback: %s" % (f["path"], url or "per item"))
        return "fetched" if url else "missing"
    if placed.ok(dest_rel, dest, f):
        return "kept"
    if os.path.lexists(dest) and not overwrite:
        return "kept"
    miss = None
    if ctx.stick:
        try:
            copy_verified(ctx.stick, f, dest, say=ctx.say)
            placed.mark(dest_rel, dest, f["sha256"])
            return "copied"
        except StickMiss as exc:
            miss = str(exc)
            ctx.say("  WARNING: %s" % miss)
    else:
        miss = "the stick is not mounted"
    url = url_for(item, f)
    if url:
        if ctx.no_network:
            raise SetupError("%s (%s) and --no-network is set. Mount a good stick or allow the network." % (f["path"], miss))
        ctx.say("  fetching %s from %s" % (f["path"], url))
        fetch_url(url, dest, f["sha256"], f["size"], say=ctx.say)
        placed.mark(dest_rel, dest, f["sha256"])
        ctx.report.event("network_fallback", path=f["path"], url=url)
        return "fetched"
    item_fallback = (item.get("network_fallback") or {})
    if (item["kind"] == "ollama-model" and item_fallback.get("ollama_pull")) or \
            (item["kind"] == "wheelhouse" and item_fallback.get("index_url")):
        return "missing"
    raise SetupError("%s: %s, and the item has no network source. Rebuild the stick (build_usb.py) and run "
                     "setup again; finished files are kept." % (item["id"], miss))


# ------------------------------------------------------------------------------ transient files
def tmp_dir(ctx, item):
    return os.path.join(ctx.paths.tmp, item["id"])


def clean_tmp(ctx, item=None):
    """Delete an item's transient folder (or all of $SF_HOME/tmp). Only sfsetup writes there."""
    path = tmp_dir(ctx, item) if item else ctx.paths.tmp
    if ctx.dry or not os.path.lexists(path):
        return
    shutil.rmtree(path, ignore_errors=True)


def verified_source(ctx, item, f):
    """A path to a verified copy of an archive or wheel that tar or uv will read: the stick's own file
    after its sha256 checks out, or for a split or network-only file, a transient copy under
    $SF_HOME/tmp/<item> (deleted by clean_tmp when the step ends). Returns (path, how)."""
    if ctx.dry:
        how = "rejoin %d parts into %s" % (len(f["parts"]), tmp_dir(ctx, item)) if f.get("parts") else "read from the stick"
        ctx.dry_note("verify sha256 of %s on the stick, then %s" % (f["path"], how))
        return (stick_path(ctx.stick, f["path"]) if ctx.stick else f["path"]), "dry-run"
    miss = None
    if ctx.stick:
        try:
            if f.get("parts"):
                dest = os.path.join(tmp_dir(ctx, item), os.path.basename(f["path"]))
                copy_verified(ctx.stick, f, dest, say=ctx.say)
                return dest, "rejoined"
            return verify_on_stick(ctx.stick, f, say=ctx.say), "stick"
        except StickMiss as exc:
            miss = str(exc)
            ctx.say("  WARNING: %s" % miss)
    else:
        miss = "the stick is not mounted"
    url = url_for(item, f)
    if url:
        if ctx.no_network:
            raise SetupError("%s (%s) and --no-network is set. Mount a good stick or allow the network." % (f["path"], miss))
        dest = os.path.join(tmp_dir(ctx, item), os.path.basename(f["path"]))
        ctx.say("  fetching %s from %s" % (f["path"], url))
        fetch_url(url, dest, f["sha256"], f["size"], say=ctx.say)
        ctx.report.event("network_fallback", path=f["path"], url=url)
        return dest, "fetched"
    raise StickMiss(miss)


def free_bytes(path):
    p = path
    while not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return shutil.disk_usage(p).free
