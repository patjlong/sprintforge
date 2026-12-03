#!/usr/bin/env python3
"""Build a retro pixel-art game character (a sprite sheet plus a move library) for SprintForge.

This is not a traced photo. The character is drawn from hand-authored ASCII pixel maps in
controller/pixel_art.py, the way sprite artists work: one character per pixel, clean clusters,
a 1 px outline, no anti-aliasing. A photo supplies the likeness, measured by
controller/pixel_likeness.py:

1. Find the face with the upstream S3FD detector, cut the person out with GrabCut, place the eyes
   (Haar pair or box ratios), brows, nose, mouth and chin.
2. White-balance from the neutral background and the whites of the eyes, then measure skin (cheeks
   and forehead, no shadows, OKLab median), hair color, brow thickness and color, eye color.
3. Hair from the photo's own shape: the hair mask is mapped onto the template head (map_hair) and
   cleaned into pixel clusters, with curly or straight texture and the part side. The named styles
   stay available as overrides; "auto" (the default with a photo) means taken from the photo.
4. Detect facial hair (none, stubble, mustache, goatee, beard), glasses (on or off, frame color,
   rect or round), face shape (oval, round, square, long, heart), and clothing: collar (collar, polo,
   vneck, crew), a button placket, a jacket over a shirt, a tie, sleeve length, a small print, pants
   color and type (jeans, khakis, slacks) and shoes when the photo shows them.

Every detection can be overridden: --hair, --glasses, --glasses-shape, --facial-hair, --brows,
--face, --collar, --jacket, --tie, --sleeves, --pants-type, --eye-color, --frame-color and
--colors key=#hex (skin, hair, shirt, eye, brow, beard, frame, jacket, tie, pants, shoes).

THE STANDARD (one set of rules, so every professor reads as one cast of characters)

Frames and proportions
  gb    64x64 native, Pokemon GBA or DS trainer feel. Head box 30x26 at (17, 8), about half the
        height (chibi). Brows on row hy+10, eyes rows hy+12 to hy+17, nose hy+18, mouth hy+21.
  tiny  32x48 native, Terraria or early-SNES feel. Head box 14x13 at (9, 13). Brows hy+4, eyes
        hy+5 to hy+7, mouth hy+10.
  The body (torso, arms, legs, shoes), the frame list and the 12-move library are identical for
  everyone. Face shapes only change the jaw rows below the eyes (at most one extra row, "long",
  which also drops the mouth one pixel). Ears always sit at eye to nose height; hair covers them
  when the photo shows covered ears.
Hair limits
  gb maps the photo's own hair shape onto the head. It may rise at most 7 px above the head top
  and 5 px beyond each side, and may hang lower at the sides for long hair. tiny takes the named
  style nearest to the photo (pick_hair_style): at 14 px wide the mapped silhouette turns into a
  band, while the hand-drawn maps stay clean. It never covers the eyes or brows: in the
  columns over the eyes the hair fill stops above the brow row. The coverage is blended 30 percent
  with its own mirror image (20 percent when a part is detected) so segmentation noise does not
  make a lopsided head, then cleaned: specks and one-pixel spurs removed, notches filled,
  fragments under 4 px dropped.
Outline and shading
  Light from the upper left for everyone. 1 px outline outside every part. gb: 3 tones per material
  (light, base, shadow) plus a colored outline darker than the material; tiny: 2 tones plus one
  shared near-black outline. Ramps come from each base color by fixed OKLab rules (RAMP); skin's
  shadow depth follows the photo but is clamped to -0.07..-0.12 in OKLab lightness.
Dark floor
  Hair, beard, brows, clothes, shoes and frames never go darker than OKLab lightness 0.24, so every
  material keeps a visible shadow tone above its outline (black suits read as charcoal).
Palette budget
  gb at most 24 colors (a full outfit lands on 20 to 24), tiny at most 16 (12 to 16). Near
  duplicates are merged in OKLab, widening the merge only as far as the budget needs.

Two styles, picked with --style (gb, tiny). Templates: `human` (built from a photo, or from the
options alone) and `dog` (the Duke Dog mascot, drawn from scratch; it never reads a photo).

Output folder (default runtime/avatars/<id>/pixel/):
  sheet.png    native-resolution frames on one transparent sheet
  pixel.json   frame rectangles, native size, style, likeness and the move library
  preview.png  the neutral frame upscaled 6x with nearest neighbour
Optional --contact writes a labelled contact sheet of every frame; --debug writes the measured
masks and landmarks next to it.

Checked 2026-09-29 on Pat's photo and on six synthetic people drawn with OpenCV under warm, cool and
neutral color casts (skin tone, hair length, part side, curly or straight, bald, beard, mustache,
goatee, stubble, rectangular and round glasses, blazer, tie, collar, sleeves, pants type varied): 61 of
61 attribute checks matched the drawings. Real photos of other professors have not been tested yet.

Runs in the backend venv (opencv, numpy, torch for S3FD).
Started by catalog.build_avatar for pixel avatars (hidden, output in runtime/avatars/<id>/build.log),
or by hand.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import pixel_art  # noqa: E402
import pixel_likeness as likeness_mod  # noqa: E402
from pixel_likeness import (from_lch, lch, oklab_to_rgb, rgb_hex, rgb_to_oklab,  # noqa: E402,F401
                            srgb_to_linear as _srgb_to_linear, linear_to_srgb as _linear_to_srgb)

HAIR_STYLES = pixel_art.HAIR_STYLES
STYLES = ("gb", "tiny")
SCALE = 6
MAX_COLORS = {"gb": 24, "tiny": 16}
COLOR_KEYS = ("skin", "hair", "shirt", "eye", "brow", "beard", "frame", "jacket", "tie", "pants", "shoes")
COLLARS = ("collar", "polo", "vneck", "crew")
DARK_FLOOR = ("hair", "beard", "brow", "shirt", "jacket", "tie", "pants", "shoes", "frame")


def log(message: str) -> None:
    print(message, flush=True)


# ------------------------------------------------------------------------------------ color math
def toward(h: float, target: float, amount: float) -> float:
    delta = ((target - h + 180) % 360) - 180
    return (h + max(-abs(amount), min(abs(amount), delta))) % 360


def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", value):
        raise SystemExit(f"Colors must look like #aabbcc, got '{value}'.")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def mix(a, b, t: float) -> tuple[int, int, int]:
    """OKLab mix of two colors, t = share of b."""
    la, lb = rgb_to_oklab(a)[0], rgb_to_oklab(b)[0]
    return tuple(int(v) for v in oklab_to_rgb([la * (1 - t) + lb * t])[0])


# How each material's ramp bends. Shadows drift cooler for most materials and warmer (toward red)
# for skin and fur, highlights drift toward yellow: the usual hand-picked pixel-art hue shift.
RAMP = {
    "default": {"light": (0.085, 0.85, 95, 8), "shadow": (-0.115, 1.12, 285, 14), "outline": (-0.31, 1.05, 290, 22)},
    "skin": {"light": (0.065, 0.80, 80, 6), "shadow": (-0.095, 1.18, 25, 12), "outline": (-0.33, 1.25, 20, 18)},
    "fur": {"light": (0.075, 0.85, 85, 6), "shadow": (-0.11, 1.12, 30, 12), "outline": (-0.34, 1.1, 25, 18)},
}
TINY_OUTLINE = (27, 20, 34)  # near-black with a little purple, shared by every material in the tiny style


def material_ramp(base, family: str, style: str, shadow_dl: float | None = None) -> list[tuple[int, int, int]]:
    """[light, base, shadow, outline] for one material. shadow_dl (skin only) comes from the photo, clamped."""
    L, C, h = lch(base)
    spec = dict(RAMP.get(family, RAMP["default"]))
    if shadow_dl is not None:
        dl, cm, target, shift = spec["shadow"]
        spec["shadow"] = (float(np.clip(shadow_dl, -0.12, -0.07)), cm, target, shift)
    out = []
    for tone in ("light", "shadow", "outline"):
        dl, cm, target, shift = spec[tone]
        chroma = C * cm + (0.012 if tone != "light" else 0.0)
        if C < 0.02:  # a gray has no hue of its own: give its shadow a cool one
            h_use = target
            chroma = min(chroma, 0.03 if tone != "light" else 0.01)
        else:
            h_use = toward(h, target, shift)
        level = L + dl
        if tone == "outline":
            level = min(level, 0.40)
            level = max(0.13, level)
        out.append(from_lch(max(0.05, min(0.985, level)), max(0.0, chroma), h_use))
    light, shadow, outline = out
    ramp = [light, tuple(int(v) for v in base), shadow, outline]
    if style == "tiny":
        ramp = [ramp[1], ramp[1], shadow, TINY_OUTLINE]  # 2 tones plus a shared near-black outline
    return ramp


def snap_palette(ramps: dict[str, list[tuple[int, int, int]]], threshold: float = 0.022) -> dict[str, list[tuple[int, int, int]]]:
    """Merge colors that sit within `threshold` in OKLab, so near-duplicates share one entry."""
    kept: list[tuple[int, int, int]] = []
    kept_lab: list[np.ndarray] = []
    snapped = {}
    for name, ramp in ramps.items():
        row = []
        for color in ramp:
            lab = rgb_to_oklab(color)[0]
            match = next((k for k, klab in zip(kept, kept_lab) if np.linalg.norm(klab - lab) < threshold), None)
            if match is None:
                kept.append(tuple(color))
                kept_lab.append(lab)
                match = tuple(color)
            row.append(match)
        snapped[name] = row
    return snapped


# ------------------------------------------------------------------------------------ drawing
class Canvas:
    """Material id and tone per pixel (-1 = empty)."""

    def __init__(self, w: int, h: int) -> None:
        self.w, self.h = w, h
        self.mat = np.full((h, w), -1, np.int16)
        self.tone = np.zeros((h, w), np.int8)

    def paste(self, other: "Canvas") -> None:
        filled = other.mat >= 0
        self.mat[filled] = other.mat[filled]
        self.tone[filled] = other.tone[filled]


def _runs(mask: np.ndarray, axis: int, reverse: bool) -> np.ndarray:
    """For each filled pixel, how many filled pixels follow it (itself included) along an axis."""
    m = mask if axis == 1 else mask.T
    if reverse:
        m = m[:, ::-1]
    out = np.zeros(m.shape, np.int16)
    count = np.zeros(m.shape[0], np.int16)
    for col in range(m.shape[1] - 1, -1, -1):
        count = np.where(m[:, col], count + 1, 0)
        out[:, col] = count
    if reverse:
        out = out[:, ::-1]
    return out if axis == 1 else out.T


def paint(canvas: Canvas, part: dict, materials: dict[str, int]) -> np.ndarray:
    """Paint one part. Returns the mask of pixels it touched (fill plus outline)."""
    rows = pixel_art.rows_of(part)
    x0, y0 = part.get("x", 0), part.get("y", 0)
    own = materials[part["mat"]] if part.get("mat") else -1
    mask = np.zeros((canvas.h, canvas.w), bool)
    shadeable = np.zeros_like(mask)
    mat = np.full((canvas.h, canvas.w), -1, np.int16)
    tone = np.zeros((canvas.h, canvas.w), np.int8)
    for r, row in enumerate(rows):
        y = y0 + r
        if not 0 <= y < canvas.h:
            continue
        for c, ch in enumerate(row):
            x = x0 + c
            if ch == "." or not 0 <= x < canvas.w:
                continue
            if ch in "1234=":
                m, t = own, {"1": 0, "2": 1, "3": 2, "4": 3, "=": 1}[ch]
                shadeable[y, x] = ch == "2"
            else:
                name, t = pixel_art.SPECIAL[ch]
                m = materials[name]
            mask[y, x] = True
            mat[y, x], tone[y, x] = m, t
    shade = part.get("shade")
    if shade:
        right, bottom, left, top = shade
        run_r, run_d = _runs(mask, 1, False), _runs(mask, 0, False)
        run_l, run_u = _runs(mask, 1, True), _runs(mask, 0, True)
        dark = shadeable & ((run_r <= right) | (run_d <= bottom))
        lit = shadeable & ~dark & ((run_l <= left) | (run_u <= top))
        tone[dark] = 2
        tone[lit] = 0
    touched = mask.copy()
    canvas.mat[mask], canvas.tone[mask] = mat[mask], tone[mask]
    if part.get("outline", True) and own >= 0:
        grown = mask.copy()
        grown[1:, :] |= mask[:-1, :]
        grown[:-1, :] |= mask[1:, :]
        grown[:, 1:] |= mask[:, :-1]
        grown[:, :-1] |= mask[:, 1:]
        ring = grown & ~mask
        canvas.mat[ring], canvas.tone[ring] = own, 3
        touched |= ring
    return touched


def cast_shadow(canvas: Canvas, caster: np.ndarray, skin: int) -> None:
    """Skin directly under the hair's bottom edge falls into shadow (one pixel)."""
    below = np.zeros_like(caster)
    below[1:, :] = caster[:-1, :]
    hit = below & ~caster & (canvas.mat == skin) & (canvas.tone < 2)
    canvas.tone[hit] = 2


def transform(layer: Canvas, dx: int, dy: int, skew: float, pivot: int) -> Canvas:
    out = Canvas(layer.w, layer.h)
    for y in range(layer.h):
        shift = dx + (int(round(skew * (pivot - y))) if skew else 0)
        ty = y + dy
        if not 0 <= ty < layer.h:
            continue
        src = slice(max(0, -shift), min(layer.w, layer.w - shift))
        dst = slice(max(0, shift), min(layer.w, layer.w + shift))
        out.mat[ty, dst] = layer.mat[y, src]
        out.tone[ty, dst] = layer.tone[y, src]
    return out


def render_frame(template: dict, spec: dict, options: dict, materials: dict[str, int]) -> Canvas:
    w, h = template["size"]
    groups = template["build"](spec, options)
    final = Canvas(w, h)
    head_tf = (spec.get("head_dx", 0), spec.get("head_dy", 0) + spec.get("body_dy", 0), spec.get("skew", 0.0), template["pivot"])
    for group in ("head_back", "body", "head", "front"):
        layer = Canvas(w, h)
        for part in groups.get(group, []):
            touched = paint(layer, part, materials)
            if part.get("cast") and "skin" in materials:
                cast_shadow(layer, touched, materials["skin"])
        if group in ("head_back", "head"):
            layer = transform(layer, *head_tf)
        elif group == "body" and spec.get("body_dy"):
            layer = shift_upper(layer, spec["body_dy"], template["waist"])
        elif group == "front" and (spec.get("head_dx") or spec.get("body_dy") or spec.get("head_dy")):
            layer = transform(layer, spec.get("head_dx", 0) if spec.get("front_follows") else 0,
                              spec.get("body_dy", 0) + (spec.get("head_dy", 0) if spec.get("front_follows") else 0), 0.0, 0)
        final.paste(layer)
    return final


def shift_upper(layer: Canvas, dy: int, waist: int) -> Canvas:
    """Move everything above the waist down by dy (a breath), leaving the legs planted."""
    out = Canvas(layer.w, layer.h)
    out.mat[waist:], out.tone[waist:] = layer.mat[waist:], layer.tone[waist:]
    upper = Canvas(layer.w, layer.h)
    upper.mat[:waist], upper.tone[:waist] = layer.mat[:waist], layer.tone[:waist]
    moved = transform(upper, 0, dy, 0.0, 0)
    out.paste(moved)
    return out


def unique_colors(pixels: np.ndarray) -> set[tuple[int, int, int]]:
    """The distinct RGB colors among the visible pixels of an (N, 4) RGBA array."""
    solid = pixels[pixels[:, 3] > 0][:, :3].astype(np.int32)
    packed = np.unique(solid[:, 0] << 16 | solid[:, 1] << 8 | solid[:, 2])
    return {(int(v >> 16), int(v >> 8 & 255), int(v & 255)) for v in packed}


def to_rgba(canvas: Canvas, palette: list[tuple[int, int, int, int]]) -> np.ndarray:
    lut = np.array(palette, np.uint8)
    img = np.zeros((canvas.h, canvas.w, 4), np.uint8)
    filled = canvas.mat >= 0
    idx = canvas.mat.astype(np.int32) * 4 + canvas.tone.astype(np.int32)
    img[filled] = lut[idx[filled]]
    return img


# ------------------------------------------------------------------------------------ likeness from a photo
def hair_length(metrics: dict[str, float], ears: dict | None = None) -> str:
    """short, medium or long.

    long: hair fills more than 35 percent of the strips beside the face below the nose, or reaches
    0.35 face heights below the chin. medium: more than 12 percent, or its lowest point is less than
    0.35 face heights above the chin, or both ears are covered. Otherwise short."""
    if metrics.get("below_ears", 0) > 0.35 or metrics.get("lowest", -1) > 0.35:
        return "long"
    covered = bool(ears) and all(v == "covered" for v in ears.values())
    if metrics.get("below_ears", 0) > 0.12 or metrics.get("lowest", -1) > -0.35 or covered:
        return "medium"
    return "short"


def pick_hair_style(metrics: dict[str, float], texture: str = "straight", ears: dict | None = None) -> str:
    """The closest NAMED hair style, used when the photo's own shape cannot be mapped (too little hair
    found, or a very small photo). All measurements in face widths so photo size does not matter.

    - coverage:     share of the crown (skull top halfway to the brows) that is hair.
    - top_above_skull: how far hair rises above the assumed skull top.
    - width_beyond: how much wider than the face the hair silhouette is above the brows.
    - below_ears:   share of the strips beside the face, nose to below the chin, that is hair.
    - contrast:     OKLab distance between the hair and skin colors.
    Rules, in order: coverage < 0.15 -> bald; coverage < 0.30, or contrast < 0.06 (hair indistinguishable from skin), or short hair
    under 0.08 fw of volume both on top and at the sides -> buzz;
    long; curly with volume (top_above_skull > 0.25 and width_beyond > 0.35) -> curly; curly ->
    short_curly; medium; short. Gray or white hair on light skin has low contrast (0.09 on the
    synthetic gray-haired man) but a full mask, so contrast alone no longer means buzz.
    """
    if metrics.get("coverage", 1.0) < 0.15:
        return "bald"
    if metrics.get("coverage", 1.0) < 0.30 or metrics.get("contrast", 1.0) < 0.06:
        return "buzz"
    if metrics.get("width_beyond", 1.0) < 0.08 and metrics.get("top_above_skull", 1.0) < 0.08 and hair_length(metrics, ears) == "short":
        return "buzz"  # hair that hugs the skull: no volume on top or at the sides
    length = hair_length(metrics, ears)
    if length == "long":
        return "long"
    if texture == "curly":
        return "curly" if metrics.get("top_above_skull", 0) > 0.25 and metrics.get("width_beyond", 0) > 0.35 else "short_curly"
    return length


def _template_head(style: str, shape: str):
    rows, hx, hy = pixel_art.head_mask(style, shape)
    w, h = (64, 64) if style == "gb" else (32, 48)
    mask = np.zeros((h, w), bool)
    for r, row in enumerate(rows):
        for c, ch in enumerate(row):
            if ch != "." and 0 <= hy + r < h and 0 <= hx + c < w:
                mask[hy + r, hx + c] = True
    return mask, hx, hy


def _ray_radius(mask: np.ndarray, cx: float, cy: float, angles: np.ndarray) -> np.ndarray:
    """Distance from (cx, cy) to the last filled pixel of `mask` along each angle (0 right, pi/2 up)."""
    out = np.zeros(len(angles))
    steps = np.arange(0, 60, 0.1)
    for i, a in enumerate(angles):
        xs = cx + steps * math.cos(a)
        ys = cy - steps * math.sin(a)
        xi, yi = np.floor(xs).astype(int), np.floor(ys).astype(int)
        ok = (xi >= 0) & (yi >= 0) & (xi < mask.shape[1]) & (yi < mask.shape[0])
        inside = np.zeros(len(steps), bool)
        inside[ok] = mask[yi[ok], xi[ok]]
        last = np.flatnonzero(inside)
        out[i] = steps[last[-1]] + 0.5 if last.size else 0.5
    return out


def map_hair(analysis: dict, style: str, shape: str) -> tuple[dict | None, dict]:
    """The photo's hair mask as a paintable hair part on the template head (see THE STANDARD).

    A polar mapping around the brow center. Inside the head a template pixel at a fraction of the
    head radius samples the photo at the same fraction of the assumed skull radius; outside the head
    the distance past the outline is converted with one isotropic scale (the geometric mean of the
    horizontal and vertical head scales) so hair thickness reads the same on top and at the sides.
    """
    hair = analysis["hair"]
    mask = hair["mask"].astype(np.float32)
    model = hair["model"]
    head, hx, hy = _template_head(style, shape)
    H, W = head.shape
    gb = style == "gb"
    cx_t, cy_t = W / 2.0, hy + (10.5 if gb else 4.5)
    angles = np.linspace(-math.pi, math.pi, 721)
    r_t = _ray_radius(head, cx_t, cy_t, angles)
    r_p = likeness_mod.skull_radius(model, angles)
    s_x = (np.interp(0.0, angles, r_t / r_p) + np.interp(math.pi, angles, r_t / r_p)) / 2
    s_up = float(np.interp(math.pi / 2, angles, r_t / r_p))
    s_vol = math.sqrt(s_x * s_up)
    ss = 4
    yy, xx = np.mgrid[0:H * ss, 0:W * ss].astype(np.float32)
    tx, ty = (xx + 0.5) / ss, (yy + 0.5) / ss
    dx, dy = tx - cx_t, cy_t - ty
    theta = np.arctan2(dy, dx)
    r = np.hypot(dx, dy)
    rt = np.interp(theta, angles, r_t).astype(np.float32)
    rp = np.interp(theta, angles, r_p).astype(np.float32)
    rho = np.where(r <= rt, r / rt * rp, rp + (r - rt) / s_vol)
    map_x = (model["cx"] + rho * np.cos(theta)).astype(np.float32)
    map_y = (model["cy"] - rho * np.sin(theta)).astype(np.float32)
    sampled = cv2.remap(mask, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    cov = sampled.reshape(H, ss, W, ss).mean(axis=(1, 3))
    part = hair.get("part", "none")
    blend = 0.2 if part in ("left", "right") else 0.3
    cov = (1 - blend) * cov + blend * cov[:, ::-1]
    # limits: volume past the head outline, and never over the eyes or brows
    pc_y, pc_x = np.mgrid[0:H, 0:W].astype(np.float32) + 0.5
    pdx, pdy = pc_x - cx_t, cy_t - pc_y
    pth = np.arctan2(pdy, pdx)
    past = np.hypot(pdx, pdy) - np.interp(pth, angles, r_t)
    side, up, down = (5, 7, 16) if gb else (3, 4, 8)
    limit = np.where(pdy >= 0, side + (up - side) * np.abs(np.sin(pth)), side + (down - side) * np.abs(np.sin(pth)))
    grid = (cov >= 0.55) & (past <= limit)
    grid[pc_y > (40 if gb else 30)] = False  # long hair stops at the chest
    inner = slice(hx + (4 if gb else 2), hx + (26 if gb else 12))
    grid[hy + (9 if gb else 3):, inner] = False
    # crown: under real hair the head top is hair too (the skull estimate can sit a little high)
    if hair["metrics"].get("coverage", 0) >= 0.5:
        for x in range(W):
            col = np.flatnonzero(grid[:hy + (8 if gb else 3), x])
            head_col = np.flatnonzero(head[:, x])
            if col.size and head_col.size and head_col[0] < col[0]:
                grid[head_col[0]:col[0], x] = True
    # clean into pixel clusters: spurs and specks out, notches in
    for _ in range(2):
        g = grid.astype(np.uint8)
        n4 = np.zeros_like(g)
        n4[1:] += g[:-1]
        n4[:-1] += g[1:]
        n4[:, 1:] += g[:, :-1]
        n4[:, :-1] += g[:, 1:]
        grid = (grid & (n4 >= 2)) | (~grid & (n4 >= 3))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(grid.astype(np.uint8), connectivity=4)
    near_head = cv2.dilate(head.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    keep = np.zeros(count, bool)
    for i in range(1, count):
        if stats[i, cv2.CC_STAT_AREA] >= (4 if gb else 2) and near_head[labels == i].any():
            keep[i] = True
    grid = keep[labels]
    grid[hy + (9 if gb else 3):, inner] = False
    info = {"pixels": int(grid.sum()), "scale_vol": round(s_vol, 4)}
    if grid.sum() < (40 if gb else 10):
        return None, info
    ys, xs = np.nonzero(grid)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    rows = ["".join("2" if grid[y, x] else "." for x in range(x0, x1)) for y in range(y0, y1)]
    rows = pixel_art.texture_rows(rows, hair["texture"]["kind"], part, style=style)
    spec = {"ox": int(x0 - hx), "oy": int(y0 - hy - 1), "front": "\n".join(rows), "mirror": False,
            "shade": (3, 1, 1, 0) if gb else (2, 1, 0, 0)}
    return spec, info


def eye_color(measured: dict) -> tuple[int, int, int] | None:
    """The iris as a pixel-art eye color: dark eyes stay near black, light eyes keep their hue."""
    rgb = measured.get("rgb")
    if not rgb:
        return None
    L, C, h = lch(rgb)
    kind = measured.get("kind")
    if kind in ("blue", "green", "gray"):
        return from_lch(float(np.clip(L, 0.42, 0.60)), float(np.clip(C, 0.03 if kind == "gray" else 0.05, 0.12)), h)
    if kind == "hazel":
        return from_lch(float(np.clip(L, 0.36, 0.50)), min(C, 0.08), h)
    return from_lch(min(L, 0.30), min(C, 0.06), h)


def analyze_photo(path: Path) -> dict:
    """Every likeness measurement for one photo (see pixel_likeness.analyze)."""
    from make_idle_avatar import detect_face, portrait_crop
    from make_sprite_avatar import person_mask
    return likeness_mod.analyze(path, detect_face, portrait_crop, person_mask)


def write_debug(analysis: dict, path: Path) -> None:
    img = analysis["balanced"].copy()
    geo = analysis["geo"]
    m = analysis["hair"]["mask"]
    img[m] = (0.5 * img[m] + np.array([0, 0, 127])).astype(np.uint8)
    for key, color in (("eye_y", (0, 255, 0)), ("brow_y", (255, 0, 0)), ("nose_y", (0, 255, 255)), ("mouth_y", (255, 0, 255)), ("chin_y", (255, 255, 0))):
        y = int(geo[key])
        cv2.line(img, (int(geo["cx"] - 0.6 * geo["fw"]), y), (int(geo["cx"] + 0.6 * geo["fw"]), y), color, 1)
    model = analysis["hair"]["model"]
    th = np.linspace(0, 2 * np.pi, 200)
    rr = likeness_mod.skull_radius(model, th)
    pts = np.stack([model["cx"] + rr * np.cos(th), model["cy"] - rr * np.sin(th)], 1).astype(np.int32)
    cv2.polylines(img, [pts], True, (255, 255, 255), 1)
    cv2.imwrite(str(path), img)


# ------------------------------------------------------------------------------------ sheet, json, previews
def contact_sheet(frames: list[tuple[str, np.ndarray]], path: Path, scale: int = 4, columns: int = 7, title: str = "") -> np.ndarray:
    h, w = frames[0][1].shape[:2]
    cell_w, cell_h = w * scale + 16, h * scale + 30
    rows = math.ceil(len(frames) / columns)
    top = 34 if title else 0
    board = np.full((top + rows * cell_h + 8, columns * cell_w + 8, 3), (40, 26, 34), np.uint8)
    if title:
        cv2.putText(board, title, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (232, 224, 238), 1, cv2.LINE_AA)
    for i, (name, rgba) in enumerate(frames):
        r, c = divmod(i, columns)
        x, y = 8 + c * cell_w, top + 8 + r * cell_h
        big = cv2.resize(rgba, (w * scale, h * scale), interpolation=cv2.INTER_NEAREST)
        panel = np.full((h * scale, w * scale, 3), (74, 44, 62), np.uint8)
        alpha = big[..., 3:4].astype(np.float32) / 255.0
        bgr = big[..., [2, 1, 0]].astype(np.float32)
        panel = (bgr * alpha + panel * (1 - alpha)).astype(np.uint8)
        board[y:y + h * scale, x:x + w * scale] = panel
        cv2.putText(board, name, (x, y + h * scale + 18), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (220, 205, 150), 1, cv2.LINE_AA)
    cv2.imwrite(str(path), board)
    return board


def build(template_name: str, style: str, colors: dict, hair_style: str, glasses: bool, out: Path,
          likeness: dict, contact: Path | None, avatar_id: str, hair_spec: dict | None = None,
          look: dict | None = None, skin_shadow_dl: float | None = None) -> dict:
    template = pixel_art.template(template_name, style)
    families = template["families"]
    base = {**template["default_colors"], **{k: v for k, v in colors.items() if v is not None and k in template["default_colors"]}}
    if template_name == "human":
        # the standard's dark floor: a base darker than OKLab lightness 0.24 leaves no room for a shadow tone
        # between it and the outline, so near-black hair, beards, suits and frames lift to 0.24
        for name in DARK_FLOOR:
            if name in base:
                L, C, h = lch(base[name])
                if L < 0.24:
                    base[name] = from_lch(0.24, C, h)
    ramps = {name: material_ramp(base[name], families.get(name, "default"), style,
                                 skin_shadow_dl if name == "skin" else None) for name in template["materials"]}
    for name, fixed in template.get("fixed_ramps", {}).get(style, {}).items():
        ramps[name] = [tuple(c) for c in fixed]
    raw_ramps = ramps
    names = list(template["materials"])
    materials = {name: i for i, name in enumerate(names)}
    options = {"hair": hair_style, "glasses": glasses, "hair_spec": hair_spec, "look": look or {}}
    w, h = template["size"]
    frame_names = list(pixel_art.FRAMES)
    canvases = [(name, render_frame(template, pixel_art.FRAMES[name], options, materials)) for name in frame_names]
    budget = MAX_COLORS[style]
    # snap near-duplicate colors; widen the snap only as far as it takes to stay within the budget
    for threshold in (0.022, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08, 0.1, 0.12):
        ramps = snap_palette(raw_ramps, threshold)
        palette = []
        for name in names:
            for color in ramps[name]:
                alpha = template.get("alpha", {}).get(name, 255)
                palette.append((color[0], color[1], color[2], alpha))
        images = [(name, to_rgba(canvas, palette)) for name, canvas in canvases]
        colors_used = unique_colors(np.concatenate([rgba.reshape(-1, 4) for _, rgba in images]))
        if len(colors_used) <= budget:
            break
    snap_used = threshold
    columns = 8
    rows = math.ceil(len(images) / columns)
    sheet = np.zeros((rows * h, columns * w, 4), np.uint8)
    frames = {}
    for i, (name, rgba) in enumerate(images):
        r, c = divmod(i, columns)
        sheet[r * h:(r + 1) * h, c * w:(c + 1) * w] = rgba
        entry = {"x": c * w, "y": r * h, "w": w, "h": h}
        if pixel_art.FRAMES[name].get("blink"):
            entry["blink"] = pixel_art.FRAMES[name]["blink"]
        frames[name] = entry
    used = unique_colors(sheet.reshape(-1, 4))
    out.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out / "sheet.png"), cv2.cvtColor(sheet, cv2.COLOR_RGBA2BGRA))
    neutral = dict(images)["neutral"]
    shadow = dict(images)["shadow"]
    both = shadow.copy()
    solid = neutral[..., 3] > 0
    both[solid] = neutral[solid]
    preview = cv2.resize(both, (w * SCALE, h * SCALE), interpolation=cv2.INTER_NEAREST)
    cv2.imwrite(str(out / "preview.png"), cv2.cvtColor(preview, cv2.COLOR_RGBA2BGRA))
    spec = {
        "version": 1, "type": "pixel", "avatar_id": avatar_id, "template": template_name, "style": style,
        "native": {"w": w, "h": h}, "scale_hint": SCALE, "fps": 10,
        "frames": frames, "neutral": "neutral", "shadow": "shadow",
        "squash_band": list(template["squash_band"]),
        "moves": pixel_art.moves(style),
        "palette": [rgb_hex(p) for p in sorted(used)],
        "palette_size": len(used),
        "palette_budget": budget,
        "palette_snap": snap_used,
        "likeness": likeness,
        "built": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "builder": "controller/make_pixel_avatar.py",
    }
    (out / "pixel.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")
    if contact:
        contact_sheet(images, contact, scale=4 if style == "gb" else 6,
                      title=f"{avatar_id}  {template_name}/{style}  hair={hair_style}  glasses={'on' if glasses else 'off'}  palette={spec['palette_size']}")
    log(f"wrote {out / 'sheet.png'} ({len(images)} frames, {spec['palette_size']} colors), pixel.json and preview.png")
    return spec


def parse_colors(text: str | None) -> dict:
    result = {}
    for item in (text or "").split(","):
        item = item.strip()
        if not item:
            continue
        key, _, value = item.partition("=")
        key = key.strip().lower()
        if key not in COLOR_KEYS:
            raise SystemExit(f"--colors takes {', '.join(COLOR_KEYS)}, got '{key}'.")
        result[key] = hex_rgb(value)
    return result


def resolve(args, analysis: dict | None, overrides: dict) -> tuple[dict, dict, dict]:
    """Photo measurements plus overrides -> (colors, look, likeness report)."""
    colors: dict = {}
    look: dict = {}
    report: dict = {"source": "template"}
    a = analysis
    if a:
        cl = a["clothes"]
        skin = a["skin"]["rgb"]
        hair = a["hair"]["rgb"]
        colors.update(skin=skin, hair=hair, shirt=cl.get("shirt"), eye=eye_color(a["eyes"]))
        brow = a["brows"].get("rgb")
        if brow:
            L, C, hh = lch(brow)
            colors["brow"] = from_lch(max(0.12, min(L, lch(hair)[0] - 0.04, 0.42)), C, hh)  # brows read darkest
        for key in ("jacket", "tie", "pants", "shoes"):
            if cl.get(key):
                colors[key] = cl[key]
        if a["glasses"].get("rgb"):
            colors["frame"] = a["glasses"]["rgb"]
        if a["facial_hair"].get("rgb"):
            colors["beard"] = a["facial_hair"]["rgb"]
        if cl.get("print") and cl.get("shirt"):
            sL, _, _ = lch(cl["shirt"])
            pL, pC, ph = lch(cl["print"])
            colors["pattern"] = from_lch(float(np.clip(sL + 1.3 * (pL - sL), 0.12, 0.97)), pC * 0.7, ph)
        look = {"face": a["face_shape"]["kind"], "facial_hair": a["facial_hair"]["kind"], "brows": a["brows"]["thickness"],
                "glasses_shape": a["glasses"].get("shape", "rect"), "collar": cl.get("collar", "crew"),
                "placket": bool(cl.get("placket")), "jacket": bool(cl.get("jacket_on")), "tie": bool(cl.get("tie_on")),
                "sleeves": cl.get("sleeves") if cl.get("sleeves") in ("short", "long") else "long",
                "print": bool(cl.get("print")), "pants": cl.get("pants_type") or "slacks"}
        report = {
            "source": "photo",
            "measured": {k: rgb_hex(v) for k, v in colors.items() if v is not None},
            "white_balance": a["white_balance"]["gains"],
            "landmarks": a["geo"]["eye_source"],
            "hair_metrics": a["hair"]["metrics"], "hair_texture": a["hair"]["texture"], "hair_part": a["hair"]["part"],
            "ears": a["hair"]["ears"],
            "detected": {"glasses": a["glasses"], "facial_hair": {"kind": a["facial_hair"]["kind"], "zones": a["facial_hair"]["zones"]},
                         "brows": {k: v for k, v in a["brows"].items() if k != "lab"}, "eyes": a["eyes"], "face_shape": a["face_shape"],
                         "clothes": {k: v for k, v in cl.items() if k not in ("shirt", "jacket", "tie", "pants", "shoes", "print")}},
        }
    # --- overrides win
    if args.eye_color:
        overrides["eye"] = hex_rgb(args.eye_color)
    if args.frame_color:
        overrides["frame"] = hex_rgb(args.frame_color)
    colors.update(overrides)
    if overrides.get("hair") and "brow" not in overrides and "brow" in colors and a:
        colors.pop("brow")  # a new hair color re-derives the brows from it
    if "brow" not in colors and colors.get("hair"):
        L, C, hh = lch(colors["hair"])
        colors["brow"] = from_lch(max(0.12, L - 0.10), C, hh)
    for key, value in (("face", args.face), ("facial_hair", args.facial_hair), ("brows", args.brows), ("glasses_shape", args.glasses_shape),
                       ("collar", args.collar), ("sleeves", args.sleeves), ("pants", args.pants_type)):
        if value and value != "auto":
            look[key] = value
    for key, value in (("jacket", args.jacket), ("tie", args.tie)):
        if value in ("on", "off"):
            look[key] = value == "on"
    if look.get("collar") in ("collar", "polo") and args.collar not in (None, "auto"):
        look["placket"] = True
    if look.get("collar") in ("crew", "vneck") and args.collar not in (None, "auto"):
        look["placket"] = False
    # beard color: stubble is a shadow of the hair over the skin, a beard is hair colored
    if look.get("facial_hair") == "stubble":
        colors["beard"] = mix(colors.get("skin") or pixel_art.HUMAN_DEFAULTS["skin"], colors.get("hair") or pixel_art.HUMAN_DEFAULTS["hair"], 0.32)
    elif look.get("facial_hair") in ("beard", "mustache", "goatee") and "beard" not in overrides:
        colors.setdefault("beard", colors.get("hair") or pixel_art.HUMAN_DEFAULTS["hair"])
    if look.get("jacket"):
        look["sleeves"] = "long"  # a jacket is drawn with long sleeves, whatever the shirt under it has
    if "pants" in overrides and args.pants_type in (None, "auto"):
        look["pants"] = likeness_mod.pants_type(rgb_to_oklab(overrides["pants"])[0])
    return colors, look, report


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a retro pixel-art game character from templates.")
    parser.add_argument("--image", type=Path, help="photo for the likeness (human template only)")
    parser.add_argument("--avatar-id", required=True)
    parser.add_argument("--out", type=Path, help="output folder (default runtime/avatars/<id>/pixel)")
    parser.add_argument("--template", choices=("human", "dog"), default="human")
    parser.add_argument("--style", choices=STYLES, default="gb", help="gb = Pokemon GBA/DS feel, tiny = Terraria/SNES feel")
    parser.add_argument("--hair", choices=HAIR_STYLES + ("auto",), help="a named hair style instead of the photo's own shape (auto)")
    parser.add_argument("--glasses", choices=("auto", "on", "off"), help="auto (default) follows the photo")
    parser.add_argument("--glasses-shape", choices=("auto", "rect", "round"))
    parser.add_argument("--frame-color", help="glasses frame color, #aabbcc")
    parser.add_argument("--facial-hair", choices=("auto",) + pixel_art.FACIAL_HAIR)
    parser.add_argument("--eye-color", help="iris color, #aabbcc")
    parser.add_argument("--brows", choices=("auto", "thin", "medium", "thick"))
    parser.add_argument("--face", choices=("auto",) + pixel_art.FACE_SHAPES)
    parser.add_argument("--collar", choices=("auto",) + COLLARS)
    parser.add_argument("--jacket", choices=("auto", "on", "off"))
    parser.add_argument("--tie", choices=("auto", "on", "off"))
    parser.add_argument("--sleeves", choices=("auto", "short", "long"))
    parser.add_argument("--pants-type", choices=("auto",) + pixel_art.PANTS_TYPES)
    parser.add_argument("--colors", help=f"overrides, for example skin=#e0ac8a,hair=#3b2a20,shirt=#2d5fa8 (keys: {', '.join(COLOR_KEYS)})")
    parser.add_argument("--contact", type=Path, help="optional labelled contact sheet of every frame")
    parser.add_argument("--debug", type=Path, help="optional image of the measured hair mask and landmarks")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", args.avatar_id):
        raise SystemExit("--avatar-id must be lowercase letters, digits and dashes.")
    out = args.out or ROOT / "runtime" / "avatars" / args.avatar_id / "pixel"
    overrides = parse_colors(args.colors)
    analysis = None
    if args.template == "human" and args.image:
        log(f"reading the likeness from {args.image.name}")
        analysis = analyze_photo(args.image)
        if args.debug:
            write_debug(analysis, args.debug)
    elif args.template == "dog" and args.image:
        log("the dog template is drawn from scratch; --image is ignored")
    colors, look, likeness = resolve(args, analysis, dict(overrides))
    # hair: the photo's own shape unless a named style is asked for
    hair_spec, hair_style, hair_info = None, args.hair or "auto", {}
    if analysis:
        texture = analysis["hair"]["texture"]["kind"]
        guess = pick_hair_style(analysis["hair"]["metrics"], texture, analysis["hair"]["ears"])
        length = hair_length(analysis["hair"]["metrics"], analysis["hair"]["ears"])
        likeness["hair_guess"] = f"{length} {texture}" if guess not in ("buzz", "bald") else guess
        if hair_style == "auto":
            if guess in ("buzz", "bald") or args.style == "tiny":
                # a buzz cut keeps the named buzz map; the tiny style's 14 px head is too small for the mapped
                # silhouette to stay clean, so tiny takes the nearest named style instead
                hair_style = guess
            else:
                hair_spec, hair_info = map_hair(analysis, args.style, look.get("face", "oval"))
                if hair_spec is None:
                    hair_style = guess
    elif hair_style == "auto":
        hair_style = "short"
    if hair_spec is None and args.template == "human":
        hair_spec = pixel_art.hair_spec(args.style, hair_style)
    detected_glasses = bool(analysis and analysis["glasses"]["on"])
    glasses = detected_glasses if args.glasses in (None, "auto") else args.glasses == "on"
    shadow_dl = analysis["skin"]["shadow_dl"] if analysis else None
    likeness.update({"hair_style": hair_style, "hair_map": hair_info, "glasses": glasses, "glasses_detected": detected_glasses,
                     "look": look,
                     "overrides": {"colors": {k: rgb_hex(v) for k, v in overrides.items()},
                                   **({"hair_style": args.hair} if args.hair else {}),
                                   **{key: getattr(args, attr) for key, attr in (
                                       ("glasses", "glasses"), ("glasses_shape", "glasses_shape"), ("facial_hair", "facial_hair"),
                                       ("brows", "brows"), ("face", "face"), ("collar", "collar"), ("jacket", "jacket"), ("tie", "tie"),
                                       ("sleeves", "sleeves"), ("pants_type", "pants_type"), ("eye_color", "eye_color"),
                                       ("frame_color", "frame_color")) if getattr(args, attr) not in (None, "auto")}}})
    if analysis:
        log(f"measured skin {likeness['measured'].get('skin')} hair {likeness['measured'].get('hair')} shirt {likeness['measured'].get('shirt')} "
            f"eye {likeness['measured'].get('eye')} (white balance {likeness['white_balance']})")
        log(f"hair {hair_style} ({likeness['hair_guess']}, part {likeness['hair_part']}, texture score {likeness['hair_texture'].get('score')}); "
            f"facial hair {look.get('facial_hair')}; glasses detected {detected_glasses} used {glasses}; brows {look.get('brows')}; "
            f"face {look.get('face')}; collar {look.get('collar')} placket {look.get('placket')} jacket {look.get('jacket')} "
            f"tie {look.get('tie')} sleeves {look.get('sleeves')} print {look.get('print')} pants {look.get('pants')}")
    build(args.template, args.style, colors, hair_style, glasses, out, likeness, args.contact, args.avatar_id,
          hair_spec=hair_spec if args.template == "human" else None, look=look, skin_shadow_dl=shadow_dl)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
