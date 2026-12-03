#!/usr/bin/env python3
"""Build a lively idle avatar (breathing and head sway; painted blinks only on request) from one still photo.

Wav2Lip only redraws the mouth, so any life in the avatar has to come from the source
frames, and a single photo makes a frozen avatar. This script synthesizes a short loop
from the photo instead:

- a soft person mask keeps the wall still while the head sways and tilts a little,
- the shoulders and head rise and fall with slow breathing,
- with --blinks, the eyelids close at the given times (upper-lid skin slides down over the
  eye, with a lash line). This is off by default since 2026-11-10: on a photoreal face the
  painted lid reads as a flat brown patch over each eye (Professor Duke), which looks worse
  than eyes that stay open. --blinks 2.0,6.3,6.68 is the old schedule. Loops and clips that
  were built with it are repaired in place by controller/remove_avatar_blinks.py.

Linly plays avatar frames forward then backward (mirror index), so the loop needs no seam.
No watermark is stamped (the upstream genavatar.py stamps one on every frame).
Face coordinates are carried through the same motion, so Wav2Lip pastes the mouth in the
right place on every frame, and the motion (and any blinks) survive while the avatar talks.

Output: upstream/data/avatars/<avatar_id>/{full_imgs,face_imgs,coords.pkl}, the layout
the upstream Wav2Lip avatar loader expects.

Started by: catalog.build_avatar with --detect for custom lip sync avatars (upstream/.venv python),
or by hand with --avatar-id naming the backend avatar to write (the default, idle_avatar, is a neutral
placeholder; Professor Duke's loop is prof_duke).
It is also the shared helper library of the other builders: make_sprite_avatar.py,
make_pixel_avatar.py and make_puppet_avatar.py import smoothstep, detect_face, portrait_crop,
find_eyes and close_eyes from here (pixel_likeness.py gets detect_face and portrait_crop through
make_pixel_avatar.py). Never rename this file or those functions.
"""

from __future__ import annotations

import argparse
import math
import pickle
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------------------------ shared face and eye helpers (imported by the other builders)
def smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def detect_face(img: np.ndarray) -> tuple[int, int, int, int]:
    """Face box (y1, y2, x1, x2) from the same S3FD detector Linly's own avatar builder uses."""
    import torch
    sys.path.insert(0, str(ROOT / "upstream" / "src" / "avatars" / "wav2lip"))
    import face_detection  # upstream module; weights come from the local torch hub cache
    scale = min(1.0, 1600 / max(img.shape[:2]))
    probe = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else img
    detector = face_detection.FaceAlignment(face_detection.LandmarksType._2D, flip_input=False,
                                            device="cuda" if torch.cuda.is_available() else "cpu")
    rects = detector.get_detections_for_batch(np.array([probe]))  # BGR, exactly as upstream genavatar.py passes frames
    if not rects or rects[0] is None:
        raise SystemExit("No face was found in the photo. Use a clear, front-facing photo with the whole face visible.")
    x1, y1, x2, y2 = [int(round(v / scale)) for v in rects[0][:4]]
    return max(0, y1), min(img.shape[0], y2 + 10), max(0, x1), min(img.shape[1], x2)  # pads (0, 10, 0, 0) like genavatar


def portrait_crop(img: np.ndarray, face: tuple[int, int, int, int]) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """Crop to a 3:4 portrait framed on the face (webcam shots are landscape). Returns the crop and the face in it."""
    y1, y2, x1, x2 = face
    fh, cx = y2 - y1, (x1 + x2) / 2
    height = min(img.shape[0], int(fh * 3.1))
    width = min(img.shape[1], int(height * 0.75))
    height = int(width / 0.75)
    top = int(min(max(0, y1 - 0.8 * fh), max(0, img.shape[0] - height)))
    left = int(min(max(0, cx - width / 2), max(0, img.shape[1] - width)))
    crop = img[top:top + height, left:left + width]
    return crop, (y1 - top, y2 - top, x1 - left, x2 - left)


def person_mask(img: np.ndarray, face: tuple[int, int, int, int]) -> np.ndarray:
    """Soft foreground mask. 1 = person, 0 = wall.

    Seeds GrabCut from the wall itself: bright, low-saturation pixels connected to the top
    edge, or to the side edges above the chin, are sure background; the face core and the
    bottom centre of the torso are sure foreground. A plain rectangle seed failed here
    because the shoulders run to both frame edges and left GrabCut almost no wall to learn.
    """
    height, width = img.shape[:2]
    y1, y2, x1, x2 = face
    fw, fh = x2 - x1, y2 - y1
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    wall_like = ((hsv[..., 2] > 120) & (hsv[..., 1] < 50)).astype(np.uint8)
    _, labels = cv2.connectedComponents(wall_like)
    seeds = set(labels[0, :][wall_like[0, :] > 0]) | set(labels[:y2, 0][wall_like[:y2, 0] > 0]) | set(labels[:y2, -1][wall_like[:y2, -1] > 0])
    wall = np.isin(labels, list(seeds)) & (wall_like > 0)
    if wall.sum() < 0.01 * height * width:
        # Not a bright neutral wall (the generated mascot sits on flat dark purple, 2026-09-29): take the
        # backdrop colour from the top edge and treat pixels close to it, connected to the top or to the
        # sides above the chin, as wall.
        lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
        border = np.concatenate([lab[:6, :].reshape(-1, 3), lab[:y1, :6].reshape(-1, 3), lab[:y1, -6:].reshape(-1, 3)])
        ref = np.median(border, axis=0)
        wall_like = (np.linalg.norm(lab - ref, axis=2) < 18).astype(np.uint8)
        _, labels = cv2.connectedComponents(wall_like)
        seeds = set(labels[0, :][wall_like[0, :] > 0]) | set(labels[:y2, 0][wall_like[:y2, 0] > 0]) | set(labels[:y2, -1][wall_like[:y2, -1] > 0])
        wall = np.isin(labels, list(seeds)) & (wall_like > 0)
    gc = np.full((height, width), cv2.GC_PR_FGD, np.uint8)
    gc[cv2.erode(wall.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0] = cv2.GC_BGD
    gc[wall & (gc != cv2.GC_BGD)] = cv2.GC_PR_BGD
    gc[int(y1 + 0.15 * fh):int(y2 - 0.1 * fh), int(x1 + 0.15 * fw):int(x2 - 0.15 * fw)] = cv2.GC_FGD
    gc[int(height * 0.9):, int(width * 0.3):int(width * 0.7)] = cv2.GC_FGD
    half = cv2.resize(img, (width // 2, height // 2), interpolation=cv2.INTER_AREA)
    mask = cv2.resize(gc, (width // 2, height // 2), interpolation=cv2.INTER_NEAREST)
    bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    cv2.grabCut(half, mask, None, bgd, fgd, 5, cv2.GC_INIT_WITH_MASK)
    fg = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(fg)
    if count > 1:
        fg = np.where(labels == 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA])), 255, 0).astype(np.uint8)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    fg = cv2.resize(fg, (width, height), interpolation=cv2.INTER_LINEAR)
    return np.clip(cv2.GaussianBlur(fg.astype(np.float32) / 255.0, (0, 0), sigmaX=7), 0.0, 1.0)


def find_eyes(img: np.ndarray, face: tuple[int, int, int, int]) -> list[dict[str, float]]:
    """Haar eye boxes inside the upper face, turned into almond-shaped eye openings."""
    y1, y2, x1, x2 = face
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    roi = gray[y1:y1 + (y2 - y1) // 2, x1:x2]
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_eye.xml")
    found: list = []
    for neighbors in (8, 5, 3):
        found = list(cascade.detectMultiScale(roi, scaleFactor=1.05, minNeighbors=neighbors, minSize=((x2 - x1) // 10,) * 2))
        if len(found) >= 2:
            break
    if len(found) < 2:
        raise SystemExit("Could not find both eyes; pass --eye twice (cx,cy,rx,up,lo).")
    boxes = sorted(sorted(found, key=lambda b: b[2] * b[3], reverse=True)[:2], key=lambda b: b[0])
    # Measured on the 2026-09-22 photo with a row profile through each pupil: the opening
    # centre sits at 56% of the box height, half-width is about 41% of the box width, and
    # each lid arc is about 11% of the box width (left eye: opening rows 474-488 at 720 px).
    return [{"cx": x1 + x + w / 2, "cy": y1 + y + 0.56 * h, "rx": 0.41 * w, "up": 0.11 * w, "lo": 0.115 * w, "k": 0.15 * w} for x, y, w, h in boxes]


def close_eyes(img: np.ndarray, eyes: list[dict[str, float]], amount: float) -> np.ndarray:
    """Lower each upper lid by `amount` (0 open, 1 shut). Returns a new image.

    The lid is painted, not stretched: stretching the thin lid band magnified its crease
    highlight into a bright bulb. Each column takes the median colour of the lid skin just
    above the lash line, shaded slightly darker toward the lashes, with a thin lash line at
    the moving edge that tapers to nothing at the eye corners.
    """
    if amount <= 0.0:
        return img
    out = img.astype(np.float32)
    for eye in eyes:
        cx, cy, rx, up, lo, k = (eye[key] for key in ("cx", "cy", "rx", "up", "lo", "k"))
        xa, xb = int(cx - rx - 3), int(cx + rx + 4)
        ya, yb = int(cy - up - k - 3), int(cy + lo + 4)
        ys = np.mgrid[ya:yb, xa:xb][0].astype(np.float32)
        shape = np.sqrt(np.clip(1.0 - ((np.arange(xa, xb, dtype=np.float32) - cx) / rx) ** 2, 0.0, 1.0))
        upper = cy - up * shape                       # upper lash line, per column
        lower = cy + lo * shape                       # lower lid rim, per column
        edge = upper + amount * (lower - upper)       # where the closing lid edge is now
        lid = np.zeros((xb - xa, 3), np.float32)
        for column, x in enumerate(range(xa, xb)):
            top = int(round(upper[column] - k))
            bottom = max(top + 1, int(round(upper[column] - 2)))
            # the band mixes bright lid skin with the crease shadow and lashes; a median lands in
            # the shadow (measured: 78,105,137 against lid skin at about 122,150,182), so take the
            # brighter skin pixels instead
            lid[column] = np.percentile(img[top:bottom, x].reshape(-1, 3).astype(np.float32), 75, axis=0)
        # per-column medians swing with the crease; smooth hard and pull toward one lid tone
        lid = 0.5 * cv2.GaussianBlur(lid[None], (0, 0), sigmaX=max(2.0, rx / 3.0))[0] + 0.5 * np.median(lid, axis=0)[None]
        depth = np.clip((ys - upper[None]) / np.maximum(edge - upper, 1e-3)[None], 0.0, 1.0)
        shading = (0.93 + 0.07 * shape)[None] * (1.0 - 0.12 * depth ** 1.5)   # convex lid, darker at corners and lashes
        # borrow the skin's fine texture from the lid band, stretched to the lid height, high-pass only
        band_top = upper - k
        src_y = band_top[None] + (ys - band_top[None]) * (k / np.maximum(edge - band_top, 1e-3))[None]
        xs_map = np.broadcast_to(np.arange(xa, xb, dtype=np.float32)[None], ys.shape)
        stretched = cv2.remap(img.astype(np.float32), np.ascontiguousarray(xs_map), src_y.astype(np.float32), interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        texture = stretched - cv2.GaussianBlur(stretched, (0, 0), 2.0)
        fill = lid[None] * shading[..., None] + 0.6 * texture
        top_fade = smoothstep(-2.5, 1.0, ys - upper[None])                     # melt into the skin above
        cover = (top_fade * (ys <= edge[None])).astype(np.float32) * np.clip(shape * 3.0, 0.0, 1.0)[None]
        cover = cv2.GaussianBlur(cover, (0, 0), 0.6)
        region = out[ya:yb, xa:xb]
        region = region * (1.0 - cover[..., None]) + fill * cover[..., None]
        lash = np.clip(1.0 - np.abs(ys - edge[None]) / 1.1, 0.0, 1.0) * (0.55 * amount) * (shape ** 1.5)[None]
        region = region * (1.0 - lash[..., None]) + np.array([30.0, 28.0, 32.0], np.float32) * lash[..., None]
        out[ya:yb, xa:xb] = region
    return np.clip(out, 0, 255).astype(np.uint8)


# ------------------------------------------------------------------------------------ motion: blinks, head sway and breathing
BLINK_SHAPE = (0.35, 0.8, 1.0, 0.85, 0.55, 0.25)  # per frame at 25 fps: about 240 ms


def blink_amounts(frames: int, fps: int, times: list[float]) -> np.ndarray:
    amounts = np.zeros(frames, np.float32)
    for when in times:
        start = int(round(when * fps))
        for offset, value in enumerate(BLINK_SHAPE):
            if 0 <= start + offset < frames:
                amounts[start + offset] = max(amounts[start + offset], value)
    return amounts


def head_motion(t: float, sway_deg: float, shift_px: float, nod_px: float, breath_px: float, breath_period: float) -> tuple[float, float, float, float]:
    """Organic motion from sums of slow sines with unrelated periods: (angle rad, dx, dy, lift)."""
    angle = math.radians(sway_deg * (0.55 * math.sin(2 * math.pi * t / 9.7 + 0.3) + 0.30 * math.sin(2 * math.pi * t / 5.3 + 1.7) + 0.15 * math.sin(2 * math.pi * t / 3.1 + 0.9)))
    dx = shift_px * (0.6 * math.sin(2 * math.pi * t / 11.3 + 2.1) + 0.4 * math.sin(2 * math.pi * t / 6.1 + 0.4))
    dy = nod_px * math.sin(2 * math.pi * t / 7.9 + 1.2)
    lift = breath_px * (0.5 - 0.5 * math.cos(2 * math.pi * t / breath_period))
    return angle, dx, dy, lift


# ------------------------------------------------------------------------------------ command line
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--image", required=True, type=Path, help="clean still (no watermark)")
    parser.add_argument("--face", help="y1,y2,x1,x2 face box in the still's own pixels (upstream coords.pkl order)")
    parser.add_argument("--detect", action="store_true", help="find the face automatically and crop to a portrait around it")
    parser.add_argument("--avatar-id", default="idle_avatar", help="backend avatar folder to write (upstream/data/avatars/<id>)")
    parser.add_argument("--width", type=int, default=720)
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--fps", type=int, default=25)
    parser.add_argument("--blinks", default="", help="blink start times in seconds, for example 2.0,6.3,6.68 (two close together make a double blink); "
                        "none by default: painted lids look wrong on photoreal faces")
    parser.add_argument("--sway-deg", type=float, default=0.9)
    parser.add_argument("--shift-px", type=float, default=2.2)
    parser.add_argument("--nod-px", type=float, default=1.0)
    parser.add_argument("--breath-px", type=float, default=1.6)
    parser.add_argument("--breath-period", type=float, default=4.2)
    parser.add_argument("--eye", action="append", default=[], help="override: cx,cy,rx,up,lo in output pixels (give twice)")
    parser.add_argument("--face-size", type=int, default=256, help="face crop size; 256 for wav2lip256")
    parser.add_argument("--preview", type=Path, help="optional MP4 preview of the loop, played forward then back")
    parser.add_argument("--debug-dir", type=Path, help="optional folder for mask, eye overlay and blink strip")
    args = parser.parse_args()

    source = cv2.imread(str(args.image))
    if source is None:
        raise SystemExit(f"Could not read {args.image}")
    if args.detect:
        source, source_face = portrait_crop(source, detect_face(source))
    elif args.face:
        source_face = tuple(int(float(v)) for v in args.face.split(","))
    else:
        raise SystemExit("Pass --face y1,y2,x1,x2 or --detect.")
    scale = args.width / source.shape[1]
    base = cv2.resize(source, (args.width, int(round(source.shape[0] * scale / 2)) * 2), interpolation=cv2.INTER_AREA)
    height, width = base.shape[:2]
    y1, y2, x1, x2 = (int(round(v * scale)) for v in source_face)
    face = (y1, y2, x1, x2)
    fh = y2 - y1

    eyes = [dict(zip(("cx", "cy", "rx", "up", "lo"), map(float, spec.split(",")))) for spec in args.eye]
    for eye in eyes:
        eye["k"] = 0.34 * eye["rx"]
    if len(eyes) != 2:
        try:
            eyes = find_eyes(base, face)
        except SystemExit as exc:  # glasses or lighting can hide the eyes: keep the motion, skip the blinks
            print(f"warning: {exc}; building without blinks")
            eyes = []

    mask = person_mask(base, face)
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
    chin = float(y2)
    head_weight = mask * (1.0 - smoothstep(chin + 0.05 * fh, chin + 0.65 * fh, ys))
    breath_weight = mask * smoothstep(float(height), chin + 0.35 * fh, ys)
    pivot = ((x1 + x2) / 2.0, chin + 0.1 * fh)

    frames = int(round(args.seconds * args.fps))
    amounts = blink_amounts(frames, args.fps, [float(v) for v in args.blinks.split(",") if v.strip()])
    closed_cache: dict[float, np.ndarray] = {}

    out_dir = ROOT / "upstream" / "data" / "avatars" / args.avatar_id
    full_dir, face_dir = out_dir / "full_imgs", out_dir / "face_imgs"
    for folder in (full_dir, face_dir):
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("*.png"):
            old.unlink()

    coords: list[tuple[int, int, int, int]] = []
    rendered: list[np.ndarray] = []
    corners = np.array([[x1, y1], [x2, y1], [x1, y2], [x2, y2]], np.float32)
    for index in range(frames):
        t = index / args.fps
        amount = round(float(amounts[index]), 3)
        if amount not in closed_cache:
            closed_cache[amount] = close_eyes(base, eyes, amount)
        still = closed_cache[amount]
        angle, dx, dy, lift = head_motion(t, args.sway_deg, args.shift_px, args.nod_px, args.breath_px, args.breath_period)
        cos_a, sin_a = math.cos(angle), math.sin(angle)
        # forward head motion of each pixel, scaled by how much of the head that pixel is
        rel_x, rel_y = xs - pivot[0], ys - pivot[1]
        move_x = (cos_a * rel_x - sin_a * rel_y + pivot[0] + dx) - xs
        move_y = (sin_a * rel_x + cos_a * rel_y + pivot[1] + dy) - ys
        disp_x = head_weight * move_x
        disp_y = head_weight * move_y - breath_weight * lift
        frame = cv2.remap(still, xs - disp_x, ys - disp_y, interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        # the face box rides the same motion (weights are 1 across the face)
        moved = np.stack([cos_a * (corners[:, 0] - pivot[0]) - sin_a * (corners[:, 1] - pivot[1]) + pivot[0] + dx,
                          sin_a * (corners[:, 0] - pivot[0]) + cos_a * (corners[:, 1] - pivot[1]) + pivot[1] + dy - lift], axis=1)
        fx1, fy1 = np.floor(moved.min(axis=0)).astype(int)
        fx2, fy2 = np.ceil(moved.max(axis=0)).astype(int)
        fx1, fy1, fx2, fy2 = max(0, fx1), max(0, fy1), min(width, fx2), min(height, fy2)
        coords.append((int(fy1), int(fy2), int(fx1), int(fx2)))
        cv2.imwrite(str(full_dir / f"{index:08d}.png"), frame, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        crop = cv2.resize(frame[fy1:fy2, fx1:fx2], (args.face_size, args.face_size))
        cv2.imwrite(str(face_dir / f"{index:08d}.png"), crop, [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if args.preview:
            rendered.append(frame)
    with (out_dir / "coords.pkl").open("wb") as handle:
        pickle.dump(coords, handle)

    if args.debug_dir:
        args.debug_dir.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(args.debug_dir / "mask.png"), (mask * 255).astype(np.uint8))
        overlay = base.copy()
        for eye in eyes:
            for sign, arc in ((-1, eye["up"]), (1, eye["lo"])):
                pts = [(int(eye["cx"] + eye["rx"] * u), int(eye["cy"] + sign * arc * math.sqrt(max(0.0, 1 - u * u)))) for u in np.linspace(-1, 1, 30)]
                cv2.polylines(overlay, [np.array(pts, np.int32)], False, (0, 0, 255), 1)
        cv2.imwrite(str(args.debug_dir / "eyes.png"), overlay[int(y1 + 0.2 * fh):int(y1 + 0.45 * fh), x1:x2])
        strip = [close_eyes(base, eyes, a)[int(y1 + 0.22 * fh):int(y1 + 0.42 * fh), x1:x2] for a in (0.0, 0.35, 0.8, 1.0)]
        cv2.imwrite(str(args.debug_dir / "blink-strip.png"), cv2.resize(np.vstack(strip), None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
        # the same frames at true size, whole face, the way a viewer actually sees them
        faces = [close_eyes(base, eyes, a)[max(0, int(y1 - 0.2 * fh)):int(y2 + 0.05 * fh), max(0, int(x1 - 0.15 * (x2 - x1))):int(x2 + 0.15 * (x2 - x1))] for a in (0.0, 0.8, 1.0)]
        cv2.imwrite(str(args.debug_dir / "blink-actual-size.png"), np.hstack(faces))

    if args.preview:
        args.preview.parent.mkdir(parents=True, exist_ok=True)
        writer = cv2.VideoWriter(str(args.preview), cv2.VideoWriter_fourcc(*"mp4v"), args.fps, (width, height))
        for frame in rendered + rendered[::-1]:
            writer.write(frame)
        writer.release()

    print(f"{args.avatar_id}: {frames} frames at {width}x{height}, {int((amounts > 0).sum())} blink frames, eyes {[(round(e['cx']), round(e['cy'])) for e in eyes]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
