"""Build a talking "puppet" rig for an animated-image avatar (first used for Duke Dog, 2026-09-29).

Wav2Lip, the lip-sync model behind the photo avatars, only knows human lips: on the Duke Dog
image it left the mouth closed (measured 2026-09-29: the mouth area changed no more than the
head motion and compression noise while it spoke). This builds a cut-out rig instead, the way
2D animation does it:

  base.png    the still at 720 px wide, with the lower teeth painted out (inpainted) so they only
              exist on the jaw layer and never show twice when the jaw drops
  blink.png   the same still with both eyes shut (painted lids from make_idle_avatar.close_eyes)
  jaw.png     the lower jaw (chin mound plus the lower teeth) cut out of the original with a soft edge
  puppet.json sizes, the jaw box, the jaw's top edge per column (where the mouth gap opens), the
              drop at full voice, and the neck pivot for head motion

PuppetAvatar.vue draws the still, then the dark mouth gap along the jaw's top edge, then the jaw
lowered by the voice level, all under a small head sway, breathing and nod. It runs in the browser
with no GPU.

    upstream/.venv/Scripts/python.exe controller/make_puppet_avatar.py --image config/avatars/duke-dog.jpg \
        --out upstream/web/public/avatars/duke-dog-puppet --jaw 354,508,84,76 --jaw-top 430 \
        --tooth 303,436,10,16 --tooth 406,433,12,15 --eye 259,349,18,12,10 --eye 464,349,18,12,10
Coordinates are in output pixels (the still resized to 720 px wide).
Run by hand only, with upstream/.venv python as above; nothing in the stack starts it. The student
page loads the rig from upstream/web/public/avatars/<avatar id>-puppet/ (StudentView.vue, PuppetAvatar.vue).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_idle_avatar import close_eyes  # noqa: E402


def ints(text: str) -> list[int]:
    return [int(float(v)) for v in text.split(",")]


def composite(canvas: np.ndarray, layer: np.ndarray, x: int, y: int) -> None:
    """Alpha-blend an RGBA layer onto a BGR canvas at (x, y), clipped to the canvas."""
    h, w = canvas.shape[:2]
    lh, lw = layer.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(w, x + lw), min(h, y + lh)
    if x1 <= x0 or y1 <= y0:
        return
    part = layer[y0 - y:y1 - y, x0 - x:x1 - x].astype(np.float32)
    a = part[..., 3:4] / 255.0
    canvas[y0:y1, x0:x1] = (canvas[y0:y1, x0:x1] * (1 - a) + part[..., :3] * a).astype(np.uint8)


def paint_lids(img: np.ndarray, eyes: list[list[float]]) -> np.ndarray:
    """Shut each eye with a cartoon lid: fur tone sampled just above the eye, shaded darker toward
    the bottom, and a curved lash line where the lid meets the lower rim. The human blink in
    make_idle_avatar paints a thin lid band; on a cartoon eye this big it reads as a gray disk."""
    out = img.astype(np.float32)
    h, w = img.shape[:2]
    for cx, cy, rx, up, lo in eyes:
        ring = img[int(cy - up - 12): int(cy - up - 3), int(cx - rx * 0.6): int(cx + rx * 0.6)]
        fur = np.median(ring.reshape(-1, 3).astype(np.float32), axis=0)
        mask = np.zeros((h, w), np.uint8)
        center = (int(round(cx)), int(round(cy + (lo - up) / 2)))
        axes = (int(rx + 3), int((up + lo) / 2 + 3))
        cv2.ellipse(mask, center, axes, 0, 0, 360, 255, -1)
        a = cv2.GaussianBlur(mask.astype(np.float32), (0, 0), sigmaX=1.6)[..., None] / 255.0
        rows = np.arange(h, dtype=np.float32)[:, None, None]
        shade = np.clip(1.06 - 0.22 * (rows - (cy - up)) / max(1.0, up + lo), 0.8, 1.06)
        lid = np.broadcast_to(fur, (h, w, 3)) * shade
        out = out * (1 - a) + lid * a
        lash = np.zeros((h, w), np.uint8)  # the closed seam, low on the eye, fading at the corners
        cv2.ellipse(lash, (center[0], int(cy + lo * 0.1)), (int(rx * 0.95), int(lo * 0.45)), 0, 15, 165, 255, 3, cv2.LINE_AA)
        la = cv2.GaussianBlur(lash.astype(np.float32), (0, 0), sigmaX=0.8)[..., None] / 255.0 * 0.85
        out = out * (1 - la) + np.array([38, 34, 36], np.float32) * la
    return out.clip(0, 255).astype(np.uint8)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--image", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--width", type=int, default=720)
    ap.add_argument("--jaw", required=True, help="cx,cy,rx,ry of the chin mound ellipse")
    ap.add_argument("--jaw-top", type=int, required=True, help="the lip line: the jaw never reaches above it, except the teeth")
    ap.add_argument("--tooth", action="append", default=[], help="cx,cy,rx,ry of a lower tooth that rides on the jaw")
    ap.add_argument("--eye", action="append", default=[], help="cx,cy,rx,up,lo (give twice) for the blink")
    ap.add_argument("--max-drop", type=int, default=24, help="how far the jaw opens at full voice, in px")
    ap.add_argument("--lids", choices=("cartoon", "human"), default="cartoon", help="how the blink is painted")
    args = ap.parse_args()

    src = cv2.imread(str(args.image))
    if src is None:
        raise SystemExit(f"Could not read {args.image}")
    scale = args.width / src.shape[1]
    still = cv2.resize(src, (args.width, int(round(src.shape[0] * scale / 2)) * 2), interpolation=cv2.INTER_AREA)
    h, w = still.shape[:2]

    cx, cy, rx, ry = ints(args.jaw)
    mound = np.zeros((h, w), np.uint8)
    cv2.ellipse(mound, (cx, cy), (rx, ry), 0, 0, 360, 255, -1)
    mound[: args.jaw_top, :] = 0
    teeth = np.zeros((h, w), np.uint8)
    for spec in args.tooth:
        tx, ty, trx, try_ = ints(spec)
        cv2.ellipse(teeth, (tx, ty), (trx, try_), 0, 0, 360, 255, -1)
    mask = cv2.bitwise_or(mound, teeth)

    # the teeth live only on the jaw layer: paint them out of the still from the fur around them
    base = cv2.inpaint(still, cv2.dilate(teeth, np.ones((5, 5), np.uint8)), 6, cv2.INPAINT_TELEA)

    alpha = cv2.GaussianBlur(mask.astype(np.float32), (0, 0), sigmaX=1.4).clip(0, 255).astype(np.uint8)
    bx, by, bw, bh = cv2.boundingRect(mask)
    pad = 4
    x0, y0 = max(0, bx - pad), max(0, by - pad)
    x1, y1 = min(w, bx + bw + pad), min(h, by + bh + pad)
    jaw = np.dstack([still, alpha])[y0:y1, x0:x1]

    # where the mouth gap opens: the top of the chin mound in each column (teeth excluded, so the gap
    # runs along the crease under the upper lip, not over the teeth); -1 where the mound is absent
    top = []
    for x in range(x0, x1):
        rows = np.flatnonzero(mound[:, x])
        top.append(int(rows[0]) if rows.size else -1)

    eyes = [[float(v) for v in spec.split(",")] for spec in args.eye]
    if args.lids == "cartoon":
        blink = paint_lids(base, eyes)
    else:
        blink = close_eyes(base, [{"cx": e[0], "cy": e[1], "rx": e[2], "up": e[3], "lo": e[4], "k": 0.34 * e[2]} for e in eyes], 1.0)

    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    for stale in ("interior.png",):
        (out / stale).unlink(missing_ok=True)
    cv2.imwrite(str(out / "base.png"), base)
    cv2.imwrite(str(out / "blink.png"), blink)
    cv2.imwrite(str(out / "jaw.png"), jaw)
    spec = {"version": 2, "w": w, "h": h,
            "jaw": {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0, "cx": cx, "rx": rx},
            "top": top, "max_drop": args.max_drop, "neck": [cx, int(cy + ry * 1.7)],
            "mouth": "#1f0d0c", "tongue": "#a24d5b",
            "files": {"base": "base.png", "blink": "blink.png", "jaw": "jaw.png"},
            "source": str(args.image.name)}
    (out / "puppet.json").write_text(json.dumps(spec, separators=(",", ":")), encoding="utf-8")

    # check picture: closed, half open, fully open, and the blink, drawn the way the browser draws them
    def pose(drop: float, still_img: np.ndarray) -> np.ndarray:
        canvas = still_img.copy()
        if drop > 0:
            gap = np.zeros((h, w), np.uint8)
            for i, t in enumerate(top):
                if t >= 0:
                    gap[t: t + int(round(drop * taper(i))) + 1, x0 + i] = 255
            canvas[gap > 0] = (12, 13, 31)
            tongue = np.zeros((h, w), np.uint8)
            cv2.ellipse(tongue, (cx, args.jaw_top + int(drop) + 4), (int(rx * 0.5), max(3, int(drop * 0.45))), 0, 0, 360, 255, -1)
            canvas[(tongue > 0) & (gap > 0)] = (91, 77, 162)
        for i in range(x1 - x0):  # the jaw drops column by column, a little less toward the corners
            composite(canvas, jaw[:, i:i + 1], x0 + i, y0 + int(round(drop * taper(i))))
        return canvas[max(0, y0 - 150): min(h, y1 + 50), max(0, x0 - 70): min(w, x1 + 70)]

    def taper(i: int) -> float:
        u = min(1.0, abs((x0 + i) - cx) / float(rx))
        return 0.6 + 0.4 * np.cos(u * np.pi / 2)

    frames = [pose(d, base) for d in (0, args.max_drop / 2, args.max_drop)] + [pose(0, blink)]
    cv2.imwrite(str(out / "check.png"), np.hstack(frames))
    print(f"puppet: {out} base {w}x{h}, jaw box {x0},{y0},{x1 - x0}x{y1 - y0}, max drop {args.max_drop}px, "
          f"teeth {len(args.tooth)}, blink {'yes' if len(eyes) == 2 else 'no'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
