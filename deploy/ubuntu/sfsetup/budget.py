"""Space budget on the box (contract 10e): 80 GB per team for everything, recordings included.

PLAN refuses when the install would leave less than RECORDINGS_RESERVE_BYTES of the quota, or when
the install itself would grow past FOOTPRINT_BUDGET_BYTES. INSTALL prints the real footprint
(du -s $SF_HOME) and what is left of the quota afterwards.

The installed size comes from the manifest. An item may carry "installed_bytes" (measured by the
builder); otherwise it is estimated from the file sizes: archives and wheels unpack bigger, by the
factors below. Files with the same sha256 are counted once (uv hard-links one torch into both torch
venvs from its cache, and Ollama models share blobs).
"""
import os

from .util import is_archive, qrun

GB = 10**9
QUOTA_BYTES = 80 * GB                    # per-team quota from the instructor (2026-10-13)
RECORDINGS_RESERVE_BYTES = 25 * GB       # always left free for future recordings
FOOTPRINT_BUDGET_BYTES = 40 * GB         # the most the install itself may take (contract 10e)
SAFETY_MARGIN_BYTES = 2 * GB             # free disk needed on top of the estimate (transient files)

# unpacked size / packed size, used only when an item has no installed_bytes
EXPAND_WHEEL = 2.0                       # a wheel installs to about twice its size
EXPAND_TGZ = {"tool": 3.5, "ollama-runtime": 2.5}
EXPAND_TGZ_OTHER = 2.5                   # a .tar.gz or .tgz inside a model, avatar or clips item
EXPAND_TAR = 1.0                         # a plain .tar (the app) unpacks to about its own size


def gb(n):
    return "%.1f GB" % ((n or 0) / GB)


def file_estimate(item, f):
    path = f["path"].lower()
    size = f["size"]
    if item["kind"] == "wheelhouse":
        return int(size * EXPAND_WHEEL) if path.endswith(".whl") else size
    if is_archive(path):
        if path.endswith(".tar"):
            return int(size * EXPAND_TAR)
        return int(size * EXPAND_TGZ.get(item["kind"], EXPAND_TGZ_OTHER))
    return size


def estimate(items):
    """Estimated bytes the items take once installed."""
    total, seen = 0, set()
    for it in items:
        measured = it.get("installed_bytes")
        if isinstance(measured, int) and measured >= 0:
            total += measured
            continue
        for f in it["files"]:
            key = f.get("sha256")
            if key in seen:
                continue
            seen.add(key)
            total += file_estimate(it, f)
    return total


def du_bytes(path):
    """du -sk total of a folder in bytes (0 when it does not exist, None when du fails)."""
    if not os.path.isdir(path):
        return 0
    rc, out, _ = qrun(["du", "-sk", path], timeout=300)
    if rc is None or not out:
        return None
    first = out.splitlines()[-1].split()
    return int(first[0]) * 1024 if first and first[0].isdigit() else None


def check(add_bytes, sf_home_now, space):
    """The PLAN decision. space is probing.space(): {limit, used, left, has_quota, ...}.
    Returns {ok, lines, problems, footprint_after, used_after, left_after}."""
    footprint_after = (sf_home_now or 0) + add_bytes
    used_after = (space.get("used") or 0) + add_bytes
    limit = space.get("limit") or QUOTA_BYTES
    left_after = limit - used_after
    allowed = limit - RECORDINGS_RESERVE_BYTES
    src = "the team quota" if space.get("has_quota") else "the instructor's 80 GB per team; no quota is set here"
    lines = ["Space: %s used now of %s (%s)." % (gb(space.get("used")), gb(limit), src),
             "This install adds about %s; the install would then take about %s (budget %s), and %s of the "
             "quota would be left (%s of it stays free for recordings)."
             % (gb(add_bytes), gb(footprint_after), gb(FOOTPRINT_BUDGET_BYTES), gb(left_after),
                gb(RECORDINGS_RESERVE_BYTES))]
    problems = []
    if add_bytes <= 0:                       # nothing to add: report, never block a re-run
        if used_after > allowed:
            lines.append("NOTE: the team's space is already past the line that keeps %s for recordings."
                         % gb(RECORDINGS_RESERVE_BYTES))
        return {"ok": True, "lines": lines, "problems": [], "footprint_after": footprint_after,
                "used_after": used_after, "left_after": left_after, "limit": limit}
    if used_after > allowed:
        problems.append("Not enough room in the team's space: after this install %s of %s would be used, "
                        "and setup keeps %s free for recordings (at most %s may be used). Free space in the "
                        "team's home folder, or ask the server administrator for more, then run setup again."
                        % (gb(used_after), gb(limit), gb(RECORDINGS_RESERVE_BYTES), gb(allowed)))
    if footprint_after > FOOTPRINT_BUDGET_BYTES:
        problems.append("The install would take about %s, over its %s budget. Add --skip-upgrades to "
                        "install the floor only, or use a smaller stick." % (gb(footprint_after),
                                                                          gb(FOOTPRINT_BUDGET_BYTES)))
    return {"ok": not problems, "lines": lines, "problems": problems, "footprint_after": footprint_after,
            "used_after": used_after, "left_after": left_after, "limit": limit}
