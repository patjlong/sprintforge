#!/usr/bin/env python3
"""Take the painted blinks out of a lip sync avatar that is already built, without rebuilding it.

make_idle_avatar.py used to paint closed eyelids on a few frames of every idle loop (blinks at 2.0 s,
6.3 s and 6.68 s by default). On a photoreal face the painted lid reads as a flat brown patch over each
eye (Professor Duke, 2026-11-10). A new build no longer paints them, but the loops already on a machine,
and the clips pre-rendered on those loops, still carry them. Rebuilding needs the GPU (MuseTalk latents,
face masks, every clip). This script only repairs the pictures, on the CPU, with numpy and Pillow:

- in each blink frame, the eye area is replaced with the same area from the nearest frame whose eyes are
  open, shifted by the small head motion between the two frames (measured on the skin around the eyes),
  and feathered into the frame;
- Wav2Lip avatars (face_imgs/ and coords.pkl next to full_imgs/) get their face crops cut again from
  the repaired frames;
- clips rendered on the loop (meta.json avatar_id, render.musetalk_avatar or render.base_loop names the
  avatar folder) get the same eye area from the repaired loop frame they sit on.

Nothing else changes: frame count, face boxes, masks, latents.pt and the lower half of every face stay
as they are, so MuseTalk and Wav2Lip keep working on the same files. The eyes simply stay open.

It only looks unless --apply is given. With --preview it writes before/after pictures to check first.
With --apply it needs --backup-dir and copies every file there before it replaces it; copy them back
to undo. Stop the backend first (it reads the frames when a session starts and caches clips) and start
it again afterwards. Running it a second time changes nothing.

On the box (as the service account, with the services stopped):
    PY=~/sprintforge/venvs/backend/bin/python
    A=~/sprintforge/data/upstream/avatars
    $PY controller/remove_avatar_blinks.py --avatar-dir $A/prof_duke_mt --avatar-dir $A/prof_duke \\
        --clips-dir ~/sprintforge/data/clips --preview ~/blink-preview            # look first
    $PY controller/remove_avatar_blinks.py --avatar-dir $A/prof_duke_mt --avatar-dir $A/prof_duke \\
        --clips-dir ~/sprintforge/data/clips --apply --backup-dir ~/sprintforge/data/blink-backup-20261111
"""

from __future__ import annotations

import argparse
import io
import json
import os
import pickle
import shutil
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

BLINK_FRAMES = 6            # frames one painted blink lasts (make_idle_avatar.BLINK_SHAPE)
DEFAULT_BLINKS = "2.0,6.3,6.68"  # make_idle_avatar's blink times before 2026-11-10
THRESHOLD = 25              # a pixel changed by more than this (0..255) between a blink frame and an open one
MIN_PIXELS = 150            # fewer changed pixels than this (at 720 px wide) is not a blink
SEARCH = 4                  # head motion looked for between a blink frame and its open neighbour, in pixels


class Refused(Exception):
    pass


# ------------------------------------------------------------------------------------ small helpers
def numbered(folder: Path, suffixes=(".png", ".jpg", ".jpeg")) -> list[Path]:
    files = [p for p in folder.iterdir() if p.suffix.lower() in suffixes and p.stem.isdigit()]
    return sorted(files, key=lambda p: int(p.stem))


def load(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"))


def mirror(size: int, index: int) -> int:
    """The loop frame shown for a running counter: forward, then backward (upstream mirror_index)."""
    turn, rest = divmod(index, size)
    return rest if turn % 2 == 0 else size - rest - 1


def blink_runs(frames: int, fps: int, blinks: str, explicit: str) -> list[tuple[int, int]]:
    """Blink frame runs as (first, last), from --frames "50-55,158-163" or from the builder's blink times."""
    marked = np.zeros(frames, bool)
    if explicit:
        for part in explicit.split(","):
            first, _, last = part.strip().partition("-")
            marked[int(first):int(last or first) + 1] = True
    else:
        for when in (float(v) for v in blinks.split(",") if v.strip()):
            start = int(round(when * fps))  # the same rounding make_idle_avatar.blink_amounts uses
            marked[max(0, start):max(0, start + BLINK_FRAMES)] = True
    runs, start = [], None
    for index, flag in enumerate(marked):
        if flag and start is None:
            start = index
        if start is not None and (not flag or index == frames - 1):
            runs.append((start, index if flag else index - 1))
            start = None
    return runs


def gray(frame: np.ndarray) -> np.ndarray:
    return frame.astype(np.float32).mean(axis=2)


def shifted(region: np.ndarray, dx: float, dy: float) -> np.ndarray:
    """`region` moved by (dx, dy) pixels (bilinear, edges repeated): out[y, x] = region[y - dy, x - dx]."""
    height, width = region.shape[:2]
    ys = np.clip(np.arange(height, dtype=np.float32) - dy, 0, height - 1)
    xs = np.clip(np.arange(width, dtype=np.float32) - dx, 0, width - 1)
    y0, x0 = np.floor(ys).astype(int), np.floor(xs).astype(int)
    y1, x1 = np.minimum(y0 + 1, height - 1), np.minimum(x0 + 1, width - 1)
    fy, fx = (ys - y0)[:, None, None], (xs - x0)[None, :, None]
    source = region.astype(np.float32)
    if source.ndim == 2:
        source = source[..., None]
    top = source[y0][:, x0] * (1 - fx) + source[y0][:, x1] * fx
    bottom = source[y1][:, x0] * (1 - fx) + source[y1][:, x1] * fx
    out = top * (1 - fy) + bottom * fy
    return out[..., 0] if region.ndim == 2 else out


def head_shift(reference: np.ndarray, target: np.ndarray, weight: np.ndarray) -> tuple[float, float]:
    """How far the picture moved from `reference` to `target` (both gray, same box), judged on `weight`
    (1 on the skin around the eyes, 0 on the eyes themselves): whole pixels by search, then a parabola."""
    pad = SEARCH + 1
    inner = (slice(pad, reference.shape[0] - pad), slice(pad, reference.shape[1] - pad))
    w = weight[inner]
    total = max(float(w.sum()), 1.0)
    costs = np.zeros((2 * SEARCH + 1, 2 * SEARCH + 1), np.float64)
    for dy in range(-SEARCH, SEARCH + 1):
        for dx in range(-SEARCH, SEARCH + 1):
            moved = reference[pad - dy:reference.shape[0] - pad - dy, pad - dx:reference.shape[1] - pad - dx]
            costs[dy + SEARCH, dx + SEARCH] = float((((moved - target[inner]) ** 2) * w).sum()) / total
    iy, ix = np.unravel_index(int(np.argmin(costs)), costs.shape)

    def refine(before: float, here: float, after: float) -> float:
        bend = before - 2 * here + after
        return float(np.clip(0.5 * (before - after) / bend, -0.5, 0.5)) if bend > 1e-9 else 0.0

    sub_y = refine(costs[iy - 1, ix], costs[iy, ix], costs[iy + 1, ix]) if 0 < iy < 2 * SEARCH else 0.0
    sub_x = refine(costs[iy, ix - 1], costs[iy, ix], costs[iy, ix + 1]) if 0 < ix < 2 * SEARCH else 0.0
    return ix - SEARCH + sub_x, iy - SEARCH + sub_y


def changed(frame: np.ndarray, reference: np.ndarray) -> np.ndarray:
    """Pixels that differ a lot between two frames, without the thin lines small head motion draws along
    sharp edges (a 5 px opening keeps only solid patches such as a painted eyelid)."""
    diff = np.abs(frame.astype(np.int16) - reference.astype(np.int16)).max(axis=2) > THRESHOLD
    solid = Image.fromarray((diff * 255).astype(np.uint8)).filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(5))
    return np.asarray(solid) > 0


class _PlainUnpickler(pickle.Unpickler):
    """coords.pkl holds lists or tuples of whole numbers (some numpy integers): nothing else may load."""

    ALLOWED = {("numpy.core.multiarray", "scalar"), ("numpy._core.multiarray", "scalar"), ("numpy", "dtype")}

    def find_class(self, module, name):
        if (module, name) in self.ALLOWED:
            return super().find_class(module, name)
        raise Refused(f"coords.pkl holds a {module}.{name}; refusing to load it")


def face_resize(crop: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """A face crop at the size the Wav2Lip avatar stores, the way make_idle_avatar made it when OpenCV is here."""
    try:
        import cv2
        return cv2.resize(crop, size)
    except ImportError:
        return np.asarray(Image.fromarray(crop).resize(size, Image.BILINEAR))


# ------------------------------------------------------------------------------------ one avatar folder
class Repair:
    """The repaired blink frames of one avatar folder, and the eye area (alpha) of each one."""

    def __init__(self, avatar_dir: Path, fps: int, blinks: str, explicit: str, log=print):
        self.dir = avatar_dir
        self.name = avatar_dir.name
        self.files = numbered(avatar_dir / "full_imgs") if (avatar_dir / "full_imgs").is_dir() else []
        if not self.files:
            raise Refused(f"{avatar_dir}: no numbered frames in full_imgs/")
        self.count = len(self.files)
        self.frames: dict[int, np.ndarray] = {}   # repaired frames by index
        self.areas: dict[int, tuple[tuple[int, int, int, int], np.ndarray]] = {}  # index -> (box, alpha in the box)
        self.before: dict[int, np.ndarray] = {}
        runs = blink_runs(self.count, fps, blinks, explicit)
        blink = {i for first, last in runs for i in range(first, last + 1)}
        for first, last in runs:
            self._repair_run(first, last, blink, log)

    def _repair_run(self, first: int, last: int, blink: set[int], log) -> None:
        refs = [i for i in (first - 1, last + 1) if 0 <= i < self.count and i not in blink]
        if not refs:
            raise Refused(f"{self.name}: frames {first}-{last} have no open-eyed neighbour")
        ref_frames = {i: load(self.files[i]) for i in refs}
        run = {i: load(self.files[i]) for i in range(first, last + 1)}
        height, width = next(iter(run.values())).shape[:2]
        nearest = {i: min(refs, key=lambda r: (abs(r - i), r)) for i in run}
        mask = np.zeros((height, width), bool)
        for i, frame in run.items():
            mask |= changed(frame, ref_frames[nearest[i]])
        scale = width / 720.0
        if mask.sum() < MIN_PIXELS * scale * scale:
            log(f"{self.name}: frames {first}-{last}: no painted blink found (already removed, or other blink times); left alone")
            return
        rows, cols = np.where(mask)
        top, bottom, left, right = int(rows.min()), int(rows.max()) + 1, int(cols.min()), int(cols.max()) + 1
        if bottom > 0.6 * height or bottom - top > 0.12 * height:
            raise Refused(f"{self.name}: frames {first}-{last} differ from their neighbours over rows {top}-{bottom}, "
                          "which is not an eye area. Wrong --blinks or --frames for this loop? Nothing was changed.")
        grow = max(3, int(round(8 * scale)))
        ring = max(SEARCH + 8, int(round(28 * scale)))
        y0, y1 = max(0, top - grow - ring), min(height, bottom + grow + ring)
        x0, x1 = max(0, left - grow - ring), min(width, right + grow + ring)
        local = Image.fromarray((mask[y0:y1, x0:x1] * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(2 * grow + 1))
        alpha = np.asarray(local.filter(ImageFilter.GaussianBlur(max(1.5, 3 * scale)))).astype(np.float32) / 255.0
        skin = (np.asarray(local.filter(ImageFilter.MaxFilter(5))) == 0).astype(np.float32)  # around the eyes, not on them
        for i, frame in run.items():
            reference = ref_frames[nearest[i]][y0:y1, x0:x1]
            dx, dy = head_shift(gray(reference), gray(frame[y0:y1, x0:x1]), skin)
            patch = shifted(reference, dx, dy)
            repaired = frame.copy()
            box = repaired[y0:y1, x0:x1].astype(np.float32)
            repaired[y0:y1, x0:x1] = np.clip(np.rint(box * (1 - alpha[..., None]) + patch * alpha[..., None]), 0, 255).astype(np.uint8)
            self.before[i], self.frames[i], self.areas[i] = frame, repaired, ((y0, y1, x0, x1), alpha)
        log(f"{self.name}: frames {first}-{last}: eyes at rows {top}-{bottom}, columns {left}-{right}; "
            f"{len(run)} frames repaired from frame(s) {', '.join(str(r) for r in refs)}")

    def outputs(self) -> list[tuple[Path, bytes]]:
        """(file, new bytes) for every file of this avatar folder that changes."""
        out = []
        for i, frame in sorted(self.frames.items()):
            out.append((self.files[i], encode(frame, self.files[i])))
        face_dir, coords_file = self.dir / "face_imgs", self.dir / "coords.pkl"
        if self.frames and face_dir.is_dir() and coords_file.is_file():
            with coords_file.open("rb") as handle:
                coords = _PlainUnpickler(handle).load()
            faces = {int(p.stem): p for p in numbered(face_dir)}
            for i, frame in sorted(self.frames.items()):
                if i in faces and i < len(coords):
                    fy1, fy2, fx1, fx2 = (int(v) for v in coords[i])  # make_idle_avatar order: y1, y2, x1, x2
                    with Image.open(faces[i]) as old:
                        size = old.size
                    out.append((faces[i], encode(face_resize(frame[fy1:fy2, fx1:fx2], size), faces[i])))
        return out


def encode(frame: np.ndarray, path: Path, quality: int = 90) -> bytes:
    buffer = io.BytesIO()
    if path.suffix.lower() == ".png":
        Image.fromarray(frame).save(buffer, format="PNG", compress_level=1)
    else:
        Image.fromarray(frame).save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()


# ------------------------------------------------------------------------------------ clips rendered on a repaired loop
def clip_folders(root: Path) -> list[Path]:
    return sorted(p.parent for p in root.rglob("meta.json") if (p.parent / "frames").is_dir())


def clip_outputs(folder: Path, repairs: dict[str, Repair], log=print) -> list[tuple[Path, bytes]]:
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(meta, dict):
        return []
    render = meta.get("render") if isinstance(meta.get("render"), dict) else {}
    names = [meta.get("avatar_id"), render.get("musetalk_avatar"), render.get("base_loop")]
    repair = next((repairs[n] for n in names if n in repairs and repairs[n].frames), None)
    if repair is None:
        return []
    try:
        loop_start = int(meta.get("loop_start", 0) or 0)
        quality = int(render.get("jpeg_quality", 90) or 90)
    except (TypeError, ValueError):
        return []
    out = []
    for j, path in enumerate(numbered(folder / "frames")):
        index = mirror(repair.count, loop_start + j)
        if index not in repair.frames:
            continue
        frame = load(path)
        (y0, y1, x0, x1), alpha = repair.areas[index]
        if frame.shape != repair.frames[index].shape:
            log(f"clip {folder.name}: frames are another size than the loop; left alone")
            return []
        # the clip has to sit on this loop frame: outside the eyes, the area around them must be the same picture
        around = alpha < 0.02
        drift = float(np.abs(gray(frame[y0:y1, x0:x1]) - gray(repair.before[index][y0:y1, x0:x1]))[around].mean())
        if drift > 8.0:
            log(f"clip {folder.name}: frame {j} does not sit on loop frame {index} (difference {drift:.1f}); clip left alone")
            return []
        # the repaired loop frame already holds the finished blend, so it goes in whole wherever the repair
        # reached; at the rim (alpha near 0) it is the same picture as the clip frame, so no seam shows
        cover = np.clip(alpha * 8.0, 0.0, 1.0)[..., None]
        box = frame[y0:y1, x0:x1].astype(np.float32)
        patch = repair.frames[index][y0:y1, x0:x1].astype(np.float32)
        frame = frame.copy()
        frame[y0:y1, x0:x1] = np.clip(np.rint(box * (1 - cover) + patch * cover), 0, 255).astype(np.uint8)
        out.append((path, encode(frame, path, quality)))
    return out


# ------------------------------------------------------------------------------------ preview, backup and write
def preview(repair: Repair, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for i in sorted(repair.frames):
        (y0, y1, x0, x1), _alpha = repair.areas[i]
        pair = np.concatenate([repair.before[i][y0:y1, x0:x1], repair.frames[i][y0:y1, x0:x1]], axis=0)
        image = Image.fromarray(pair)
        image.resize((image.width * 2, image.height * 2), Image.LANCZOS).save(folder / f"{repair.name}-{i:08d}-before-above-after.png")


def backup_base(avatar_dirs: list[Path], clips_dirs: list[Path]) -> Path:
    """The folder backup paths are counted from: the one that holds every avatar folder and clips folder
    (on the box ~/sprintforge/data, so a backup reads upstream/avatars/<id>/... and clips/<voice>/...)."""
    roots = [str(folder.resolve().parent) for folder in avatar_dirs] + [str(folder.resolve()) for folder in clips_dirs]
    try:
        return Path(os.path.commonpath(roots))
    except ValueError:
        raise Refused("the avatar and clips folders are on different drives; repair them in separate runs")


def write_all(outputs: list[tuple[Path, bytes]], backup: Path, base: Path) -> None:
    for path, _data in outputs:  # every backup first: nothing is replaced until all originals are safe
        target = backup / path.resolve().relative_to(base)
        if target.exists():
            raise Refused(f"{target} is already in the backup folder. Use a new --backup-dir so the originals are never overwritten.")
    for path, _data in outputs:
        target = backup / path.resolve().relative_to(base)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    for path, data in outputs:
        temp = path.with_name(path.name + ".tmp")
        temp.write_bytes(data)
        os.replace(temp, path)


def main(argv: list[str] | None = None, log=print) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--avatar-dir", action="append", required=True, type=Path, help="an avatar folder with full_imgs/ (give once per avatar)")
    parser.add_argument("--clips-dir", action="append", default=[], type=Path, help="a folder of pre-rendered clips, searched for meta.json + frames/")
    parser.add_argument("--blinks", default=DEFAULT_BLINKS, help="blink start times in seconds the loop was built with")
    parser.add_argument("--fps", type=int, default=25)
    parser.add_argument("--frames", default="", help='blink frames instead of --blinks, for example "50-55,158-163,167-172"')
    parser.add_argument("--preview", type=Path, help="folder for before/after pictures of every repaired eye area")
    parser.add_argument("--apply", action="store_true", help="replace the files (needs --backup-dir); without it nothing is changed")
    parser.add_argument("--backup-dir", type=Path, help="where the original files are copied before they are replaced")
    args = parser.parse_args(argv)
    try:
        if args.apply and not args.backup_dir:
            raise Refused("--apply needs --backup-dir.")
        repairs = {}
        for folder in args.avatar_dir:
            if folder.name in repairs:
                raise Refused(f"two avatar folders are named {folder.name}")
            repairs[folder.name] = Repair(folder, args.fps, args.blinks, args.frames, log)
        outputs: list[tuple[Path, bytes]] = []
        for repair in repairs.values():
            changed_files = repair.outputs()
            log(f"{repair.name}: {len(repair.frames)} loop frames and {len(changed_files) - len(repair.frames)} face crops to replace")
            outputs += changed_files
            if args.preview:
                preview(repair, args.preview)
        clips = 0
        for root in args.clips_dir:
            for folder in clip_folders(root):
                found = clip_outputs(folder, repairs, log)
                clips += bool(found)
                outputs += found
        log(f"clips: {clips} with blink frames")
        if not args.apply:
            log(f"Looked only: {len(outputs)} files would be replaced. Add --apply --backup-dir <folder> to do it.")
            return 0
        if outputs:
            base = backup_base(args.avatar_dir, args.clips_dir)
            write_all(outputs, args.backup_dir, base)
            log(f"Replaced {len(outputs)} files. The originals are in {args.backup_dir} (paths below {base}).")
        else:
            log("Nothing to replace.")
        return 0
    except Refused as exc:
        log(f"REFUSED: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
