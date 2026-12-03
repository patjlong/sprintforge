"""Import a professor's question list (a study guide) into an exam's question bank.

Index cards mode (interview.py) lays one card per bank question on the table, up to 25. The professor usually has
the questions already, in a study guide, so this reads that file instead of making them type each one:

  * CSV with a header row: a question (or text) column, and optional follow_up and topic columns. Without a
    header, column 1 is the question and column 2 its follow-up.
  * Text or Markdown, and Word, PowerPoint or PDF (converted to Markdown first by materials_md.py): one question
    per numbered, lettered or bulleted item, or per line ending in a question mark. A line that starts with
    "Follow-up:" (or "Follow up:") is the written follow-up for the question above it. A heading becomes the topic
    of the questions under it.

Nothing is guessed: a line that is not a list item and does not end in "?" is skipped and reported. Imported
questions are marked origin "professor"; questions already in the bank (same words, ignoring case and spacing)
are skipped. The bank keeps at most 60 questions.
"""

from __future__ import annotations

import csv
import io
import re
import secrets
from pathlib import Path
from typing import Any, Callable

import materials_md
import question_rules
from question_drafts import BANK_LIMIT, is_placeholder

TYPES = {".csv", ".txt", ".md", ".docx", ".pptx", ".pdf"}
MAX_BYTES = 20_000_000
ITEM = re.compile(r"^\s*(?:[-*•▪●]|\(?(?:\d{1,3}|[a-zA-Z])[.)]|q(?:uestion)?\s*\d{1,3}\s*[:.)-])\s+(.*)$", re.I)
FOLLOW = re.compile(r"^\s*(?:[-*•]\s*)?(?:\*\*)?follow[\s-]?up(?:\s+question)?(?:\*\*)?\s*[:.-]\s*(.+)$", re.I)
HEADING = re.compile(r"^\s*#{1,6}\s+(.+?)\s*#*\s*$")
# headings materials_md.py adds to a PDF or a deck: "## Page 2", "## Slide 3: Title", "## Slide 4 (hidden slide)"
CONVERTER_HEADING = re.compile(r"^(?:Page|Slide) \d+(?: \(hidden slide\))?(?::\s*|$)")
COLUMN = {"question": "text", "questions": "text", "text": "text", "prompt": "text",
          "follow_up": "follow_up", "follow-up": "follow_up", "followup": "follow_up", "follow up": "follow_up",
          "topic": "topic", "section": "topic", "chapter": "topic"}


def _clean(text: str, limit: int) -> str:
    text = re.sub(r"\*\*|__|`", "", str(text or ""))           # Markdown emphasis from a converted document
    text = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|>])", r"\1", text)  # escapes the converter adds
    text = re.sub(r"\s+", " ", text).strip().strip('"').strip()
    text = re.sub(r"\s*\u2014\s*", ", ", text).replace("\u2013", "-")  # house rule: no em or en dashes
    return text[:limit]


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _delimiter(text: str) -> str:
    """A comma, unless the header row names a question column and is split by semicolons or tabs (what Excel
    writes in some regions, and its "Text (Tab delimited)" export). Without such a header nothing is guessed:
    a question may hold a semicolon of its own."""
    first = next((line for line in text.splitlines() if line.strip()), "")
    for candidate in ("\t", ";"):
        if any(COLUMN.get(cell.strip().strip('"').strip().lower()) == "text" for cell in first.split(candidate)):
            return candidate
    return ","


def parse_csv(text: str) -> tuple[list[dict[str, str]], list[str]]:
    try:
        # newline="": the csv module splits the lines itself, so CR LF, LF and a lone CR each end a row
        rows = [row for row in csv.reader(io.StringIO(text, newline=""), delimiter=_delimiter(text))
                if any(cell.strip() for cell in row)]
    except csv.Error:
        raise ValueError("That CSV file could not be read. Save it again as CSV UTF-8 (Comma delimited), with one "
                         "question per row, then upload that file.") from None
    if not rows:
        return [], []
    header = [COLUMN.get(cell.strip().lower()) for cell in rows[0]]
    if "text" in header:
        body, columns = rows[1:], header
    else:
        body, columns = rows, ["text", "follow_up", "topic"]
    out, skipped = [], []
    for row in body:
        item = {name: _clean(row[i], 600 if name == "text" else 300 if name == "follow_up" else 80)
                for i, name in enumerate(columns[:len(row)]) if name}
        if len(item.get("text", "").split()) >= 3:
            out.append({k: v for k, v in item.items() if v})
        elif any(cell.strip() for cell in row):
            skipped.append(_clean(" ".join(row), 120))
    return out, skipped


def parse_text(text: str) -> tuple[list[dict[str, str]], list[str]]:
    text = materials_md.strip_front_matter(text)
    out: list[dict[str, str]] = []
    skipped: list[str] = []
    topic = ""
    for raw in text.splitlines():
        line = re.sub(r"^\\(?=[\d#*+\-.>])", "", raw.strip())  # the converter escapes "1." at a line start as "\1."
        if not line or set(line) <= set("-=*_|: "):
            continue
        heading = HEADING.match(line)
        if heading:
            # "Page 3" and "Slide 3" are headings the converter adds to a PDF or a deck, not the professor's topics
            topic = _clean(CONVERTER_HEADING.sub("", heading.group(1)), 80)
            continue
        if line.startswith(("|", ">")):       # a table row or a slide's speaker notes in a converted document
            skipped.append(_clean(line.strip("|> "), 120))
            continue
        follow = FOLLOW.match(line)
        if follow and out:
            out[-1]["follow_up"] = _clean(follow.group(1), 300)
            continue
        item = ITEM.match(line)
        body = _clean(item.group(1) if item else line, 600)
        if (item or body.endswith("?")) and len(body.split()) >= 3:
            out.append({"text": body, **({"topic": topic} if topic else {})})
        elif len(body.split()) >= 3 and out and not item and not out[-1]["text"].endswith("?") and len(out[-1]["text"]) < 500:
            out[-1]["text"] = _clean(out[-1]["text"] + " " + body, 600)   # a question that wraps onto a second line
        else:
            skipped.append(body[:120])
    return out, skipped


def parse(filename: str, data: bytes) -> dict[str, Any]:
    """The questions found in one uploaded file: {"questions": [...], "skipped": [the first 20 lines that were not
    read as questions], "skipped_total": how many such lines there were}."""
    suffix = Path(filename or "").suffix.lower()
    if suffix in (".doc", ".ppt"):                    # Office 97-2003 files cannot be read here
        old, new = materials_md.LEGACY[suffix]
        raise ValueError(f"This is the older {old} format. Open it and use Save As, {new}, then upload that copy.")
    if suffix not in TYPES:
        raise ValueError("Upload the question list as a Word, PowerPoint, PDF, CSV, Markdown or text file.")
    if len(data) > MAX_BYTES:
        raise ValueError("That file is too large (20 MB limit).")
    if not data.strip():
        raise ValueError("That file is empty.")
    if suffix in (".csv", ".txt", ".md"):
        # UTF-8 (with or without Excel's marker), UTF-16 with a marker, else the older Windows encoding: the same
        # reading as an uploaded course material, so a smart quote or an accent is never turned into a "?" box
        text = materials_md.decode_text(data)
        questions, skipped = parse_csv(text) if suffix == ".csv" else parse_text(text)
    else:
        converted = materials_md.to_markdown(filename, data)
        if not converted["ok"]:
            raise ValueError(f"The question list could not be read: {converted['reason']}.")
        questions, skipped = parse_text(converted["markdown"])
    if not questions:
        raise ValueError("No questions were found. Put one question per numbered or bulleted line, or end each one with a "
                         "question mark.")
    return {"questions": questions, "skipped": skipped[:20], "skipped_total": len(skipped)}


def import_into(bank: dict[str, Any], found: list[dict[str, str]], save_bank: Callable[[dict[str, Any]], dict[str, Any]],
                source: str) -> dict[str, Any]:
    """Add the found questions to the bank after the ones already there. Returns counts and the saved bank."""
    kept = [q for q in bank.get("questions", []) if not is_placeholder(q)]
    seen = {_key(str(q.get("text", ""))) for q in kept}
    added, duplicates, over = [], 0, 0
    for item in found:
        if _key(item["text"]) in seen:
            duplicates += 1
            continue
        if len(kept) + len(added) >= BANK_LIMIT:
            over += 1
            continue
        seen.add(_key(item["text"]))
        follow = item.get("follow_up", "")
        added.append({"id": "l" + secrets.token_hex(3), "topic": item.get("topic", ""), "text": item["text"], "probe_hints": [],
                      "hidden": False, "priority": "normal", "origin": "professor", "source": {"file": source[:160]},
                      **({"follow_up": follow, "follow_up_mode": "written"} if follow else {})})
    saved = save_bank({**bank, "questions": kept + added}) if added else bank
    return {"added": len(added), "duplicates": duplicates, "over_limit": over, "bank": saved,
            "visible": sum(1 for q in saved.get("questions", []) if question_rules.usable(q))}   # the count beside the exam
