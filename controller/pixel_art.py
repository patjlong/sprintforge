"""Hand-authored pixel art for make_pixel_avatar.py: ASCII pixel maps, frame specs and the move library.

Map legend (one character per pixel):
  .        transparent
  1 2 3    the part's own material: light, base, shadow ('2' may be auto-shaded, see `shade`)
  4        the part's own outline color, for drawn lines inside a part
  =        base tone that auto-shading leaves alone
  letters  fixed materials, see SPECIAL (eyes, eye rims, whites, brows, mouth, nose, glasses, belt, gold trim)

Part fields: map (rows), x, y (top-left in frame pixels), mat (material), mirror (the map is a left
half, mirrored to make the right), flip (mirror the whole map), outline (default True: a 1 px ring
in the material's outline color), shade (right, bottom, left, top) band widths for auto-shading
'2' pixels (light from the upper left), cast (the part casts a 1 px shadow on skin below it).
"""

from __future__ import annotations

SPECIAL = {
    "E": ("eye", 1), "e": ("eye", 0), "W": ("white", 1), "w": ("white", 2),
    "M": ("mouth", 1), "T": ("tongue", 1), "G": ("frame", 1), "g": ("frame", 0),
    "N": ("nose", 1), "n": ("nose", 0), "Y": ("gold", 1), "y": ("gold", 0), "u": ("gold", 2),
    "C": ("collar", 1), "c": ("collar", 2), "Q": ("muzzle", 3), "R": ("fur", 3), "P": ("cape", 1), "p": ("cape", 0), "k": ("skin", 3), "K": ("hair", 3), "D": ("ground", 1),
    "O": ("eye", 3), "B": ("brow", 1), "L": ("shoes", 2),
}


def rows_of(part: dict) -> list[str]:
    rows = [line.strip() for line in part["map"].strip("\n").splitlines()]
    rows = [row for row in rows if row]
    if part.get("mirror"):
        widths = {len(row) for row in rows}
        if len(widths) != 1:
            raise ValueError(f"a mirrored half map needs rows of one width, got {sorted(widths)}: {rows[0]}")
        rows = [row + row[::-1] for row in rows]
    if part.get("flip"):
        width = max(len(row) for row in rows)
        rows = [row.ljust(width, ".")[::-1] for row in rows]
    return rows


def at(part_map: str, x: int, y: int, mat: str | None = None, **extra) -> dict:
    return {"map": part_map, "x": x, "y": y, "mat": mat, **extra}


# ============================================================================ frames
# eyes: open blink happy surprised up | mouth: closed open o smile flat | arms: neutral wave_1 wave_2
# think celebrate_1 celebrate_2 | brows: neutral up | head_dx, head_dy, skew | face_dx (eyes and
# mouth slide a pixel for a head turn) | dots (thought dots) | body_dy (a breath: upper body down)
FRAMES = {
    "neutral": {"eyes": "open", "mouth": "closed", "blink": "blink"},
    "blink": {"eyes": "blink", "mouth": "closed"},
    "breathe": {"eyes": "open", "mouth": "closed", "body_dy": 1, "blink": "breathe_blink"},
    "breathe_blink": {"eyes": "blink", "mouth": "closed", "body_dy": 1},
    "talk_open": {"eyes": "open", "mouth": "open"},
    "talk_mid": {"eyes": "open", "mouth": "flat"},
    "smile": {"eyes": "open", "mouth": "smile", "blink": "blink"},
    "happy": {"eyes": "happy", "mouth": "smile"},
    "happy_open": {"eyes": "happy", "mouth": "open"},
    "surprised": {"eyes": "surprised", "mouth": "o", "brows": "up"},
    "think_0": {"eyes": "up", "mouth": "flat", "arms": "think", "brows": "up", "blink": "think_blink"},
    "think_1": {"eyes": "up", "mouth": "flat", "arms": "think", "brows": "up", "dots": 1},
    "think_2": {"eyes": "up", "mouth": "flat", "arms": "think", "brows": "up", "dots": 2},
    "think_3": {"eyes": "up", "mouth": "flat", "arms": "think", "brows": "up", "dots": 3},
    "think_blink": {"eyes": "blink", "mouth": "flat", "arms": "think", "brows": "up"},
    "wave_1": {"eyes": "open", "mouth": "smile", "arms": "wave_1"},
    "wave_2": {"eyes": "happy", "mouth": "open", "arms": "wave_2"},
    "celebrate_1": {"eyes": "happy", "mouth": "open", "arms": "celebrate_1"},
    "celebrate_2": {"eyes": "happy", "mouth": "smile", "arms": "celebrate_2"},
    "tilt": {"eyes": "open", "mouth": "flat", "skew": 0.08, "head_dx": -1, "brows": "tilt", "blink": "tilt_blink"},
    "tilt_blink": {"eyes": "blink", "mouth": "flat", "skew": 0.08, "head_dx": -1, "brows": "tilt"},
    "look_l": {"eyes": "open", "mouth": "flat", "head_dx": -1, "face_dx": -1},
    "look_r": {"eyes": "open", "mouth": "flat", "head_dx": 1, "face_dx": 1},
    "nod": {"eyes": "open", "mouth": "closed", "head_dy": 2},
    "listen": {"eyes": "open", "mouth": "closed", "head_dx": 1, "head_dy": 1, "face_dx": 1, "blink": "listen_blink"},
    "listen_blink": {"eyes": "blink", "mouth": "closed", "head_dx": 1, "head_dy": 1, "face_dx": 1},
    "shadow": {"shadow_only": True},
}


# ============================================================================ moves
def _k(frame: str, ms: int, dx: int = 0, dy: int = 0, sy: float | None = None) -> dict:
    key = {"frame": frame, "dx": dx, "dy": dy, "ms": ms}
    if sy is not None:
        key["sy"] = sy
    return key


def moves(style: str) -> dict:
    """The move library. Stepped keyframes at 8 to 12 fps, offsets in whole native pixels.

    `loop` moves can also run as a state (idle, talk, listen, think). `blinks` asks the player to
    swap in each frame's blink variant at random moments while the move loops.
    """
    hop = 4 if style == "gb" else 3  # native pixels; the tiny sprite is smaller, so a smaller hop
    return {
        "idle": {"loop": True, "blinks": True, "description": "Stand still and breathe calmly, blinking now and then. The neutral default.",
                 "keys": [_k("neutral", 600), _k("breathe", 600)]},
        "talk": {"loop": True, "description": "Talking: a quick one-pixel shake while the mouth opens and closes. Plays while the voice is heard.",
                 "keys": [_k("talk_open", 100, dx=1), _k("neutral", 100), _k("talk_mid", 100, dx=-1), _k("talk_open", 100), _k("neutral", 100, dx=1),
                          _k("talk_open", 100, dx=-1), _k("talk_mid", 100), _k("neutral", 100)]},
        "nod": {"description": "A small nod, acknowledging that the student has finished and the conversation moves on.",
                "keys": [_k("neutral", 100), _k("nod", 150), _k("neutral", 120), _k("nod", 150), _k("neutral", 150)]},
        "hop": {"description": "One small neutral hop in place, a light way to start a new part of the session.",
                "keys": [_k("neutral", 80, sy=0.92), _k("neutral", 100, dy=-hop + 1), _k("neutral", 100, dy=-hop), _k("neutral", 100, dy=-hop + 1),
                         _k("neutral", 80, sy=0.94), _k("neutral", 120)]},
        "happy_bounce": {"description": "Happy eyes and two quick hops. Only for a friendly greeting at the opening or a warm goodbye at the closing.",
                         "keys": [_k("happy", 80, sy=0.92), _k("happy_open", 100, dy=-hop + 1), _k("happy_open", 100, dy=-hop), _k("happy", 80, dy=-2),
                                  _k("happy", 80, sy=0.94), _k("happy_open", 100, dy=-hop + 1), _k("happy_open", 100, dy=-hop), _k("happy", 80, dy=-2),
                                  _k("happy", 150)]},
        "think": {"loop": True, "blinks": True, "description": "Eyes up, hand on chin, three dots appear above the head. Pondering, or waiting while the next line is prepared.",
                  "keys": [_k("think_0", 250), _k("think_1", 250), _k("think_2", 250), _k("think_3", 500)]},
        "surprised": {"description": "A small jump with wide eyes and an O mouth. Only when the session itself changes suddenly, never about an answer.",
                      "keys": [_k("surprised", 80), _k("surprised", 100, dy=-2), _k("surprised", 100, dy=-3), _k("surprised", 80, dy=-2),
                               _k("surprised", 80, sy=0.95), _k("surprised", 400)]},
        "wave": {"description": "Raise a hand and wave hello or goodbye. Fits greetings at the opening and farewells at the closing.",
                 "keys": [_k("wave_1", 150), _k("wave_2", 150), _k("wave_1", 150), _k("wave_2", 150), _k("wave_1", 200)]},
        "head_shake": {"description": "A gentle side to side head turn, like saying no problem, let's move on.",
                       "keys": [_k("look_l", 120), _k("look_r", 120), _k("look_l", 120), _k("look_r", 120), _k("neutral", 150)]},
        "tilt": {"description": "Tilt the head with a curious look, as if asking the question a different way.",
                 "keys": [_k("tilt", 500), _k("tilt_blink", 100), _k("tilt", 500), _k("neutral", 100)]},
        "listen": {"loop": True, "blinks": True, "description": "Lean in slightly and listen, blinking now and then, while the student answers.",
                   "keys": [_k("listen", 900), _k("listen", 900, dy=1)]},
        "celebrate": {"description": "Both arms up with a couple of hops. Only for the very end of the session, never about an answer.",
                      "keys": [_k("celebrate_1", 100, sy=0.92), _k("celebrate_2", 100, dy=-hop + 1), _k("celebrate_2", 120, dy=-hop),
                               _k("celebrate_1", 80, dy=-2), _k("celebrate_1", 100, sy=0.94), _k("celebrate_2", 100, dy=-hop + 1),
                               _k("celebrate_2", 120, dy=-hop), _k("celebrate_1", 80, dy=-2), _k("celebrate_1", 200)]},
    }


# ============================================================================ human, gb (64x64)
GB = {"hx": 17, "hy": 8}

HEAD_GB = """
.........222222
......222222222
....22222222222
...222222222222
..2222222222222
.22222222222222
.22222222222222
.22222222222222
.22222222222222
.22222222222222
.22222222222222
.22222222222222
222222222222222
222222222222222
222222222222222
.22222222222222
.22222222222222
.22222222222222
..2222222222222
..2222222222222
...222222222222
....22222222222
.....2222222222
.......22222222
.........222222
...........2222
"""

# hair: maps are left halves in head-relative boxes (offset ox, oy from the head's top-left)
HAIR_GB = {
    "short": {"ox": -1, "oy": -3, "front": """
........22222222
.....22222222222
...2222222222222
..22222222221111
.222222221112222
.222222112222222
.222221122222222
.222212222222222
.222222222222222
.222232222232222
.222322223222232
.2223.2223.22222
.223..323..32223
.23...33....32..
.2..............
"""},
    "medium": {"ox": -2, "oy": -3, "front": """
.........2222222
......2222222222
....222222222222
...2222222222111
..22222222211122
.222222221122222
.222222112222222
.222221122222222
2222222222222222
2222222222222222
2222322222322222
2223222232222232
2232222322223222
223.22232.232222
222.2232..32.222
222..23...3...22
222...........3.
222.............
222.............
222.............
.22.............
.2..............
"""},
    "long": {"ox": -2, "oy": -3, "front": """
.........2222222
......2222222222
....222222222222
...2222222222111
..22222222211122
.222222221122222
.222222112222222
.222221122222222
2222222222222222
2222222222222222
2222322222322222
2223222232222232
2232222322223222
223.22232.232222
222.2232..32.222
222..23...3...22
222.............
222.............
222.............
222.............
222.............
232.............
222.............
222.............
2222............
2222............
2322............
2222............
2222............
2232............
2222............
2222............
.222............
.222............
.232............
.222............
..22............
..2.............
""", "back": """
..22222222222222
.222222222222222
2222222222222222
2222222222222222
2222222222222222
2222222222222222
2222222222222222
2222222222222222
2222222222222222
2222222222222222
2222222222222222
2222222222222222
2222222222222222
2222222222222222
222222222.......
222222222.......
222222222.......
.22222222.......
.2222222........
..222222........
""", "back_ox": -3, "back_oy": 6},
    "curly": {"ox": -5, "oy": -7, "front": """
...........222222222
........222222222222
......22222222222222
.....222222211112222
....2222221112222222
...22222211222222222
...22222112222222222
..222222122222222222
.2222222222222222222
..223222222232222222
.2232222222322222322
22222222322222223222
22222223222222322222
.2222222222222322222
22222222222222222222
22222222222222222222
2222222222.2222.2222
2222223.22...22...22
222222..............
.22222..............
222222..............
223222..............
.22222..............
.22222..............
..2322..............
..222...............
...22...............
""", "shade": (3, 1, 1, 0)},
    "buzz": {"ox": 0, "oy": -1, "front": """
.........222222
........2222222
.....2222211111
...222222112222
..2222211222222
.22222122222222
222222222222222
22222222222....
2222222........
22222..........
222............
22.............
.2.............
""", "shade": (3, 1, 1, 0)},
    "bun": {"ox": -1, "oy": -3, "front": """
........22222222
.....22222222222
...2222222222222
..22222222221111
.222222221112222
.222222112222222
.222221122222222
.222212222222222
.222222222222222
.222222222222222
.222222222232222
.2222222223.2222
.222222223...222
.22.2222.....322
.2...22.......2.
.2..............
""", "bun": """
.....222
...22222
..222211
.2222122
.2222222
.2222222
..222222
....2222
""", "bun_ox": 8, "bun_oy": -10},
}

EYES_GB = {
    "open": """
.EE.
EWEE
EWEE
EEEE
EeeE
.EE.
""",
    "blink": """
....
....
....
....
EEEE
.EE.
""",
    "happy": """
....
....
.EE.
E..E
....
....
""",
    "surprised": """
.EE.
EWWE
WEEW
WEEW
EWWE
.EE.
""",
    "up": """
.EE.
EEWE
EeeE
EWWE
EWWE
.EE.
""",
}

MOUTHS_GB = {
    "closed": """
.MM.
""",
    "open": """
MMMM
MTTM
.MM.
""",
    "o": """
.MM.
MTTM
MTTM
.MM.
""",
    "smile": """
M..M
.MM.
""",
    "flat": """
MMMM
""",
}

BROWS_GB = {"neutral": (".KKK", "KKK.", 0, 0), "up": (".KKK", "KKK.", -1, -1), "tilt": (".KKK", "KKK.", 0, -2)}

TORSO_GB = """
....2222...
..222222...
.2222222222
.2222222222
22222222222
22222222222
22222222222
22222222222
22222222222
22222222222
22222222222
22222222222
22222222222
"""

NECK_GB = """
33333333
33333333
33333333
33333333
33333333
"""

ARM_GB = """
..22
.222
.222
2222
2222
2222
2222
2222
2222
2222
"""

HAND_GB = """
2222
2222
.22.
"""

LEGS_GB = """
2222222222
2222222222
222222222.
22222222..
.2222222..
.2222222..
.2222222..
.222222...
"""

SHOES_GB = """
.222222....
2222222....
"""

ARMS_GB = {
    # open hand, used for waves and cheers
    "palm": """
.2.2.
.2222
22222
22222
.222.
""",
    # an arm raised from the left shoulder to beside the head (two angles for the wave)
    "raise_1": """
.2222.....
.2222.....
..2222....
..2222....
...2222...
...2222...
....2222..
....2222..
.....2222.
.....2222.
......2222
......2222
.......222
""",
    "raise_2": """
2222........
.2222.......
.2222.......
..2222......
...2222.....
....2222....
.....2222...
......2222..
.......2222.
.......2222.
........2222
........2222
.........222
""",
    # the right arm bent up so the hand rests on the chin
    "upper": """
22..
222.
2222
2222
2222
2222
2222
2222
""",
    "forearm": """
2222.....
.2222....
.2222....
..2222...
..2222...
...2222..
...2222..
....2222.
....2222.
.....2222
.....2222
""",
    "chin_hand": """
.222.
22222
22222
.222.
""",
}

GLASSES_GB = """
GGGGGGGG......GGGGGGGG
G.....gG......G.....gG
G......GGGGGGGG......G
G......G......G......G
G......G......G......G
G......G......G......G
G......G......G......G
GGGGGGGG......GGGGGGGG
"""


DOT = """
22
22
"""


def mirror_x(x: int, width: int, frame_w: int = 64) -> int:
    """Left edge of a part flipped to the other side of the frame."""
    return frame_w - x - width


def _shadow_gb() -> dict:
    return at("""
......DDDDDDDDDDDDDD......
..DDDDDDDDDDDDDDDDDDDDDD..
DDDDDDDDDDDDDDDDDDDDDDDDDD
..DDDDDDDDDDDDDDDDDDDDDD..
""", 19, 57, None, outline=False)



# ============================================================================ human, tiny (32x48)
TN = {"hx": 9, "hy": 13}

HEAD_TN = """
...2222
.222222
2222222
2222222
2222222
2222222
2222222
2222222
2222222
2222222
.222222
..22222
....222
"""

HAIR_TN = {
    "short": {"ox": -1, "oy": -2, "front": """
....2222
..222222
.2222211
22222122
22221222
22322232
23.22.22
2.......
2.......
"""},
    "medium": {"ox": -1, "oy": -2, "front": """
....2222
..222222
.2222211
22222122
22221222
22322232
22322.22
222.....
222.....
222.....
22......
2.......
"""},
    "long": {"ox": -1, "oy": -2, "front": """
....2222
..222222
.2222211
22222122
22221222
22322232
22322.22
222.....
222.....
222.....
222.....
222.....
222.....
232.....
222.....
222.....
222.....
222.....
232.....
222.....
.22.....
.2......
""", "back": """
..222222
.2222222
22222222
22222222
22222222
22222222
22222222
22222222
2222....
2222....
.222....
""", "back_ox": -2, "back_oy": 4},
    "curly": {"ox": -3, "oy": -4, "front": """
.....22222
...2222222
..22222211
.222221122
.222212222
2222122222
2232222232
2222223222
2222222222
2222222.22
2222.22...
22222.....
.2222.....
22222.....
2232......
.222......
..22......
"""},
    "buzz": {"ox": 0, "oy": -1, "front": """
....222
..22211
.221122
2212222
2222...
22.....
2......
"""},
    "bun": {"ox": -1, "oy": -2, "front": """
....2222
..222222
.2222211
22222122
22221222
22222232
2222.2.2
22......
2.......
""", "bun": """
..22
.221
2212
2222
.222
""", "bun_ox": 3, "bun_oy": -6},
}

EYES_TN = {
    "open": """
..
WE
EE
""",
    "blink": """
..
..
EE
""",
    "happy": """
..
EE
E.
""",
    "surprised": """
EE
WE
EE
""",
    "up": """
WE
EE
..
""",
}

MOUTHS_TN = {
    "closed": ".MM.",
    "open": """
MMMM
.MM.
""",
    "o": """
.MM.
M..M
.MM.
""",
    "smile": """
M..M
.MM.
""",
    "flat": "MMMM",
}

BROWS_TN = {"neutral": ("KK", "KK", 0, 0), "up": ("KK", "KK", -1, -1), "tilt": ("KK", "KK", 0, -1)}

NECK_TN = """
333333
333333
333333
"""

TORSO_TN = """
.22..
2222.
22222
22222
22222
22222
22222
22222
22222
"""

ARM_TN = """
.2
22
22
22
22
22
22
"""

HAND_TN = """
22
22
"""

LEGS_TN = """
2222
2222
222.
222.
222.
222.
222.
"""

SHOE_TN = """
.222
2222
"""

ARMS_TN = {
    "palm": """
2.2
222
222
""",
    "raise_1": """
.22...
.22...
..22..
..22..
...22.
...22.
....22
""",
    "raise_2": """
22.....
.22....
..22...
...22..
....22.
.....22
.....22
""",
    "upper": """
22
22
22
22
""",
    "forearm": """
22...
.22..
..22.
...22
...22
""",
    "chin_hand": """
.22.
2222
.22.
""",
}

GLASSES_TN = """
GGGG..GGGG
G..GGGG..G
G..G..G..G
GGGG..GGGG
"""

DOT_TN = "2"


# ============================================================================ human likeness parts (both styles)
# The photo builds all share one standard (documented in make_pixel_avatar.py): the same frame, head
# box, feature rows, body and move library for everyone. Only the parts below vary, and each varies
# inside fixed limits, so every professor reads as one set of characters.

FACE_SHAPES = ("oval", "round", "square", "long", "heart")
# left-half widths of the head's rows below the widest point (rows 15 on in gb, 9 on in tiny); the rows
# above never change, so eyes, brows and hair sit in the same place on every face
FACE_LOWER_GB = {
    "oval": [14, 14, 14, 13, 13, 12, 11, 10, 8, 6, 4],
    "round": [14, 14, 14, 14, 13, 13, 12, 11, 9, 7, 4],
    "square": [14, 14, 14, 14, 14, 13, 13, 12, 11, 9, 6],
    "long": [14, 14, 14, 14, 13, 13, 12, 11, 10, 8, 6, 4],
    "heart": [14, 14, 13, 13, 12, 11, 10, 9, 7, 5, 3],
}
FACE_LOWER_TN = {
    "oval": [7, 6, 5, 3],
    "round": [7, 7, 5, 3],
    "square": [7, 6, 6, 4],
    "long": [7, 7, 6, 5, 3],
    "heart": [6, 6, 4, 2],
}


def head_half(style: str, shape: str = "oval") -> list[str]:
    """Left half of the head map for one face shape."""
    base = rows_of({"map": HEAD_GB if style == "gb" else HEAD_TN})
    keep = 15 if style == "gb" else 9
    width = len(base[0])
    lower = (FACE_LOWER_GB if style == "gb" else FACE_LOWER_TN).get(shape) or (FACE_LOWER_GB if style == "gb" else FACE_LOWER_TN)["oval"]
    return base[:keep] + ["." * (width - w) + "2" * w for w in lower]


def head_mask(style: str, shape: str = "oval") -> tuple[list[str], int, int]:
    """Full head rows (mirrored) and the head's top-left corner in the frame."""
    half = head_half(style, shape)
    x, y = (GB["hx"], GB["hy"]) if style == "gb" else (TN["hx"], TN["hy"])
    return [row + row[::-1] for row in half], x, y


EAR_GB = """
.22
222
232
232
.22
..2
"""
EAR_TN = """
2
2
"""

EYES_HUMAN_GB = {
    "open": """
.OO.
OWEO
OWEO
OEEO
OeeO
.OO.
""",
    "blink": """
....
....
....
....
OOOO
.OO.
""",
    "happy": """
....
....
.OO.
O..O
....
....
""",
    "surprised": """
.OO.
OWWO
WEEW
WEEW
OWWO
.OO.
""",
    "up": """
.OO.
OEWO
OeeO
OWWO
OWWO
.OO.
""",
}

EYES_HUMAN_TN = {
    "open": """
..
WE
OE
""",
    "blink": """
..
..
OO
""",
    "happy": """
..
OO
O.
""",
    "surprised": """
OO
WE
OO
""",
    "up": """
WE
OE
..
""",
}

# brows: (left map, right map, rows); thick brows take a second row above
BROW_SHAPES_GB = {"thin": (".BB.", ".BB."), "medium": (".BBB", "BBB."), "thick": (".BBB\nBBBB", "BBB.\nBBBB")}
BROW_SHAPES_TN = {"thin": ("BB", "BB", 0), "medium": ("BB", "BB", 0), "thick": ("BBB", "BBB", -1)}


def _join(*pieces: str) -> str:
    return "".join(pieces)


GLASSES_SHAPES_GB = {
    "rect": "\n".join([
        _join("....", "GGGGGGGG", "......", "GGGGGGGG", "...."),
        _join("....", "G.....gG", "......", "G.....gG", "...."),
        _join("GGGG", "G......G", "GGGGGG", "G......G", "GGGG"),
        *[_join("....", "G......G", "......", "G......G", "....")] * 4,
        _join("....", "GGGGGGGG", "......", "GGGGGGGG", "...."),
    ]),
    "round": "\n".join([
        _join("....", ".GGGGGG.", "......", ".GGGGGG.", "...."),
        _join("....", "G.....gG", "......", "G.....gG", "...."),
        _join("GGGG", "G......G", "GGGGGG", "G......G", "GGGG"),
        *[_join("....", "G......G", "......", "G......G", "....")] * 4,
        _join("....", ".GGGGGG.", "......", ".GGGGGG.", "...."),
    ]),
}
GLASSES_SHAPES_TN = {
    "rect": "\n".join([_join("..", "GGGG", "..", "GGGG", ".."), _join("GG", "G..G", "GG", "G..G", "GG"),
                       _join("..", "G..G", "..", "G..G", ".."), _join("..", "GGGG", "..", "GGGG", "..")]),
    "round": "\n".join([_join("..", ".GG.", "..", ".GG.", ".."), _join("GG", "G..G", "GG", "G..G", "GG"),
                        _join("..", "G..G", "..", "G..G", ".."), _join("..", ".GG.", "..", ".GG.", "..")]),
}

FACIAL_HAIR = ("none", "stubble", "mustache", "beard", "goatee")


def beard_half(style: str, kind: str, shape: str = "oval") -> tuple[list[str], int]:
    """Left half of the facial hair map and its first row (head-relative). '2' shaded hair, '=' flat stubble."""
    half = head_half(style, shape)
    width = len(half[0])
    widths = [row.count("2") for row in half]
    last = len(half) - 1
    lo = 1 if shape == "long" else 0
    gb = style == "gb"
    mouth = (21 if gb else 10) + lo
    center = width - 1
    grid: dict[int, set[int]] = {}

    def add(r, cols):
        grid.setdefault(r, set()).update(c for c in cols if 0 <= c <= center)

    def left(r):
        return width - widths[min(r, last)]

    mustache = [(mouth - 2, range(center - 2, center + 1)), (mouth - 1, range(center - 4, center + 1))] if gb else \
               [(mouth - 1, range(center - 1, center + 1))]
    if kind in ("beard", "stubble"):
        start = 13 if gb else 6
        for r in range(start, last + 1):
            l = left(r)
            if gb:
                if r <= 16:
                    add(r, range(l, l + 2))
                elif r < mouth - 1:
                    add(r, range(l, l + 2 + (r - 16)))
                elif r == mouth - 1:
                    add(r, range(l, l + 6))
                else:
                    add(r, range(l, center + 1))
            else:
                if r <= 8:
                    add(r, range(l, l + 1))
                elif r == mouth - 1:
                    add(r, range(l, l + 2))
                elif r < mouth - 1:
                    add(r, range(l, l + 2))
                else:
                    add(r, range(l, center + 1))
        for r, cols in mustache:
            add(r, cols)
        if kind == "beard":  # a full beard hangs a little below the chin
            w_last = widths[last]
            if gb:
                add(last + 1, range(width - max(1, w_last - 1), center + 1))
                add(last + 2, range(width - max(1, w_last - 3), center + 1))
            else:
                add(last + 1, range(width - 2, center + 1))
    elif kind == "mustache":
        for r, cols in mustache:
            add(r, cols)
    elif kind == "goatee":
        for r, cols in mustache:
            add(r, cols)
        for r in range(mouth + 1, last + (3 if gb else 2)):
            add(r, range(center - (2 if gb else 1), center + 1))
    if not grid:
        return [], 0
    first, final = min(grid), max(grid)
    char = "=" if kind == "stubble" else "2"
    rows = ["".join(char if c in grid.get(r, ()) else "." for c in range(width)) for r in range(first, final + 1)]
    return rows, first


# clothing, gb. Coordinates are frame pixels; the torso sits at x 21, y 36, the neck at x 28, y 33.
NECK_V_GB = {"collar": ("""
.==
..=
""", 38), "vneck": ("""
.==
.==
..=
""", 38)}
COLLAR_WING_GB = """
11..
111.
.111
..11
"""
COLLAR_WING_SMALL_GB = """
11..
111.
.11.
"""
PLACKET_GB = {"collar": """
3.
34
3.
3.
34
3.
3.
34
3.
""", "polo": """
3.
34
3.
34
"""}
SHIRT_V_GB = """
===
===
.==
.==
..=
..=
"""
LAPEL_GB = """
1...
1...
.1..
.1..
..1.
..1.
...1
"""
TIE_GB = """
1
2
2
2
2
2
2
2
3
"""

# pants: jeans have a faded thigh and a darker cuff, khakis and slacks a crease; the first row of
# khakis and slacks is a belt in the shoes' leather
PANTS_GB = {
    "jeans": """
2222222222
2222122222
222212222.
22221222..
.2222222..
.2222222..
.2222222..
.333333...
""",
    "khakis": """
LLLLLLLLLL
2222222222
222222222.
22223222..
.2223222..
.2223222..
.2223222..
.222322...
""",
}
PANTS_GB["slacks"] = PANTS_GB["khakis"]
PANTS_TN = {
    "jeans": """
2222
2122
212.
222.
222.
222.
333.
""",
    "khakis": """
LLLL
2222
222.
232.
232.
232.
232.
""",
}
PANTS_TN["slacks"] = PANTS_TN["khakis"]
PANTS_TYPES = ("jeans", "khakis", "slacks")


def only_rows(part_map: str, start: int, stop: int) -> str:
    """The map with every row outside [start, stop) blanked, so one arm can be half sleeve, half skin."""
    rows = [line.strip() for line in part_map.strip("\n").splitlines() if line.strip()]
    return "\n".join(row if start <= i < stop else "." * len(row) for i, row in enumerate(rows))


def print_dots(style: str, collar: str, placket: bool) -> str:
    """A small print as a dot grid inside the torso, clear of the edges, the neckline and the placket."""
    if style == "gb":
        rows = rows_of({"map": TORSO_GB, "mirror": True})
        x0, y0, step_x, step_y = 21, 36, 4, 2
    else:
        rows = rows_of({"map": TORSO_TN, "mirror": True})
        x0, y0, step_x, step_y = 11, 27, 3, 2
    height, width = len(rows), len(rows[0])
    out = []
    for r in range(height):
        line = []
        for c in range(width):
            x, y = x0 + c, y0 + r
            inside = rows[r][c] != "." and 0 < c < width - 1 and 0 < r < height - 1 and \
                all(0 <= r + dr < height and 0 <= c + dc < width and rows[r + dr][c + dc] != "." for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)))
            neck = abs(x - (x0 + width / 2 - 0.5)) < (3 if style == "gb" else 2) and r < (5 if style == "gb" else 3)
            button = placket and style == "gb" and x in (31, 32)
            dot = r % step_y == 1 and (c + (r // step_y) % 2 * (step_x // 2)) % step_x == 1
            line.append("=" if inside and dot and not neck and not button else ".")
        out.append("".join(line))
    return "\n".join(out)


# ---------------------------------------------------------------------------- hair
def texture_rows(rows: list[str], kind: str, part: str = "none", style: str = "gb") -> list[str]:
    """Pixel-art hair texture on a plain silhouette ('2' fill).

    curly: the top edge gets a bump every third column, and a staggered grid of curl marks (a
           two-pixel shadow dash under a one-pixel highlight) sits at least one pixel inside the edge;
           the lower edge alternates base and shadow so the fringe ends in clumps.
    straight: a highlight arc two pixels under the top edge on the lit (left) side and a few strand
           lines running down the sides.
    part: a short shadow line from the top at the part side.
    Rows gain one empty row on top (for the bumps); callers move the part up one pixel.
    """
    width = max(len(r) for r in rows)
    grid = [list("." * width)] + [list(r.ljust(width, ".")) for r in rows]
    h = len(grid)

    def filled(y, x):
        return 0 <= y < h and 0 <= x < width and grid[y][x] != "."

    def interior(y, x):
        return all(filled(y + dy, x + dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1))

    tops = {x: next((y for y in range(h) if filled(y, x)), None) for x in range(width)}
    if kind == "curly":
        # scalloped top: two-pixel bumps with a one-pixel notch between, only on a flat run of the contour
        for x, top in tops.items():
            if top is None or top == 0 or x % 3 == 2:
                continue
            if tops.get(x - 1) is not None and tops.get(x + 1) is not None and abs(tops[x - 1] - top) <= 1 and abs(tops[x + 1] - top) <= 1:
                grid[top - 1][x] = "2"
        # curls: a highlight pixel with a shadow crescent under it, on a staggered grid, one pixel inside the edge
        cell_w, cell_h = (4, 3) if style == "gb" else (3, 3)
        for y in range(1, h - 2):
            for x in range(1, width - 2):
                if (y - 1) % cell_h or (x + ((y - 1) // cell_h) % 2 * (cell_w // 2)) % cell_w:
                    continue
                if not (interior(y, x) and interior(y + 1, x + 1)):
                    continue
                grid[y][x] = "1"
                grid[y + 1][x + 1] = "3"
                if style == "gb" and interior(y + 1, x - 1):
                    grid[y + 1][x - 1] = "3"
        # clumped lower edge: every other bottom pixel falls into shadow
        for x in range(width):
            ys = [y for y in range(h) if filled(y, x)]
            if ys and x % 2 == 0:
                bottom = ys[-1]
                if not filled(bottom + 1, x) and grid[bottom][x] == "2":
                    grid[bottom][x] = "3"
    elif kind == "straight":
        lit = [x for x, top in tops.items() if top is not None][: max(1, int(width * 0.55))]
        for x in lit:
            y = tops[x] + (2 if style == "gb" else 1)
            if interior(y, x) and grid[y][x] == "2":
                grid[y][x] = "1"
        for x in range(2, width - 2, 5 if style == "gb" else 4):
            top = tops.get(x)
            if top is None:
                continue
            for y in range(top + 4, h):
                if interior(y, x) and grid[y][x] == "2":
                    grid[y][x] = "3"
    if part in ("left", "right"):
        xs = [x for x, t in tops.items() if t is not None]
        if xs:
            mid = (xs[0] + xs[-1]) / 2
            px = int(round(mid + (-1 if part == "left" else 1) * (xs[-1] - xs[0]) * 0.18))
            top = tops.get(px)
            if top is not None:
                for y in range(top, min(h, top + (4 if style == "gb" else 2))):
                    if filled(y, px):
                        grid[y][px] = "3"
    return ["".join(r) for r in grid]


HAIR_GB["short_curly"] = {"ox": -2, "oy": -5, "texture": "curly", "front": """
..........2222222
........222222222
......22222222222
....2222222222222
...22222222222222
..222222222222222
.2222222222222222
.2222222222222222
22222222222222222
2222222222222.222
222222.2222...2..
22222...22.......
2222....2........
2222.............
222..............
222..............
.2...............
"""}
HAIR_TN["short_curly"] = {"ox": -2, "oy": -3, "texture": "curly", "front": """
.....2222
...222222
..2222222
.22222222
222222222
222222222
2222.22.2
222......
22.......
"""}
# bald: no hair part at all, the head itself reads as a bald head
HAIR_GB["bald"] = {"ox": 0, "oy": 0, "front": "."}
HAIR_TN["bald"] = {"ox": 0, "oy": 0, "front": "."}
HAIR_STYLES = ("short", "short_curly", "medium", "long", "curly", "buzz", "bun", "bald")


def hair_spec(style: str, name: str) -> dict:
    """A named hair style ready to paint: short_curly gets its curl texture baked into full-width rows."""
    table = HAIR_GB if style == "gb" else HAIR_TN
    spec = dict(table.get(name) or table["short"])
    if spec.get("texture"):
        rows = rows_of({"map": spec["front"], "mirror": True})
        spec["front"] = "\n".join(texture_rows(rows, spec["texture"], style=style))
        spec["oy"] -= 1
        spec["mirror"] = False
    return spec


def _arms(style: str, arms: str, body: list, front: list, sleeve_mat: str, short: bool) -> None:
    """Both arms for one frame; short sleeves split each arm map into a sleeve and bare skin."""
    gb = style == "gb"
    frame_w = 64 if gb else 32
    A = ARMS_GB if gb else ARMS_TN
    arm, hand = (ARM_GB, HAND_GB) if gb else (ARM_TN, HAND_TN)
    left = right = "down"
    if arms in ("wave_1", "wave_2"):
        left = arms
    elif arms == "think":
        right = "think"
    elif arms in ("celebrate_1", "celebrate_2"):
        left = right = arms
    for side, pose in (("left", left), ("right", right)):
        flip = side == "right"

        def x_of(x, w):
            return mirror_x(x, w, frame_w) if flip else x

        def sleeve(part_map, x, y, w, sleeve_rows, shade, target=body):
            """sleeve_rows: the rows (start, stop) that stay fabric when the sleeves are short."""
            n = len([r for r in part_map.strip("\n").splitlines() if r.strip()])
            if short:
                skin_rows = [(0, sleeve_rows[0]), (sleeve_rows[1], n)]
                for a, b in skin_rows:
                    if b > a:
                        target.append(at(only_rows(part_map, a, b), x_of(x, w), y, "skin", flip=flip, shade=shade))
                target.append(at(only_rows(part_map, *sleeve_rows), x_of(x, w), y, sleeve_mat, flip=flip, shade=shade))
            else:
                target.append(at(part_map, x_of(x, w), y, sleeve_mat, flip=flip, shade=shade))

        if gb:
            if pose == "down":
                sleeve(arm, 17, 37, 4, (0, 5), (2, 1, 1, 0))
                body.append(at(hand, x_of(17, 4), 47, "skin", flip=flip, shade=(1, 1, 0, 0)))
            elif pose in ("wave_1", "celebrate_1"):
                sleeve(A["raise_1"], 11, 25, 10, (8, 13), (2, 0, 1, 0))
                body.append(at(A["palm"], x_of(11, 5), 20, "skin", flip=flip, shade=(1, 1, 0, 0)))
            elif pose in ("wave_2", "celebrate_2"):
                sleeve(A["raise_2"], 9, 25, 12, (8, 13), (2, 0, 1, 0))
                body.append(at(A["palm"], x_of(8, 5), 20, "skin", flip=flip, shade=(1, 1, 0, 0)))
            elif pose == "think":
                sleeve(A["upper"], 17, 37, 4, (0, 4), (2, 1, 1, 0))
                front.append(at(A["forearm"], 37, 34, "skin" if short else sleeve_mat, shade=(1, 1, 1, 0)))
                front.append(at(A["chin_hand"], 35, 30, "skin", shade=(1, 1, 0, 0)))
        else:
            if pose == "down":
                sleeve(arm, 9, 28, 2, (0, 3), (1, 0, 0, 0))
                body.append(at(hand, x_of(9, 2), 35, "skin", flip=flip))
            elif pose in ("wave_1", "celebrate_1"):
                sleeve(A["raise_1"], 5, 21, 6, (5, 7), (1, 0, 0, 0))
                body.append(at(A["palm"], x_of(5, 3), 18, "skin", flip=flip))
            elif pose in ("wave_2", "celebrate_2"):
                sleeve(A["raise_2"], 4, 21, 7, (5, 7), (1, 0, 0, 0))
                body.append(at(A["palm"], x_of(3, 3), 18, "skin", flip=flip))
            elif pose == "think":
                sleeve(A["upper"], 9, 28, 2, (0, 2), (1, 0, 0, 0))
                front.append(at(A["forearm"], 17, 27, "skin" if short else sleeve_mat, shade=(1, 0, 0, 0)))
                front.append(at(A["chin_hand"], 15, 24, "skin"))


def _look(options: dict) -> dict:
    look = {"face": "oval", "facial_hair": "none", "brows": "medium", "glasses_shape": "rect", "collar": "crew",
            "placket": False, "jacket": False, "tie": False, "sleeves": "long", "print": False, "pants": "slacks"}
    look.update({k: v for k, v in (options.get("look") or {}).items() if v is not None})
    return look


def _human_gb(spec: dict, options: dict) -> dict:
    if spec.get("shadow_only"):
        return {"body": [_shadow_gb()]}
    hx, hy = GB["hx"], GB["hy"]
    fdx = spec.get("face_dx", 0)
    look = _look(options)
    shape = look["face"] if look["face"] in FACE_SHAPES else "oval"
    lo = 1 if shape == "long" else 0
    hair = options.get("hair_spec") or hair_spec("gb", options.get("hair", "short"))
    jacket, tie = bool(look["jacket"]), bool(look["tie"])
    top_mat = "jacket" if jacket else "shirt"
    body, head, head_back, front = [], [], [], []
    if "back" in hair:
        head_back.append(at(hair["back"], hx + hair["back_ox"], hy + hair["back_oy"], "hair", mirror=True, shade=(3, 2, 1, 0)))
    body.append(at(PANTS_GB.get(look["pants"], PANTS_GB["slacks"]), 22, 49, "pants", mirror=True, shade=(3, 1, 0, 0)))
    body.append(at(SHOES_GB, 21, 57, "shoes", shade=(0, 1, 0, 0)))
    body.append(at(SHOES_GB, mirror_x(21, 11), 57, "shoes", flip=True, shade=(0, 1, 0, 0)))
    body.append(at(NECK_GB, 28, 33, "skin", outline=False))
    body.append(at(TORSO_GB, 21, 36, top_mat, mirror=True, shade=(4, 2, 1, 1)))
    collar = look["collar"]
    if jacket:
        body.append(at(SHIRT_V_GB, 29, 38, "shirt", mirror=True, outline=False))
        body.append(at(LAPEL_GB, 28, 38, "jacket", mirror=True, outline=False))
        body.append(at(COLLAR_WING_SMALL_GB, 26, 35, "shirt", shade=None))
        body.append(at(COLLAR_WING_SMALL_GB, mirror_x(26, 4), 35, "shirt", flip=True, shade=None))
    else:
        if look["print"]:
            body.append(at(print_dots("gb", collar, look["placket"]), 21, 36, "pattern", outline=False))
        if collar in ("collar", "polo", "vneck"):
            v_map, v_y = NECK_V_GB["vneck" if collar == "vneck" else "collar"]
            body.append(at(v_map, 29, v_y, "skin", mirror=True, outline=False))
        if collar in ("collar", "polo"):
            body.append(at(COLLAR_WING_GB, 26, 35, "shirt", shade=None))
            body.append(at(COLLAR_WING_GB, mirror_x(26, 4), 35, "shirt", flip=True, shade=None))
        if look["placket"] and not tie:
            body.append(at(PLACKET_GB["polo" if collar == "polo" else "collar"], 31, 40, "shirt", outline=False))
    if tie:
        body.append(at(TIE_GB, 31, 38, "tie", mirror=True, shade=None))
    _arms("gb", spec.get("arms", "neutral"), body, front, top_mat, look["sleeves"] == "short" and not jacket)
    head.append(at(EAR_GB, hx - 2, hy + 12, "skin", shade=None))
    head.append(at(EAR_GB, mirror_x(hx - 2, 3), hy + 12, "skin", flip=True, shade=None))
    head.append(at("\n".join(head_half("gb", shape)), hx, hy, "skin", mirror=True, shade=(3, 2, 1, 0)))
    brows = BROWS_GB.get(spec.get("brows", "neutral"), BROWS_GB["neutral"])
    b_left, b_right = BROW_SHAPES_GB.get(look["brows"], BROW_SHAPES_GB["medium"])
    extra = 1 if look["brows"] == "thick" else 0
    head.append(at(b_left, hx + 6 + fdx, hy + 10 + brows[2] - extra, None, outline=False))
    head.append(at(b_right, hx + 20 + fdx, hy + 10 + brows[3] - extra, None, outline=False))
    kind = look["facial_hair"]
    if kind in FACIAL_HAIR and kind != "none":
        rows, first = beard_half("gb", kind, shape)
        if rows:
            moves = kind in ("mustache", "goatee")
            head.append(at("\n".join(rows), hx + (fdx if moves else 0), hy + first, "beard", mirror=True,
                           outline=kind == "beard", shade=(2, 1, 1, 0) if kind != "stubble" else None))
    head.append(at(hair["front"], hx + hair["ox"], hy + hair["oy"], "hair", mirror=hair.get("mirror", True),
                   shade=hair.get("shade", (3, 1, 1, 0)), cast=True))
    if "bun" in hair:
        head.append(at(hair["bun"], hx + hair["bun_ox"], hy + hair["bun_oy"], "hair", mirror=True, shade=(3, 2, 1, 1)))
    eyes = EYES_HUMAN_GB[spec.get("eyes", "open")]
    head.append(at(eyes, hx + 6 + fdx, hy + 12, None, outline=False))
    head.append(at(eyes, hx + 20 + fdx, hy + 12, None, outline=False))
    head.append(at("3", hx + 15 + fdx, hy + 18, "skin", outline=False))
    mouth = MOUTHS_GB[spec.get("mouth", "closed")]
    head.append(at(mouth, hx + 13 + fdx, hy + 21 + lo, None, outline=False))
    if options.get("glasses"):
        g_map = GLASSES_SHAPES_GB.get(look["glasses_shape"], GLASSES_SHAPES_GB["rect"])
        head.append(at(g_map, hx + fdx, hy + 11, None, outline=False))
    for i in range(spec.get("dots", 0)):
        front.append(at(DOT, 49 + i * 4, 5 - i, "white", outline=True))
    return {"head_back": head_back, "body": body, "head": head, "front": front}


def _human_tiny(spec: dict, options: dict) -> dict:
    if spec.get("shadow_only"):
        return {"body": [at("""
..DDDDDDDDDD..
DDDDDDDDDDDDDD
..DDDDDDDDDD..
""", 9, 44, None, outline=False)]}
    hx, hy = TN["hx"], TN["hy"]
    fdx = spec.get("face_dx", 0)
    look = _look(options)
    shape = look["face"] if look["face"] in FACE_SHAPES else "oval"
    lo = 1 if shape == "long" else 0
    hair = options.get("hair_spec") or hair_spec("tiny", options.get("hair", "short"))
    jacket, tie = bool(look["jacket"]), bool(look["tie"])
    top_mat = "jacket" if jacket else "shirt"
    body, head, head_back, front = [], [], [], []
    if "back" in hair:
        head_back.append(at(hair["back"], hx + hair["back_ox"], hy + hair["back_oy"], "hair", mirror=True, shade=(2, 1, 0, 0)))
    body.append(at(PANTS_TN.get(look["pants"], PANTS_TN["slacks"]), 12, 36, "pants", mirror=True, shade=(2, 1, 0, 0)))
    body.append(at(SHOE_TN, 11, 43, "shoes", outline=True))
    body.append(at(SHOE_TN, mirror_x(11, 4, 32), 43, "shoes", flip=True))
    body.append(at(NECK_TN, 13, 25, "skin", outline=False))
    body.append(at(TORSO_TN, 11, 27, top_mat, mirror=True, shade=(3, 1, 0, 0)))
    collar = look["collar"]
    if jacket:
        body.append(at("=\n=\n=\n=", 15, 28, "shirt", mirror=True, outline=False))
    else:
        if look["print"]:
            body.append(at(print_dots("tiny", collar, look["placket"]), 11, 27, "pattern", outline=False))
        if collar in ("collar", "polo", "vneck"):
            body.append(at("=\n=" if collar == "vneck" else "=", 15, 29, "skin", mirror=True, outline=False))
        if collar in ("collar", "polo"):
            body.append(at("1.\n.1", 13, 26, "shirt", outline=False))
            body.append(at("1.\n.1", mirror_x(13, 2, 32), 26, "shirt", flip=True, outline=False))
        if look["placket"] and not tie and not look["print"]:  # at 10 px wide, buttons on a print read as holes
            body.append(at("4\n.\n4" if collar != "polo" else "4", 16, 31, "shirt", outline=False))
    if tie:
        body.append(at("2\n2\n2\n2\n3", 15, 29, "tie", mirror=True, outline=False))
    _arms("tiny", spec.get("arms", "neutral"), body, front, top_mat, look["sleeves"] == "short" and not jacket)
    head.append(at(EAR_TN, hx - 1, hy + 5, "skin", shade=None))
    head.append(at(EAR_TN, mirror_x(hx - 1, 1, 32), hy + 5, "skin", flip=True, shade=None))
    head.append(at("\n".join(head_half("tiny", shape)), hx, hy, "skin", mirror=True, shade=(2, 1, 0, 0)))
    brows = BROWS_TN.get(spec.get("brows", "neutral"), BROWS_TN["neutral"])
    b_left, b_right, b_dx = BROW_SHAPES_TN.get(look["brows"], BROW_SHAPES_TN["medium"])
    head.append(at(b_left, hx + 3 + b_dx + fdx, hy + 4 + brows[2], None, outline=False))
    head.append(at(b_right, hx + 9 + fdx, hy + 4 + brows[3], None, outline=False))
    kind = look["facial_hair"]
    if kind in FACIAL_HAIR and kind != "none":
        rows, first = beard_half("tiny", kind, shape)
        if rows:
            moves = kind in ("mustache", "goatee")
            head.append(at("\n".join(rows), hx + (fdx if moves else 0), hy + first, "beard", mirror=True,
                           outline=kind == "beard", shade=None))
    head.append(at(hair["front"], hx + hair["ox"], hy + hair["oy"], "hair", mirror=hair.get("mirror", True),
                   shade=hair.get("shade", (2, 1, 0, 0)), cast=True))
    if "bun" in hair:
        head.append(at(hair["bun"], hx + hair["bun_ox"], hy + hair["bun_oy"], "hair", mirror=True, shade=(2, 1, 0, 0)))
    eyes = EYES_HUMAN_TN[spec.get("eyes", "open")]
    head.append(at(eyes, hx + 3 + fdx, hy + 5, None, outline=False))
    head.append(at(eyes, hx + 9 + fdx, hy + 5, None, outline=False))
    mouth = MOUTHS_TN[spec.get("mouth", "closed")]
    head.append(at(mouth, hx + 5 + fdx, hy + 10 + lo, None, outline=False))
    if options.get("glasses"):
        g_map = GLASSES_SHAPES_TN.get(look["glasses_shape"], GLASSES_SHAPES_TN["rect"])
        head.append(at(g_map, hx + fdx, hy + 5, None, outline=False))
    for i in range(spec.get("dots", 0)):
        front.append(at(DOT_TN, 25 + i * 2, 9 - i, "white", outline=True))
    return {"head_back": head_back, "body": body, "head": head, "front": front}


# ============================================================================ Duke Dog (bulldog), both styles
# An original pixel character that evokes JMU's mascot (not its logo artwork): a gray anthropomorphic
# English bulldog in a purple cape, a purple and gold crown and a studded collar. Bulldog face: wide
# flat muzzle, heavy jowls, a small underbite with two lower teeth, small folded rose ears, a wrinkled
# brow, friendly rather than angry. Gray fur in three tones plus a lighter muzzle.

DOG_HEAD_GB = """
.........22222222
......22222222222
....2222222222222
...22222222222222
..222222222222222
..222222222222222
.2222222222222222
.2222222222222222
.2222222222222222
.2222222222222222
.2222222222222222
.2222222222222222
.2222222222222222
.2222222222222222
.2222222222222222
22222222222222222
22222222222222222
22222222222222222
22222222222222222
22222222222222222
22222222222222222
22222222222222222
22222222222222222
22222222222222222
22222222222222222
.2222222222222222
..222222222222222
....2222222222222
"""

# small folded rose ear, flapping out from the top corner of the head
DOG_EAR_GB = """
.....2222
...222222
.22233322
2233333..
.23333...
..222....
"""

DOG_MUZZLE_GB = """
............22
...........222
.......2222222
.....222222222
...22222222222
..222222222222
.2222222222222
.2222222222222
22222222222222
22222222222222
22222222222222
22222222222222
.2222222222222
..222222222222
....2222222222
......22222222
"""

DOG_NOSE_GB = """
.NNNN
NnnNN
NnNNN
.NNNN
...NN
"""

# jowl lines; the closed mouth shows the underbite with two small lower teeth
DOG_MOUTHS_GB = {
    "closed": """
.......QQ.......
......Q..Q......
..QQQQ....QQQQ..
.Q...QW..WQ...Q.
.....QQQQQQ.....
""",
    "smile": """
.......QQ.......
.Q....Q..Q....Q.
..QQQQ....QQQQ..
.....QW..WQ.....
.....QQQQQQ.....
""",
    "open": """
.......QQ.......
......Q..Q......
..QQQQMMMMQQQQ..
.Q...MMTTMM...Q.
.....QWTTWQ.....
......QQQQ......
""",
    "o": """
.......QQ.......
.......MM.......
......MTTM......
......MTTM......
.......MM.......
""",
    "flat": """
.......QQ.......
.......QQ.......
..QQQQQQQQQQQQ..
.....QW..WQ.....
.....QQQQQQ.....
""",
}

# relaxed brows (level, never slanted down toward the nose, so he reads friendly, not angry)
DOG_BROWS_GB = {"neutral": (".RRRR", "RRRR.", 0, 0), "up": (".RRRR", "RRRR.", -1, -1), "tilt": (".RRRR", "RRRR.", 0, -2)}
DOG_WRINKLE_GB = """
.RR.
R..R
"""

# purple and gold crown: three gold points, purple velvet between them, a jeweled gold band
DOG_CROWN_GB = """
.1......1
.2p....22
.2Pp..p22
.2PPPPP22
222222222
2W222W222
333333333
"""

# purple cape hanging from the shoulders behind the body, gold hem
DOG_CAPE_GB = """
........222222222222
......22222222222222
....2222222222222222
...22222222222222222
...22222222222222222
..222222222222222222
..222222222222222222
..232222222222222222
.2232222222222222222
.2232222222222322222
.2232222222222322222
.2232222222222322222
.2232222222222322222
.2232222222222322222
.2232222222222322222
.2232222222222322222
.2232222222222322222
2223222222222232222Y
YYYYYYYYYYYYYYYYYYYY
.YYYYYYYYYYYYYYYYYYY
"""

# the cape's top, draped over each shoulder and fastened at the collar
DOG_MANTLE_GB = """
...22222
.2222222
22222222
22222YY.
YYYYY...
"""

DOG_MANTLE_TN = """
2222
22Y.
"""

# dark studded collar
DOG_COLLAR_GB = """
2222222222
2W22W22W22
3333333333
"""

DOG_TORSO_GB = """
....2222222
..222222222
.2222222222
.2222222222
22222222222
22222222222
22222222222
22222222222
22222222222
22222222222
22222222222
22222222222
22222222222
"""

DOG_CHEST_GB = """
2222
2222
.222
.222
..22
..22
"""


def _dog_gb(spec: dict, options: dict) -> dict:
    if spec.get("shadow_only"):
        return {"body": [_shadow_gb()]}
    hx, hy = 15, 8
    fdx = spec.get("face_dx", 0)
    arms = spec.get("arms", "neutral")
    body, head, front, head_back = [], [], [], []
    body.append(at(DOG_CAPE_GB, 12, 35, "cape", mirror=True, shade=(4, 0, 1, 0)))
    body.append(at(LEGS_GB, 22, 49, "fur", mirror=True, shade=(3, 1, 1, 0)))
    body.append(at(SHOES_GB, 21, 57, "muzzle", shade=(0, 1, 0, 0)))
    body.append(at(SHOES_GB, mirror_x(21, 11), 57, "muzzle", flip=True, shade=(0, 1, 0, 0)))
    body.append(at(DOG_TORSO_GB, 21, 36, "fur", mirror=True, shade=(4, 2, 1, 0)))
    body.append(at(DOG_CHEST_GB, 28, 38, "muzzle", mirror=True, outline=False, shade=(2, 1, 0, 0)))
    left = right = "down"
    if arms in ("wave_1", "wave_2"):
        left = arms
    elif arms == "think":
        right = "think"
    elif arms in ("celebrate_1", "celebrate_2"):
        left = right = arms
    for side, pose in (("left", left), ("right", right)):
        flip = side == "right"

        def x_of(x, w):
            return mirror_x(x, w) if flip else x
        if pose == "down":
            body.append(at(ARM_GB, x_of(17, 4), 37, "fur", flip=flip, shade=(2, 1, 1, 0)))
            body.append(at(HAND_GB, x_of(17, 4), 47, "muzzle", flip=flip, shade=(1, 1, 0, 0)))
        elif pose in ("wave_1", "celebrate_1"):
            body.append(at(ARMS_GB["raise_1"], x_of(11, 10), 25, "fur", flip=flip, shade=(2, 0, 1, 0)))
            body.append(at(ARMS_GB["palm"], x_of(11, 5), 20, "muzzle", flip=flip, shade=(1, 1, 0, 0)))
        elif pose in ("wave_2", "celebrate_2"):
            body.append(at(ARMS_GB["raise_2"], x_of(9, 12), 25, "fur", flip=flip, shade=(2, 0, 1, 0)))
            body.append(at(ARMS_GB["palm"], x_of(8, 5), 20, "muzzle", flip=flip, shade=(1, 1, 0, 0)))
        elif pose == "think":
            body.append(at(ARMS_GB["upper"], x_of(17, 4), 37, "fur", flip=flip, shade=(2, 1, 1, 0)))
            front.append(at(ARMS_GB["forearm"], 37, 34, "fur", shade=(1, 1, 1, 0)))
            front.append(at(ARMS_GB["chin_hand"], 35, 30, "muzzle", shade=(1, 1, 0, 0)))
    body.append(at(DOG_MANTLE_GB, 18, 36, "cape", shade=(0, 1, 1, 0)))
    body.append(at(DOG_MANTLE_GB, mirror_x(18, 8), 36, "cape", flip=True, shade=(0, 1, 1, 0)))
    body.append(at(DOG_COLLAR_GB, 22, 37, "collar", mirror=True, shade=None))
    head.append(at(DOG_EAR_GB, 10, 7, "fur", shade=None))
    head.append(at(DOG_EAR_GB, mirror_x(10, 9), 7, "fur", flip=True, shade=None))
    head.append(at(DOG_HEAD_GB, hx, hy, "fur", mirror=True, shade=(3, 2, 1, 1)))
    head.append(at(DOG_MUZZLE_GB, hx + 3 + fdx, hy + 12, "muzzle", mirror=True, outline=False, shade=(2, 2, 0, 0)))
    head.append(at(DOG_WRINKLE_GB, hx + 9 + fdx, hy + 4, None, outline=False))
    head.append(at(DOG_WRINKLE_GB, hx + 21 + fdx, hy + 4, None, outline=False))
    head.append(at("RRRR", hx + 15 + fdx, hy + 7, None, outline=False))
    brows = DOG_BROWS_GB.get(spec.get("brows", "neutral"), DOG_BROWS_GB["neutral"])
    head.append(at(brows[0], hx + 6 + fdx, hy + 6 + brows[2], None, outline=False))
    head.append(at(brows[1], hx + 23 + fdx, hy + 6 + brows[3], None, outline=False))
    eyes = EYES_GB[spec.get("eyes", "open")]
    head.append(at(eyes, hx + 7 + fdx, hy + 8, None, outline=False))
    head.append(at(eyes, hx + 23 + fdx, hy + 8, None, outline=False))
    head.append(at(DOG_NOSE_GB, hx + 12 + fdx, hy + 13, None, mirror=True, outline=False))
    head.append(at(DOG_MOUTHS_GB[spec.get("mouth", "closed")], hx + 9 + fdx, hy + 18, None, outline=False))
    head.append(at(DOG_CROWN_GB, 23, 1, "gold", mirror=True, shade=None))
    for i in range(spec.get("dots", 0)):
        front.append(at(DOT, 50 + i * 4, 5 - i, "white", outline=True))
    return {"head_back": head_back, "body": body, "head": head, "front": front}


DOG_HEAD_TN = """
....2222
..222222
.2222222
.2222222
.2222222
.2222222
.2222222
.2222222
22222222
22222222
22222222
22222222
.2222222
...22222
"""

DOG_EAR_TN = """
.222
2233
.2..
"""

DOG_MUZZLE_TN = """
.....2
...222
.22222
222222
222222
.22222
..2222
....22
"""

DOG_NOSE_TN = """
nN
.N
"""

DOG_MOUTHS_TN = {
    "closed": """
...QQ...
.QQ..QQ.
..QWWQ..
""",
    "smile": """
Q..QQ..Q
.QQ..QQ.
..QWWQ..
""",
    "open": """
...QQ...
.QQMMQQ.
...TT...
""",
    "o": """
...MM...
..MTTM..
...MM...
""",
    "flat": """
...QQ...
.QQQQQQ.
..QWWQ..
""",
}

DOG_CROWN_TN = """
1.1
2P2
222
2W2
"""

DOG_CAPE_TN = """
....222222
..22222222
.222222222
.222222222
.232222222
.232222222
2232222222
2232222222
2232222222
2232222222
2232222222
2232222222
2232222222
2232222222
2232222222
YYYYYYYYYY
"""

DOG_COLLAR_TN = """
2222
2W2W
"""

DOG_CHEST_TN = """
22
.2
.2
"""


def _dog_tiny(spec: dict, options: dict) -> dict:
    if spec.get("shadow_only"):
        return _human_tiny(spec, options)
    hx, hy = 8, 12
    fdx = spec.get("face_dx", 0)
    arms = spec.get("arms", "neutral")
    body, head, front = [], [], []
    body.append(at(DOG_CAPE_TN, 6, 26, "cape", mirror=True, shade=(2, 0, 0, 0)))
    body.append(at(LEGS_TN, 12, 36, "fur", mirror=True, shade=(2, 1, 0, 0)))
    body.append(at(SHOE_TN, 11, 43, "muzzle"))
    body.append(at(SHOE_TN, mirror_x(11, 4, 32), 43, "muzzle", flip=True))
    body.append(at(TORSO_TN, 11, 27, "fur", mirror=True, shade=(3, 1, 0, 0)))
    body.append(at(DOG_CHEST_TN, 14, 28, "muzzle", mirror=True, outline=False))
    left = right = "down"
    if arms in ("wave_1", "wave_2"):
        left = arms
    elif arms == "think":
        right = "think"
    elif arms in ("celebrate_1", "celebrate_2"):
        left = right = arms
    for side, pose in (("left", left), ("right", right)):
        flip = side == "right"

        def x_of(x, w):
            return mirror_x(x, w, 32) if flip else x
        if pose == "down":
            body.append(at(ARM_TN, x_of(9, 2), 28, "fur", flip=flip, shade=(1, 0, 0, 0)))
            body.append(at(HAND_TN, x_of(9, 2), 35, "muzzle", flip=flip))
        elif pose in ("wave_1", "celebrate_1"):
            body.append(at(ARMS_TN["raise_1"], x_of(5, 6), 21, "fur", flip=flip, shade=(1, 0, 0, 0)))
            body.append(at(ARMS_TN["palm"], x_of(5, 3), 18, "muzzle", flip=flip))
        elif pose in ("wave_2", "celebrate_2"):
            body.append(at(ARMS_TN["raise_2"], x_of(4, 7), 21, "fur", flip=flip, shade=(1, 0, 0, 0)))
            body.append(at(ARMS_TN["palm"], x_of(3, 3), 18, "muzzle", flip=flip))
        elif pose == "think":
            body.append(at(ARMS_TN["upper"], x_of(9, 2), 28, "fur", flip=flip, shade=(1, 0, 0, 0)))
            front.append(at(ARMS_TN["forearm"], 17, 27, "fur", shade=(1, 0, 0, 0)))
            front.append(at(ARMS_TN["chin_hand"], 15, 24, "muzzle"))
    body.append(at(DOG_MANTLE_TN, 9, 27, "cape"))
    body.append(at(DOG_MANTLE_TN, mirror_x(9, 4, 32), 27, "cape", flip=True))
    body.append(at(DOG_COLLAR_TN, 12, 26, "collar", mirror=True, shade=None))
    head.append(at(DOG_EAR_TN, 5, 12, "fur", shade=None))
    head.append(at(DOG_EAR_TN, mirror_x(5, 4, 32), 12, "fur", flip=True, shade=None))
    head.append(at(DOG_HEAD_TN, hx, hy, "fur", mirror=True, shade=(2, 1, 0, 0)))
    head.append(at(DOG_MUZZLE_TN, hx + 2 + fdx, hy + 6, "muzzle", mirror=True, outline=False, shade=(1, 1, 0, 0)))
    head.append(at("R", hx + 7 + fdx, hy + 2, None, mirror=True, outline=False))
    if spec.get("brows") in ("up", "tilt"):  # on fur the resting brows crowd the eyes, so only raised ones show
        brows = BROWS_TN[spec["brows"]]
        head.append(at(brows[0].replace("K", "R"), hx + 3 + fdx, hy + 2 + brows[2], None, outline=False))
        head.append(at(brows[1].replace("K", "R"), hx + 11 + fdx, hy + 2 + brows[3], None, outline=False))
    eyes = EYES_TN[spec.get("eyes", "open")]
    head.append(at(eyes, hx + 3 + fdx, hy + 4, None, outline=False))
    head.append(at(eyes, hx + 11 + fdx, hy + 4, None, outline=False))
    head.append(at(DOG_NOSE_TN, hx + 6 + fdx, hy + 7, None, mirror=True, outline=False))
    head.append(at(DOG_MOUTHS_TN[spec.get("mouth", "closed")], hx + 4 + fdx, hy + 9, None, outline=False))
    head.append(at(DOG_CROWN_TN, 13, 8, "gold", mirror=True, shade=None))
    for i in range(spec.get("dots", 0)):
        front.append(at(DOT_TN, 25 + i * 2, 8 - i, "white", outline=True))
    return {"head_back": [], "body": body, "head": head, "front": front}


DOG_MATERIALS = ["fur", "muzzle", "nose", "cape", "gold", "collar", "eye", "white", "mouth", "tongue", "ground"]
DOG_DEFAULTS = {"fur": (146, 146, 160), "muzzle": (218, 218, 226), "nose": (40, 36, 48), "cape": (69, 0, 132),
                "gold": (203, 182, 119), "collar": (46, 38, 56), "eye": (36, 28, 36), "white": (252, 250, 246),
                "mouth": (92, 34, 44), "tongue": (226, 112, 118), "ground": (16, 8, 20)}
DOG_FAMILIES = {"fur": "fur", "muzzle": "fur"}
# Hand-picked ramps [light, base, shadow, outline]: three gray fur tones, a lighter muzzle, and JMU
# purple (#450084) and gold (#CBB677) as the base tones of the cape and crown.
DOG_RAMPS = {
    "gb": {
        "fur": [(192, 192, 204), (146, 146, 160), (102, 102, 120), (46, 42, 62)],
        "muzzle": [(242, 242, 246), (218, 218, 226), (178, 178, 194), (88, 86, 106)],
        "cape": [(112, 44, 172), (69, 0, 132), (44, 0, 90), (24, 6, 46)],
        "gold": [(234, 218, 160), (203, 182, 119), (158, 134, 76), (88, 66, 34)],
    },
    "tiny": {
        "fur": [(146, 146, 160), (146, 146, 160), (102, 102, 120), (27, 20, 34)],
        "muzzle": [(218, 218, 226), (218, 218, 226), (178, 178, 194), (27, 20, 34)],
        "cape": [(69, 0, 132), (69, 0, 132), (44, 0, 90), (27, 20, 34)],
        "gold": [(203, 182, 119), (203, 182, 119), (158, 134, 76), (27, 20, 34)],
    },
}


HUMAN_MATERIALS = ["skin", "hair", "shirt", "pants", "shoes", "eye", "white", "mouth", "tongue", "frame", "ground",
                   "brow", "beard", "jacket", "tie", "pattern"]
HUMAN_DEFAULTS = {"skin": (232, 180, 140), "hair": (86, 56, 40), "shirt": (60, 96, 168), "pants": (52, 58, 84),
                  "shoes": (58, 42, 40), "eye": (40, 28, 34), "white": (250, 246, 240), "mouth": (110, 40, 52),
                  "tongue": (226, 112, 118), "frame": (40, 34, 38), "ground": (16, 8, 20), "brow": (52, 36, 28),
                  "beard": (86, 56, 40), "jacket": (48, 54, 72), "tie": (140, 34, 46), "pattern": (240, 240, 236)}
HUMAN_FAMILIES = {"skin": "skin"}


def template(name: str, style: str) -> dict:
    if name == "human" and style == "gb":
        return {"size": (64, 64), "materials": HUMAN_MATERIALS, "default_colors": HUMAN_DEFAULTS, "families": HUMAN_FAMILIES,
                "build": _human_gb, "pivot": GB["hy"] + 25, "waist": 49, "squash_band": [40, 56],
                "alpha": {"ground": 110}}
    if name == "human" and style == "tiny":
        return {"size": (32, 48), "materials": HUMAN_MATERIALS, "default_colors": HUMAN_DEFAULTS, "families": HUMAN_FAMILIES,
                "build": _human_tiny, "pivot": TN["hy"] + 12, "waist": 36, "squash_band": [29, 42],
                "alpha": {"ground": 110}}
    if name == "dog" and style == "gb":
        return {"size": (64, 64), "materials": DOG_MATERIALS, "default_colors": DOG_DEFAULTS, "families": DOG_FAMILIES,
                "fixed_ramps": DOG_RAMPS, "build": _dog_gb, "pivot": 35, "waist": 49, "squash_band": [40, 56],
                "alpha": {"ground": 110}}
    if name == "dog" and style == "tiny":
        return {"size": (32, 48), "materials": DOG_MATERIALS, "default_colors": DOG_DEFAULTS, "families": DOG_FAMILIES,
                "fixed_ramps": DOG_RAMPS, "build": _dog_tiny, "pivot": 25, "waist": 36, "squash_band": [29, 42],
                "alpha": {"ground": 110}}
    raise KeyError(f"no template {name}/{style}")
