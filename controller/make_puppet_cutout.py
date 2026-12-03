"""Cut a puppet avatar out of its flat studio wall, for exam backgrounds.

The puppet rigs (upstream/web/public/avatars/<id>-puppet/) were drawn on a single flat colour. This finds the wall
(flat texture, that colour, connected to the frame edge), keeps narrow dark folds of clothing, and gives the edge a
soft alpha from the true fur colour and the wall colour, so there is no coloured rim on a new background.

    python controller/make_puppet_cutout.py base.png alpha_mask.png base-cutout.png
    python controller/make_puppet_cutout.py blink.png unused.png blink-cutout.png alpha_mask.png   # same outline as base

Made for Duke Dog on 2026-10-15. The jaw piece (jaw.png) is already transparent and is not changed.
"""
import sys, cv2, numpy as np
src, out_alpha, out_png = sys.argv[1], sys.argv[2], sys.argv[3]
img = cv2.imread(src); h, w = img.shape[:2]; f = img.astype(np.float32)
bgc = np.median(np.concatenate([f[:8].reshape(-1,3), f[:, :8].reshape(-1,3), f[:, -8:].reshape(-1,3)]), 0)
diff = np.abs(f - bgc).max(2)
gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
mu = cv2.blur(gray, (7,7)); sd = np.sqrt(np.maximum(cv2.blur(gray*gray, (7,7)) - mu*mu, 0))
cand = ((diff <= 10) & (sd <= 4)).astype(np.uint8)
# wide opening: the wall is one big flat area, dark velvet folds are narrow -> bridges break
core = cv2.morphologyEx(cand, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15,15)))
n, lbl, st, _ = cv2.connectedComponentsWithStats(core)
keep = [i for i in range(1, n) if (lbl[0] == i).any() or st[i, cv2.CC_STAT_AREA] > 20000]
core = np.isin(lbl, keep).astype(np.uint8)
# grow back into the candidate area, but only a few pixels (geodesic dilation)
wall = core.copy()
for _ in range(10):
    wall = cv2.dilate(wall, np.ones((3,3), np.uint8)) & cand
edge = np.zeros_like(cand); edge[:840, :14] = 1; edge[:840, -14:] = 1
wall = wall | (cand & edge)
hard = np.where(wall > 0, 0, 255).astype(np.uint8)
if len(sys.argv) > 4: hard = cv2.imread(sys.argv[4], 0)  # reuse the base mask (blink frame)
n, lbl, st, _ = cv2.connectedComponentsWithStats(hard)
big = 1 + np.argmax(st[1:, cv2.CC_STAT_AREA]); hard = np.where(lbl == big, 255, 0).astype(np.uint8)
cv2.imwrite(out_alpha, hard)
hard = cv2.erode(hard, np.ones((3,3), np.uint8), iterations=1)  # pull the edge in: no dark rim
# --- matte: alpha from known foreground F and background B along the edge band
k = np.ones((3,3), np.uint8)
inner = cv2.erode(hard, k, iterations=7)
outer = cv2.dilate(hard, k, iterations=2)
band = (outer > 0) & (inner == 0)
B = np.tile(bgc, (h, w, 1)).astype(np.float32)  # the wall is flat
F = cv2.inpaint(img, (inner == 0).astype(np.uint8) * 255, 6, cv2.INPAINT_TELEA).astype(np.float32)
FB = F - B; den = np.maximum((FB * FB).sum(2), 400)
a_proj = np.clip(((f - B) * FB).sum(2) / den, 0, 1)
a = np.where(inner > 0, 1.0, 0.0).astype(np.float32)
a[band] = np.clip((a_proj[band] - 0.18) / 0.72, 0, 1)
a = cv2.GaussianBlur(a, (0,0), 0.7); a[inner > 0] = 1.0; a[outer == 0] = 0.0
aa = np.clip(a, 0.08, 1)[..., None]
fg = np.clip((f - (1 - aa) * B) / aa, 0, 255)
fg = np.where(band[..., None], 0.1 * fg + 0.9 * F, f)  # edges lean on nearby true colour: no purple fringe
cv2.imwrite(out_png, np.dstack([fg, a * 255]).astype(np.uint8))
print('figure %', round(100 * (a > 0.5).mean(), 1))
