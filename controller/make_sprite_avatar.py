#!/usr/bin/env python3
"""Turn one photo into a 2D animated sprite pack (a drawn-style character, not a photo).

Steps:
1. Find the face (the same upstream S3FD detector the lip-sync builder uses, or a manual
   --face box) and crop a 3:4 head-and-shoulders portrait around it.
2. Cut the person out of the background with GrabCut seeded from the face box.
3. Stylize to a flat 2D look: mean-shift and bilateral smoothing, k-means colour
   quantization (about 10 colours), dark lines where flat regions meet, and a heavy
   silhouette outline.
4. Paint the moving parts on the flat image (lids for blinks, a mouth opening with a lip rim
   per mouth shape, a small gaze shift) and warp the head and shoulders for breathing, nods
   and tilts.

Output folder (default runtime/avatars/<id>/sprite/, off any synced folder):
  sheet.png    every frame on one transparent sheet
  sprite.json  frame rectangles and named animations (fps, loop, optional next)
  preview.png  the neutral frame, for avatar cards

Runs in the backend venv (opencv, numpy, torch). Coordinates given on the command line
are in the source photo's own pixels.

Status: superseded on 2026-09-28 by make_pixel_avatar.py as the main 2D avatar. catalog.build_avatar
still starts this file (upstream/.venv python) for avatars whose render is "sprite", and
make_pixel_avatar.py imports its person_mask(), so keep the name.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_idle_avatar import detect_face, find_eyes, portrait_crop, smoothstep  # noqa: E402

FRAME_W, FRAME_H = 384, 512
WORK = 2                                   # everything is drawn at 2x, then downsampled for clean lines
OUTLINE = np.array([34, 16, 28], np.float32)  # BGR, a purple-black ink


def log(message: str) -> None:
    print(message, flush=True)


# ---------------------------------------------------------------------------------- geometry
def parse_floats(text: str, count: int, label: str) -> list[float]:
    try:
        values = [float(v) for v in text.split(",")]
    except ValueError:
        values = []
    if len(values) != count:
        raise SystemExit(f"{label} needs {count} comma separated numbers, got '{text}'.")
    return values


def locate_face(source: np.ndarray, manual: str | None) -> tuple[int, int, int, int]:
    """Face box (y1, y2, x1, x2) in source pixels."""
    if manual:
        x, y, w, h = parse_floats(manual, 4, "--face x,y,w,h")
        if w <= 4 or h <= 4:
            raise SystemExit("--face box is too small.")
        return int(y), int(y + h), int(x), int(x + w)
    try:
        return detect_face(source)
    except SystemExit as exc:
        log("hint: for a mascot or drawing, mark the face by hand with --face x,y,w,h")
        raise SystemExit(str(exc)) from None


def person_mask(img: np.ndarray, face: tuple[int, int, int, int]) -> np.ndarray:
    """Hard-ish foreground mask (float 0..1) from GrabCut seeded around the face box."""
    height, width = img.shape[:2]
    y1, y2, x1, x2 = face
    fw, fh = x2 - x1, y2 - y1
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    gc = np.full((height, width), cv2.GC_PR_BGD, np.uint8)
    # probably the person: an oval around the head, and a trapezoid body under the chin
    cv2.ellipse(gc, (int(cx), int(cy - 0.08 * fh)), (int(0.78 * fw), int(0.82 * fh)), 0, 0, 360, int(cv2.GC_PR_FGD), -1)
    neck_y = int(y2 - 0.05 * fh)
    body = np.array([[x1 - 0.1 * fw, neck_y], [x2 + 0.1 * fw, neck_y], [width + 0.2 * width, height], [-0.2 * width, height]], np.int32)
    cv2.fillPoly(gc, [body], int(cv2.GC_PR_FGD))
    # surely the person: the face core and the middle of the chest at the bottom edge
    gc[int(y1 + 0.18 * fh):int(y2 - 0.12 * fh), int(x1 + 0.18 * fw):int(x2 - 0.18 * fw)] = cv2.GC_FGD
    gc[int(height * 0.9):, int(width * 0.35):int(width * 0.65)] = cv2.GC_FGD
    # surely background: a thin strip along the top, and the side edges above the shoulders
    strip = max(3, int(0.025 * width))
    gc[:strip, :] = cv2.GC_BGD
    side_bottom = max(strip, int(y1 + 0.35 * fh))
    gc[:side_bottom, :strip] = cv2.GC_BGD
    gc[:side_bottom, -strip:] = cv2.GC_BGD
    # wall colour: pixels that match the strips and connect to the frame edge are background too
    # (a plain seed left the wall beside sloping shoulders inside the person)
    lab = cv2.cvtColor(cv2.GaussianBlur(img, (0, 0), 2), cv2.COLOR_BGR2LAB).astype(np.float32)
    seed = np.zeros((height, width), bool)
    seed[:strip, :] = True
    seed[:side_bottom, :strip] = True
    seed[:side_bottom, -strip:] = True
    wall = lab[seed]
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, _, wall_colors = cv2.kmeans(wall[:: max(1, len(wall) // 5000)].copy(), 3, None, criteria, 2, cv2.KMEANS_PP_CENTERS)
    dist = np.min(np.stack([np.linalg.norm(lab - c[None, None], axis=2) for c in wall_colors]), axis=0)
    # below the chin, trust wall colour only when the clothes look nothing like the wall (Duke Dog's
    # purple jacket is the same colour as his purple backdrop, and colour alone would cut it away)
    chest = lab[int(height * 0.9):, int(width * 0.35):int(width * 0.65)].reshape(-1, 3)
    chest_gap = float(np.min([np.linalg.norm(np.median(chest, axis=0) - c) for c in wall_colors]))
    region = np.ones((height, width), bool)
    if chest_gap < 30.0:
        region[int(y2):, :] = False
    for limit, value in ((22.0, cv2.GC_PR_BGD), (11.0, cv2.GC_BGD)):
        near = ((dist < limit) & region).astype(np.uint8)
        _, comp = cv2.connectedComponents(near)
        edge_ids = set(np.unique(comp[seed & (near > 0)])) - {0}
        wall_like = np.isin(comp, list(edge_ids)) & (gc != cv2.GC_FGD)
        gc[wall_like] = value
    # pockets of wall enclosed by the neck and shoulders do not touch the edge but match it closely
    gc[(dist < 12.0) & region & (gc == cv2.GC_PR_FGD)] = cv2.GC_PR_BGD
    half = cv2.resize(img, (width // 2, height // 2), interpolation=cv2.INTER_AREA)
    mask = cv2.resize(gc, (width // 2, height // 2), interpolation=cv2.INTER_NEAREST)
    bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    cv2.grabCut(half, mask, None, bgd, fgd, 6, cv2.GC_INIT_WITH_MASK)
    fg = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(fg)
    if count > 1:
        fg = np.where(labels == 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA])), 255, 0).astype(np.uint8)
    # fill holes (anything not reachable from the border is inside the person)
    flood = cv2.copyMakeBorder(255 - fg, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=255)
    cv2.floodFill(flood, None, (0, 0), 0)
    holes = flood[1:-1, 1:-1]
    count, comp, stats, _ = cv2.connectedComponentsWithStats(holes)
    small = np.zeros(count, bool)
    small[1:] = stats[1:, cv2.CC_STAT_AREA] < 0.0005 * holes.size  # only pinholes; real wall pockets stay out
    fg = np.maximum(fg, np.where(small[comp], 255, 0).astype(np.uint8))
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    fg = cv2.resize(fg, (width, height), interpolation=cv2.INTER_LINEAR)
    fg = cv2.GaussianBlur(fg, (0, 0), 2.5)
    return (fg > 127).astype(np.float32)


# ---------------------------------------------------------------------------------- stylize
def merge_small_regions(labels: np.ndarray, inside: np.ndarray, min_area: int) -> np.ndarray:
    """Fold colour islands smaller than `min_area` into the label that surrounds them most."""
    out = labels.copy()
    kernel = np.ones((3, 3), np.uint8)
    for _ in range(2):
        changed = False
        for value in np.unique(out[inside]):
            region = ((out == value) & inside).astype(np.uint8)
            count, comp, stats, _ = cv2.connectedComponentsWithStats(region, connectivity=4)
            for index in range(1, count):
                x, y, w, h, area = stats[index]
                if area >= min_area:
                    continue
                xa, ya, xb, yb = max(0, x - 2), max(0, y - 2), min(out.shape[1], x + w + 2), min(out.shape[0], y + h + 2)
                piece = (comp[ya:yb, xa:xb] == index).astype(np.uint8)
                ring = (cv2.dilate(piece, kernel) > 0) & (piece == 0)
                around = out[ya:yb, xa:xb][ring]
                if around.size:
                    out[ya:yb, xa:xb][piece > 0] = np.bincount(around).argmax()
                    changed = True
        if not changed:
            break
    return out


def stylize(img: np.ndarray, mask: np.ndarray, colors: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Flat colours plus ink lines. Returns (bgr float, alpha float, palette lab)."""
    height, width = img.shape[:2]
    smooth = cv2.pyrMeanShiftFiltering(img, sp=14, sr=28)
    for _ in range(3):
        smooth = cv2.bilateralFilter(smooth, 9, 30, 7)
    lab = cv2.cvtColor(smooth, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
    inside = mask.reshape(-1) > 0.5
    samples = lab[inside]
    if len(samples) < colors * 20:
        raise SystemExit("The person cut-out is too small to stylize; check the face box.")
    rng = np.random.default_rng(7)
    pick = samples[rng.choice(len(samples), size=min(60000, len(samples)), replace=False)]
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 40, 0.5)
    cv2.setRNGSeed(7)
    _, _, centers = cv2.kmeans(pick, colors, None, criteria, 4, cv2.KMEANS_PP_CENTERS)
    centers = centers[np.argsort(centers[:, 0])]  # dark to light, so a median on labels stays sensible
    labels = np.empty(len(lab), np.uint8)
    for start in range(0, len(lab), 200000):
        chunk = lab[start:start + 200000]
        labels[start:start + 200000] = np.argmin(((chunk[:, None, :] - centers[None]) ** 2).sum(-1), axis=1)
    labels = labels.reshape(height, width)
    for size in (5, 7, 7):
        labels = cv2.medianBlur(labels, size)
    labels = merge_small_regions(labels, mask > 0.5, int(0.0005 * height * width))
    # a touch more saturation reads as paint rather than photo
    palette = centers.copy()
    palette[:, 1:] = 128 + (palette[:, 1:] - 128) * 1.18
    palette = np.clip(palette, 0, 255)
    flat_lab = palette[labels].astype(np.uint8)
    flat = cv2.cvtColor(flat_lab, cv2.COLOR_LAB2BGR).astype(np.float32)

    # ink: where two flat regions of clearly different lightness meet, plus strong photo edges
    light = palette[labels][..., 0]
    step = np.zeros_like(light)
    step[:, :-1] = np.maximum(step[:, :-1], np.abs(light[:, 1:] - light[:, :-1]))
    step[:-1, :] = np.maximum(step[:-1, :], np.abs(light[1:, :] - light[:-1, :]))
    region_lines = (step > 30).astype(np.uint8)
    gray = cv2.cvtColor(smooth, cv2.COLOR_BGR2GRAY)
    canny = cv2.Canny(cv2.GaussianBlur(gray, (0, 0), 2.0), 70, 170)
    count, comp, stats, _ = cv2.connectedComponentsWithStats(canny, connectivity=8)
    keep = np.zeros(count, bool)
    keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= 60 * WORK // 2
    detail = keep[comp].astype(np.uint8)
    lines = np.maximum(region_lines, detail)
    lines = cv2.dilate(lines, np.ones((2, 2), np.uint8))
    inner = cv2.erode((mask > 0.5).astype(np.uint8), np.ones((3, 3), np.uint8))
    lines = lines * inner
    ink = cv2.GaussianBlur(lines.astype(np.float32), (0, 0), 0.7)
    ink = np.clip(ink * 1.6, 0, 0.92)
    flat = flat * (1 - ink[..., None]) + OUTLINE[None, None] * ink[..., None]

    # silhouette: a thick outline just outside the cut-out
    body = (mask > 0.5).astype(np.uint8)
    grown = cv2.dilate(body, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (4 * WORK + 1, 4 * WORK + 1)))
    ring = (grown > 0) & (cv2.erode(body, np.ones((3, 3), np.uint8)) == 0)
    flat[ring] = OUTLINE
    alpha = cv2.GaussianBlur(grown.astype(np.float32), (0, 0), 0.8)
    return flat, np.clip(alpha, 0, 1), palette


def nearest_palette_bgr(bgr: np.ndarray, palette_lab: np.ndarray) -> np.ndarray:
    lab = cv2.cvtColor(np.uint8([[np.clip(bgr, 0, 255)]]), cv2.COLOR_BGR2LAB)[0, 0].astype(np.float32)
    best = palette_lab[int(np.argmin(((palette_lab - lab) ** 2).sum(-1)))]
    return cv2.cvtColor(np.uint8([[best]]), cv2.COLOR_LAB2BGR)[0, 0].astype(np.float32)


def band_median(img: np.ndarray, alpha: np.ndarray, y0: float, y1: float, x0: float, x1: float) -> np.ndarray | None:
    h, w = img.shape[:2]
    ya, yb = int(max(0, y0)), int(min(h, max(y0 + 1, y1)))
    xa, xb = int(max(0, x0)), int(min(w, max(x0 + 1, x1)))
    patch = img[ya:yb, xa:xb].reshape(-1, 3)
    keep = alpha[ya:yb, xa:xb].reshape(-1) > 0.5
    if keep.sum() < 4:
        return None
    patch = patch[keep]
    lum = patch.mean(axis=1)
    bright = patch[lum >= np.percentile(lum, 35)]  # skip ink lines in the band
    return np.median(bright if len(bright) else patch, axis=0)


# ---------------------------------------------------------------------------------- features
def estimate_eyes(face: tuple[int, int, int, int]) -> list[dict[str, float]]:
    y1, y2, x1, x2 = face
    fw, fh = x2 - x1, y2 - y1
    return [{"cx": x1 + fx * fw, "cy": y1 + 0.40 * fh, "rx": 0.10 * fw, "up": 0.045 * fw, "lo": 0.045 * fw} for fx in (0.31, 0.69)]


def refine_mouth_y(gray: np.ndarray, cx: float, cy: float, width: float, span: float) -> float:
    """The lip line is the darkest row near the estimate."""
    ya, yb = int(max(0, cy - span)), int(min(gray.shape[0], cy + span))
    xa, xb = int(max(0, cx - width / 4)), int(min(gray.shape[1], cx + width / 4))
    if yb - ya < 5 or xb - xa < 3:
        return cy
    rows = cv2.GaussianBlur(gray[ya:yb, xa:xb].astype(np.float32), (0, 0), 1.5).mean(axis=1)
    weights = 1.0 + 0.6 * (np.abs(np.arange(ya, yb) - cy) / span)  # prefer rows near the estimate
    return float(ya + int(np.argmin(rows * weights)))


def refine_lips(photo: np.ndarray, mouth: dict[str, float]) -> dict[str, float]:
    """Centre and width of the lips from their redness (Lab a) against the skin around them."""
    w = mouth["w"]
    ya, yb = int(max(0, mouth["cy"] - 0.12 * w)), int(min(photo.shape[0], mouth["cy"] + 0.12 * w))
    xa, xb = int(max(0, mouth["cx"] - 0.75 * w)), int(min(photo.shape[1], mouth["cx"] + 0.75 * w))
    if yb - ya < 3 or xb - xa < 6:
        return {}
    a = cv2.cvtColor(photo[ya:yb, xa:xb], cv2.COLOR_BGR2LAB)[..., 1].astype(np.float32)
    score = a - np.median(a)
    ys_, xs_ = np.nonzero(score > 7)
    if len(xs_) < 30:
        return {}
    left, right = np.percentile(xs_, 5), np.percentile(xs_, 95)
    width = float(np.clip((right - left) * 1.05, 0.6 * w, 1.4 * w))
    return {"cx": float(xa + (left + right) / 2), "cy": float(ya + np.median(ys_)), "w": width}


# ---------------------------------------------------------------------------------- painting
def ellipse_mask(shape: tuple[int, int], cx: float, cy: float, ax: float, ay: float) -> np.ndarray:
    ys, xs = np.mgrid[0:shape[0], 0:shape[1]].astype(np.float32)
    d = ((xs - cx) / max(ax, 1e-3)) ** 2 + ((ys - cy) / max(ay, 1e-3)) ** 2
    return np.clip((1.0 - d) * max(ax, ay) / 1.5, 0, 1)  # about a 1.5 px soft edge


def blend(img: np.ndarray, cover: np.ndarray, color: np.ndarray) -> None:
    img[..., :3] = img[..., :3] * (1 - cover[..., None]) + color[None, None] * cover[..., None]


def paint_lids(img: np.ndarray, eyes: list[dict[str, float]], amount: float) -> None:
    """Lower each upper lid to `amount` (0 open, 1 shut) in the eye's lid colour, with a lash line."""
    h, w = img.shape[:2]
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    for eye in eyes:
        cx, cy, ax, ay, lid = eye["cx"], eye["cy"], eye["ax"], eye["ay"], eye["lid"]
        inside = ellipse_mask((h, w), cx, cy, ax, ay)
        top = cy - ay
        edge = top + amount * 2 * ay
        cover = inside * np.clip((edge - ys) + 0.5, 0, 1)
        blend(img, cover, lid)
        u = np.clip((xs - cx) / ax, -1, 1)
        if amount >= 0.99:
            curve = cy + 0.28 * ay * (1 - u ** 2)      # closed: a soft downward arc
        else:
            curve = np.full_like(xs, edge)             # half: the lid's straight edge
        span = np.clip(1.15 - np.abs((xs - cx) / (ax * 0.98)), 0, 1)
        # a half lid's lash stays inside the eye; a shut eye's arc may dip just below the opening
        within = (np.abs(xs - cx) < ax * 1.02) if amount >= 0.99 else (inside > 0.02)
        lash = np.clip(1.6 * WORK - np.abs(ys - curve), 0, 1) * np.clip(span * 4, 0, 1) * within
        blend(img, lash * 0.95, OUTLINE)


def shift_gaze(img: np.ndarray, eyes: list[dict[str, float]], gx: float, gy: float) -> None:
    """Slide the eye contents inside each eye opening; the uncovered part takes the sclera colour."""
    h, w = img.shape[:2]
    for eye in eyes:
        cx, cy, ax, ay = eye["cx"], eye["cy"], eye["iax"], eye["iay"]
        dx, dy = gx * ax * 0.38, gy * ay * 0.42
        xa, xb = int(max(0, cx - ax - 2)), int(min(w, cx + ax + 3))
        ya, yb = int(max(0, cy - ay - 2)), int(min(h, cy + ay + 3))
        patch = img[ya:yb, xa:xb, :3].copy()
        moved = cv2.warpAffine(patch, np.float32([[1, 0, dx], [0, 1, dy]]), (xb - xa, yb - ya), borderMode=cv2.BORDER_REPLICATE)
        pys, pxs = np.mgrid[ya:yb, xa:xb].astype(np.float32)
        inside = ((pxs - cx) / ax) ** 2 + ((pys - cy) / ay) ** 2 <= 1.0
        source_inside = ((pxs - dx - cx) / ax) ** 2 + ((pys - dy - cy) / ay) ** 2 <= 1.0
        result = patch.copy()
        result[inside & source_inside] = moved[inside & source_inside]
        result[inside & ~source_inside] = eye["sclera"]
        img[ya:yb, xa:xb, :3] = result


MOUTHS = {  # (width, height) of the opening as fractions of the mouth width
    "closed": None,
    "slight": (0.46, 0.13),
    "open": (0.56, 0.34),
    "wide": (0.80, 0.25),
    "round": (0.34, 0.36),
}


def jaw_drop(img: np.ndarray, mouth: dict[str, float], face: tuple[int, int, int, int], drop: float) -> np.ndarray:
    if drop <= 0.3:
        return img
    h, w = img.shape[:2]
    y1, y2, x1, x2 = face
    fw, fh = x2 - x1, y2 - y1
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    my, mx = mouth["cy"], mouth["cx"]
    vertical = smoothstep(my - 0.02 * fh, my + 0.10 * fh, ys) * (1 - smoothstep(y2 + 0.05 * fh, y2 + 0.45 * fh, ys))
    horizontal = 1 - smoothstep(0.42 * fw, 0.62 * fw, np.abs(xs - mx))
    map_y = ys - drop * vertical * horizontal
    return cv2.remap(img, xs, map_y, interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))


def paint_mouth(img: np.ndarray, mouth: dict[str, float], shape: str) -> None:
    size = MOUTHS[shape]
    if size is None:
        return
    h, w = img.shape[:2]
    mw = mouth["w"]
    ax, ay = size[0] * mw / 2, size[1] * mw / 2
    cx, cy = mouth["cx"], mouth["cy"] + ay * 0.3
    rim = max(2.0 * WORK, 0.07 * mw)
    blend(img, ellipse_mask((h, w), cx, cy, ax + rim + 1.4 * WORK, ay + rim + 1.4 * WORK), OUTLINE)
    blend(img, ellipse_mask((h, w), cx, cy, ax + rim, ay + rim), mouth["lip"])
    blend(img, ellipse_mask((h, w), cx, cy, ax + 1.0 * WORK, ay + 1.0 * WORK), OUTLINE)
    inner = ellipse_mask((h, w), cx, cy, ax, ay)
    blend(img, inner, np.array([40, 22, 58], np.float32))           # the dark opening
    ys = np.mgrid[0:h, 0:w][0].astype(np.float32)
    if ay > 0.1 * mw:
        teeth = inner * np.clip((cy - ay + 0.30 * ay) - ys, 0, 1)
        blend(img, teeth, np.array([236, 240, 244], np.float32))
        tongue = ellipse_mask((h, w), cx, cy + ay * 0.78, ax * 0.62, ay * 0.45) * inner
        blend(img, tongue, np.array([112, 96, 206], np.float32))


def thought_dots(img: np.ndarray, anchor: tuple[float, float], unit: float, count: int) -> None:
    h, w = img.shape[:2]
    for index in range(count):
        radius = unit * (0.55 + 0.25 * index)
        x = anchor[0] + index * unit * 1.7
        y = anchor[1] - index * unit * 1.5
        blend(img, ellipse_mask((h, w), x, y, radius + 1.4 * WORK, radius + 1.4 * WORK), OUTLINE)
        blend(img, ellipse_mask((h, w), x, y, radius, radius), np.array([119, 182, 203], np.float32))  # JMU gold, BGR
        cover = ellipse_mask((h, w), x, y, radius + 1.4 * WORK, radius + 1.4 * WORK)
        img[..., 3] = np.maximum(img[..., 3], cover)


def dots_anchor(alpha: np.ndarray, face: tuple[int, int, int, int]) -> tuple[float, float, float]:
    """An empty spot beside the head for the thinking dots: (x, y, unit)."""
    h, w = alpha.shape
    y1, y2, x1, x2 = face
    unit = max(5.0 * WORK, 0.045 * (x2 - x1))
    best, best_cost = (w - 5.5 * unit, 1.5 * unit + 3 * unit), None
    for fy in np.linspace(0.08, 0.35, 8):
        for fx in np.linspace(0.62, 0.86, 7):
            x, y = fx * w, fy * h
            box = alpha[int(max(0, y - 4 * unit)):int(min(h, y + unit)), int(max(0, x - unit)):int(min(w, x + 5 * unit))]
            cost = float(box.mean()) if box.size else 1.0
            cost += 0.02 * abs(fy - 0.18)
            if best_cost is None or cost < best_cost:
                best, best_cost = (x, y), cost
    return best[0], best[1], unit


# ---------------------------------------------------------------------------------- frames
class Rig:
    def __init__(self, base: np.ndarray, face: tuple[int, int, int, int], eyes: list[dict[str, float]], mouth: dict[str, float]) -> None:
        self.base, self.face, self.eyes, self.mouth = base, face, eyes, mouth
        h, w = base.shape[:2]
        self.h, self.w = h, w
        y1, y2, x1, x2 = face
        self.fh, self.fw = y2 - y1, x2 - x1
        self.ys, self.xs = np.mgrid[0:h, 0:w].astype(np.float32)
        chin = float(y2)
        self.head_weight = 1.0 - smoothstep(chin + 0.02 * self.fh, chin + 0.55 * self.fh, self.ys)
        self.body_weight = smoothstep(float(h) - 1, chin + 0.2 * self.fh, self.ys)  # 0 at the bottom edge, 1 from the neck up
        self.pivot = ((x1 + x2) / 2.0, chin + 0.12 * self.fh)
        self.anchor = dots_anchor(base[..., 3], face)

    def render(self, blink: float = 0.0, mouth: str = "closed", gaze: tuple[float, float] = (0.0, 0.0), angle_deg: float = 0.0,
               head_dx: float = 0.0, head_dy: float = 0.0, squash: float = 0.0, lift: float = 0.0, widen: float = 0.0, dots: int = 0) -> np.ndarray:
        img = self.base.copy()
        size = MOUTHS[mouth]
        if size is not None:
            # wipe the drawn closed lips first, so the open mouth does not show a second pair behind it
            m = self.mouth
            if m.get("wipe"):
                blend(img, ellipse_mask((self.h, self.w), m["cx"], m["cy"], 0.64 * m["w"], 0.22 * m["w"]), m["skin"])
            img = jaw_drop(img, self.mouth, self.face, size[1] * self.mouth["w"] * 0.45)
            paint_mouth(img, self.mouth, mouth)
        if gaze != (0.0, 0.0) and self.eyes:
            shift_gaze(img, self.eyes, *gaze)
        if blink > 0 and self.eyes:
            paint_lids(img, self.eyes, blink)
        if any(abs(v) > 1e-4 for v in (angle_deg, head_dx, head_dy, squash, lift, widen)):
            a = math.radians(angle_deg)
            px, py = self.pivot
            rx, ry = self.xs - px, self.ys - py
            fx = (math.cos(a) * rx - math.sin(a) * ry) + px + head_dx
            fy = (math.sin(a) * rx + math.cos(a) * ry) * (1 - squash) + py + head_dy
            move_x = (fx - self.xs) * self.head_weight + widen * (self.xs - px) * self.body_weight * (1 - self.head_weight)
            move_y = (fy - self.ys) * self.head_weight - lift * self.body_weight
            img = cv2.remap(img, self.xs - move_x, self.ys - move_y, interpolation=cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
        if dots:
            thought_dots(img, (self.anchor[0], self.anchor[1]), self.anchor[2], dots)
        return img


def to_frame(img: np.ndarray) -> np.ndarray:
    """2x float BGRA (alpha 0..1) to a 1x uint8 BGRA frame, resized with premultiplied alpha."""
    alpha = np.clip(img[..., 3:4], 0, 1)
    premul = np.concatenate([img[..., :3] * alpha, alpha], axis=2).astype(np.float32)
    small = cv2.resize(premul, (FRAME_W, FRAME_H), interpolation=cv2.INTER_AREA)
    a = small[..., 3:4]
    color = np.where(a > 1e-4, small[..., :3] / np.maximum(a, 1e-4), 0)
    return np.concatenate([np.clip(color, 0, 255), np.clip(a * 255, 0, 255)], axis=2).astype(np.uint8)


def contact_sheet(frames: list[tuple[str, np.ndarray]], path: Path, columns: int = 8) -> None:
    cell_w, cell_h = FRAME_W // 2, FRAME_H // 2 + 22
    rows = math.ceil(len(frames) / columns)
    sheet = np.zeros((rows * cell_h, columns * cell_w, 3), np.uint8)
    tile = 12
    ys, xs = np.mgrid[0:FRAME_H // 2, 0:FRAME_W // 2]
    checker = np.where(((ys // tile + xs // tile) % 2)[..., None] == 0, np.uint8([58, 40, 52]), np.uint8([40, 26, 36]))
    for index, (name, frame) in enumerate(frames):
        r, c = divmod(index, columns)
        small = cv2.resize(frame, (FRAME_W // 2, FRAME_H // 2), interpolation=cv2.INTER_AREA).astype(np.float32)
        a = small[..., 3:4] / 255.0
        cell = (small[..., :3] * a + checker * (1 - a)).astype(np.uint8)
        y0, x0 = r * cell_h, c * cell_w
        sheet[y0:y0 + FRAME_H // 2, x0:x0 + cell_w] = cell
        cv2.putText(sheet, f"{index} {name}", (x0 + 4, y0 + FRAME_H // 2 + 16), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (220, 230, 240), 1, cv2.LINE_AA)
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), sheet)


# ---------------------------------------------------------------------------------- main
def main() -> int:
    parser = argparse.ArgumentParser(description="Build a 2D animated sprite pack from one photo.")
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--avatar-id", required=True)
    parser.add_argument("--out", type=Path, help="output folder (default runtime/avatars/<id>/sprite)")
    parser.add_argument("--face", help="manual face box x,y,w,h in the photo's pixels, used when detection fails (a mascot, a drawing)")
    parser.add_argument("--eye", action="append", default=[], help="manual eye cx,cy,r in the photo's pixels; give twice")
    parser.add_argument("--mouth", help="manual mouth cx,cy,width in the photo's pixels")
    parser.add_argument("--wipe-lips", action="store_true", help="paint over the closed lips before drawing an open mouth (on by default when the mouth is found automatically)")
    parser.add_argument("--colors", type=int, default=10, help="flat colours in the palette (8 to 12 looks drawn)")
    parser.add_argument("--contact", type=Path, help="optional labelled contact sheet of every frame")
    args = parser.parse_args()

    if not 4 <= args.colors <= 16:
        raise SystemExit("--colors must be between 4 and 16.")
    source = cv2.imread(str(args.image), cv2.IMREAD_COLOR)
    if source is None:
        raise SystemExit(f"Could not read the photo {args.image}.")
    face_src = locate_face(source, args.face)
    crop, face_crop = portrait_crop(source, face_src)
    top, left = face_src[0] - face_crop[0], face_src[2] - face_crop[2]
    work_w, work_h = FRAME_W * WORK, FRAME_H * WORK
    sx, sy = work_w / crop.shape[1], work_h / crop.shape[0]
    photo = cv2.resize(crop, (work_w, work_h), interpolation=cv2.INTER_AREA if sx < 1 else cv2.INTER_CUBIC)
    face = (int(face_crop[0] * sy), int(face_crop[1] * sy), int(face_crop[2] * sx), int(face_crop[3] * sx))
    y1, y2, x1, x2 = face
    fw, fh = x2 - x1, y2 - y1
    if fw < 40 or fh < 40:
        raise SystemExit("The face is too small in this photo. Move closer to the camera.")

    def to_work(x: float, y: float) -> tuple[float, float]:
        return (x - left) * sx, (y - top) * sy

    # eyes: manual, then the Haar finder the lip-sync builder uses, then face proportions
    eyes_raw: list[dict[str, float]] = []
    eye_source = "manual"
    if args.eye:
        if len(args.eye) != 2:
            raise SystemExit("Give --eye twice (left and right).")
        for spec in args.eye:
            cx, cy, r = parse_floats(spec, 3, "--eye cx,cy,r")
            wx, wy = to_work(cx, cy)
            eyes_raw.append({"cx": wx, "cy": wy, "rx": r * sx, "up": 0.55 * r * sy, "lo": 0.55 * r * sy})
    else:
        try:
            eyes_raw, eye_source = find_eyes(photo, face), "haar"
        except SystemExit:
            eyes_raw, eye_source = estimate_eyes(face), "estimated"
    eyes_raw.sort(key=lambda e: e["cx"])

    gray = cv2.cvtColor(photo, cv2.COLOR_BGR2GRAY)
    if args.mouth:
        mx, my, mw = parse_floats(args.mouth, 3, "--mouth cx,cy,width")
        mcx, mcy = to_work(mx, my)
        mouth = {"cx": mcx, "cy": mcy, "w": mw * sx}
        mouth_source = "manual"
    else:
        ex = (eyes_raw[0]["cx"] + eyes_raw[1]["cx"]) / 2
        ey = (eyes_raw[0]["cy"] + eyes_raw[1]["cy"]) / 2
        span = max(8.0, abs(eyes_raw[1]["cx"] - eyes_raw[0]["cx"]))
        guess = min(ey + 1.05 * span, y2 - 0.12 * fh)
        mx = 0.5 * ex + 0.5 * (x1 + x2) / 2
        mouth = {"cx": mx, "cy": refine_mouth_y(gray, mx, guess, 0.85 * span, 0.12 * fh), "w": 0.85 * span}
        mouth.update(refine_lips(photo, mouth))
        mouth_source = "estimated"

    log(f"face {face} in a {work_w}x{work_h} work image; eyes {eye_source}, mouth {mouth_source}")
    mask = person_mask(photo, face)
    coverage = float(mask.mean())
    if coverage < 0.08:
        raise SystemExit("Could not separate the person from the background. Use a plainer background.")
    flat, alpha, palette = stylize(photo, mask, args.colors)
    base = np.concatenate([flat, alpha[..., None]], axis=2).astype(np.float32)

    eyes = []
    for eye in eyes_raw:
        ax = eye["rx"] * 1.22 + 1.5 * WORK
        ay = max(eye["up"], eye["lo"]) * 1.45 + 1.5 * WORK
        lid = band_median(flat, alpha, eye["cy"] - ay - 0.9 * eye["rx"], eye["cy"] - ay - 0.25 * eye["rx"], eye["cx"] - 0.6 * eye["rx"], eye["cx"] + 0.6 * eye["rx"])
        lid = nearest_palette_bgr(lid, palette) if lid is not None else flat[int(eye["cy"]), int(eye["cx"])]
        inner = flat[int(max(0, eye["cy"] - eye["up"])):int(eye["cy"] + eye["lo"]) + 1, int(max(0, eye["cx"] - eye["rx"])):int(eye["cx"] + eye["rx"]) + 1].reshape(-1, 3)
        sclera = inner[np.argsort(inner.sum(axis=1))[-max(1, len(inner) // 5):]].mean(axis=0) if len(inner) else lid
        eyes.append({**eye, "ax": ax, "ay": ay, "iax": eye["rx"] * 1.05, "iay": max(eye["up"], eye["lo"]) * 1.2, "lid": lid.astype(np.float32), "sclera": sclera.astype(np.float32)})
    lip = band_median(flat, alpha, mouth["cy"] - 0.06 * mouth["w"], mouth["cy"] + 0.12 * mouth["w"], mouth["cx"] - 0.3 * mouth["w"], mouth["cx"] + 0.3 * mouth["w"])
    lip = lip if lip is not None and np.all(np.isfinite(lip)) else np.array([120, 120, 190], np.float32)
    pink = np.array([128, 112, 200], np.float32)  # BGR
    mouth["lip"] = np.clip(0.55 * lip + 0.45 * pink + 12, 0, 255).astype(np.float32)
    cheeks = [band_median(flat, alpha, mouth["cy"] - 0.08 * mouth["w"], mouth["cy"] + 0.08 * mouth["w"], mouth["cx"] + side * 0.62 * mouth["w"] - 0.1 * mouth["w"],
                          mouth["cx"] + side * 0.62 * mouth["w"] + 0.1 * mouth["w"]) for side in (-1, 1)]
    cheeks = [c for c in cheeks if c is not None and np.all(np.isfinite(c))]
    skin = np.median(np.stack(cheeks), axis=0) if cheeks else flat[int(mouth["cy"] + 0.2 * mouth["w"]), int(mouth["cx"])]
    mouth["skin"] = nearest_palette_bgr(skin, palette)
    mouth["wipe"] = mouth_source == "estimated" or args.wipe_lips

    rig = Rig(base, face, eyes, mouth)
    breath = 2.2 * WORK                                  # px of lift at the top of a breath
    frames: list[tuple[str, np.ndarray]] = []
    animations: dict[str, dict] = {}

    def add(name: str, img: np.ndarray) -> int:
        frames.append((name, to_frame(img)))
        return len(frames) - 1

    idle = []
    for i in range(12):
        phase = 0.5 - 0.5 * math.cos(2 * math.pi * i / 12)
        idle.append(add(f"idle_{i:02d}", rig.render(lift=breath * phase, widen=0.006 * phase, angle_deg=0.6 * math.sin(2 * math.pi * i / 12))))
    animations["idle"] = {"frames": idle, "fps": 4, "loop": True}
    half, shut = add("blink_half", rig.render(blink=0.55)), add("blink_closed", rig.render(blink=1.0))
    animations["blink"] = {"frames": [half, shut, shut, half], "fps": 16, "loop": False}
    levels = {shape: add(f"mouth_{shape}", rig.render(mouth=shape)) for shape in MOUTHS}
    animations["talk"] = {"frames": [levels[s] for s in ("closed", "slight", "open", "wide", "open", "slight", "round", "slight")], "fps": 10, "loop": True}
    nod = []
    for i, v in enumerate((0.0, 0.45, 1.0, 0.75, 0.35, 0.0)):
        nod.append(add(f"nod_{i}", rig.render(head_dy=0.07 * fh * v, squash=0.035 * v, gaze=(0.0, 0.25 * v))))
    animations["nod"] = {"frames": nod, "fps": 12, "loop": False}
    tilt = 5.0
    enter = [add(f"listen_enter_{i}", rig.render(angle_deg=tilt * t, head_dx=-0.02 * fw * t)) for i, t in enumerate((0.35, 0.7, 1.0))]
    animations["listen_enter"] = {"frames": enter, "fps": 10, "loop": False, "next": "listen"}
    listen = []
    for i in range(4):
        phase = 0.5 - 0.5 * math.cos(2 * math.pi * i / 4)
        listen.append(add(f"listen_{i}", rig.render(angle_deg=tilt, head_dx=-0.02 * fw, lift=breath * phase)))
    animations["listen"] = {"frames": listen, "fps": 2.5, "loop": True}
    lb_half = add("listen_blink_half", rig.render(angle_deg=tilt, head_dx=-0.02 * fw, blink=0.55))
    lb_shut = add("listen_blink_closed", rig.render(angle_deg=tilt, head_dx=-0.02 * fw, blink=1.0))
    animations["listen_blink"] = {"frames": [lb_half, lb_shut, lb_shut, lb_half], "fps": 16, "loop": False, "next": "listen"}
    think_pose = {"angle_deg": -4.0, "head_dy": -0.025 * fh, "gaze": (0.6, -0.7)}
    t_enter = []
    for i, t in enumerate((0.35, 0.7, 1.0)):
        t_enter.append(add(f"think_enter_{i}", rig.render(angle_deg=think_pose["angle_deg"] * t, head_dy=think_pose["head_dy"] * t,
                                                           gaze=(think_pose["gaze"][0] * t, think_pose["gaze"][1] * t))))
    animations["think_enter"] = {"frames": t_enter, "fps": 10, "loop": False, "next": "think"}
    think = [add(f"think_{i}", rig.render(dots=d, lift=breath * 0.5 * (i % 2), **think_pose)) for i, d in enumerate((1, 2, 3, 3))]
    animations["think"] = {"frames": think, "fps": 3, "loop": True}

    out_dir = args.out or (ROOT / "runtime" / "avatars" / args.avatar_id / "sprite")
    out_dir.mkdir(parents=True, exist_ok=True)
    columns = 8
    rows = math.ceil(len(frames) / columns)
    sheet = np.zeros((rows * FRAME_H, columns * FRAME_W, 4), np.uint8)
    rects = []
    for index, (name, frame) in enumerate(frames):
        r, c = divmod(index, columns)
        sheet[r * FRAME_H:(r + 1) * FRAME_H, c * FRAME_W:(c + 1) * FRAME_W] = frame
        rects.append({"name": name, "x": c * FRAME_W, "y": r * FRAME_H, "w": FRAME_W, "h": FRAME_H})
    if not cv2.imwrite(str(out_dir / "sheet.png"), sheet, [cv2.IMWRITE_PNG_COMPRESSION, 9]):
        raise SystemExit("Could not write sheet.png.")
    cv2.imwrite(str(out_dir / "preview.png"), frames[idle[0]][1], [cv2.IMWRITE_PNG_COMPRESSION, 9])

    def one_x(v: float) -> float:
        return round(v / WORK, 1)

    spec = {
        "version": 1,
        "id": args.avatar_id,
        "built": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "image": "sheet.png",
        "frame_width": FRAME_W,
        "frame_height": FRAME_H,
        "columns": columns,
        "neutral": idle[0],
        "frames": rects,
        "animations": animations,
        "talk_levels": levels,
        "features": {
            "face": {"x": one_x(x1), "y": one_x(y1), "w": one_x(fw), "h": one_x(fh)},
            "eyes": [{"cx": one_x(e["cx"]), "cy": one_x(e["cy"]), "rx": one_x(e["rx"])} for e in eyes],
            "eye_source": eye_source,
            "mouth": {"cx": one_x(mouth["cx"]), "cy": one_x(mouth["cy"]), "w": one_x(mouth["w"])},
            "mouth_source": mouth_source,
        },
        "colors": args.colors,
        "style": "flat 2D: mean-shift and bilateral smoothing, k-means palette, ink lines, silhouette outline",
    }
    (out_dir / "sprite.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")
    if args.contact:
        contact_sheet(frames, args.contact)
    log(f"sprite {args.avatar_id}: {len(frames)} frames, animations [{', '.join(animations)}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
