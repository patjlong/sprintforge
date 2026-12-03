"""Checks for the pixel feedback reader: python controller/test_pixel_feedback.py (no model needed).

A plain script, not unittest: 38 keyword cases through keyword_form() and _apply(), then 3 model
fallback cases through interpret() with fake routes (MisfiringRoute replays the model answer from
2026-09-29 14:09 that misread Pat's feedback). It prints PASS or FAIL per case and "failures: N",
and exits 1 when any case fails.
The cases run at import time and end with sys.exit(), so "python -m unittest discover" in
controller/ reports this file as a failed import and exits 1 even when every case passes. Run it
directly; test_materials_md.py is the unittest suite.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from pixel_feedback import VAGUE_REPLY, _apply, interpret, keyword_form  # noqa: E402

CURRENT = {"style": "gb", "colors": {"skin": "#c78f6d", "hair": "#4d423b", "shirt": "#87a1c2"}}
CASES = [
    ("make my skin a bit lighter", {"colors": ["skin"]}),
    ("give me glasses and a maroon shirt", {"glasses": "on", "colors": ["shirt"]}),
    ("shorter hair and make it darker", {"hair": "short", "colors": ["hair"]}),
    ("switch to the terraria style", {"style": "tiny"}),
    ("much darker skin and a gold shirt", {"colors": ["skin", "shirt"]}),
    ("my hair is dark brown and I usually wear a navy hoodie", {"colors": ["hair", "shirt"]}),
    ("remove the glasses", {"glasses": "off"}),
    ("blonde hair in a bun", {"hair": "bun", "colors": ["hair"]}),
    ("looks great", {}),
    # facial hair, eyes, glasses frames
    ("add a beard", {"facial_hair": "beard"}),
    ("no beard", {"facial_hair": "none"}),
    ("I'm clean shaven", {"facial_hair": "none"}),
    ("give me some stubble", {"facial_hair": "stubble"}),
    ("I have a mustache", {"facial_hair": "mustache"}),
    ("blue eyes", {"colors": ["eye"]}),
    ("black glasses", {"glasses": "on", "colors": ["frame"]}),
    ("round gold glasses", {"glasses": "on", "glasses_shape": "round", "colors": ["frame"]}),
    ("thicker eyebrows", {"brows": "thick"}),
    ("I have a square jaw", {"face": "square"}),
    ("my face is longer than that", {"face": "long"}),
    ("I'm bald", {"hair": "bald"}),
    # hair length plus texture
    ("curly short hair", {"hair": "short_curly"}),
    ("short curly hair please", {"hair": "short_curly"}),
    ("my hair is curly", {"hair": "curly"}),
    # shirt type, jacket, tie, sleeves
    ("I wear a blue button down", {"collar": "collar", "colors": ["shirt"]}),
    ("make it a polo", {"collar": "polo"}),
    ("a collared shirt with short sleeves", {"collar": "collar", "sleeves": "short"}),
    ("navy blazer and a red tie", {"jacket": "on", "tie": "on", "colors": ["jacket", "tie"]}),
    ("no tie", {"tie": "off"}),
    # pants
    ("jeans", {"pants_type": "jeans", "colors": ["pants"]}),
    ("khaki pants", {"pants_type": "khakis", "colors": ["pants"]}),
    ("I wear slacks", {"pants_type": "slacks"}),
    ("that is jeans not khakis", {"pants_type": "jeans", "colors": ["pants"]}),
    ("black jeans", {"pants_type": "jeans", "colors": ["pants"]}),
    # Pat's own feedback from 2026-09-29, read literally
    ("Fix the hair and the face so it is more detailed to actually look like me in the photo, I also was wearing a blue "
     "button down and khaki pants so keep that consistent too.", {"collar": "collar", "pants_type": "khakis", "colors": ["pants", "shirt"]}),
    ("Still not what my hair looks like I have curly short hair, and that is jeans not kahkis",
     {"hair": "short_curly", "pants_type": "jeans", "colors": ["pants"]}),
    # vague requests change nothing in the reader
    ("make it more detailed so it looks like me", {}),
    ("fix the hair and the face so it looks more like me", {}),
]


class MisfiringRoute:
    """Stands in for the local model and returns the answer it gave Pat on 2026-09-29 at 14:09."""

    def chat(self, body, timeout=40, assist_timeout=15):
        form = {"style": "keep", "hair_style": "long", "glasses": "keep", "facial_hair": "keep",
                "skin": {"change": "lighter", "strength": "some", "color": ""},
                "hair_color": {"change": "darker", "strength": "strong", "color": ""},
                "shirt": {"change": "keep", "strength": "some", "color": ""},
                "eye": {"change": "keep", "strength": "some", "color": ""},
                "pants": {"change": "keep", "strength": "some", "color": ""},
                "cannot_do": ["hat"], "summary": "Changing hair and skin."}
        return {"message": {"content": json.dumps(form)}}, "fake"


class SkinRoute(MisfiringRoute):
    """A model answer the strict rule must keep: the feedback really asks for lighter skin."""

    def chat(self, body, timeout=40, assist_timeout=15):
        payload, host = super().chat(body)
        form = json.loads(payload["message"]["content"])
        form.update(hair_style="keep", hair_color={"change": "keep", "strength": "some", "color": ""}, cannot_do=[])
        return {"message": {"content": json.dumps(form)}}, host


failures = 0
for text, expect in CASES:
    overrides, changes, skipped = _apply(keyword_form(text), CURRENT)
    got = {k: v for k, v in overrides.items() if k != "colors"}
    if "colors" in overrides:
        got["colors"] = sorted(overrides["colors"])
    ok = got == {k: (sorted(v) if k == "colors" else v) for k, v in expect.items()}
    failures += not ok
    print(("PASS" if ok else "FAIL"), repr(text[:70]), "->", changes, overrides.get("colors", ""), "" if ok else f"(got {got})")

# the model fallback: a vague request with the misfiring model answer must change nothing and say why
MODEL_CASES = [
    ("Fix the hair and the face so it is more detailed to actually look like me in the photo", MisfiringRoute(), {}, True),
    ("can you make it look more like me", MisfiringRoute(), {}, True),
    ("the skin should be a shade paler please", SkinRoute(), {"colors": ["skin"]}, False),
]
for text, route, expect, vague in MODEL_CASES:
    result = interpret(text, CURRENT, route)
    overrides = result["overrides"]
    got = {k: v for k, v in overrides.items() if k != "colors"}
    if "colors" in overrides:
        got["colors"] = sorted(overrides["colors"])
    ok = got == expect and ("hat" not in result["cannot_do"]) and ((result["summary"] == VAGUE_REPLY) == vague)
    failures += not ok
    print(("PASS" if ok else "FAIL"), "model:", repr(text[:60]), "->", result["changes"], result["cannot_do"], result["summary"][:60])

print("failures:", failures)
if __name__ == "__main__":  # a script, not a unittest module: exit only when run directly
    sys.exit(1 if failures else 0)
