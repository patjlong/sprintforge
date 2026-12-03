"""Turn a professor's plain-English feedback on a pixel avatar into rebuild settings.

"Make my skin a bit lighter, give me glasses and a maroon shirt" becomes
{"glasses": "on", "colors": {"skin": "#d69c79", "shirt": "#800000"}}, which the normal rebuild
path validates and applies. A deterministic keyword reader runs first and covers everything the
builder can change: style, hair (length plus texture, so "curly short" is short curly), glasses
(on or off, frame color, round or rectangular), facial hair, face shape, eye color, brows, collar and shirt type,
jacket, tie, sleeves, pants type and color, and lighter or darker or named colors.

Only when the reader finds nothing does the local model (llama3.2 through the same ChatRoute as the
exam's decision model) fill a small JSON form, and that answer is then held to the reader's own
evidence rule: a model change survives only when the feedback names that exact field AND gives an
explicit instruction for it ("lighter" or "darker" next to skin, a color word next to that field, a
style word next to hair, the word glasses, beard and so on). A vague request ("more detailed", "look
like me") therefore changes nothing and gets a reply that the likeness comes from the photo, which
the builder now reads for hair shape, face, glasses, facial hair and clothes on every rebuild.
Anything the builder cannot do is reported back instead of silently ignored.

Used by: gateway.py (POST /catalog/avatar/feedback calls interpret(); when it returns overrides,
catalog.build_avatar rebuilds with them, and the gateway appends the request to
runtime/avatars/<id>/feedback.jsonl) and
test_pixel_feedback.py. The model call goes through the gateway's model_route.ChatRoute (the assist
host first, then this laptop's Ollama); its body and model tag come from ollama_client.py (2026-10-13).
This module reads and writes no files.
"""
from __future__ import annotations

import colorsys
import json
import re
import time
from typing import Any

import ollama_client

# ------------------------------------------------------------------------------------ vocabulary: what the builder can change, color names, the model's form and prompt
HAIR_STYLES = ("short", "short_curly", "medium", "long", "curly", "buzz", "bun", "bald")
HAIR_LABEL = {"short_curly": "short curly"}
STRENGTH = {"slight": 0.06, "some": 0.12, "strong": 0.2}
FACIAL_HAIR = ("none", "stubble", "mustache", "beard", "goatee")
COLLARS = ("collar", "polo", "vneck", "crew")
PANTS_TYPES = ("jeans", "khakis", "slacks")
FACES = ("oval", "round", "square", "long", "heart")

# common color words a professor might use, mapped to plain hex values
NAMED = {
    "black": "#1c1c1c", "white": "#f2f2f2", "gray": "#8a8a8a", "grey": "#8a8a8a", "silver": "#bfbfbf",
    "red": "#c0392b", "maroon": "#800000", "burgundy": "#7a1f33", "pink": "#e8879c", "orange": "#e67e22",
    "yellow": "#f1c40f", "gold": "#cbb677", "green": "#2e8b57", "olive": "#6b7a2e", "teal": "#1f8a8a",
    "blue": "#3c60a8", "navy": "#1f2d5a", "sky blue": "#87b5e0", "light blue": "#9ec3e6", "purple": "#450084",
    "lavender": "#b8a2d9", "brown": "#6b4423", "dark brown": "#3d2616", "light brown": "#9c6b43",
    "blonde": "#d9b36c", "blond": "#d9b36c", "auburn": "#8a3b1f", "ginger": "#c46a2b", "tan": "#c9a27a",
    "beige": "#d9c7a7", "jmu purple": "#450084", "jmu gold": "#cbb677", "khaki": "#c3b091", "denim": "#3d5a87",
    "charcoal": "#3a3d42", "tortoise": "#6b4226", "tortoiseshell": "#6b4226",
}
# iris colors read better a little muted
EYE_COLORS = {"blue": "#4f7fb8", "light blue": "#7aa6d6", "green": "#4e8a5a", "hazel": "#8a6a3a", "brown": "#5a3a24",
              "dark brown": "#3a2418", "dark": "#2a1d18", "black": "#221a18", "gray": "#7d8a96", "grey": "#7d8a96", "amber": "#a0702a"}
PANTS_DEFAULT = {"jeans": "#3d5a87", "khakis": "#c3b091"}

FORM = {
    "type": "object",
    "properties": {
        "style": {"type": "string", "enum": ["keep", "gb", "tiny"]},
        "hair_style": {"type": "string", "enum": ["keep", *HAIR_STYLES]},
        "glasses": {"type": "string", "enum": ["keep", "on", "off"]},
        "facial_hair": {"type": "string", "enum": ["keep", *FACIAL_HAIR]},
        "skin": {"$ref": "#/$defs/color"},
        "hair_color": {"$ref": "#/$defs/color"},
        "shirt": {"$ref": "#/$defs/color"},
        "eye": {"$ref": "#/$defs/color"},
        "pants": {"$ref": "#/$defs/color"},
        "cannot_do": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": ["style", "hair_style", "glasses", "facial_hair", "skin", "hair_color", "shirt", "eye", "pants", "cannot_do", "summary"],
    "$defs": {"color": {"type": "object", "properties": {
        "change": {"type": "string", "enum": ["keep", "lighter", "darker", "set"]},
        "strength": {"type": "string", "enum": ["slight", "some", "strong"]},
        "color": {"type": "string"}}, "required": ["change", "strength", "color"]}},
}

PROMPT = """You adjust a retro pixel-art avatar from the owner's feedback. Fill the form. Change ONLY what the feedback explicitly asks for; everything else is "keep". If the feedback is general (for example "make it look more like me"), keep everything.

What can change:
- style: gb (Pokemon-style, 64 px) or tiny (Terraria-style, smaller)
- hair_style: short, short_curly, medium, long, curly, buzz, bun, bald
- glasses: on or off
- facial_hair: none, stubble, mustache, beard, goatee
- skin, hair_color, shirt, eye, pants: each can go lighter or darker (strength slight, some or strong), or be set to a named color (put the color word, like "maroon" or "navy", in color)

Anything else (hat, earrings, a different pose, background) goes in cannot_do as a short phrase.
summary: one plain sentence saying what you will change.

Current avatar: {current}

Feedback: "{feedback}"
"""

VAGUE_REPLY = ("Nothing to change from that feedback. The likeness comes from your photo: every rebuild now reads your hair shape and "
               "texture, face, brows, eyes, glasses, facial hair and clothes from it. To override something, name it, for example "
               "\"curly short hair\", \"blue eyes\", \"add a beard\" or \"khaki pants\".")
VAGUE = re.compile(r"\b(detail|detailed|details|look(s)? (more )?like me|more like me|like the photo|resembl\w*|accurate|realistic|"
                   r"identifiable|recogni[sz]able|better|closer|fix)\b")


# ------------------------------------------------------------------------------------ color helpers
def _hex_to_rgb(value: str) -> tuple[float, float, float]:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _rgb_to_hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{max(0, min(255, round(c * 255))):02x}" for c in rgb)


def shift_lightness(value: str, amount: float) -> str:
    h, l, s = colorsys.rgb_to_hls(*_hex_to_rgb(value))
    return _rgb_to_hex(colorsys.hls_to_rgb(h, max(0.04, min(0.96, l + amount)), s))


def resolve_color(word: str, table: dict[str, str] | None = None) -> str | None:
    table = table or NAMED
    word = (word or "").strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}", word):
        return word
    if word in table:
        return table[word]
    for name in sorted(table, key=len, reverse=True):  # "a dark navy blue" -> navy
        if re.search(rf"\b{re.escape(name)}\b", word):
            return table[name]
    return None


# ------------------------------------------------------------------------------------ form to rebuild overrides
# color fields: form key -> (override color key, words that name the field, label, color table)
COLOR_FIELDS = {
    "skin": ("skin", ("skin", "skin tone", "complexion", "face"), "skin", NAMED),
    "hair_color": ("hair", ("hair",), "hair color", NAMED),
    "shirt": ("shirt", ("shirt", "top", "sweater", "hoodie", "clothes", "polo", "outfit", "button down", "button-down", "tee", "t-shirt"), "shirt", NAMED),
    "eye": ("eye", ("eyes", "eye", "eye color", "iris"), "eyes", EYE_COLORS),
    "pants": ("pants", ("pants", "trousers", "jeans", "khakis", "khaki pants", "slacks", "chinos", "kahkis", "dress pants"), "pants", NAMED),
    "frame": ("frame", ("glasses", "frames", "frame", "specs", "spectacles"), "glasses frame", NAMED),
    "jacket_color": ("jacket", ("jacket", "blazer", "suit jacket", "sport coat", "coat", "cardigan", "suit"), "jacket", NAMED),
    "tie_color": ("tie", ("tie", "necktie"), "tie", NAMED),
    "shoes": ("shoes", ("shoes", "shoe", "boots", "sneakers"), "shoes", NAMED),
}
FIELD_WORDS = {field: spec[1] for field, spec in COLOR_FIELDS.items()}


def _apply(form: dict[str, Any], current: dict[str, Any]) -> tuple[dict[str, Any], list[str], list[str]]:
    """Form -> rebuild overrides, plus a list of human-readable changes and of things not done."""
    overrides: dict[str, Any] = {}
    changes: list[str] = []
    skipped = [str(item) for item in form.get("cannot_do") or [] if str(item).strip()]
    if form.get("style") in ("gb", "tiny") and form["style"] != current.get("style"):
        overrides["style"] = form["style"]
        changes.append("Pokemon style" if form["style"] == "gb" else "Terraria style")
    if form.get("hair_style") in HAIR_STYLES:
        overrides["hair"] = form["hair_style"]
        changes.append(f"{HAIR_LABEL.get(form['hair_style'], form['hair_style'])} hair")
    elif form.get("hair_style") == "auto":
        overrides["hair"] = "auto"
        changes.append("hair from the photo")
    if form.get("glasses") in ("on", "off"):
        overrides["glasses"] = form["glasses"]
        changes.append("glasses on" if form["glasses"] == "on" else "no glasses")
    if form.get("glasses_shape") in ("round", "rect"):
        overrides["glasses_shape"] = form["glasses_shape"]
        changes.append(f"{'round' if form['glasses_shape'] == 'round' else 'rectangular'} glasses")
    if form.get("facial_hair") in FACIAL_HAIR:
        overrides["facial_hair"] = form["facial_hair"]
        changes.append("clean shaven" if form["facial_hair"] == "none" else form["facial_hair"])
    if form.get("face") in FACES:
        overrides["face"] = form["face"]
        changes.append({"square": "square jaw", "round": "rounder face", "long": "longer face", "oval": "oval face",
                        "heart": "narrower chin"}[form["face"]])
    if form.get("brows") in ("thin", "medium", "thick"):
        overrides["brows"] = form["brows"]
        changes.append(f"{form['brows']} eyebrows")
    if form.get("collar") in COLLARS:
        overrides["collar"] = form["collar"]
        changes.append({"collar": "collared button-down shirt", "polo": "polo shirt", "vneck": "v-neck", "crew": "crew-neck tee"}[form["collar"]])
    for key, label in (("jacket", "jacket"), ("tie", "tie")):
        if form.get(key) in ("on", "off"):
            overrides[key] = form[key]
            changes.append(f"{label} on" if form[key] == "on" else f"no {label}")
    if form.get("sleeves") in ("short", "long"):
        overrides["sleeves"] = form["sleeves"]
        changes.append(f"{form['sleeves']} sleeves")
    if form.get("pants_type") in PANTS_TYPES:
        overrides["pants_type"] = form["pants_type"]
        changes.append(form["pants_type"])
    colors: dict[str, str] = {}
    known = {**(current.get("colors") or {}), **(current.get("colors_overridden") or {})}
    for field, (key, _words, label, table) in COLOR_FIELDS.items():
        spec = form.get(field) or {}
        base = known.get(key)
        change = spec.get("change")
        if change in ("lighter", "darker") and base:
            amount = STRENGTH.get(spec.get("strength"), 0.12)
            colors[key] = shift_lightness(base, amount if change == "lighter" else -amount)
            how = {"slight": "a little ", "strong": "much "}.get(spec.get("strength"), "")
            changes.append(f"{label} {how}{change}")
        elif change == "set":
            value = resolve_color(spec.get("color", ""), table) or (resolve_color(spec.get("color", "")) if table is not NAMED else None)
            if value:
                colors[key] = value
                changes.append(f"{label} {spec.get('color')}")
            else:
                skipped.append(f"{label} color \"{spec.get('color')}\" (not a color I know)")
    # a pants type with no color of its own takes that type's usual color (jeans in denim, khakis in khaki)
    if form.get("pants_type") in PANTS_DEFAULT and "pants" not in colors:
        colors["pants"] = PANTS_DEFAULT[form["pants_type"]]
    if colors:
        overrides["colors"] = {**(current.get("colors_overridden") or {}), **colors}
    return overrides, changes, skipped


# ------------------------------------------------------------------------------------ the keyword reader (runs first)
HAIR_WORDS = {"short": ("short hair", "shorter", "short", "cropped"), "long": ("long hair", "longer", "long"),
              "curly": ("curly", "curlier", "curls", "afro", "wavy"), "buzz": ("buzz", "buzzed", "buzz cut", "crew cut"),
              "bald": ("bald", "shaved head", "no hair"),
              "bun": ("bun", "ponytail", "tied back"), "medium": ("medium",)}
UNSUPPORTED = ("hat", "cap", "earring", "earrings", "freckles", "background", "tattoo", "smile", "pose", "necklace", "scarf",
               "headband", "piercing", "makeup", "lipstick", "wrinkles", "mole")
NEGATION = r"(?:not|no|never|instead of|rather than|isn't|aren't|without)"


def _window(text: str, words: tuple[str, ...], span: int = 32) -> str:
    """Text around every mention of any of `words`, so 'shorter hair and make it darker' keeps 'darker'."""
    parts = []
    for word in words:
        for match in re.finditer(rf"\b{re.escape(word)}\b", text):
            parts.append(text[max(0, match.start() - span): match.end() + span])
    return " | ".join(parts)


def _mentions(text: str, words: tuple[str, ...]) -> bool:
    return any(re.search(rf"\b{re.escape(word)}\b", text) for word in words)


def _negated(text: str, start: int) -> bool:
    """Is the word starting at `start` preceded by a negation within three words ('jeans not khakis')?"""
    before = text[max(0, start - 24):start]
    return bool(re.search(rf"\b{NEGATION}\s+(?:\w+\s+){{0,2}}$", before))


def _nearest_color(text: str, words: tuple[str, ...], span: int = 40, table: dict[str, str] | None = None) -> str | None:
    """The color word closest to a mention of the field ('navy hoodie', not the 'dark brown' hair before it)."""
    table = table or NAMED
    anchors = [m for w in words for m in re.finditer(rf"\b{re.escape(w)}\b", text)]
    best: tuple[int, int, str] | None = None
    for name in table:
        for m in re.finditer(rf"\b{re.escape(name)}\b", text):
            if _negated(text, m.start()):
                continue
            for a in anchors or [None]:
                gap = 0 if a is None else (a.start() - m.end() if m.end() <= a.start() else m.start() - a.end())
                rank = (max(gap, 0), -len(name))  # closest first, then the longer name ("navy" over "blue" in "navy blue")
                if gap <= span and (best is None or rank < best[:2]):
                    best = (*rank, name)
    return best[2] if best else None


CLAUSES = re.compile(r"\s*(?:,|;|\.|!|\?|\band\b|\bbut\b|\bplus\b|\balso\b|\bthen\b)\s*")
PRONOUN = re.compile(r"\b(it|them|that|those)\b")


def _hair_style_in(clause: str) -> str | None:
    """Length plus texture: 'curly short hair' and 'short curly hair' are short_curly, 'long curly' stays big curly."""
    found = {style for style, words in HAIR_WORDS.items() if any(re.search(rf"\b{re.escape(w)}\b", clause) for w in words)}
    if "curly" in found and "short" in found:
        return "short_curly"
    for style in HAIR_WORDS:
        if style in found:
            return style
    return None


def _modifier_in(clause: str) -> tuple[str | None, str]:
    """('lighter' | 'darker' | None, strength) for one clause. 'light blue' is a color, not a modifier."""
    strength = "slight" if re.search(r"\b(bit|little|slight|slightly|touch)\b", clause) else \
        "strong" if re.search(r"\b(much|lot|way|very|really)\b", clause) else "some"
    if re.search(r"\b(lighter|paler|brighter)\b", clause) or (re.search(r"\blight\b", clause) and not re.search(r"\blight (blue|brown)\b", clause)):
        return "lighter", strength
    if re.search(r"\b(darker|deeper)\b", clause) or (re.search(r"\bdark\b", clause) and not re.search(r"\bdark (brown)\b", clause)):
        return "darker", strength
    return None, strength


def _keep() -> dict[str, str]:
    return {"change": "keep", "strength": "some", "color": ""}


def _blank_form() -> dict[str, Any]:
    form: dict[str, Any] = {"style": "keep", "hair_style": "keep", "glasses": "keep", "glasses_shape": "keep", "facial_hair": "keep", "face": "keep",
                            "brows": "keep", "collar": "keep", "jacket": "keep", "tie": "keep", "sleeves": "keep", "pants_type": "keep",
                            "cannot_do": [], "summary": ""}
    for field in COLOR_FIELDS:
        form[field] = _keep()
    return form


def _first_unnegated(text: str, table: dict[str, tuple[str, ...]]) -> str | None:
    """The first key of `table` whose words appear in the text without a negation in front."""
    hits = []
    for key, words in table.items():
        for w in words:
            for m in re.finditer(rf"\b{re.escape(w)}\b", text):
                if not _negated(text, m.start()):
                    hits.append((m.start(), key))
    return min(hits)[1] if hits else None


def keyword_form(feedback: str) -> dict[str, Any]:
    """Deterministic reader for the requests the builder supports. Runs first; the model only fills gaps.

    Works clause by clause ('much darker skin and a gold shirt' keeps 'darker' on the skin), and a clause
    with only a pronoun ('shorter hair and make it darker') applies to the last thing named. Words after a
    negation ('jeans not khakis') are skipped."""
    text = feedback.lower()
    form = _blank_form()
    # glasses on or off, frame shape
    if re.search(r"\b(no|remove|without|take off|lose|drop)\b[^.]{0,20}\b(glasses|specs|spectacles)\b|\b(glasses|specs)\b[^.]{0,12}\b(off|gone)\b", text):
        form["glasses"] = "off"
    elif re.search(r"\b(glasses|specs|spectacles|frames)\b", text):
        form["glasses"] = "on"
        if re.search(r"\bround\b[^.]{0,12}\b(glasses|frames|specs)\b", text):
            form["glasses_shape"] = "round"
        elif re.search(r"\b(square|rectangular|rectangle)\b[^.]{0,12}\b(glasses|frames|specs)\b", text):
            form["glasses_shape"] = "rect"
    # facial hair
    if re.search(r"\b(clean[- ]shaven|shave|shaved face|no facial hair)\b|\b(no|remove|without|take off|lose|drop)\b[^.]{0,16}\b(beard|mustache|moustache|goatee|stubble)\b", text):
        form["facial_hair"] = "none"
    else:
        found = _first_unnegated(text, {"goatee": ("goatee",), "mustache": ("mustache", "moustache"),
                                        "stubble": ("stubble", "scruff", "five o'clock shadow", "5 o'clock shadow"),
                                        "beard": ("beard", "full beard")})
        if found:
            form["facial_hair"] = found
    # brows
    if re.search(r"\b(thick|thicker|bushy|bushier|heavy|heavier)\b[^.]{0,10}\b(eye)?brows?\b", text):
        form["brows"] = "thick"
    elif re.search(r"\b(thin|thinner|light|lighter|fine)\b[^.]{0,10}\b(eye)?brows?\b", text):
        form["brows"] = "thin"
    # face shape
    face = _first_unnegated(text, {"square": ("square jaw", "strong jaw", "wide jaw", "square face", "squarer", "jawline"),
                                   "round": ("round face", "rounder face", "chubby", "fuller face"),
                                   "long": ("long face", "longer face", "narrow face", "thin face"),
                                   "heart": ("pointed chin", "narrow chin", "heart shaped", "heart-shaped"),
                                   "oval": ("oval face",)})
    if not face and re.search(r"\bface\b", text):
        # "my face is longer", "a rounder face": a shape word near the word face
        near = _window(text, ("face",), 20)
        for word, shape in (("longer", "long"), ("long", "long"), ("rounder", "round"), ("round", "round"),
                            ("squarer", "square"), ("square", "square"), ("oval", "oval")):
            if re.search(rf"\b{word}\b", near):
                face = shape
                break
    if face:
        form["face"] = face
    # shirt type
    collar = _first_unnegated(text, {"collar": ("button down", "button-down", "button up", "button-up", "collared", "collar", "dress shirt", "oxford"),
                                     "polo": ("polo",), "vneck": ("v-neck", "v neck", "vneck"),
                                     "crew": ("t-shirt", "tee", "tshirt", "crew neck", "crew-neck", "crewneck")})
    if collar:
        form["collar"] = collar
    # jacket and tie
    if re.search(r"\b(no|remove|without|take off|lose|drop)\b[^.]{0,14}\b(jacket|blazer|coat|suit jacket|sport coat)\b", text):
        form["jacket"] = "off"
    elif re.search(r"\b(jacket|blazer|suit jacket|sport coat|suit)\b", text):
        form["jacket"] = "on"
    if re.search(r"\b(no|remove|without|take off|lose|drop)\b[^.]{0,10}\b(tie|necktie)\b", text):
        form["tie"] = "off"
    elif re.search(r"\b(tie|necktie)\b", text):
        form["tie"] = "on"
    # sleeves
    if re.search(r"\bshort[- ]sleeved?\b|\bshort sleeves\b", text):
        form["sleeves"] = "short"
    elif re.search(r"\blong[- ]sleeved?\b|\blong sleeves\b", text):
        form["sleeves"] = "long"
    # pants type
    pants = _first_unnegated(text, {"jeans": ("jeans", "denim"), "khakis": ("khakis", "khaki pants", "chinos", "kahkis", "kahki", "khaki"),
                                    "slacks": ("slacks", "dress pants", "trousers")})
    if pants:
        form["pants_type"] = pants
    # style
    if re.search(r"\bterraria\b|\bsmaller\b|\btiny\b", text):
        form["style"] = "tiny"
    elif re.search(r"\bpokemon\b|\bbigger\b|\blarger\b", text):
        form["style"] = "gb"
    if re.search(r"\bhair\b[^.]{0,30}\b(from|like) (the|my) (photo|picture)\b", text):
        form["hair_style"] = "auto"
    # colors, clause by clause
    last_field: str | None = None
    for clause in (c for c in CLAUSES.split(text) if c and c.strip()):
        fields = [field for field, words in FIELD_WORDS.items() if _mentions(clause, words)]
        about_hair = "hair_color" in fields or (not fields and last_field == "hair_color" and PRONOUN.search(clause))
        if about_hair and form["hair_style"] == "keep":
            style = _hair_style_in(clause)
            if style:
                form["hair_style"] = style
        if not fields and last_field and PRONOUN.search(clause):
            fields = [last_field]
        if not fields:
            continue
        # a field named only by a pants-type or shirt-type word is a garment choice, not a color request
        change, strength = _modifier_in(clause)
        for field in fields:
            table = COLOR_FIELDS[field][3]
            if change:
                if field == "eye":
                    continue  # "dark eyes" is a color, handled below
                form[field] = {"change": change, "strength": strength, "color": ""}
                continue
            anchor_words = FIELD_WORDS[field] if _mentions(clause, FIELD_WORDS[field]) else ("it", "them", "that")
            name = _nearest_color(clause, anchor_words, table=table)
            if name and name not in HAIR_WORDS:
                form[field] = {"change": "set", "strength": "some", "color": name}
        if "eye" in fields and form["eye"]["change"] == "keep":
            name = _nearest_color(clause, FIELD_WORDS["eye"], table=EYE_COLORS)
            if name:
                form["eye"] = {"change": "set", "strength": "some", "color": name}
        last_field = fields[-1]
    # hair styles that need no word "hair": "I'm bald", "a buzz cut", "in a bun"
    if form["hair_style"] == "keep":
        for style, words in (("bald", ("bald", "shaved head")), ("buzz", ("buzz cut", "buzzed", "crew cut")),
                             ("bun", ("bun", "ponytail", "tied back")), ("curly", ("afro", "curls"))):
            if any(re.search(rf"\b{re.escape(w)}\b", text) and not _negated(text, re.search(rf"\b{re.escape(w)}\b", text).start())
                   for w in words):
                form["hair_style"] = style
                break
    for thing in UNSUPPORTED:
        if re.search(rf"\b{re.escape(thing)}\b", text):
            form["cannot_do"].append(thing)
    return form


# ------------------------------------------------------------------------------------ the evidence rule for model answers
def _evidence(field: str, text: str) -> bool:
    """Does the feedback itself give an explicit instruction for this field? (The strict rule for model answers.)"""
    if field == "style":
        return bool(re.search(r"\b(style|terraria|pokemon|smaller|bigger|larger|tiny)\b", text))
    if field == "glasses":
        return _mentions(text, ("glasses", "specs", "spectacles", "frames"))
    if field == "facial_hair":
        return _mentions(text, ("beard", "mustache", "moustache", "goatee", "stubble", "scruff", "shave", "shaven", "clean shaven", "facial hair"))
    if field == "hair_style":
        return any(_hair_style_in(part) for part in _window(text, ("hair",), 30).split(" | ") if part) or \
            _mentions(text, ("bun", "ponytail", "afro", "buzz cut", "bald", "curls"))
    if field in COLOR_FIELDS:
        words = FIELD_WORDS[field]
        near = _window(text, words, 30)
        if not near:
            return False
        change, _ = _modifier_in(near)
        return bool(change) or _nearest_color(near, words, table=COLOR_FIELDS[field][3]) is not None
    return False


def _guard(form: dict[str, Any], feedback: str) -> dict[str, Any]:
    """Keep a model change only when the feedback names that field and says what to do with it."""
    text = feedback.lower()
    clean = _blank_form()
    for field in ("style", "hair_style", "glasses", "facial_hair"):
        value = form.get(field)
        if value not in (None, "keep") and _evidence(field, text):
            clean[field] = value
    for field in COLOR_FIELDS:
        spec = form.get(field)
        if isinstance(spec, dict) and spec.get("change") not in (None, "keep") and _evidence(field, text):
            if spec.get("change") == "set" and not re.search(rf"\b{re.escape(str(spec.get('color', '')).lower())}\b", text):
                continue  # the model named a color the feedback never did
            clean[field] = spec
    clean["cannot_do"] = [item for item in form.get("cannot_do") or []
                          if re.search(rf"\b{re.escape(str(item).lower().replace('_', ' ').strip())}\b", text)]
    return clean


def _actionable(form: dict[str, Any]) -> bool:
    return any(form.get(k) not in (None, "keep") for k in ("style", "hair_style", "glasses", "glasses_shape", "facial_hair", "face", "brows",
                                                           "collar", "jacket", "tie", "sleeves", "pants_type")) or \
        any((form.get(f) or {}).get("change") not in (None, "keep") for f in COLOR_FIELDS)


# ------------------------------------------------------------------------------------ entry point (called by gateway.py)
def interpret(feedback: str, current: dict[str, Any], route, log=lambda kind, data: None) -> dict[str, Any]:
    """Return {"overrides", "changes", "cannot_do", "summary", "source", "ms"} for this feedback."""
    feedback = (feedback or "").strip()[:600]
    if not feedback:
        raise ValueError("Write what you want changed first.")
    shown = {"style": current.get("style"), "hair_style": current.get("hair_style"), "glasses": "on" if current.get("glasses") else "off",
             "colors": current.get("colors")}
    body = ollama_client.chat_body([{"role": "user", "content": PROMPT.replace("{current}", json.dumps(shown)).replace("{feedback}", feedback.replace('"', "'"))}],
                                   fmt=FORM, num_ctx=4096, options={"temperature": 0, "num_predict": 260})
    started = time.perf_counter()
    form = keyword_form(feedback)
    source = "reader"
    if not _actionable(form):
        # nothing the reader recognises: ask the local model, then keep only changes the feedback explicitly asks for
        try:
            payload, host = route.chat(body, timeout=40, assist_timeout=15)
            model_form = _guard(json.loads(payload.get("message", {}).get("content", "") or "{}"), feedback)
            model_form["cannot_do"] = sorted(set(model_form.get("cannot_do") or []) | set(form["cannot_do"]))
            form, source = model_form, f"model@{host}"
        except Exception as exc:
            log("pixel_feedback_model_error", {"error": str(exc)[:200]})
    overrides, changes, skipped = _apply(form, current)
    skipped = sorted({item.replace("_", " ") for item in skipped})
    if changes:
        summary = "Changing: " + ", ".join(changes) + "."
    elif VAGUE.search(feedback.lower()):
        summary = VAGUE_REPLY
    else:
        summary = "Nothing I can change was found in that feedback."
    result = {"overrides": overrides, "changes": changes, "cannot_do": skipped, "summary": summary, "source": source,
              "ms": round((time.perf_counter() - started) * 1000)}
    log("pixel_feedback", {"source": source, "changes": changes, "cannot_do": skipped, "ms": result["ms"]})
    return result
