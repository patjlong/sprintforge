"""Measure a person's likeness from one photo, for make_pixel_avatar.py.

Everything here is plain OpenCV and numpy measurement on top of the S3FD face box. Nothing is
generated or traced: the builder draws the character from hand-authored pixel maps, and this module
only answers questions about the photo (what color is the skin under neutral light, how does the
hair sit on the head, is there a beard, are there glasses, what is the person wearing).

Order of work, all in `analyze`:

1. Face box (S3FD, from make_idle_avatar.detect_face), a 3:4 portrait crop and a GrabCut person mask.
2. Landmarks: Haar eye pair when found, else fixed ratios of the S3FD box; brow line, nose bottom,
   mouth line and chin refined as the darkest row (or the strongest light-to-dark step for the chin)
   inside small search bands.
3. White balance. Near-neutral background pixels (outside the person, not clipped, low chroma) give a
   gray-world estimate of the light's color; the whites of the eyes add a smaller vote when enough
   of them are visible. Clothing never votes (it is inside the person mask). The per-channel gains
   are clamped to +-12 percent and applied at 80 percent strength, so a beige wall cannot swing it
   (at +-18 percent Pat's khakis turned olive: phone photos arrive mostly balanced already).
4. Skin: cheeks and forehead, minus anything far from a first-pass median (hair, brows, eyes,
   mouth), minus shadows and highlights, then the median hue in OKLab at the 60th percentile of
   lightness (the lit mid tone a pixel artist would pick).
5. Hair: person-mask pixels that are not skin, sit near the measured hair color, and have hair-like
   local texture, minus the face core, kept only where connected to the head. The builder maps this
   mask onto the template head grid (see make_pixel_avatar.map_hair). Curly texture, part side,
   length and volume are measured from the same mask.
6. Facial hair, glasses, brows, eye color, face shape, ears, clothing (collar, button placket,
   jacket, tie, sleeve length, a small print), pants and shoes when the photo shows them.

Every detector returns its raw scores next to its decision, so a wrong call can be traced and a
threshold tuned against real photos. Thresholds were set on Pat's photo and on synthetic people
drawn with OpenCV (see the verification notes in make_pixel_avatar.py); real photos of other
professors may need a nudge, and every decision can be overridden from the command line.
"""

from __future__ import annotations

import math

import cv2
import numpy as np


# ------------------------------------------------------------------------------------ color math
def srgb_to_linear(c: np.ndarray) -> np.ndarray:
    c = c / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055) * 255.0


def rgb_to_oklab(rgb) -> np.ndarray:
    r, g, b = srgb_to_linear(np.asarray(rgb, np.float64).reshape(-1, 3)).T
    l_ = np.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
    m_ = np.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
    s_ = np.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
    return np.stack([0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
                     1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
                     0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_], axis=1)


def oklab_to_rgb(lab) -> np.ndarray:
    L, a, b = np.asarray(lab, np.float64).reshape(-1, 3).T
    l_ = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    rgb = np.stack([4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
                    -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
                    -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_], axis=1)
    return np.round(linear_to_srgb(rgb)).astype(int)


def lch(rgb) -> tuple[float, float, float]:
    L, a, b = rgb_to_oklab(rgb)[0]
    return float(L), float(math.hypot(a, b)), float(math.degrees(math.atan2(b, a)) % 360)


def from_lch(L: float, C: float, h: float) -> tuple[int, int, int]:
    a, b = C * math.cos(math.radians(h)), C * math.sin(math.radians(h))
    return tuple(int(v) for v in oklab_to_rgb([[L, a, b]])[0])


def lab_image(img_bgr: np.ndarray) -> np.ndarray:
    rgb = img_bgr[..., ::-1].reshape(-1, 3)
    return rgb_to_oklab(rgb).reshape(img_bgr.shape[0], img_bgr.shape[1], 3).astype(np.float32)


def lab_to_rgb_tuple(lab) -> tuple[int, int, int]:
    return tuple(int(max(0, min(255, v))) for v in oklab_to_rgb([lab])[0])


def rgb_hex(rgb) -> str:
    return "#" + "".join(f"{int(max(0, min(255, v))):02x}" for v in rgb[:3])


def dist(lab: np.ndarray, ref) -> np.ndarray:
    return np.linalg.norm(lab - np.asarray(ref, np.float32)[None, None], axis=2)


def skin_like(lab: np.ndarray, skin_lab, drop: float = 0.28) -> np.ndarray:
    """Skin in light or shadow: the skin's hue, a similar chroma-to-lightness ratio, not too dark.

    Shadowed skin keeps its hue and roughly its chroma per unit of lightness; hair, even brown hair
    of a similar hue, is far grayer for its lightness, and most walls and clothes differ in hue."""
    L = lab[..., 0]
    C = np.hypot(lab[..., 1], lab[..., 2])
    sC = float(math.hypot(skin_lab[1], skin_lab[2]))
    sL = float(skin_lab[0])
    hue = np.degrees(np.arctan2(lab[..., 2], lab[..., 1]))
    s_hue = math.degrees(math.atan2(skin_lab[2], skin_lab[1]))
    dh = np.abs(((hue - s_hue + 180) % 360) - 180)
    ratio = (C / np.maximum(0.05, L)) / max(1e-3, sC / sL)
    # lightness window: a face in shadow rarely drops more than 0.28 below its lit tone, while dark brown
    # hair (as chromatic per unit of lightness as skin) sits about 0.4 below it
    return (dh < 32) & (ratio > 0.55) & (ratio < 1.8) & (L > max(0.28, sL - drop)) & (L < min(0.99, sL + 0.16))


# ------------------------------------------------------------------------------------ small helpers
def box(shape, y0, y1, x0, x1) -> np.ndarray:
    sel = np.zeros(shape[:2], bool)
    h, w = shape[:2]
    sel[max(0, int(round(y0))):min(h, int(round(y1))), max(0, int(round(x0))):min(w, int(round(x1)))] = True
    return sel


def median_lab(lab: np.ndarray, sel: np.ndarray, minimum: int = 12) -> np.ndarray | None:
    if int(sel.sum()) < minimum:
        return None
    return np.median(lab[sel], axis=0)


def robust_median(lab: np.ndarray, sel: np.ndarray, spread: float = 0.09, rounds: int = 2) -> np.ndarray | None:
    """Median, then the median again of only the pixels near it (drops strays of another color)."""
    center = median_lab(lab, sel)
    if center is None:
        return None
    for _ in range(rounds):
        near = sel & (dist(lab, center) < spread)
        again = median_lab(lab, near)
        if again is None:
            break
        center = again
    return center


def darkest_row(L: np.ndarray, y0: float, y1: float, x0: float, x1: float, default: float) -> float:
    y0, y1 = int(max(0, y0)), int(min(L.shape[0], y1))
    x0, x1 = int(max(0, x0)), int(min(L.shape[1], x1))
    if y1 - y0 < 3 or x1 - x0 < 2:
        return default
    profile = cv2.GaussianBlur(L[y0:y1, x0:x1].mean(axis=1).reshape(-1, 1).astype(np.float32), (1, 5), 0).ravel()
    return float(y0 + int(np.argmin(profile)))


def local_std(L: np.ndarray, k: int) -> np.ndarray:
    L = L.astype(np.float32)
    mean = cv2.blur(L, (k, k))
    sq = cv2.blur(L * L, (k, k))
    return np.sqrt(np.maximum(0.0, sq - mean * mean))


# ------------------------------------------------------------------------------------ landmarks
def find_eye_pair(gray: np.ndarray, face) -> list[tuple[float, float, float]] | None:
    """Two Haar eye boxes as (cx, cy, w), left then right, or None."""
    y1, y2, x1, x2 = face
    fw, fh = x2 - x1, y2 - y1
    top, bottom = int(y1 + 0.12 * fh), int(y1 + 0.58 * fh)
    roi = gray[max(0, top):bottom, max(0, x1):x2]
    if roi.size == 0:
        return None
    found = []
    for name in ("haarcascade_eye.xml", "haarcascade_eye_tree_eyeglasses.xml"):
        cascade = cv2.CascadeClassifier(cv2.data.haarcascades + name)
        for neighbors in (6, 4, 2):
            hits = cascade.detectMultiScale(roi, scaleFactor=1.05, minNeighbors=neighbors, minSize=(max(8, fw // 9),) * 2,
                                            maxSize=(fw // 2, fw // 2))
            found += [(x1 + x + w / 2, top + y + 0.55 * h, float(w)) for x, y, w, h in hits]
            if len(found) >= 2:
                break
    cx = (x1 + x2) / 2
    best, best_score = None, None
    for a in found:
        for b in found:
            if not (a[0] < cx < b[0]):
                continue
            gap = (b[0] - a[0]) / fw
            if not 0.28 < gap < 0.62 or abs(a[1] - b[1]) > 0.08 * fh:
                continue
            score = abs(a[1] - b[1]) / fh + abs(gap - 0.42) + abs(((a[1] + b[1]) / 2 - y1) / fh - 0.39) + abs(a[2] - b[2]) / fw
            if best_score is None or score < best_score:
                best, best_score = [a, b], score
    return best


def mouth_row(img: np.ndarray, y0: float, y1: float, x0: float, x1: float, default: float) -> float:
    """The mouth line: dark AND colored. Rows score z(chroma) - z(lightness) inside the window, so the
    lips win over a mustache or goatee (darker but gray) and over plain shadow (darker but not redder)."""
    y0, y1 = int(max(0, y0)), int(min(img.shape[0], y1))
    x0, x1 = int(max(0, x0)), int(min(img.shape[1], x1))
    if y1 - y0 < 4 or x1 - x0 < 2:
        return default
    lab = lab_image(img[y0:y1, x0:x1])
    Lr = lab[..., 0].mean(axis=1)
    Cr = np.hypot(lab[..., 1], lab[..., 2]).mean(axis=1)
    z = lambda v: (v - v.mean()) / max(1e-4, float(v.std()))  # noqa: E731
    score = cv2.GaussianBlur((z(Cr) - z(Lr)).reshape(-1, 1).astype(np.float32), (1, 5), 0).ravel()
    return float(y0 + int(np.argmax(score)))


def locate(img: np.ndarray, face) -> dict:
    y1, y2, x1, x2 = face
    fw, fh = float(x2 - x1), float(y2 - y1)
    cx = (x1 + x2) / 2
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    L = gray.astype(np.float32) / 255.0
    pair = find_eye_pair(gray, face)
    if pair:
        eye_y = (pair[0][1] + pair[1][1]) / 2
        eyes = [(pair[0][0], eye_y), (pair[1][0], eye_y)]
        cx = (pair[0][0] + pair[1][0]) / 2 * 0.6 + cx * 0.4  # the eye midpoint is a better face center than the box
        source = "haar"
    else:
        eye_y = y1 + 0.385 * fh
        eyes = [(cx - 0.21 * fw, eye_y), (cx + 0.21 * fw, eye_y)]
        source = "ratios"
    eye_dx = (eyes[1][0] - eyes[0][0]) / 2
    brow_y = min(darkest_row(L, eye_y - 0.17 * fh, eye_y - 0.035 * fh, eyes[0][0] - 0.08 * fw, eyes[0][0] + 0.08 * fw, eye_y - 0.09 * fh),
                 darkest_row(L, eye_y - 0.17 * fh, eye_y - 0.035 * fh, eyes[1][0] - 0.08 * fw, eyes[1][0] + 0.08 * fw, eye_y - 0.09 * fh))
    # below the eyes every feature is searched near a prior set by the eye distance (a beard, a shadow or a
    # mustache can be the darkest row anywhere, so the search window stays small). Priors from Pat's
    # photo and the synthetic set: nose bottom 0.78, mouth 1.2, chin 1.35 to 2.4 eye distances below the eyes.
    iod = 2 * eye_dx if source == "haar" else 0.42 * fw
    nose_y = darkest_row(L, eye_y + 0.64 * iod, eye_y + 0.92 * iod, cx - 0.07 * fw, cx + 0.07 * fw, eye_y + 0.78 * iod)
    mouth_y = mouth_row(img, max(nose_y + 0.22 * iod, eye_y + 1.04 * iod), eye_y + 1.38 * iod, cx - 0.08 * fw, cx + 0.08 * fw,
                        eye_y + 1.2 * iod)
    # chin: the biggest light-to-dark step going down the middle (skin into the shadow under the jaw)
    c0, c1 = int(max(mouth_y + 0.3 * iod, eye_y + 1.35 * iod)), int(min(img.shape[0] - 2, eye_y + 2.4 * iod))
    chin_y = min(y2 - 0.03 * fh, eye_y + 2.1 * iod)
    if c1 - c0 > 6:
        col = cv2.GaussianBlur(L[c0:c1, int(cx - 0.1 * fw):int(cx + 0.1 * fw)].mean(axis=1).reshape(-1, 1), (1, 7), 0).ravel()
        step = col[:-4] - col[4:]
        if step.size and step.max() > 0.04:
            chin_y = float(c0 + int(np.argmax(step)) + 2)
    chin_y = float(np.clip(chin_y, max(mouth_y + 0.3 * iod, eye_y + 1.35 * iod), eye_y + 2.4 * iod))
    return {"cx": float(cx), "fw": fw, "fh": fh, "eye_y": float(eye_y), "eyes": eyes, "eye_dx": float(eye_dx), "brow_y": float(brow_y),
            "nose_y": float(nose_y), "mouth_y": float(mouth_y), "chin_y": chin_y, "eye_source": source, "box": tuple(int(v) for v in face),
            "iod": float(iod)}


# ------------------------------------------------------------------------------------ white balance
def white_balance(img: np.ndarray, person: np.ndarray, geo: dict) -> tuple[np.ndarray, dict]:
    """Gains that make near-neutral background (and eye whites, when visible) gray. See the module notes."""
    rgb = img[..., ::-1].astype(np.float32)
    lin = srgb_to_linear(rgb)
    lab = lab_image(cv2.GaussianBlur(img, (0, 0), 1.0))
    chroma = np.hypot(lab[..., 1], lab[..., 2])
    unclipped = rgb.max(axis=2) < 248
    neutral = (person < 0.1) & unclipped & (lab[..., 0] > 0.35) & (lab[..., 0] < 0.97) & (chroma < 0.07)
    votes, info = [], {"neutral_px": int(neutral.sum())}
    if neutral.sum() > 0.01 * neutral.size:
        mean = lin[neutral].mean(axis=0)
        votes.append((mean, 1.0))
    # eye whites: bright, low-chroma pixels inside the two eye boxes
    fw = geo["fw"]
    sclera = np.zeros(img.shape[:2], bool)
    for ex, ey in geo["eyes"]:
        sclera |= box(img.shape, ey - 0.05 * fw, ey + 0.05 * fw, ex - 0.13 * fw, ex + 0.13 * fw)
    if sclera.any():
        bright = lab[..., 0] > np.percentile(lab[..., 0][sclera], 85)
        sclera &= bright & (chroma < 0.06) & unclipped
    info["sclera_px"] = int(sclera.sum())
    if sclera.sum() >= 15:
        votes.append((lin[sclera].mean(axis=0), 0.35))
    if not votes:
        info["gains"] = [1.0, 1.0, 1.0]
        return img.copy(), info
    total = sum(w for _, w in votes)
    log_mean = sum(w * np.log(np.maximum(m, 1e-4)) for m, w in votes) / total
    mean = np.exp(log_mean)
    gains = mean.mean() / mean
    gains = gains / gains[1]
    gains = np.clip(gains, 0.88, 1.12)
    gains = 1.0 + 0.8 * (gains - 1.0)
    info["gains"] = [round(float(g), 3) for g in gains]
    balanced = linear_to_srgb(lin * gains[None, None, :])[..., ::-1]
    return np.clip(balanced, 0, 255).astype(np.uint8), info


# ------------------------------------------------------------------------------------ skin
def measure_skin(lab: np.ndarray, person: np.ndarray, geo: dict) -> dict:
    cx, fw, fh = geo["cx"], geo["fw"], geo["fh"]
    shape = lab.shape
    forehead = box(shape, geo["brow_y"] - 0.13 * fh, geo["brow_y"] - 0.035 * fh, cx - 0.17 * fw, cx + 0.17 * fw)
    cheeks = (box(shape, geo["eye_y"] + 0.10 * fh, geo["mouth_y"] - 0.04 * fh, cx - 0.36 * fw, cx - 0.13 * fw)
              | box(shape, geo["eye_y"] + 0.10 * fh, geo["mouth_y"] - 0.04 * fh, cx + 0.13 * fw, cx + 0.36 * fw))
    sel = (forehead | cheeks) & (person > 0.5)
    if sel.sum() < 40:
        sel = forehead | cheeks
    first = median_lab(lab, sel)
    if first is None:
        first = rgb_to_oklab((224, 172, 138))[0]
    near = sel & (dist(lab, first) < 0.09)
    Ls = lab[..., 0]
    if near.sum() > 20:
        mL = float(np.median(Ls[near]))
        near &= (Ls > mL - 0.05) & (Ls < mL + 0.07)   # no shadows, no shine
    skin = median_lab(lab, near) if near.sum() > 20 else first
    if near.sum() > 20:
        # the base tone of a pixel-art face is the lit mid tone: 60th percentile of lightness, median hue
        skin = np.array([float(np.percentile(Ls[near], 60)), skin[1], skin[2]], np.float32)
    # the face's own shadow tone: skin-hued pixels over the whole face, 12th percentile of lightness
    oval = np.zeros(shape[:2], np.uint8)
    cv2.ellipse(oval, (int(cx), int((geo["brow_y"] + geo["chin_y"]) / 2)), (int(0.46 * fw), int((geo["chin_y"] - geo["brow_y"]) / 2 + 0.05 * fh)),
                0, 0, 360, 1, -1)
    ab_near = np.linalg.norm(lab[..., 1:] - skin[None, None, 1:], axis=2) < 0.035
    shade_sel = (oval > 0) & ab_near & (Ls < skin[0] + 0.02) & (Ls > skin[0] - 0.25)
    shadow_dl = float(np.clip(np.percentile(Ls[shade_sel], 12) - skin[0], -0.13, -0.06)) if shade_sel.sum() > 50 else -0.095
    return {"lab": skin, "rgb": lab_to_rgb_tuple(skin), "shadow_dl": round(shadow_dl, 3), "samples": int(near.sum())}


# ------------------------------------------------------------------------------------ hair
def head_model(geo: dict) -> dict:
    """The skull outline assumed under the hair: eyes at mid-head (vertex as far above the eyes as the chin is below)."""
    e2c = geo["chin_y"] - geo["eye_y"]
    return {"cx": geo["cx"], "cy": geo["brow_y"], "a": 0.5 * geo["fw"], "up": geo["brow_y"] - (geo["eye_y"] - e2c),
            "down": geo["chin_y"] - geo["brow_y"], "n_up": 2.6, "n_down": 2.0}


def skull_radius(model: dict, theta: np.ndarray) -> np.ndarray:
    """Distance from the brow center to the assumed skull outline along angle theta (0 = right, pi/2 = up)."""
    c, s = np.cos(theta), np.sin(theta)
    b = np.where(s >= 0, model["up"], model["down"])
    n = np.where(s >= 0, model["n_up"], model["n_down"])
    return 1.0 / np.power(np.power(np.abs(c) / model["a"], n) + np.power(np.abs(s) / b, n), 1.0 / n)


def measure_hair(img: np.ndarray, lab: np.ndarray, person: np.ndarray, geo: dict, skin_lab) -> dict:
    cx, fw, fh = geo["cx"], geo["fw"], geo["fh"]
    shape = lab.shape
    model = head_model(geo)
    top = model["cy"] - model["up"]
    Ls = lab[..., 0]
    tex = cv2.blur(local_std(Ls, 5), (9, 9))
    not_skin = ~skin_like(lab, skin_lab) & (dist(lab, skin_lab) > 0.06)
    band = box(shape, top - 0.45 * fw, geo["brow_y"] - 0.02 * fh, cx - 0.62 * fw, cx + 0.62 * fw) & (person > 0.5) & not_skin
    color = robust_median(lab, band & (tex > 0.006), spread=0.10) if (band & (tex > 0.006)).sum() > 30 else robust_median(lab, band, 0.10)
    # coverage: the crown, from the assumed skull top halfway down to the brows (a high forehead still counts as covered)
    coverage_band = box(shape, top, top + 0.5 * (geo["brow_y"] - top), cx - 0.25 * fw, cx + 0.25 * fw)
    if color is None:
        L, C, h = lch(lab_to_rgb_tuple(skin_lab))
        color = rgb_to_oklab(from_lch(max(0.2, L - 0.25), C * 0.8, h))[0]
    contrast = float(np.linalg.norm(color - skin_lab))
    tol = float(np.clip(0.11 + 0.25 * (color[0] - 0.3), 0.09, 0.16))  # light hair varies more in the photo than black hair
    hairish = (person > 0.5) & not_skin & (dist(lab, color) < tol) & (tex > 0.003)  # 0.003: only flat walls and screens fail
    # the face is never hair (brows, eyes, nostrils, a beard, the shadow side of the face), and neither
    # is the neck; hair beside the face and below the ears stays
    core = np.zeros(shape[:2], np.uint8)
    cv2.ellipse(core, (int(cx), int(geo["chin_y"] - 0.5 * (geo["chin_y"] - geo["brow_y"]))),
                (int(0.47 * fw), int(0.5 * (geo["chin_y"] - geo["brow_y"]) + 0.02 * fh)), 0, 0, 360, 1, -1)
    core[:int(geo["brow_y"] - 0.02 * fh)] = 0
    core[int(geo["mouth_y"]):, max(0, int(cx - 0.40 * fw)):int(cx + 0.40 * fw)] = 1
    hairish &= core == 0
    hairish = cv2.morphologyEx(hairish.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    hairish = cv2.morphologyEx(hairish, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)) > 0
    # keep only pieces that touch the region around the skull top and temples
    count, labels, stats, _ = cv2.connectedComponentsWithStats(hairish.astype(np.uint8))
    anchor = box(shape, top - 0.5 * fw, geo["brow_y"] - 0.12 * fh, cx - 0.75 * fw, cx + 0.75 * fw)  # the crown, not the brows
    keep = np.zeros(count, bool)
    for i in range(1, count):
        if stats[i, cv2.CC_STAT_AREA] >= 0.002 * fw * fw and anchor[labels == i].any():
            keep[i] = True
    hair_mask = keep[labels] & hairish
    # hair color from the final mask, a touch below the median: photo hair carries a lot of shine
    if hair_mask.sum() > 40:
        vals = lab[hair_mask]
        Lq = np.percentile(vals[:, 0], [25, 50])
        mid = vals[(vals[:, 0] >= Lq[0]) & (vals[:, 0] <= Lq[1])]
        if len(mid) > 20:
            color = np.median(mid, axis=0)
    # dark hair photographs almost colorless; unless it is truly gray or black-blue, keep a trace of
    # its own warm hue so it reads as dark brown, not as a gray helmet
    L_h, C_h = float(color[0]), float(math.hypot(color[1], color[2]))
    hue_h = math.degrees(math.atan2(color[2], color[1])) % 360
    if L_h < 0.45 and C_h < 0.02 and 15 <= hue_h <= 110:
        scale = 0.02 / max(C_h, 1e-4)
        color = np.array([L_h, color[1] * scale, color[2] * scale], np.float32)
    result = {"lab": color, "rgb": lab_to_rgb_tuple(color), "mask": hair_mask, "model": model, "contrast": contrast}
    result.update(hair_shape(img, lab, person, geo, skin_lab, hair_mask, model))
    return result


def hair_shape(img, lab, person, geo, skin_lab, hair_mask, model) -> dict:
    """Coverage, height, width, length, ears, texture and part, all from the hair mask, in face widths."""
    cx, fw, fh = geo["cx"], geo["fw"], geo["fh"]
    shape = lab.shape
    top = model["cy"] - model["up"]
    coverage_band = box(shape, top, top + 0.5 * (geo["brow_y"] - top), cx - 0.25 * fw, cx + 0.25 * fw)
    coverage = float((hair_mask & coverage_band).sum() / max(1, coverage_band.sum()))
    ys, xs = np.nonzero(hair_mask)
    metrics = {"coverage": round(coverage, 3)}
    if ys.size:
        metrics["height_above"] = round(float((geo["brow_y"] - ys.min()) / fw), 3)
        metrics["top_above_skull"] = round(float((top - ys.min()) / fw), 3)
        row_t = int(geo["brow_y"] - 0.05 * fh)
        spans = [np.flatnonzero(hair_mask[y]) for y in range(max(0, int(ys.min())), max(1, row_t))]
        widths = [s[-1] - s[0] + 1 for s in spans if s.size]
        metrics["width_beyond"] = round(max(0.0, (float(np.percentile(widths, 85)) - fw) / fw) if widths else 0.0, 3)
        strips = (box(shape, geo["nose_y"], geo["chin_y"] + 0.35 * fh, cx - 0.85 * fw, cx - 0.42 * fw)
                  | box(shape, geo["nose_y"], geo["chin_y"] + 0.35 * fh, cx + 0.42 * fw, cx + 0.85 * fw))
        metrics["below_ears"] = round(float((strips & hair_mask).sum() / max(1, strips.sum())), 3)
        metrics["lowest"] = round(float((ys.max() - geo["chin_y"]) / fh), 3)
    else:
        metrics.update({"height_above": 0.0, "top_above_skull": 0.0, "width_beyond": 0.0, "below_ears": 0.0, "lowest": -1.0})
    # ears: skin beside the face between the eyes and the nose, or hair over that spot
    ears = {}
    for side, sign in (("left", -1), ("right", 1)):
        zone = box(shape, geo["eye_y"], geo["nose_y"] + 0.02 * fh, *sorted((cx + sign * 0.47 * fw, cx + sign * 0.62 * fw)))
        skin_frac = float((zone & (dist(lab, skin_lab) < 0.10) & (person > 0.5)).sum() / max(1, zone.sum()))
        hair_frac = float((zone & hair_mask).sum() / max(1, zone.sum()))
        ears[side] = "covered" if hair_frac > 0.45 else "visible" if skin_frac > 0.25 else "unclear"
    return {"metrics": metrics, "ears": ears, "texture": hair_texture(img, lab[..., 0], hair_mask, fw),
            "part": hair_part(hair_mask, geo, lab, skin_lab)}



def hair_texture(img: np.ndarray, L: np.ndarray, mask: np.ndarray, fw: float) -> dict:
    """Curly or straight, from two cues measured inside the hair mask.

    - clump: local contrast at curl scale (std of lightness in a window about fw/12 wide) over the
      hair, divided by the hair's mean lightness. Curls throw many small highlight and shadow clumps.
    - coherence: structure-tensor coherence (0 random, 1 all strands parallel). Straight hair is
      combed into long parallel strands; curls point every way.
    - rough: perimeter of the hair mask over the perimeter of the same mask smoothed at curl scale
      (open and close with a disc about fw/10 wide). Curly hair has a clumped, bumpy edge; a long
      straight curtain has a concave outline but a smooth one, so the hull is not the reference.
    curly when score = (0.65 - coherence) * 4 + (rough - 1.0) * 2 > 0.4. Coherence carries most of
    the weight: 0.44 on Pat's curls, 0.77 to 0.94 on the straight synthetic heads. clump is reported
    only (it inflates on dark hair, where the mean lightness is small).
    """
    if mask.sum() < 200:
        return {"kind": "straight", "score": 0.0}
    k = max(5, int(fw / 12) | 1)
    std = local_std(L, k)
    inner = cv2.erode(mask.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    if inner.sum() < 100:
        inner = mask
    clump = float(np.median(std[inner]) / max(0.05, float(np.mean(L[inner]))))
    gx = cv2.Sobel(L.astype(np.float32), cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(L.astype(np.float32), cv2.CV_32F, 0, 1, ksize=3)
    sig = max(2.0, fw / 25)
    jxx, jyy, jxy = (cv2.GaussianBlur(v, (0, 0), sig) for v in (gx * gx, gy * gy, gx * gy))
    lam_diff = np.sqrt((jxx - jyy) ** 2 + 4 * jxy ** 2)
    coh = lam_diff / np.maximum(1e-6, jxx + jyy)
    coherence = float(np.median(coh[inner]))
    def perimeter(m):
        contours, _ = cv2.findContours(m.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        return sum(cv2.arcLength(c, True) for c in contours if cv2.contourArea(c) > 0.001 * fw * fw)

    disc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (max(5, int(fw / 10) | 1),) * 2)
    smooth = cv2.morphologyEx(cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, disc), cv2.MORPH_CLOSE, disc)
    rough = float(perimeter(mask) / max(1.0, perimeter(smooth)))
    score = (0.65 - coherence) * 4 + (rough - 1.0) * 2
    return {"kind": "curly" if score > 0.4 else "straight", "score": round(score, 3), "clump": round(clump, 3),
            "coherence": round(coherence, 3), "rough": round(rough, 3)}


def hair_part(mask: np.ndarray, geo: dict, lab: np.ndarray | None = None, skin_lab=None) -> str:
    """left, right or none (sides of the picture).

    Two cues, either one decides:
    - hairline: the hairline sits higher on the part side; the median hairline row beside the middle
      differs between the sides by more than 0.04 face heights;
    - part line: a narrow column of skin (or a gap) running down through the hair from the crown,
      at least 0.08 face widths off the middle, with hair on both sides of it.
    """
    cx, fw, fh = geo["cx"], geo["fw"], geo["fh"]
    lines = {}
    for side, sign in (("left", -1), ("right", 1)):
        cols = range(int(cx + sign * 0.05 * fw), int(cx + sign * 0.33 * fw), sign)
        lows = []
        for x in cols:
            if not 0 <= x < mask.shape[1]:
                continue
            ys = np.flatnonzero(mask[:int(geo["brow_y"] - 0.04 * fh), x])
            if ys.size:
                lows.append(ys.max())
        lines[side] = float(np.median(lows)) if len(lows) > 3 else None
    if lines["left"] is not None and lines["right"] is not None:
        gap = (lines["left"] - lines["right"]) / fh
        if gap < -0.04:
            return "left"   # the left hairline is higher (smaller y): the part sits on the left of the picture
        if gap > 0.04:
            return "right"
    # part line: in the crown band, a thin column of skin (or scalp) with hair close on both sides. Measured on
    # the photo itself, since the hair mask's clean-up closes gaps this thin.
    ys = np.flatnonzero(mask.any(axis=1))
    if ys.size == 0 or lab is None or skin_lab is None:
        return "none"
    y0 = int(ys.min() + 0.02 * fh)
    y1 = int(min(geo["brow_y"] - 0.12 * fh, y0 + 0.16 * fh))
    if y1 - y0 < 5:
        return "none"
    near = cv2.dilate(mask.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    scalp = skin_like(lab, skin_lab, drop=0.4) & near
    xs = np.arange(int(cx - 0.35 * fw), int(cx + 0.35 * fw))
    xs = xs[(xs >= 8) & (xs < mask.shape[1] - 8)]
    if not xs.size:
        return "none"
    col = scalp[y0:y1].mean(axis=0)
    hairy = mask[y0:y1].mean(axis=0)
    step = max(3, int(0.04 * fw))
    best, best_x = 0.0, None
    for x in xs:
        if abs(x - cx) < 0.08 * fw:
            continue
        around = min(hairy[max(0, x - step):x - 1].mean(), hairy[x + 2:x + step].mean())
        score = col[x - 1:x + 2].max() - 0.5 * (col[max(0, x - step):x - 2].mean() + col[x + 3:x + step].mean())
        if around > 0.7 and score > best:
            best, best_x = float(score), x
    if best_x is not None and best > 0.4:
        return "left" if best_x < cx else "right"
    return "none"


# ------------------------------------------------------------------------------------ face features
def measure_brows(lab: np.ndarray, geo: dict, skin_lab, hair_lab) -> dict:
    fw, fh = geo["fw"], geo["fh"]
    Ls = lab[..., 0]
    thick, colors = [], []
    for ex, _ in geo["eyes"]:
        y0, y1 = int(geo["brow_y"] - 0.07 * fh), int(geo["brow_y"] + 0.06 * fh)
        x0, x1 = int(ex - 0.10 * fw), int(ex + 0.10 * fw)
        if y1 <= y0 or x1 <= x0 or y0 < 0:
            continue
        region = Ls[y0:y1, x0:x1]
        dark = region < skin_lab[0] - 0.10
        dark = cv2.morphologyEx(dark.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8)) > 0
        counts = dark.sum(axis=0)
        filled = counts[counts > 0]
        if filled.size > 0.4 * counts.size:
            thick.append(float(np.median(filled)) / fh)
            px = lab[y0:y1, x0:x1][dark]
            colors.append(np.median(px[px[:, 0] <= np.percentile(px[:, 0], 40)], axis=0))
    if not thick:
        return {"thickness": "medium", "ratio": None, "rgb": None}
    ratio = float(np.mean(thick))
    kind = "thin" if ratio < 0.022 else "thick" if ratio > 0.036 else "medium"
    color = np.median(np.array(colors), axis=0)
    return {"thickness": kind, "ratio": round(ratio, 4), "rgb": lab_to_rgb_tuple(color), "lab": color}


def measure_eye_color(lab: np.ndarray, geo: dict, skin_lab) -> dict:
    fw = geo["fw"]
    Ls = lab[..., 0]
    chroma = np.hypot(lab[..., 1], lab[..., 2])
    sel = np.zeros(lab.shape[:2], bool)
    for ex, ey in geo["eyes"]:
        sel |= box(lab.shape, ey - 0.035 * fw, ey + 0.035 * fw, ex - 0.06 * fw, ex + 0.06 * fw)
    iris = sel & (dist(lab, skin_lab) > 0.08) & (Ls > 0.2) & ~((Ls > 0.7) & (chroma < 0.04))
    if iris.sum() < 8:
        return {"kind": "dark", "rgb": None}
    med = np.median(lab[iris], axis=0)
    L, C = float(med[0]), float(math.hypot(med[1], med[2]))
    hue = float(math.degrees(math.atan2(med[2], med[1])) % 360)
    if C > 0.022 and 150 <= hue <= 290:
        kind = "blue" if hue >= 200 else "green"
    elif L > 0.46 and C < 0.03:
        kind = "gray"
    elif L > 0.42:
        kind = "hazel"
    else:
        kind = "brown"
    return {"kind": kind, "rgb": lab_to_rgb_tuple(med), "L": round(L, 3), "C": round(C, 3), "hue": round(hue, 1)}


def detect_glasses(img: np.ndarray, lab: np.ndarray, geo: dict, skin_lab) -> dict:
    """Glasses from a frame line across the nose bridge plus rim or temple-arm lines beside the eyes.

    - bridge: for every column across the middle of the nose bridge (cx +- 0.035 fw, from a little
      above the eyes to just below the eye line) the darkest pixel's contrast against its own column.
      Brows never cross the middle and bare skin is smooth there, so a frame shows up as a thin line
      in almost every column, at almost the same row. A column where a lens rim runs down (dark over
      70 percent of the rows) counts too: a narrow bridge puts the inner rims inside the zone.
    - rims: a thin dark horizontal line under each eye (the lower rim).
    - arms: a thin dark horizontal line from the outer eye corner to the side of the face.
    - shine: very bright, colorless specks over the eye boxes (lens reflections), reported only.
    on when bridge >= 0.75 and (rims >= 0.7 or arms >= 0.5), or bridge >= 0.95 and (rims or arms) >= 0.4.
    The rims alone never decide: the crease under a bare eye is a thin dark line too (0.82 on Pat's
    photo, no glasses), and a nose-bridge shadow can fill part of the bridge zone (0.6 on Pat's).
    Shape: from each eye, rays find the lens rim straight outward (a) and straight down (b); a third ray
    toward the lower outer corner of that a x b box meets a rectangular frame at the corner (distance
    ratio 1.0) and a round one about 0.71 of the way; round below 0.86.
    """
    cx, fw = geo["cx"], geo["fw"]
    Ls = cv2.GaussianBlur(lab[..., 0], (0, 0), max(0.8, fw / 140))
    ey = geo["eye_y"]
    (lx, _), (rx, _) = geo["eyes"]
    ref = float(skin_lab[0])

    def line_columns(y0, y1, x0, x1, depth=0.07, rims_count=False):
        y0, y1, x0, x1 = int(max(0, y0)), int(min(Ls.shape[0], y1)), int(max(0, x0)), int(min(Ls.shape[1], x1))
        if y1 - y0 < 3 or x1 - x0 < 3:
            return 0.0, None, []
        region = Ls[y0:y1, x0:x1]
        lows = region.min(axis=0)
        rows = region.argmin(axis=0)
        contrast = np.median(region, axis=0) - lows
        hit = (contrast > depth * 0.6) & (lows < ref - depth)
        width = (region < (lows + np.median(region, axis=0)) / 2).sum(axis=0)
        thin = hit & (width <= max(3, 0.05 * fw))
        if rims_count:
            # a lens rim running down the column: dark (well below the skin) over most of the rows
            rim_col = (region < ref - 2 * depth).mean(axis=0) > 0.7
            hit = thin | rim_col
        else:
            hit = thin
        pts = [(y0 + int(rows[i]), x0 + i) for i in np.flatnonzero(hit)]
        return float(hit.mean()), (float(np.std(rows[hit])) if hit.sum() > 2 else None), pts

    bridge, bridge_spread, bridge_pts = line_columns(ey - 0.12 * fw, ey + 0.03 * fw, cx - 0.035 * fw, cx + 0.035 * fw, rims_count=True)
    if bridge_spread is not None and bridge_spread > 0.02 * fw:
        bridge *= 0.5  # the "line" wanders: not a frame
    rims, arm_scores, pts = [], [], list(bridge_pts)
    for ex, sign in ((lx, -1), (rx, 1)):
        r, _, p = line_columns(ey + 0.06 * fw, ey + 0.17 * fw, ex - 0.10 * fw, ex + 0.10 * fw)
        rims.append(r)
        pts += p
        a0, a1 = sorted((ex + sign * 0.14 * fw, cx + sign * 0.47 * fw))
        a, _, p = line_columns(ey - 0.06 * fw, ey + 0.05 * fw, a0, a1)
        arm_scores.append(a)
        pts += p
    rim, arm = float(min(rims)), float(max(arm_scores))
    chroma = np.hypot(lab[..., 1], lab[..., 2])
    shine_zone = np.zeros(lab.shape[:2], bool)
    for ex, _ in geo["eyes"]:
        shine_zone |= box(lab.shape, ey - 0.09 * fw, ey + 0.09 * fw, ex - 0.14 * fw, ex + 0.14 * fw)
    shine = float(((lab[..., 0] > 0.93) & (chroma < 0.03) & shine_zone).sum() / max(1, shine_zone.sum()))
    on = (bridge >= 0.75 and (rim >= 0.7 or arm >= 0.5)) or (bridge >= 0.95 and max(rim, arm) >= 0.4)
    result = {"on": bool(on), "bridge": round(bridge, 3), "rim": round(rim, 3), "arm": round(arm, 3), "shine": round(shine, 4)}
    if on and pts:
        ys, xs = zip(*pts)
        frame = np.median(lab[np.array(ys), np.array(xs)], axis=0)
        result["rgb"] = lab_to_rgb_tuple(frame)
        framey = (dist(lab, frame) < 0.10) & (Ls < ref - 0.06)

        def hit(ex, dx, dy, r0, r1):
            """Distance from the eye center to the first frame pixel along (dx, dy), or None."""
            n = math.hypot(dx, dy)
            for r in np.arange(r0, r1, 0.5):
                x, y = int(round(ex + dx / n * r)), int(round(ey + dy / n * r))
                if 0 <= y < framey.shape[0] and 0 <= x < framey.shape[1] and framey[y, x]:
                    return float(r)
            return None

        ratios = []
        for ex, sign in ((lx, -1), (rx, 1)):
            a = hit(ex, sign, 0, 0.14 * fw, 0.32 * fw)      # outer side of the lens
            b = hit(ex, 0, 1, 0.08 * fw, 0.26 * fw)         # bottom rim
            if a is None or b is None:
                continue
            d = hit(ex, sign * a, b, 0.10 * fw, 0.45 * fw)  # toward the lower outer corner of the box a x b
            if d is not None:
                ratios.append(d / math.hypot(a, b))
        # a rectangle meets that diagonal at its corner (ratio 1), a circle or oval at about 0.71
        if ratios:
            result["corner_ratio"] = round(float(np.mean(ratios)), 3)
            result["shape"] = "round" if np.mean(ratios) < 0.86 else "rect"
        else:
            result["shape"] = "rect"
    return result


def detect_facial_hair(lab: np.ndarray, geo: dict, skin_lab, hair_lab, person: np.ndarray | None = None) -> dict:
    """none, stubble, mustache, goatee or beard from hair-colored, grayer or speckled pixels on the lower face.

    Each zone (upper lip, chin, the two jaw sides, cut to the lower face and the person) is compared
    with the upper cheeks. Shadow is the trap: overhead light darkens the whole lower face, but
    shadowed skin keeps its chroma per unit of lightness (C/L) and stays smooth. So:
    - a pixel is "hairy" when it is darker than the cheek by 0.08 with its C/L under 60 percent of the
      cheek's, or close to the hair color and either darker by 0.10 (dark brown beards keep their
      chroma) or gray (white beards are not darker); a zone is full above 45 percent;
    - a zone is "speckled" (stubble) when its fine texture (lightness std in a 3 px window) is more
      than 1.8 times the cheek's, or its median C/L is under 80 percent of the cheek's while it is
      darker by 0.03; stubble needs three speckled or full zones.
    Lips are cut out as the pixels more saturated than the cheek.
    """
    cx, fw, fh = geo["cx"], geo["fw"], geo["fh"]
    shape = lab.shape
    Ls = lab[..., 0]
    chroma = np.hypot(lab[..., 1], lab[..., 2])
    cpl = chroma / np.maximum(0.05, Ls)
    fine = local_std(Ls, 3)
    ref_zone = (box(shape, geo["eye_y"] + 0.12 * fh, geo["nose_y"] - 0.02 * fh, cx - 0.34 * fw, cx - 0.16 * fw)
                | box(shape, geo["eye_y"] + 0.12 * fh, geo["nose_y"] - 0.02 * fh, cx + 0.16 * fw, cx + 0.34 * fw))
    ref_zone &= skin_like(lab, skin_lab)
    if ref_zone.sum() < 20:
        return {"kind": "none", "zones": {}}
    refL, refC, refR = float(np.median(Ls[ref_zone])), float(np.median(chroma[ref_zone])), float(np.median(cpl[ref_zone]))
    refT = float(np.median(fine[ref_zone]))
    lips = (chroma > refC * 1.2) & (cpl > refR * 1.1)
    # the lower face as a half ellipse from the nose to the chin, so the jaw zones never reach the wall
    oval = np.zeros(shape[:2], np.uint8)
    cv2.ellipse(oval, (int(cx), int(geo["nose_y"])), (int(0.46 * fw), int(geo["chin_y"] - geo["nose_y"] + 0.03 * fh)), 0, 0, 180, 1, -1)
    oval[int(geo["nose_y"]) - 1:int(geo["nose_y"]) + 1] = 1
    inside = oval > 0
    inside[:int(geo["nose_y"])] = True
    if person is not None:
        inside &= person > 0.5
    zones = {
        "lip": box(shape, geo["nose_y"] + 0.015 * fh, geo["mouth_y"] - 0.015 * fh, cx - 0.13 * fw, cx + 0.13 * fw),
        "chin": box(shape, geo["mouth_y"] + 0.05 * fh, min(geo["chin_y"] - 0.02 * fh, geo["mouth_y"] + 0.5 * geo.get("iod", 0.42 * fw)),
                    cx - 0.12 * fw, cx + 0.12 * fw),
        "jaw_l": box(shape, geo["mouth_y"] - 0.04 * fh, geo["chin_y"] - 0.06 * fh, cx - 0.40 * fw, cx - 0.20 * fw),
        "jaw_r": box(shape, geo["mouth_y"] - 0.04 * fh, geo["chin_y"] - 0.06 * fh, cx + 0.20 * fw, cx + 0.40 * fw),
    }
    near_hair = dist(lab, hair_lab) < 0.09
    # gray against the cheek and darker, or the hair's own color and darker (a dark brown beard on brown
    # skin keeps its chroma), or the hair's own color and gray (a white beard is not darker)
    hairy_px = ((cpl < 0.6 * refR) & (Ls < refL - 0.08)) | (near_hair & (Ls < refL - 0.10)) | (near_hair & (cpl < 0.6 * refR))
    scores = {}
    for name, zone in zones.items():
        zone = zone & ~lips & inside
        if zone.sum() < 10:
            scores[name] = {"hairy": 0.0, "dl": 0.0, "dc": 1.0, "tex": 1.0}
            continue
        hairy = float((zone & hairy_px).sum() / zone.sum())
        dl = float(np.median(Ls[zone]) - refL)
        dc = float(np.median(cpl[zone]) / max(1e-3, refR))
        tx = float(np.median(fine[zone]) / max(1e-4, refT))
        scores[name] = {"hairy": round(hairy, 3), "dl": round(dl, 3), "dc": round(dc, 3), "tex": round(tx, 2)}

    def full(z):
        return scores[z]["hairy"] > 0.45

    def speckled(z):
        return scores[z]["tex"] > 1.8 or (scores[z]["dl"] < -0.03 and scores[z]["dc"] < 0.80)

    jaw = full("jaw_l") and full("jaw_r")
    if jaw and (full("chin") or full("lip")):
        kind = "beard"
    elif full("chin") and not (full("jaw_l") or full("jaw_r")):
        kind = "goatee"
    elif full("lip") and not full("chin") and not jaw:
        kind = "mustache"
    elif sum(speckled(z) or full(z) for z in ("chin", "jaw_l", "jaw_r", "lip")) >= 3:
        kind = "stubble"
    else:
        kind = "none"
    hair_px = np.zeros(shape[:2], bool)
    for zone in zones.values():
        hair_px |= zone & (Ls < refL - 0.05) & ~lips
    color = lab_to_rgb_tuple(np.median(lab[hair_px], axis=0)) if kind in ("beard", "goatee", "mustache") and hair_px.sum() > 20 else None
    return {"kind": kind, "zones": scores, "rgb": color}


def measure_face_shape(lab: np.ndarray, person: np.ndarray, geo: dict, skin_lab) -> dict:
    """oval, round, square, long or heart from skin widths below the ears and the eye-to-chin length."""
    cx, fw = geo["cx"], geo["fw"]
    skin = skin_like(lab, skin_lab, drop=0.38) & (person > 0.5)  # the jaw's shadow side still counts
    gap = max(2, int(0.08 * fw))

    def width_at(y):
        """Skin extent across one row, walking out from the middle and hopping gaps up to 0.08 fw (the lips)."""
        y = int(y)
        if not 0 <= y < skin.shape[0]:
            return None
        row = skin[max(0, y - 2):y + 3].mean(axis=0) > 0.5
        c = int(cx)
        if not 0 <= c < row.size:
            return None
        edges = []
        for step in (-1, 1):
            x, last, miss = int(c + step * 0.16 * fw), None, 0  # start beside the mouth, not on the lips
            while 0 <= x < row.size and miss <= gap and abs(x - c) < 0.8 * fw:
                if row[x]:
                    last, miss = x, 0
                else:
                    miss += 1
                x += step
            edges.append(last)
        if edges[0] is None or edges[1] is None:
            return None
        return (edges[1] - edges[0] + 1) / fw

    jaw = width_at(geo["mouth_y"])
    chin = width_at(geo["mouth_y"] + 0.6 * (geo["chin_y"] - geo["mouth_y"]))
    length = (geo["chin_y"] - geo["eye_y"]) / fw
    jaw_v = jaw if jaw is not None else 0.88
    chin_v = chin if chin is not None else 0.6
    if length >= 0.98:
        kind = "long"
    elif jaw_v >= 0.90 and chin_v >= 0.70:
        kind = "square"
    elif length <= 0.80 and jaw_v >= 0.86:
        kind = "round"
    elif jaw_v <= 0.76 or chin_v <= 0.46:
        kind = "heart"
    else:
        kind = "oval"
    return {"kind": kind, "jaw": None if jaw is None else round(jaw, 3), "chin": None if chin is None else round(chin, 3),
            "length": round(length, 3)}


# ------------------------------------------------------------------------------------ clothing
def measure_clothes(src: np.ndarray, lab: np.ndarray, geo: dict, skin_lab) -> dict:
    """Shirt, print, collar, placket, jacket, tie and sleeves, all in source-image coordinates."""
    cx, fw, fh, chin = geo["cx"], geo["fw"], geo["fh"], geo["chin_y"]
    H, W = src.shape[:2]
    shape = lab.shape
    skinish = skin_like(lab, skin_lab) | (dist(lab, skin_lab) < 0.08)
    out: dict = {}

    def med(y0, y1, x0, x1, exclude_skin=True, lit=False):
        sel = box(shape, chin + y0 * fh, chin + y1 * fh, cx + x0 * fw, cx + x1 * fw)
        if exclude_skin:
            sel &= ~skinish
        if lit and sel.sum() > 60:
            # fabric folds: a pixel artist picks the lit tone, so drop the darkest third first
            sel &= lab[..., 0] >= np.percentile(lab[..., 0][sel], 35)
        return robust_median(lab, sel, spread=0.14) if sel.sum() > 30 else None

    chest = med(0.55, 1.15, -0.55, 0.55)
    if chest is None:
        chest = med(0.3, 0.7, -0.5, 0.5, exclude_skin=False)
    if chest is None:
        return {"visible": False}
    out["visible"] = True
    # a small print: two distinct color clusters mixed at a fine scale inside the chest box
    sel = box(shape, chin + 0.55 * fh, chin + 1.15 * fh, cx - 0.5 * fw, cx + 0.5 * fw) & ~skinish
    base = chest
    if sel.sum() > 200:
        vals = lab[sel][:: max(1, int(sel.sum()) // 6000)].astype(np.float32)
        crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 1e-4)
        _, labels_k, centers = cv2.kmeans(vals, 2, None, crit, 3, cv2.KMEANS_PP_CENTERS)
        share = float(np.mean(labels_k.ravel() == 0))
        gap = float(np.linalg.norm(centers[0] - centers[1]))
        fine = float(np.median(local_std(lab[..., 0], max(3, int(fw / 20) | 1))[sel]))
        out["print_scores"] = {"share": round(min(share, 1 - share), 3), "gap": round(gap, 3), "fine": round(fine, 4)}
        if min(share, 1 - share) >= 0.15 and gap > 0.10 and fine > 0.035:
            main = 0 if share >= 0.5 else 1
            if 0.3 < share < 0.7:
                # close to half and half: the fabric is the more colorful cluster, or the darker one when
                # both are about as colorful (white dots on blue, not blue dots on light blue)
                chroma = [float(np.hypot(*centers[i][1:])) for i in (0, 1)]
                if abs(chroma[0] - chroma[1]) > 0.015:
                    main = int(np.argmax(chroma))
                else:
                    main = int(np.argmin([centers[0][0], centers[1][0]]))
            base = centers[main].copy()
            # seen from a step back the fabric reads a little lighter than its darkest cluster
            base[0] = base[0] + 0.35 * (float(chest[0]) - base[0])
            out["print"] = lab_to_rgb_tuple(centers[1 - main])
    out["shirt"] = lab_to_rgb_tuple(base)
    shirt_lab = base
    shirtish = (dist(lab, shirt_lab) < 0.14) & ~skinish
    if "print" in out:
        shirtish |= (dist(lab, rgb_to_oklab(out["print"])[0]) < 0.10) & ~skinish
        shirtish = cv2.morphologyEx(shirtish.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)) > 0
    # jacket: the sides of the chest differ from the middle, and agree with each other
    center = med(0.75, 1.3, -0.10, 0.10)
    left, right = med(0.55, 1.25, -0.85, -0.42), med(0.55, 1.25, 0.42, 0.85)
    jacket = False
    if center is not None and left is not None and right is not None:
        side = (left + right) / 2
        gap_c = float(np.linalg.norm(side - center))
        gap_lr = float(np.linalg.norm(left - right))
        out["jacket_scores"] = {"center_vs_sides": round(gap_c, 3), "left_vs_right": round(gap_lr, 3)}
        if gap_c > 0.10 and gap_lr < 0.07:
            jacket = True
            out["jacket"] = lab_to_rgb_tuple(side)
            out["shirt"] = lab_to_rgb_tuple(center)
            shirt_lab = center
            out.pop("print", None)
    out["jacket_on"] = jacket
    # tie: a narrow middle strip unlike the strips beside it, all the way down the chest
    mid = med(0.35, 1.1, -0.035, 0.035)
    flank = [med(0.35, 1.1, -0.17, -0.08), med(0.35, 1.1, 0.08, 0.17)]
    tie = False
    if mid is not None and all(f is not None for f in flank):
        fl = (flank[0] + flank[1]) / 2
        gap_t = float(np.linalg.norm(mid - fl))
        rows = [med(a, a + 0.15, -0.035, 0.035) for a in (0.4, 0.6, 0.8)]
        steady = all(r is not None and np.linalg.norm(r - mid) < 0.06 for r in rows)
        out["tie_scores"] = {"gap": round(gap_t, 3), "steady": steady}
        if gap_t > 0.12 and steady and float(np.linalg.norm(mid - skin_lab)) > 0.10:
            tie = True
            out["tie"] = lab_to_rgb_tuple(mid)
    out["tie_on"] = tie
    # collar: how far the skin (or undershirt) V runs down the middle, compared with beside the neck
    first = {}
    def first_shirt(col):
        start, stop = int(chin + 0.02 * fh), int(min(H, chin + 1.1 * fh))
        if not 0 <= col < W or stop <= start:
            return None
        strip = shirtish[start:stop, max(0, col - 2):col + 3].mean(axis=1) > 0.5
        for i in range(len(strip) - 3):
            if strip[i:i + 4].all():
                return (start + i - chin) / fh
        return None

    for name, dx in (("left", -0.42), ("right", 0.42)):
        first[name] = first_shirt(int(cx + dx * fw))
    # the middle, sampled just beside the exact center so a button placket line does not hide the V
    beside = [v for v in (first_shirt(int(cx - 0.05 * fw)), first_shirt(int(cx + 0.05 * fw))) if v is not None]
    first["center"] = max(beside) if beside else None
    depth = None
    if first["center"] is not None and first["left"] is not None and first["right"] is not None:
        depth = first["center"] - (first["left"] + first["right"]) / 2
    out["neck_scores"] = {k: (None if v is None else round(v, 3)) for k, v in first.items()}
    sides = None if first["left"] is None or first["right"] is None else (first["left"] + first["right"]) / 2
    if tie or (depth is not None and depth > 0.2 and (sides is None or sides < 0.35)):
        out["collar"] = "collar"      # a deep opening with fabric standing up beside the neck
    elif depth is not None and depth > 0.2:
        out["collar"] = "vneck"       # a deep opening with the neckline low at the sides too
    else:
        out["collar"] = "crew"
    # button placket: a vertical edge that stays in the same column all the way down the chest
    placket = False
    y0, y1 = int(chin + 0.5 * fh), int(min(H, chin + 1.5 * fh))
    x0, x1 = int(cx - 0.35 * fw), int(cx + 0.35 * fw)
    if y1 - y0 > 10 and x0 >= 0 and x1 <= W:
        L = lab[y0:y1, x0:x1, 0]
        gx = cv2.Sobel(L, cv2.CV_32F, 1, 0, ksize=3)
        prof = np.abs(cv2.blur(gx, (1, 9)).mean(axis=0))
        prof = cv2.GaussianBlur(prof.reshape(1, -1), (3, 1), 0).ravel()
        middle = prof[int(len(prof) * 0.35):int(len(prof) * 0.65)]
        ratio = float(middle.max() / max(1e-5, np.median(prof)))
        out["placket_ratio"] = round(ratio, 2)
        placket = ratio > 2.6
    out["placket"] = bool(placket or (out["collar"] == "collar" and not jacket))
    # sleeves: skin beside the torso at forearm height and shirt at the upper arm
    out["sleeves"] = "unknown"
    fa0, fa1 = chin + 1.5 * fh, chin + 2.3 * fh  # elbow to wrist on a real body (Pat: elbow 1.5, wrist 2.7 face heights under the chin)
    if fa1 < H:
        short = 0
        for sign in (-1, 1):
            cols = np.arange(int(cx + sign * 0.9 * fw), int(cx + sign * 2.3 * fw), sign)
            cols = cols[(cols >= 0) & (cols < W)]
            if not cols.size:
                continue
            fore = skinish[int(fa0):int(fa1)][:, cols].mean(axis=0)
            upper = shirtish[int(chin + 0.95 * fh):int(chin + 1.3 * fh)][:, cols].mean(axis=0)
            run = np.convolve((fore > 0.35).astype(float), np.ones(max(3, int(0.12 * fw))), "valid")
            if run.size and run.max() >= max(3, int(0.12 * fw)) and upper.max() > 0.4:
                short += 1
        sleeve_zone = shirtish[int(fa0):int(fa1)]
        out["sleeves"] = "short" if short >= 1 else "long" if sleeve_zone.size else "unknown"
    # pants and shoes, only when the photo reaches that far down
    out["pants"] = None
    if chin + 3.9 * fh < H:
        pants = med(3.0, 3.8, -0.4, 0.4, exclude_skin=False, lit=True)
        if pants is not None and float(np.linalg.norm(pants - shirt_lab)) > 0.05:
            out["pants"] = lab_to_rgb_tuple(pants)
            out["pants_type"] = pants_type(pants)
            out["shoes"] = find_shoes(lab, geo, pants)
    return out


def pants_type(pants_lab) -> str:
    L, C = float(pants_lab[0]), float(math.hypot(pants_lab[1], pants_lab[2]))
    hue = float(math.degrees(math.atan2(pants_lab[2], pants_lab[1])) % 360)
    if 215 <= hue <= 285 and C > 0.03 and 0.25 < L < 0.72:
        return "jeans"
    if 50 <= hue <= 110 and L > 0.45 and C > 0.02:
        return "khakis"
    return "slacks"


def find_shoes(lab: np.ndarray, geo: dict, pants_lab) -> tuple[int, int, int] | None:
    cx, fw, fh, chin = geo["cx"], geo["fw"], geo["fh"], geo["chin_y"]
    H = lab.shape[0]
    found = []
    for sign in (-1, 1):
        x = int(cx + sign * 0.45 * fw)
        x0, x1 = max(0, int(x - 0.1 * fw)), min(lab.shape[1], int(x + 0.1 * fw))
        if x1 - x0 < 3:
            continue
        rows = np.median(lab[:, x0:x1], axis=1)
        d = np.linalg.norm(rows - pants_lab[None], axis=1)
        start = int(chin + 3.8 * fh)
        run = max(3, int(0.05 * fh))
        hem = None
        for y in range(start, H - run):
            if (d[y:y + run] > 0.15).all():
                hem = y
                break
        if hem is None or hem + 0.3 * fh >= H:
            continue
        zone = lab[int(hem + 0.06 * fh):int(hem + 0.28 * fh), max(0, int(x - 0.14 * fw)):int(x + 0.14 * fw)].reshape(-1, 3)
        if len(zone) > 30:
            found.append(np.median(zone, axis=0))
    if len(found) == 2 and np.linalg.norm(found[0] - found[1]) < 0.10:
        shoes = (found[0] + found[1]) / 2
        if float(np.linalg.norm(shoes - pants_lab)) > 0.12:  # tan shoes under khakis are too close to call
            return lab_to_rgb_tuple(shoes)
    return None


# ------------------------------------------------------------------------------------ everything
def fallback_person(img: np.ndarray, face) -> np.ndarray:
    """A plain background-color person mask, for when GrabCut loses the head (it keeps only its largest
    piece, and a white collar can cut the head off the torso). Wall colors come from the top strip and
    the side strips above the chin; everything farther than 0.05 in OKLab from all of them is person."""
    height, width = img.shape[:2]
    y1, y2, x1, x2 = face
    lab = lab_image(cv2.GaussianBlur(img, (0, 0), 2.0))
    strip = max(3, int(0.03 * width))
    seed = np.zeros((height, width), bool)
    seed[:strip, :] = True
    seed[:y2, :strip] = True
    seed[:y2, -strip:] = True
    wall = lab[seed].astype(np.float32)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1e-4)
    _, _, centers = cv2.kmeans(wall[:: max(1, len(wall) // 5000)].copy(), 3, None, crit, 2, cv2.KMEANS_PP_CENTERS)
    d = np.min(np.stack([dist(lab, c) for c in centers]), axis=0)
    fg = (d > 0.05).astype(np.uint8)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(fg)
    core = labels[int((y1 + y2) / 2), int((x1 + x2) / 2)]
    keep = np.zeros(count, bool)
    keep[core] = core > 0
    bottom = labels[-5:, int(width * 0.3):int(width * 0.7)].ravel()
    for i in np.unique(bottom):
        keep[i] = keep[i] or i > 0
    fg = keep[labels].astype(np.float32)
    return np.clip(cv2.GaussianBlur(fg, (0, 0), 3), 0, 1)


def analyze(path, detect_face, portrait_crop, person_mask) -> dict:
    """All likeness measurements for one photo. The helpers come from make_idle_avatar / make_sprite_avatar."""
    source = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if source is None:
        raise SystemExit(f"Could not read the photo {path}.")
    face_src = detect_face(source)
    img, face = portrait_crop(source, face_src)
    person = person_mask(img, face)
    y1, y2, x1, x2 = face
    core = person[int(y1 + 0.25 * (y2 - y1)):int(y2 - 0.25 * (y2 - y1)), int(x1 + 0.25 * (x2 - x1)):int(x2 - 0.25 * (x2 - x1))]
    mask_source = "grabcut"
    if core.size and float(core.mean()) < 0.6:
        person = np.maximum(person, fallback_person(img, face))
        mask_source = "grabcut+background"
    geo = locate(img, face)
    geo["mask"] = mask_source
    balanced, wb = white_balance(img, person, geo)
    lab = lab_image(cv2.GaussianBlur(balanced, (0, 0), 1.0))
    skin = measure_skin(lab, person, geo)
    hair = measure_hair(balanced, lab, person, geo, skin["lab"])
    brows = measure_brows(lab, geo, skin["lab"], hair["lab"])
    eyes = measure_eye_color(lab, geo, skin["lab"])
    glasses = detect_glasses(balanced, lab, geo, skin["lab"])
    beard = detect_facial_hair(lab, geo, skin["lab"], hair["lab"], person)
    if beard["kind"] in ("beard", "goatee"):
        lower = np.zeros(lab.shape[:2], np.uint8)
        cv2.ellipse(lower, (int(geo["cx"]), int(geo["eye_y"])), (int(0.62 * geo["fw"]), int(geo["chin_y"] - geo["eye_y"] + 0.12 * geo["fh"])),
                    0, 0, 180, 1, -1)
        hair["mask"] = hair["mask"] & (lower == 0)
        hair.update(hair_shape(balanced, lab, person, geo, skin["lab"], hair["mask"], hair["model"]))
    hair["metrics"]["contrast"] = round(hair["contrast"], 3)
    shape = measure_face_shape(lab, person, geo, skin["lab"])
    # clothing works on the whole balanced source photo (pants and shoes sit below the portrait crop)
    y1s, y2s, x1s, x2s = face_src
    shift_y, shift_x = y1s - face[0], x1s - face[2]
    geo_src = dict(geo, cx=geo["cx"] + shift_x, eye_y=geo["eye_y"] + shift_y, brow_y=geo["brow_y"] + shift_y,
                   nose_y=geo["nose_y"] + shift_y, mouth_y=geo["mouth_y"] + shift_y, chin_y=geo["chin_y"] + shift_y,
                   eyes=[(x + shift_x, y + shift_y) for x, y in geo["eyes"]])
    gains = np.array(wb["gains"], np.float32)
    src_bal = np.clip(linear_to_srgb(srgb_to_linear(source[..., ::-1].astype(np.float32)) * gains[None, None, :])[..., ::-1], 0, 255).astype(np.uint8)
    src_lab = lab_image(cv2.GaussianBlur(src_bal, (0, 0), 1.0))
    clothes = measure_clothes(src_bal, src_lab, geo_src, skin["lab"])
    return {"geo": geo, "white_balance": wb, "skin": skin, "hair": hair, "brows": brows, "eyes": eyes, "glasses": glasses,
            "facial_hair": beard, "face_shape": shape, "clothes": clothes, "crop": img, "balanced": balanced, "person": person}
