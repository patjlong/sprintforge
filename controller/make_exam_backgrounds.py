"""Usage: run from config/backgrounds/ (writes the four JPEGs there).

Original exam backgrounds for SprintForge, drawn in code (no photos, no logos).
Each is drawn sharp, then softened like a camera's shallow depth of field so the avatar stands out."""
import cv2, numpy as np
W, H = 1920, 1080
rng = np.random.default_rng(7)

def vgrad(top, bottom, h=H, w=W):
    t = np.linspace(0, 1, h)[:, None, None]
    return (np.array(top)[None, None] * (1 - t) + np.array(bottom)[None, None] * t) * np.ones((1, w, 1))

def glow(img, cx, cy, r, color, strength):
    yy, xx = np.mgrid[0:img.shape[0], 0:img.shape[1]]
    g = np.exp(-(((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * r * r)))[..., None]
    return img + g * np.array(color) * strength

def finish(img, blur, name, vignette=0.28):
    img = cv2.GaussianBlur(img.astype(np.float32), (0, 0), blur)
    yy, xx = np.mgrid[0:H, 0:W]
    d = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
    img = img * (1 - vignette * np.clip(d - 0.35, 0, 1)[..., None])
    img = img + rng.normal(0, 2.2, img.shape)  # fine grain so flat areas do not band
    cv2.imwrite(name, np.clip(img, 0, 255).astype(np.uint8)[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, 88])

def rect(img, x0, y0, x1, y1, color):
    img[int(y0):int(y1), int(x0):int(x1)] = color

# 1. Exam room: quiet painted wall, wood wainscot, clock and a whiteboard edge
img = vgrad((222, 219, 210), (200, 196, 186))
rect(img, 0, 700, W, H, (122, 90, 62))
for x in range(0, W, 160): rect(img, x, 700, x + 4, H, (98, 70, 48))
rect(img, 0, 690, W, 712, (146, 112, 80))
rect(img, 1420, 170, 1920, 560, (238, 240, 240)); rect(img, 1410, 160, 1920, 172, (170, 172, 175)); rect(img, 1410, 160, 1422, 570, (170, 172, 175)); rect(img, 1410, 560, 1920, 576, (170, 172, 175))
for i, y in enumerate((240, 300, 360)): rect(img, 1480, y, 1480 + (300 - 60 * i), y + 10, (120, 140, 175))
cv2.circle(img, (300, 300), 92, (60, 60, 64), -1); cv2.circle(img, (300, 300), 80, (246, 245, 240), -1)
cv2.line(img, (300, 300), (300, 245), (40, 40, 44), 7); cv2.line(img, (300, 300), (345, 318), (40, 40, 44), 5)
img = glow(img, W / 2, -200, 700, (255, 245, 225), 0.18)
finish(img, 7, 'exam-room.jpg')

# 2. Lecture hall: green board at the back, rows of seats rising toward the camera, warm ceiling lights
img = vgrad((70, 62, 58), (40, 34, 32))
rect(img, 260, 170, 1660, 560, (46, 78, 62)); rect(img, 250, 160, 1670, 172, (120, 96, 70)); rect(img, 250, 556, 1670, 572, (120, 96, 70))
for i in range(5):
    y = 120 + i * 40; rect(img, 360 + i * 210, y + 160, 520 + i * 210, y + 166, (190, 205, 195))
rect(img, 0, 600, W, H, (36, 28, 26))
for r in range(5):  # rows of seat backs, nearer rows bigger and lower
    scale = 1 + r * 0.45; y = int(640 + r * r * 22 + r * 40); sw = int(90 * scale); sh = int(60 * scale)
    rect(img, 0, y + sh - 6, W, y + sh + int(18 * scale), (92, 66, 52))
    for x in range(-sw // 2 + (r % 2) * sw // 2, W + sw, int(sw * 1.18)):
        cv2.ellipse(img, (x + sw // 2, y + sh // 3), (sw // 2, sh // 3), 0, 180, 360, (120, 42, 48), -1)
        rect(img, x, y + sh // 3, x + sw, y + sh, (120, 42, 48))
        rect(img, x + 6, y + sh // 3, x + sw - 6, y + sh // 3 + 6, (146, 60, 64))
for x in range(160, W, 320): img = glow(img, x, 40, 90, (255, 214, 150), 0.9)
finish(img, 9, 'lecture-hall.jpg', vignette=0.35)

# 3. Faculty office: bookshelves on both sides, a bright window, a lamp glow
img = vgrad((196, 186, 170), (168, 156, 140))
rect(img, 720, 120, 1200, 640, (176, 196, 214)); rect(img, 720, 470, 1200, 640, (150, 172, 150)); img = glow(img, 960, 330, 240, (255, 250, 235), 0.16)
for x in (720, 955, 1192): rect(img, x - 6, 120, x + 8, 640, (236, 232, 224))
rect(img, 700, 108, 1220, 124, (236, 232, 224)); rect(img, 700, 636, 1220, 656, (236, 232, 224))
colors = [(128, 40, 46), (40, 70, 110), (70, 98, 60), (190, 150, 70), (90, 60, 110), (150, 120, 90), (40, 40, 48), (170, 80, 50)]
for side in ((0, 520), (1400, 1920)):
    rect(img, side[0], 60, side[1], H, (104, 72, 48))
    for s in range(5):
        y0 = 90 + s * 190; rect(img, side[0], y0 + 150, side[1], y0 + 168, (128, 92, 62))
        x = side[0] + 20
        while x < side[1] - 30:
            bw = int(rng.integers(18, 38)); bh = int(rng.integers(100, 148))
            rect(img, x, y0 + 150 - bh, x + bw, y0 + 150, colors[int(rng.integers(len(colors)))]); x += bw + 2
rect(img, 0, 860, W, H, (92, 64, 44))
img = glow(img, 1620, 760, 160, (255, 210, 140), 0.6)
finish(img, 9, 'faculty-office.jpg', vignette=0.3)

# 4. Purple and gold studio: a seamless backdrop with a gold rim light and soft bokeh
img = vgrad((58, 26, 92), (30, 14, 50))
img = glow(img, W / 2, H * 0.45, 520, (120, 70, 170), 0.55)
img = glow(img, 220, 980, 380, (220, 170, 70), 0.35); img = glow(img, 1700, 980, 380, (220, 170, 70), 0.35)
for _ in range(26):
    x, y, r = int(rng.integers(0, W)), int(rng.integers(0, H)), int(rng.integers(14, 46))
    if 640 < x < 1280: continue
    layer = np.zeros_like(img); cv2.circle(layer, (x, y), r, (230, 190, 110), -1); img = img + layer * 0.22
finish(img, 10, 'purple-gold-studio.jpg', vignette=0.4)
print('ok')
