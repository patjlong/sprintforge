"""Draft oral-exam questions from an exam's Markdown materials, for the professor to review.

Two stages, on purpose:

1. Deterministic. The chosen Markdown files (see materials_md.py) are split into sections at their
   headings; a slide, a PDF page and a spreadsheet sheet are sections too. Each section is scored by
   the professor's drafting settings (headings, bold or key terms, lines that read like learning
   objectives, slide titles, tables, focus keywords, keywords to avoid, questions already in the
   bank) and the best sections become candidates. Every candidate cites its file and its heading,
   slide or page. The same materials and settings always pick the same candidates.
2. Model. Candidates go to the local model through the gateway's ChatRoute (the assist host first,
   this laptop's Ollama last). The assist host caps every reply at 256 tokens, so only one to three
   questions are asked for per call. The reply must be strict JSON; malformed items are dropped and
   never repaired by guessing. When the model cannot be reached, the candidates come back as
   "topics found, no questions written" instead of an error.

Drafts never enter the bank on their own. The professor accepts, edits then accepts, or rejects each
one; accepted questions are marked as drafted from materials, with their source. The system never
grades: "points a strong answer covers" are notes for the professor, never shown to the student and
never used to score anything.
"""

from __future__ import annotations

import json
import math
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import ollama_client
from materials_md import count_words, md_path, strip_front_matter

DEFAULT_MODEL = None                # None: the registry's live model (config/models.json, the tag the assist host allow-lists)
ASSIST_CAP = 256                    # tokens per reply the assist host allows
SETTINGS_FILE = "draft-settings.json"
DRAFTS_FILE = "drafts.json"
TIME_BUDGET = 180.0                 # seconds of model calls per draft run; unfinished topics are listed instead
MAX_COUNT = 20
BANK_LIMIT = 60                     # interview.save_bank keeps at most 60 questions
PLACEHOLDER = "Replace this with your first question."
EM_DASH, EN_DASH = chr(0x2014), chr(0x2013)  # removed from everything the model writes (house rule: no em or en dashes)

IDENTIFY = {
    "headings": "Headings",
    "bold_terms": "Bold or key terms",
    "objectives": "Lines that read like learning objectives",
    "slide_titles": "Slide titles",
    "tables": "Tables",
}
TYPES = {
    "define": "Define a term",
    "explain": "Explain a concept",
    "compare": "Compare two ideas",
    "apply": "Apply it to a scenario",
    "process": "Walk through a process",
}
LEVELS = {"intro": "Foundational", "core": "Core", "stretch": "Stretch"}
MIXES = {
    "easier": {"label": "Mostly foundational", "split": {"intro": 0.6, "core": 0.3, "stretch": 0.1}},
    "balanced": {"label": "Balanced", "split": {"intro": 0.3, "core": 0.5, "stretch": 0.2}},
    "harder": {"label": "Mostly stretch", "split": {"intro": 0.1, "core": 0.4, "stretch": 0.5}},
}
DEFAULTS: dict[str, Any] = {
    "skip_materials": [],          # file names NOT to draw from; new uploads are included by default
    "identify": ["headings", "bold_terms", "objectives", "slide_titles"],
    "focus": [],
    "avoid": [],
    "count": 5,
    "types": list(TYPES),
    "difficulty": "balanced",
    "follow_up": True,
    "strong_points": True,
    "skip_duplicates": True,
}
TYPE_GUIDE = {
    "define": "ask the student to define a term from the section in their own words",
    "explain": "ask the student to explain why or how something in the section works",
    "compare": "ask the student to compare two ideas from the section and say how they differ",
    "apply": "describe a short realistic scenario and ask the student to apply an idea from the section to it",
    "process": "ask the student to walk through the steps of a process from the section, in order",
}
LEVEL_GUIDE = {"intro": "recall and basic understanding", "core": "explain and connect ideas",
               "stretch": "apply, analyze or justify"}
SYSTEM = ("You write oral exam questions for a college professor from the professor's own course material. The professor "
          "reviews every question before a student hears it. You never grade and you never answer the questions. "
          "Reply with JSON only.")
SCHEMA = {
    "type": "object",
    "properties": {"questions": {"type": "array", "items": {
        "type": "object",
        "properties": {"section": {"type": "string"}, "type": {"type": "string", "enum": list(TYPES)},
                       "difficulty": {"type": "string", "enum": list(LEVELS)}, "question": {"type": "string"},
                       "follow_up": {"type": "string"}, "strong_answer": {"type": "array", "items": {"type": "string"}}},
        "required": ["section", "question"]}}},
    "required": ["questions"],
}

_lock = threading.Lock()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def options() -> dict[str, Any]:
    """Everything the settings panel needs to draw itself."""
    return {"identify": IDENTIFY, "types": TYPES, "levels": LEVELS,
            "mixes": {key: {"label": mix["label"], "split": mix["split"]} for key, mix in MIXES.items()},
            "max_count": MAX_COUNT, "defaults": DEFAULTS}


# ---------------------------------------------------------------------------------------------- settings
def _terms(value: Any) -> list[str]:
    parts = re.split(r"[,;\n]", value) if isinstance(value, str) else [str(v) for v in value] if isinstance(value, list) else []
    out: list[str] = []
    for part in parts:
        term = re.sub(r"\s+", " ", part).strip()[:60]
        if term and term.lower() not in {t.lower() for t in out}:
            out.append(term)
    return out[:20]


def normalize_settings(data: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validated settings: `data` over `base` (the saved settings, else the defaults). Unknown keys are dropped."""
    settings = json.loads(json.dumps(base if base is not None else DEFAULTS))
    for key, value in DEFAULTS.items():
        settings.setdefault(key, json.loads(json.dumps(value)))
    data = data if isinstance(data, dict) else {}
    if "skip_materials" in data:
        names = data["skip_materials"] if isinstance(data["skip_materials"], list) else []
        settings["skip_materials"] = [str(name)[:120] for name in names if isinstance(name, str)][:200]
    if "identify" in data:
        chosen = data["identify"] if isinstance(data["identify"], list) else []
        settings["identify"] = [key for key in IDENTIFY if key in chosen]
    for key in ("focus", "avoid"):
        if key in data:
            settings[key] = _terms(data[key])
    if "count" in data:
        try:
            settings["count"] = max(1, min(MAX_COUNT, int(data["count"])))
        except (TypeError, ValueError):
            pass
    if "types" in data:
        chosen = data["types"] if isinstance(data["types"], list) else []
        settings["types"] = [key for key in TYPES if key in chosen]
    if data.get("difficulty") in MIXES:
        settings["difficulty"] = data["difficulty"]
    for flag in ("follow_up", "strong_points", "skip_duplicates"):
        if flag in data:
            settings[flag] = bool(data[flag])
    return {key: settings[key] for key in DEFAULTS}


def load_settings(folder: Path) -> dict[str, Any]:
    try:
        stored = json.loads((folder / SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        stored = {}
    return normalize_settings(stored if isinstance(stored, dict) else {}, DEFAULTS)


def save_settings(folder: Path, data: dict[str, Any]) -> dict[str, Any]:
    settings = normalize_settings(data, load_settings(folder))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / SETTINGS_FILE).write_text(json.dumps({**settings, "updated": now()}, indent=2, ensure_ascii=False), encoding="utf-8")
    return settings


# ---------------------------------------------------------------------------------------------- sections
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
SLIDE = re.compile(r"^Slide (\d+)(?::\s*(.*?))?(?: \(hidden slide\))?$")
PAGE = re.compile(r"^Page (\d+)$")
SHEET = re.compile(r"^(Sheet|Table): (.+?)(?: \(hidden sheet\))?$")
CHUNK_WORDS = 300
LONG_SECTION = 450


def _heading_kind(heading: str | None) -> str | None:
    if heading is None:
        return None
    if SLIDE.match(heading):
        return "slide"
    if PAGE.match(heading):
        return "page"
    if SHEET.match(heading):
        return "sheet"
    return "heading"


def _topic(heading: str | None, file: str) -> str:
    """A short topic for the bank's Topic field."""
    if heading is None:
        return Path(file).stem[:80]
    slide = SLIDE.match(heading)
    if slide:
        return (slide.group(2) or f"Slide {slide.group(1)}")[:80]
    sheet = SHEET.match(heading)
    if sheet:
        return sheet.group(2)[:80]
    return heading[:80]


def split_sections(markdown: str, file: str, kind: str) -> list[dict[str, Any]]:
    """Sections of one Markdown file, split at its headings. Long sections are cut into parts of about
    300 words at paragraph breaks, so one candidate is never a whole chapter."""
    text = strip_front_matter(markdown)
    sections: list[dict[str, Any]] = []
    stack: list[tuple[int, str]] = []
    current: dict[str, Any] = {"heading": None, "level": 0, "path": [], "lines": []}
    fence = False

    def flush() -> None:
        body = "\n".join(current["lines"]).strip()
        words = count_words(body)
        if words == 0:
            return
        heading = current["heading"]
        where = heading if _heading_kind(heading) in ("slide", "page", "sheet") else \
            " > ".join(current["path"][-3:]) if current["path"] else "Start of the file"
        base = {"file": file, "kind": kind, "heading": heading, "heading_kind": _heading_kind(heading), "level": current["level"],
                "path": list(current["path"]), "where": where, "topic": _topic(heading, file)}
        if words <= LONG_SECTION:
            sections.append({**base, "text": body, "words": words})
            return
        part, parts, size = [], [], 0
        for paragraph in re.split(r"\n\s*\n", body):
            count = count_words(paragraph)
            if part and size + count > CHUNK_WORDS:
                parts.append("\n\n".join(part))
                part, size = [], 0
            part.append(paragraph)
            size += count
        if part:
            parts.append("\n\n".join(part))
        for number, chunk in enumerate(parts, 1):
            sections.append({**base, "where": f"{where} (part {number})", "text": chunk, "words": count_words(chunk)})

    for line in text.split("\n"):
        if line.strip().startswith("```"):
            fence = not fence
            current["lines"].append(line)
            continue
        match = None if fence else HEADING.match(line)
        if match:
            flush()
            level, title = len(match.group(1)), re.sub(r"\*\*|__", "", match.group(2)).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            current = {"heading": title, "level": level, "path": [t for _, t in stack], "lines": []}
        else:
            current["lines"].append(line)
    flush()
    return sections


# ---------------------------------------------------------------------------------------------- scoring
BOLD = re.compile(r"\*\*([^*\n]{2,80}?)\*\*")
OBJECTIVE = re.compile(r"(?i)\b(learning (objective|outcome|goal)s?|objectives?\s*:|outcomes?\s*:|"
                       r"(students?|you|learners?) (will|should) be able to|by the end of (this|the)\b|"
                       r"after (this|completing) (lesson|chapter|module|unit|week|section))")
BLOOM = re.compile(r"(?im)^\s*(?:[-*+]|\d+[.)])\s+(?:\*\*)?(define|describe|explain|compare|contrast|identify|list|name|"
                   r"analy[sz]e|apply|evaluate|summari[sz]e|distinguish|discuss|demonstrate|calculate|compute|illustrate|"
                   r"classify|interpret|justify|outline|differentiate|predict|recogni[sz]e|recall|state|design|construct|"
                   r"assess|critique)\b")
TABLE_ROW = re.compile(r"(?m)^\|.*\|\s*$")
NUMBERED = re.compile(r"(?m)^\s*\d+[.)]\s+\S")
CUES = {
    "define": re.compile(r"(?i)\b(is defined as|refers to|is called|means|definition|term)\b"),
    "compare": re.compile(r"(?i)\b(versus|vs\.?|compared (to|with)|difference|differs?|unlike|whereas|in contrast|"
                          r"advantages?|disadvantages?|trade-?offs?|pros and cons)\b"),
    "apply": re.compile(r"(?i)\b(for example|for instance|example|scenario|case study|suppose|imagine|in practice|real[- ]world)\b"),
    "process": re.compile(r"(?i)\b(steps?|first|then|next|finally|procedure|process|stages?|phases?|workflow|sequence|cycle)\b"),
}
STOP = set("""a an and are as at be been by can could do does for from had has have how in into is it its of on or should
that the their them then there these this those to was were what when where which while who why will with would you your
about explain describe give example examples question student students answer
own word define compare contrast walk through discuss tell name list identify mean meaning happen importance important
role purpose significance impact affect way kind""".split())  # the last two lines are question scaffolding, not topic


def _mentions(text: str, term: str) -> bool:
    return bool(re.search(r"(?<!\w)" + re.escape(term.lower()) + r"(?:s|es)?(?!\w)", text))


def tokens(text: str) -> set[str]:
    """Content words, lightly stemmed (plural s, ies), without stop words or question scaffolding."""
    out = set()
    for word in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(word) < 3 or word in STOP:
            continue
        if word.endswith("ies") and len(word) > 4:
            word = word[:-3] + "y"
        elif word.endswith("s") and not word.endswith("ss") and len(word) > 3:
            word = word[:-1]
        if word not in STOP:
            out.add(word)
    return out


def grounded(text: str, source: str, share: float = 0.5) -> bool:
    """At least `share` of the text's content words appear in the source material."""
    words = tokens(text)
    return bool(words) and len(words & tokens(source)) / len(words) >= share


def similarity(a: str, b: str) -> float:
    """How alike two questions are: word overlap, or near containment when four or more words are shared."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    shared = len(ta & tb)
    containment = shared / min(len(ta), len(tb)) if shared >= 4 else 0.0
    return max(shared / len(ta | tb), containment)


DUPLICATE_AT = 0.6


def find_duplicate(text: str, others: list[tuple[str, str]]) -> str | None:
    """The label of the first (label, text) pair that `text` duplicates, or None."""
    for label, other in others:
        if other and similarity(text, other) >= DUPLICATE_AT:
            return label
    return None


def _covered(section: dict[str, Any], bold: list[str], existing: list[str]) -> bool:
    """A bank question already asks about this section's heading (two or more of its words) or its key terms."""
    head = tokens(section.get("topic") or "")
    keys = tokens(" ".join(bold))
    for text in existing:
        words = tokens(text)
        if len(head) >= 2 and head <= words:
            return True
        if len(keys) >= 2 and len(keys & words) >= 2:
            return True
    return False


def score_section(section: dict[str, Any], settings: dict[str, Any], existing: list[str]) -> dict[str, Any]:
    identify = set(settings["identify"])
    text, heading = section["text"], section.get("heading") or ""
    low_text, low_head = text.lower(), heading.lower()
    bold = []
    for term in BOLD.findall(text):
        term = term.strip()
        if 1 <= len(term.split()) <= 8 and term.lower() not in {b.lower() for b in bold}:
            bold.append(term)
    objectives = len(OBJECTIVE.findall(text)) + len(BLOOM.findall(text))
    tables = len(TABLE_ROW.findall(text))
    score, why, matched = 0.0, [], False
    if "headings" in identify and section["heading_kind"] == "heading":
        score += 2
        why.append("sits under a heading")
        matched = True
    slide = SLIDE.match(heading) if section["heading_kind"] == "slide" else None
    if "slide_titles" in identify and slide and slide.group(2):
        score += 2
        why.append("has a slide title")
        matched = True
    if "bold_terms" in identify and bold:
        score += min(len(bold), 4)
        why.append(f"{len(bold)} bold term{'s' if len(bold) != 1 else ''}: " + ", ".join(bold[:3]))
        matched = True
    if "objectives" in identify and objectives:
        score += 2.5 * min(objectives, 3)
        why.append("reads like a learning objective")
        matched = True
    if "tables" in identify and tables:
        score += 2
        why.append("has a table")
        matched = True
    words = section["words"]
    if words < 15:
        score -= 2
        why.append("very little text")
    else:
        score += min(words / 80, 2)
    focus = [term for term in settings["focus"] if _mentions(low_head, term) or _mentions(low_text, term)]
    score += 3 * len(focus) + 2 * sum(1 for term in focus if _mentions(low_head, term))
    if focus:
        why.append("matches your focus: " + ", ".join(focus))
    excluded = any(_mentions(low_head, term) for term in settings["avoid"])
    avoided = [term for term in settings["avoid"] if _mentions(low_text, term)]
    if avoided:
        score -= 4 * len(avoided)
        why.append("mentions a topic to avoid: " + ", ".join(avoided))
    covered = bool(settings["skip_duplicates"]) and _covered(section, bold, existing)
    if covered:
        score -= 3
        why.append("a bank question already covers this")
    if identify and not matched:
        score *= 0.6
    cues = {kind: len(pattern.findall(text)) for kind, pattern in CUES.items()}
    return {**section, "score": round(score, 2), "why": why, "focus_hits": focus, "excluded": excluded, "covered": covered,
            "bold": bold, "objectives": objectives, "tables": tables, "numbered": len(NUMBERED.findall(text)), "cues": cues}


def pick_candidates(scored: list[dict[str, Any]], settings: dict[str, Any]) -> list[dict[str, Any]]:
    """The best sections, spread across files and headings. Sections matching a focus keyword come first."""
    remaining = [s for s in scored if not s["excluded"] and s["words"] >= 8]
    files = {s["file"] for s in remaining}
    chosen: list[dict[str, Any]] = []

    def value(section: dict[str, Any]) -> float:
        same_file = sum(1 for c in chosen if c["file"] == section["file"]) if len(files) > 1 else 0
        same_branch = sum(1 for c in chosen if c["file"] == section["file"] and c["path"][:1] == section["path"][:1] and section["path"])
        boost = 100 if settings["focus"] and section["focus_hits"] else 0
        return section["score"] + boost - 0.75 * same_file - 1.5 * same_branch

    while remaining and len(chosen) < settings["count"]:
        best = max(remaining, key=value)
        chosen.append(best)
        remaining.remove(best)
    return chosen


def _split_levels(n: int, split: dict[str, float]) -> list[str]:
    raw = {key: n * split[key] for key in LEVELS}
    counts = {key: int(math.floor(value)) for key, value in raw.items()}
    for key in sorted(raw, key=lambda k: raw[k] - counts[k], reverse=True)[: n - sum(counts.values())]:
        counts[key] += 1
    return [key for key in LEVELS for _ in range(counts[key])]


def plan(candidates: list[dict[str, Any]], settings: dict[str, Any]) -> list[dict[str, Any]]:
    """Give each candidate a target difficulty (by the mix) and a question type (by what the section is like,
    spread across the chosen types)."""
    levels = _split_levels(len(candidates), MIXES[settings["difficulty"]]["split"])
    order = sorted(range(len(candidates)), key=lambda i: candidates[i]["words"] / 100 + sum(
        candidates[i]["cues"][k] for k in ("compare", "apply", "process")) * 0.3)
    for rank, index in enumerate(order):
        candidates[index]["difficulty"] = levels[rank]
    types = settings["types"] or ["explain"]
    usage = {kind: 0 for kind in types}
    for candidate in candidates:
        def fit(kind: str) -> float:
            cue = min(candidate["cues"].get(kind, 0), 3)
            if kind == "explain":
                cue += 0.5
            if kind == "define" and candidate["bold"]:
                cue += 2
            if kind == "process" and candidate["numbered"] >= 3:
                cue += 2
            if kind == "apply" and candidate["difficulty"] == "stretch":
                cue += 1
            if kind == "define" and candidate["difficulty"] == "stretch":
                cue -= 1
            return cue - 1.5 * usage[kind]
        kind = max(types, key=fit)
        usage[kind] += 1
        candidate["type"] = kind
    return candidates


# ---------------------------------------------------------------------------------------------- the model stage
def per_call(settings: dict[str, Any]) -> int:
    """Questions to ask for per model call so the reply fits the assist host's 256-token cap.
    A question with a follow-up and three points is about 130 tokens of JSON."""
    extras = int(bool(settings["follow_up"])) + int(bool(settings["strong_points"]))
    return {2: 1, 1: 2, 0: 3}[extras]


def _excerpt(text: str, limit: int) -> str:
    text = re.sub(r"\n{2,}", "\n", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    stop = max(cut.rfind(". "), cut.rfind("\n"))
    return (cut[: stop + 1] if stop > limit * 0.6 else cut).rstrip() + " ..."


# ---------------------------------------------------------------------------------------------- the professor's style
STYLE_EXAMPLES = 6


def style_profile(questions: list[dict[str, Any]]) -> dict[str, Any] | None:
    """How the professor writes questions, measured from their own (not drafted) questions, so drafted questions can
    match them: a few examples spread across topics, their usual length, whether they end in a question mark or give
    an instruction, the words they usually start with, and examples of their written follow-ups. None without any."""
    own = [q for q in questions if q.get("origin") != "materials" and not q.get("hidden")
           and len(str(q.get("text", "")).split()) >= 3 and str(q.get("text", "")).strip() != PLACEHOLDER]
    if not own:
        return None
    by_topic: dict[str, list[dict[str, Any]]] = {}
    for question in own:
        by_topic.setdefault(str(question.get("topic", "")).strip().lower(), []).append(question)
    picked: list[str] = []
    while len(picked) < STYLE_EXAMPLES and any(by_topic.values()):  # one per topic in turn, so the examples are varied
        for topic in list(by_topic):
            if by_topic[topic] and len(picked) < STYLE_EXAMPLES:
                picked.append(clean_text(by_topic[topic].pop(0)["text"], 300))
    texts = [str(q["text"]).strip() for q in own]
    counts = sorted(len(t.split()) for t in texts)
    openers: dict[str, int] = {}
    for text in texts:
        first = re.sub(r"[^a-z']", "", text.split()[0].lower())
        if first:
            openers[first] = openers.get(first, 0) + 1
    follow_ups = [clean_text(q["follow_up"], 200) for q in own if str(q.get("follow_up", "")).strip()][:3]
    return {"examples": picked, "words_median": counts[len(counts) // 2], "words_max": counts[-1],
            "question_mark": sum(t.endswith("?") for t in texts) / len(texts),
            "openers": [word for word, _ in sorted(openers.items(), key=lambda item: -item[1])[:4]],
            "follow_ups": follow_ups}


def style_lines(style: dict[str, Any] | None) -> list[str]:
    """Prompt lines that ask the model to write like the professor."""
    if not style:
        return []
    form = ("They are phrased as questions ending in a question mark." if style["question_mark"] >= 0.8
            else "They are phrased as instructions, not questions." if style["question_mark"] <= 0.2
            else "Some end in a question mark and some are instructions.")
    lines = ["", "Write every question in the same style as these questions the professor wrote for this exam:"]
    lines += [f"- {example}" for example in style["examples"]]
    openers = f" They usually begin with: {', '.join(style['openers'])}." if style["openers"] else ""
    lines += [f"Match their length (about {style['words_median']} words, never more than {style_limit(style)}), their wording "
              f"and their level of formality. {form}{openers} Do not copy or reword these examples; ask about the section instead."]
    if style["follow_ups"]:
        lines.append("Write follow_up in the same style as the professor's own follow-ups: " + " | ".join(style["follow_ups"]))
    return lines


def style_limit(style: dict[str, Any]) -> int:
    """The longest a drafted question may be: a little over the professor's own longest, never under 12 words."""
    return max(12, round(style["words_max"] * 1.3))


def style_problem(question: str, style: dict[str, Any] | None) -> str | None:
    """Why a drafted question does not fit the professor's style, or None when it fits."""
    if not style:
        return None
    if len(question.split()) > style_limit(style):
        return "a question was much longer than the professor's own questions"
    if style["question_mark"] >= 0.8 and not question.endswith("?"):
        return "a question was not phrased as a question, unlike the professor's"
    return None


def build_prompt(batch: list[tuple[str, dict[str, Any]]], settings: dict[str, Any], style: dict[str, Any] | None = None) -> str:
    lines = ["Write exactly one oral exam question for each section below.", "", "Rules:",
             "- Use only what the section says. Do not invent facts, names or numbers.",
             "- An avatar reads the question aloud: one or two sentences, under 40 words, no lists, no numbering.",
             "- Match the type and difficulty given for the section.",
             "- Do not use dashes as punctuation."]
    if settings["avoid"]:
        lines.append("- Never ask about: " + ", ".join(settings["avoid"]) + ".")
    lines.append("- follow_up: one short follow-up question that goes one step deeper." if settings["follow_up"]
                 else '- follow_up: always "".')
    if settings["strong_points"]:
        lines.append("- strong_answer: 2 or 3 short points a strong answer covers, for the professor only. Take them from the "
                     "section or its related text, in the material's own words. Never make up steps, names or facts.")
    lines += style_lines(style)
    lines += ["", "Sections:"]
    limit = 1100 if len(batch) == 1 else 800
    for local, candidate in batch:
        kind, level = candidate["type"], candidate["difficulty"]
        lines += ["", f"[{local}] type: {kind} ({TYPE_GUIDE[kind]}). difficulty: {level} ({LEVEL_GUIDE[level]}). "
                      f"from: {candidate['file']}, {candidate['where']}", _excerpt(candidate["text"], limit)]
        if candidate.get("next_text") and settings["strong_points"]:
            lines.append("Related text that follows it in the same file: " + _excerpt(candidate["next_text"], 450 if len(batch) == 1 else 300))
    lines += ["", 'Reply as {"questions": [{"section": "S1", "type": "...", "difficulty": "...", "question": "...", '
                  '"follow_up": "...", "strong_answer": ["..."]}]}']
    return "\n".join(lines)


IMPERATIVE = re.compile(r"(?i)^(explain|describe|walk|compare|contrast|define|tell|give|imagine|suppose|talk|discuss|name|list|"
                        r"identify|outline|summari[sz]e|how|why|what|which|when|where|who|in your own words|using|consider|say|"
                        r"picture|a |an |your |you )")


def clean_text(value: Any, limit: int = 400) -> str:
    """One line of model or professor text: no Markdown bold, no em or en dashes, no leading labels or numbers."""
    if isinstance(value, (dict, list)) or value is None:
        return ""
    text = str(value).replace("**", "").replace(EM_DASH, ", ").replace(EN_DASH, "-")
    text = re.sub(r"\s+", " ", text).strip().strip('"').strip()
    text = re.sub(r"^(question|follow[- ]?up|q\d*)\s*[:.)]\s*", "", text, flags=re.I)
    text = re.sub(r"^\d+[.)]\s+", "", text)
    text = re.sub(r"\s+([,.?!;:])", r"\1", text).replace(",,", ",")
    return clip(text, limit)


def clip(text: str, limit: int) -> str:
    """Shorten to `limit` characters without cutting a word in half: end at the last full sentence when
    that keeps most of the text, else at the last space. A hard slice left points like "In contrast, S"
    in the drafts review (2026-09-29, live run on the CIS 454 study guide)."""
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    if end >= limit * 0.6:
        return cut[:end + 1].strip()
    space = cut.rfind(" ")
    return (cut[:space] if space > 0 else cut).rstrip(",;: ").strip()


def _complete_objects(text: str) -> list[Any]:
    """Whole {...} items from a reply that the token cap cut off mid-array. Nothing partial is kept."""
    start = text.find("[")
    if start < 0:
        return []
    out, depth, begin, in_string, escape = [], 0, None, False, False
    for index in range(start + 1, len(text)):
        ch = text[index]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            if depth == 0:
                begin = index
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and begin is not None:
                try:
                    out.append(json.loads(text[begin:index + 1]))
                except json.JSONDecodeError:
                    pass
                begin = None
            elif depth < 0:
                break
        elif ch == "]" and depth == 0:
            break
    return out


def parse_reply(raw: str) -> Any:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return {"questions": _complete_objects(text), "salvaged": True}


def _points(value: Any) -> list[str]:
    items = re.split(r"[;\n]", value) if isinstance(value, str) else value if isinstance(value, list) else []
    points: list[str] = []
    for item in items[:8]:
        text = clean_text(item, 300).lstrip("-* ").rstrip(".").strip()  # points are capped at 35 words later
        if text and text.lower() not in {p.lower() for p in points}:
            points.append(text)
    return points


def validate_drafts(raw: str, batch: dict[str, dict[str, Any]], settings: dict[str, Any],
                    style: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """Keep only well-formed drafts from one model reply. Returns (drafts, problems); a problem drops that item."""
    data = parse_reply(raw)
    items = data.get("questions") if isinstance(data, dict) else data if isinstance(data, list) else None
    if not isinstance(items, list):
        return [], ["the reply was not the JSON that was asked for"]
    drafts: list[dict[str, Any]] = []
    problems: list[str] = []
    used: set[str] = set()
    for item in items[:10]:
        if not isinstance(item, dict):
            problems.append("an item was not an object")
            continue
        sid = re.sub(r"[^A-Za-z0-9]", "", str(item.get("section", ""))).upper()
        if sid.isdigit():
            sid = "S" + sid
        if sid not in batch:
            if len(batch) == 1:
                sid = next(iter(batch))
            else:
                problems.append("an item named a section that was not sent")
                continue
        if sid in used:
            problems.append("two questions came back for one section")
            continue
        question = clean_text(item.get("question"))
        words = len(question.split())
        if words < 5 or words > 60:
            problems.append("a question was too short or too long")
            continue
        if not (question.endswith("?") or IMPERATIVE.match(question)):
            problems.append("an item did not read as a question")
            continue
        mismatch = style_problem(question, style)
        if mismatch:  # dropped, so the retry below asks for that section again
            problems.append(mismatch)
            continue
        candidate = batch[sid]
        source = " ".join([candidate.get("text", ""), candidate.get("next_text", ""), candidate.get("where", "")]).strip()
        if source and not tokens(question) & tokens(source):
            problems.append("a question shared no words with its section")
            continue
        kind = str(item.get("type", "")).strip().lower()
        kind = kind if kind in settings["types"] else candidate["type"]
        level = str(item.get("difficulty", "")).strip().lower()
        level = level if level in LEVELS else candidate["difficulty"]
        follow = ""
        if settings["follow_up"]:
            follow = clean_text(item.get("follow_up"), 300)
            if len(follow.split()) < 4 or follow.lower() == question.lower():
                follow = ""
        points: list[str] = []
        if settings["strong_points"]:
            offered = [p for p in _points(item.get("strong_answer")) if 2 <= len(p.split()) <= 35][:5]
            points = [p for p in offered if not source or grounded(p, source)]  # a point the material does not support is dropped
            if len(points) < len(offered):
                problems.append("a strong-answer point was not in the material")
        used.add(sid)
        drafts.append({"section": sid, "question": question, "type": kind, "difficulty": level, "follow_up": follow,
                       "strong_points": points})
    return drafts, problems


def schema_for(batch_ids: list[str], settings: dict[str, Any]) -> dict[str, Any]:
    """SCHEMA narrowed to one call: exactly one item per section sent, section ids limited to those sent, and the
    follow-up and strong-answer fields required when the settings ask for them (llama3.2 skips optional fields)."""
    schema = json.loads(json.dumps(SCHEMA))
    array = schema["properties"]["questions"]
    array["minItems"] = array["maxItems"] = len(batch_ids)
    item = array["items"]
    item["properties"]["section"]["enum"] = list(batch_ids)
    item["properties"]["type"]["enum"] = list(settings["types"]) or list(TYPES)
    item["required"] = ["section", "type", "difficulty", "question"]
    if settings["follow_up"]:
        item["required"].append("follow_up")
    else:
        item["properties"].pop("follow_up")
    if settings["strong_points"]:
        item["properties"]["strong_answer"].update({"minItems": 2, "maxItems": 3})
        item["required"].append("strong_answer")
    else:
        item["properties"].pop("strong_answer")
    return schema


def _ask(route: Any, model: str | None, batch: list[tuple[str, dict[str, Any]]], settings: dict[str, Any],
         style: dict[str, Any] | None = None) -> tuple[str, str]:
    body = ollama_client.chat_body([{"role": "system", "content": SYSTEM}, {"role": "user", "content": build_prompt(batch, settings, style)}],
                                   model=model, fmt=schema_for([local for local, _ in batch], settings), num_ctx=4096,
                                   options={"temperature": 0.3, "num_predict": ASSIST_CAP})
    payload, host = route.chat(body, timeout=90, assist_timeout=30)
    return str((payload.get("message") or {}).get("content", "")), host


# ---------------------------------------------------------------------------------------------- drafts on disk
def load_drafts(folder: Path) -> dict[str, Any]:
    try:
        store = json.loads((folder / DRAFTS_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        store = {}
    if not isinstance(store, dict) or not isinstance(store.get("drafts"), list):
        store = {"drafts": [], "last_run": None}
    return store


def save_drafts(folder: Path, store: dict[str, Any]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    temp = folder / (DRAFTS_FILE + ".tmp")
    temp.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(folder / DRAFTS_FILE)


def pending(folder: Path) -> dict[str, Any]:
    store = load_drafts(folder)
    return {"drafts": [d for d in store["drafts"] if d.get("status") == "pending"], "last_run": store.get("last_run")}


def _plain_excerpt(text: str, limit: int = 320) -> str:
    """The section as one readable line for the review list: no Markdown marks, table rows as 'cell, cell;'."""
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if re.fullmatch(r"\|?(\s*:?-{3,}:?\s*\|)+\s*:?-*:?\s*\|?", stripped):
            continue  # a table's separator row
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", stripped.strip("|"))]
            stripped = ", ".join(cell.replace("\\|", "|") for cell in cells if cell) + ";"
        lines.append(stripped)
    text = re.sub(r"\*\*|__|^#+\s*|^>\s*", "", "\n".join(lines), flags=re.M)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


def _topic_row(candidate: dict[str, Any]) -> dict[str, Any]:
    return {"topic": candidate["topic"], "source": {"file": candidate["file"], "where": candidate["where"], "kind": candidate["kind"]},
            "why": candidate["why"], "excerpt": _plain_excerpt(candidate["text"]), "type": candidate.get("type"),
            "difficulty": candidate.get("difficulty"), "key_terms": candidate["bold"][:6]}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


# ---------------------------------------------------------------------------------------------- one draft run
def run_draft(folder: Path, rows: list[dict[str, Any]], settings: dict[str, Any], bank_questions: list[dict[str, Any]], route: Any,
              log: Callable[[str, dict], None] = lambda kind, data: None, model: str | None = DEFAULT_MODEL,
              budget: float = TIME_BUDGET, clock: Callable[[], float] = time.perf_counter,
              style: dict[str, Any] | None = None) -> dict[str, Any]:
    """Draft questions from this exam's converted materials. Nothing is added to the bank here. With `style`
    (style_profile of the professor's own questions), drafts are written, and checked, to read like theirs."""
    started = clock()
    settings = normalize_settings(settings, DEFAULTS)
    if not settings["types"]:
        raise ValueError("Choose at least one question type.")
    chosen = [row for row in rows if (row.get("markdown") or {}).get("status") == "converted"
              and row["name"] not in settings["skip_materials"]]
    base = {"drafts": [], "topics": [], "requested": settings["count"], "written": 0, "duplicates": 0, "dropped": 0,
            "sections_scanned": 0, "files": [row["name"] for row in chosen], "settings": settings,
            "model": {"ok": None, "host": None, "calls": 0, "error": ""}}
    if not chosen:
        return {**base, "ok": False, "message": "No converted materials are selected. Upload a file that converts to Markdown, "
                                                "or tick one under Materials to draw from."}
    sections: list[dict[str, Any]] = []
    for row in chosen:
        try:
            markdown = md_path(folder, row["name"]).read_text(encoding="utf-8")
        except OSError:
            continue
        sections += split_sections(markdown, row["name"], row.get("kind", "File"))
    for number, section in enumerate(sections, 1):
        section["id"] = f"S{number}"
        following = sections[number] if number < len(sections) else None
        # answers often sit just after the question's section (an objectives list, then the lesson; a slide, then the next)
        section["next_text"] = following["text"] if following and following["file"] == section["file"] else ""
    store = load_drafts(folder)
    existing = [str(q.get("text", "")) for q in bank_questions if str(q.get("text", "")).strip() and str(q.get("text")) != PLACEHOLDER]
    scored = [score_section(section, settings, existing) for section in sections]
    candidates = plan(pick_candidates(scored, settings), settings)
    base["sections_scanned"] = len(sections)
    if not candidates:
        return {**base, "ok": False, "message": "Nothing in the selected materials matched these settings. Try fewer topics "
                                                "to avoid, a broader focus, or more ways to find what matters."}

    # model stage: a few candidates per call, then one retry for any candidate that got nothing usable
    size = per_call(settings)
    written: dict[str, dict[str, Any]] = {}
    hosts: list[str] = []
    problems: list[str] = []
    error = ""
    calls = 0
    queue = [candidates[i:i + size] for i in range(0, len(candidates), size)]
    retried: set[str] = set()
    while queue:
        group = queue.pop(0)
        if clock() - started > budget:
            error = error or "the time limit for drafting ran out"
            break
        batch = [(f"S{i + 1}", candidate) for i, candidate in enumerate(group)]
        calls += 1
        try:
            content, host = _ask(route, model, batch, settings, style)
        except Exception as exc:  # both the assist host and this laptop's Ollama failed: stop, list the topics
            error = f"the local model could not be reached ({type(exc).__name__}: {str(exc)[:160]})"
            log("draft_model_unavailable", {"error": str(exc)[:200]})
            break
        hosts.append(host)
        drafts, issues = validate_drafts(content, dict(batch), settings, style)
        problems += issues
        for draft in drafts:
            candidate = dict(batch)[draft["section"]]
            written[candidate["id"]] = {**draft, "host": host}
        missing = [c for _, c in batch if c["id"] not in written and c["id"] not in retried]
        if missing:  # one more try each, alone, so a reply cut off by the token cap costs only that question
            for candidate in missing:
                retried.add(candidate["id"])
                queue.append([candidate])
    # duplicates against the bank, drafts already accepted or rejected (a rejected question should not come back),
    # and this run. Pending drafts from an earlier run are being replaced, so they do not count.
    others = [(f"bank question {i + 1}", text) for i, text in enumerate(existing)]
    others += [("a draft you accepted" if d.get("status") == "accepted" else "a draft you rejected",
                d.get("accepted_text") or d.get("question", "")) for d in store["drafts"] if d.get("status") in ("accepted", "rejected")]
    new_drafts, topics, duplicates, skipped = [], [], 0, []
    for candidate in candidates:
        draft = written.get(candidate["id"])
        if draft is None:
            topics.append(_topic_row(candidate))
            continue
        twin = find_duplicate(draft["question"], others)
        if twin and settings["skip_duplicates"]:
            duplicates += 1
            skipped.append({"question": draft["question"], "similar_to": twin,
                            "source": {"file": candidate["file"], "where": candidate["where"]}})
            continue
        record = {"id": "d" + secrets.token_hex(4), "status": "pending", "question": draft["question"], "type": draft["type"],
                  "difficulty": draft["difficulty"], "follow_up": draft["follow_up"], "strong_points": draft["strong_points"],
                  "topic": candidate["topic"], "source": {"file": candidate["file"], "where": candidate["where"], "kind": candidate["kind"]},
                  "why": candidate["why"], "excerpt": _plain_excerpt(candidate["text"]), "similar_to": twin, "model_host": draft["host"],
                  "created": now()}
        others.append(("another draft from this run", draft["question"]))
        new_drafts.append(record)
    model_ok = bool(hosts) and not (error and not written)
    message = _message(len(new_drafts), settings["count"], len(candidates), len(topics), duplicates, len(chosen), bool(hosts), error)
    last_run = {"at": now(), "written": len(new_drafts), "requested": settings["count"], "topics": topics, "duplicates": duplicates,
                "skipped": skipped, "message": message, "files": [row["name"] for row in chosen]}
    with _lock:
        latest = load_drafts(folder)  # decisions made while the model was writing are kept
        kept = [d for d in latest["drafts"] if d.get("status") in ("accepted", "rejected")][-200:]
        save_drafts(folder, {"drafts": kept + new_drafts, "last_run": last_run, "updated": now()})
    ms = round((clock() - started) * 1000)
    log("materials_draft", {"sections": len(sections), "candidates": len(candidates), "written": len(new_drafts), "topics": len(topics),
                            "duplicates": duplicates, "dropped": len(problems), "calls": calls, "hosts": sorted(set(hosts)), "ms": ms})
    return {**base, "ok": bool(new_drafts), "drafts": new_drafts, "topics": topics, "written": len(new_drafts), "duplicates": duplicates,
            "skipped": skipped,
            "dropped": len(problems), "problems": sorted(set(problems))[:6], "candidates": len(candidates), "message": message, "ms": ms,
            "model": {"ok": model_ok, "host": hosts[-1] if hosts else None, "hosts": sorted(set(hosts)), "calls": calls, "error": error}}


def _message(written: int, requested: int, candidates: int, unwritten: int, duplicates: int, files: int, reached: bool, error: str) -> str:
    if not reached:
        text = ("The local model could not be reached, so no questions were written. These are the topics found in your "
                "materials. Start the model and draft again, or write your own questions from them.")
    elif written == 0 and not unwritten:
        text = "Every draft was skipped because the bank already has a similar question."
    elif unwritten:
        text = (f"Drafted {written} of {requested}. {_plural(unwritten, 'topic')} did not get a usable question from the model"
                + (f" ({error})" if error else "") + "; they are listed below so you can write your own or draft again.")
    else:
        text = f"Drafted {_plural(written, 'question')} from {_plural(files, 'file')}. Nothing is added to the bank until you accept it."
    if duplicates and written + unwritten:
        text += f" {_plural(duplicates, 'draft')} skipped because the bank already has a similar question."
    if candidates < requested:
        text += f" Only {_plural(candidates, 'section')} had enough to ask about."
    return text


# ---------------------------------------------------------------------------------------------- accept or reject
def is_placeholder(question: dict[str, Any]) -> bool:
    """The stand-in question a new exam's bank starts with."""
    return str(question.get("text", "")).strip() == PLACEHOLDER and not str(question.get("topic", "")).strip()


def decide(folder: Path, draft_id: str, action: str, edits: dict[str, Any] | None, load_bank: Callable[[], dict[str, Any]],
           save_bank: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """Accept (optionally edited) or reject one pending draft. Accepting adds it to the exam's bank."""
    if action not in ("accept", "reject"):
        raise ValueError("Choose accept or reject.")
    with _lock:
        store = load_drafts(folder)
        draft = next((d for d in store["drafts"] if d.get("id") == draft_id), None)
        if draft is None:
            raise ValueError("That draft is gone. Draft again to get new ones.")
        if draft.get("status") != "pending":
            raise ValueError(f"That draft was already {draft.get('status')}.")
        if action == "reject":
            draft.update(status="rejected", decided=now())
            save_drafts(folder, store)
            return {"draft": draft}
        edits = edits if isinstance(edits, dict) else {}
        text = clean_text(edits.get("question", draft["question"]), 600)
        if len(text.split()) < 3:
            raise ValueError("Write the question before accepting it.")
        follow = clean_text(edits.get("follow_up", draft.get("follow_up", "")), 300)
        points = _points(edits.get("strong_points", draft.get("strong_points", [])))
        topic = clean_text(edits.get("topic", draft.get("topic", "")), 80)
        edited = (text != draft["question"] or follow != draft.get("follow_up", "") or points != draft.get("strong_points", [])
                  or topic != draft.get("topic", ""))
        bank = load_bank()
        kept = [q for q in bank.get("questions", []) if not is_placeholder(q)]
        if len(kept) >= BANK_LIMIT:
            raise ValueError(f"This bank already has {BANK_LIMIT} questions, the most it can hold. Remove one first.")
        question = {"id": "m" + secrets.token_hex(3), "topic": topic, "text": text, "probe_hints": [], "hidden": False,
                    "priority": "normal", "follow_up": follow, "strong_points": points, "origin": "materials",
                    "source": {"file": draft["source"]["file"], "where": draft["source"]["where"], "draft_id": draft["id"]},
                    "type": draft.get("type"), "difficulty": draft.get("difficulty")}
        saved = save_bank({**bank, "questions": kept + [question]})
        draft.update(status="accepted", decided=now(), edited=edited, question_id=question["id"], accepted_text=text)
        save_drafts(folder, store)
    return {"draft": draft, "question": question, "bank": saved,
            "removed_placeholder": len(kept) < len(bank.get("questions", []))}


def question_extras(question: dict[str, Any]) -> dict[str, Any]:
    """The optional bank fields next to text, topic and probe hints: a written follow-up, points a strong answer
    covers (professor only), where the question came from, and its type and difficulty. interview.save_bank keeps these."""
    out: dict[str, Any] = {}
    follow = clean_text(question.get("follow_up"), 300)
    if follow:
        out["follow_up"] = follow
    mode = question.get('follow_up_mode') or ('written' if follow else 'generated' if question.get('probe_hints') else 'none')
    if mode not in ('none', 'written', 'generated'):
        raise ValueError('Choose none, written, or model-generated follow-up.')
    if mode == 'written' and not follow:
        raise ValueError('Enter the written follow-up question or choose model-generated.')
    out['follow_up_mode'] = mode
    for field in ('answer_requirement', 'follow_up_answer_requirement'):
        value = question.get(field, 'auto')
        if value not in ('auto', 'identify', 'explain'):
            raise ValueError('Choose automatic, identify, or explain for the expected answer.')
        out[field] = value

    follow_points = _points(question.get('follow_up_strong_points'))
    if follow_points:
        out['follow_up_strong_points'] = follow_points[:8]
    points = _points(question.get("strong_points"))
    if points:
        out["strong_points"] = points[:8]
    if question.get("origin") in ("materials", "professor"):
        out["origin"] = question["origin"]
    source = question.get("source")
    if isinstance(source, dict):
        clean = {key: str(source.get(key, ""))[:limit] for key, limit in (("file", 160), ("where", 200), ("draft_id", 24))
                 if str(source.get(key, "")).strip()}
        if clean:
            out["source"] = clean
    if question.get("type") in TYPES:
        out["type"] = question["type"]
    if question.get("difficulty") in LEVELS:
        out["difficulty"] = question["difficulty"]
    return out
