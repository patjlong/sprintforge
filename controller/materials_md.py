"""Materials converter: an exam's course files become Markdown that question drafting can read.

A professor uploads Word, PowerPoint, Excel, PDF, CSV, Markdown or text files for an exam. Each one is
converted to Markdown as soon as it is stored, and the .md is saved beside the original
(runtime/materials/<course>/<exam>/md/<file name>.md). Drafting questions then reads plain text split
at headings instead of re-parsing Office files every time.

- .docx, .pptx and .xlsx are Office Open XML: zip archives of XML parts. They are read with zipfile and
  xml.etree from the standard library, so the converter runs air-gapped with nothing installed.
- .md and .txt pass through; .csv becomes a Markdown table.
- .pdf needs pypdf (or PyMuPDF, imported as fitz). When neither is importable the PDF is stored, not
  converted, and the row says so. Nothing is ever installed or downloaded from here.
- Older binary Office files (.doc, .ppt, .xls) are stored with a note asking for the newer format.

Uploaded files are untrusted: XML that declares a DTD is refused, every part has a size cap, nothing is
extracted to disk, external links are never followed and macros are never run.

Every Markdown file starts with a small front matter block: source file, kind, converted at, counts.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

CONVERTER = "sprintforge-materials-md"
CONVERTER_VERSION = 1
MAX_PART_BYTES = 80_000_000      # one uncompressed XML part (a whole Word document body, say)
MAX_SHEET_CHUNKS = 4_000         # 64 KB chunks read from one worksheet before giving up (about 250 MB)
MAX_ROWS = 200                   # rows per sheet or CSV table
MAX_COLS = 30                    # columns per sheet or CSV table
MAX_PDF_PAGES = 400
MAX_VIEW_CHARS = 400_000         # what the View Markdown panel returns

KINDS = {".docx": "Word", ".doc": "Word", ".pptx": "PowerPoint", ".ppt": "PowerPoint", ".xlsx": "Excel", ".xls": "Excel",
         ".pdf": "PDF", ".csv": "CSV", ".md": "Markdown", ".markdown": "Markdown", ".txt": "Text"}
LEGACY = {
    ".doc": ("Word 97-2003 (.doc)", "Word Document (.docx)"),
    ".ppt": ("PowerPoint 97-2003 (.ppt)", "PowerPoint Presentation (.pptx)"),
    ".xls": ("Excel 97-2003 (.xls)", "Excel Workbook (.xlsx)"),
}
PDF_MISSING = "the PDF converter is not installed on this computer"

# transitional OOXML namespaces; strict-format files are mapped onto these before parsing
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
EXT = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"
STRICT = {
    b"http://purl.oclc.org/ooxml/wordprocessingml/main": W.encode(),
    b"http://purl.oclc.org/ooxml/drawingml/main": A.encode(),
    b"http://purl.oclc.org/ooxml/presentationml/main": P.encode(),
    b"http://purl.oclc.org/ooxml/spreadsheetml/main": S.encode(),
    b"http://purl.oclc.org/ooxml/officeDocument/relationships": R.encode(),
}
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # old binary Office files, and password-protected new ones


def w(tag: str) -> str:
    return f"{{{W}}}{tag}"


def a(tag: str) -> str:
    return f"{{{A}}}{tag}"


def p(tag: str) -> str:
    return f"{{{P}}}{tag}"


def s(tag: str) -> str:
    return f"{{{S}}}{tag}"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class NotConverted(Exception):
    """The file is stored but cannot become Markdown. `code` lets a later pass retry the fixable ones."""

    def __init__(self, reason: str, code: str = "unreadable", hint: str = "") -> None:
        super().__init__(reason)
        self.reason, self.code, self.hint = reason, code, hint


# ---------------------------------------------------------------------------------------------- entry point
def to_markdown(filename: str, data: bytes) -> dict[str, Any]:
    """Convert one uploaded file.

    Returns {"ok", "status", "markdown", "meta", "reason", "code", "hint"}. `status` is "converted" or
    "not_converted"; `meta` has kind, words, pages|slides|sheets (whichever the format has) and warnings.
    A damaged file never raises: it comes back not converted with a plain reason.
    """
    name = Path(filename or "file").name
    ext = Path(name).suffix.lower()
    meta: dict[str, Any] = {"source": name, "kind": KINDS.get(ext, "File"), "converter": CONVERTER_VERSION}
    try:
        if ext in LEGACY:
            old, new = LEGACY[ext]
            raise NotConverted(f"this is the older {old} format. Open it and use Save As, {new}, then upload that copy",
                               "legacy_format")
        convert = CONVERTERS.get(ext)
        if convert is None:
            raise NotConverted("SprintForge cannot read this file type yet", "unsupported")
        body, counts, warnings = convert(data, name)
        body = tidy(body)
        words = count_words(body)
        if words == 0:
            raise NotConverted("no text was found in this file", "no_text")
    except NotConverted as exc:
        return {"ok": False, "status": "not_converted", "markdown": "", "meta": {**meta, "warnings": []},
                "reason": exc.reason, "code": exc.code, "hint": exc.hint}
    except Exception as exc:  # a damaged or unusual file must never take the upload down with it
        return {"ok": False, "status": "not_converted", "markdown": "", "meta": {**meta, "warnings": []},
                "reason": f"the file could not be read ({type(exc).__name__}). It may be damaged; save it again and re-upload",
                "code": "damaged", "hint": ""}
    meta.update(counts)
    meta.update({"words": words, "warnings": warnings, "converted_at": now()})
    return {"ok": True, "status": "converted", "markdown": front_matter(meta) + body, "meta": meta, "reason": "", "code": "", "hint": ""}


def front_matter(meta: dict[str, Any]) -> str:
    lines = ["---", f"source: {json.dumps(meta['source'], ensure_ascii=False)}", f"kind: {meta['kind']}",
             f"converted_at: {meta.get('converted_at') or now()}", f"converter: {CONVERTER} {CONVERTER_VERSION}"]
    for key in ("pages", "slides", "sheets", "rows", "paragraphs", "headings", "words"):
        if key in meta:
            lines.append(f"{key}: {meta[key]}")
    if meta.get("warnings"):
        lines.append(f"warnings: {len(meta['warnings'])}")
    return "\n".join(lines + ["---", "", ""])


def strip_front_matter(markdown: str) -> str:
    if markdown.startswith("---\n"):
        end = markdown.find("\n---\n", 4)
        if end != -1:
            return markdown[end + 5:].lstrip("\n")
    return markdown


WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
# markers the converter itself adds; they are not the professor's words
SYNTHETIC = re.compile(r"(?m)^## Page \d+$|^## Slide \d+(?::)?|^## (?:Sheet|Table): |^> Notes: |\((?:hidden slide|hidden sheet)\)|"
                       r"^_Only the first \d+ (?:rows|columns)[^\n]*_$")


def count_words(text: str) -> int:
    return len(WORD.findall(SYNTHETIC.sub(" ", strip_front_matter(text))))


def tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    text = re.sub(r"[​‌‍﻿]", "", text)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


# ---------------------------------------------------------------------------------------------- shared helpers
def _check_prolog(head: bytes, part: str) -> None:
    """Refuse XML with a DTD. A DTD can only appear before the root element, so the prolog is enough."""
    match = re.search(rb"<(?![?!])", head)
    prolog = head if match is None else head[:match.start()]
    if b"<!DOCTYPE" in prolog.upper() or b"<!ENTITY" in prolog.upper():
        raise NotConverted(f"the file contains XML with a document type declaration ({part}), which is refused for safety", "unsafe")


def _strict_to_transitional(data: bytes) -> bytes:
    if b"purl.oclc.org/ooxml" in data:
        for strict, transitional in STRICT.items():
            data = data.replace(strict, transitional)
    return data


def _open_zip(data: bytes, ext: str) -> zipfile.ZipFile:
    if data[:8] == OLE_MAGIC:
        raise NotConverted(f"this file is password protected, or it is an older Office file renamed to {ext}. "
                           f"Remove the password (or use Save As {ext}) and upload it again", "password_or_legacy")
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise NotConverted(f"this is not a valid {ext} file. It may be damaged or renamed", "damaged")
    return zipfile.ZipFile(io.BytesIO(data))


def _xml(zf: zipfile.ZipFile, name: str, required: bool = True) -> ET.Element | None:
    try:
        info = zf.getinfo(name)
    except KeyError:
        if required:
            raise NotConverted(f"a required part is missing ({name}). The file may be damaged", "damaged")
        return None
    if info.file_size > MAX_PART_BYTES:
        raise NotConverted(f"one part of the file is too large to read ({name})", "too_large")
    data = zf.read(info)
    _check_prolog(data[:65536], name)
    return ET.fromstring(_strict_to_transitional(data))


def _resolve(folder: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(folder, target))


def _rels(zf: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    """{relationship id: (type, part path)} for one part. External targets are dropped, never followed."""
    folder, name = posixpath.split(part)
    root = _xml(zf, posixpath.join(folder, "_rels", name + ".rels"), required=False)
    out: dict[str, tuple[str, str]] = {}
    if root is None:
        return out
    for rel in root:
        if rel.get("TargetMode") == "External":
            continue
        out[rel.get("Id", "")] = (rel.get("Type", ""), _resolve(folder, rel.get("Target", "")))
    return out


def _rel_of_type(rels: dict[str, tuple[str, str]], suffix: str) -> str | None:
    return next((path for kind, path in rels.values() if kind.endswith(suffix)), None)


def _main_part(zf: zipfile.ZipFile, default: str) -> str:
    root_rels = _rels(zf, "")
    found = _rel_of_type(root_rels, "/officeDocument")
    return found if found and found in zf.namelist() else default


def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().replace("|", "\\|")


def md_table(rows: list[list[str]]) -> str:
    """A Markdown table, first row as the header. One-column tables (layout boxes) become paragraphs."""
    rows = [row for row in rows if any((c or "").strip() for c in row)]
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    if width == 1:
        return "\n\n".join(_cell(row[0]) for row in rows)
    grid = [[_cell(c) for c in row] + [""] * (width - len(row)) for row in rows]
    header = [c or f"Column {i + 1}" for i, c in enumerate(grid[0])]
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] * width) + "|"]
    lines += ["| " + " | ".join(row) + " |" for row in grid[1:]]
    return "\n".join(lines)


def _inline(runs: Iterable[tuple[str, bool]], bold_allowed: bool = True) -> str:
    """Join text runs; bold runs become **bold**, with the spaces kept outside the markers."""
    groups: list[list[Any]] = []
    for text, bold in runs:
        if not text:
            continue
        bold = bold and bold_allowed
        if groups and (groups[-1][1] == bold or not text.strip()):
            groups[-1][0] += text
        else:
            groups.append([text, bold])
    parts = []
    for text, bold in groups:
        core = text.strip()
        if bold and core and not re.fullmatch(r"\W+", core):
            lead, trail = text[: len(text) - len(text.lstrip())], text[len(text.rstrip()):]
            parts.append(f"{lead}**{core}**{trail}")
        else:
            parts.append(text)
    return re.sub(r"[ \t]+", " ", "".join(parts)).strip()


def _plain(runs: Iterable[tuple[str, bool]]) -> str:
    return _inline(runs, bold_allowed=False)


LIST_START = re.compile(r"^(#{1,6}\s|>|[-*+]\s|\d+[.)]\s)")


def _escape_start(text: str) -> str:
    """A normal paragraph that happens to start like Markdown syntax keeps its meaning."""
    return "\\" + text if LIST_START.match(text) else text


def _join_blocks(blocks: list[tuple[str, str]]) -> str:
    """Blank line between blocks, except between consecutive list items."""
    out: list[str] = []
    previous = ""
    for kind, text in blocks:
        if not text:
            continue
        if out:
            out.append("\n" if kind == "list" and previous == "list" else "\n\n")
        out.append(text)
        previous = kind
    return "".join(out)


# ---------------------------------------------------------------------------------------------- Word (.docx)
BOLD_OFF = {"0", "false", "off", "none"}
SKIP_IN_PARAGRAPH = {w("del"), w("moveFrom"), w("instrText"), w("delText"), w("rPr"), w("pPr"), w("commentReference"),
                     w("footnoteReference"), w("endnoteReference"), w("proofErr"), w("bookmarkStart"), w("bookmarkEnd")}


def _on(element: ET.Element | None) -> bool:
    return element is not None and element.get(w("val"), "true").lower() not in BOLD_OFF


def _docx_styles(zf: zipfile.ZipFile, path: str | None) -> dict[str, dict[str, Any]]:
    root = _xml(zf, path, required=False) if path else None
    raw: dict[str, dict[str, Any]] = {}
    if root is None:
        return raw
    for style in root.iter(w("style")):
        sid = style.get(w("styleId"), "")
        name_el = style.find(w("name"))
        based = style.find(w("basedOn"))
        ppr = style.find(w("pPr"))
        rpr = style.find(w("rPr"))
        outline = ppr.find(w("outlineLvl")) if ppr is not None else None
        num = ppr.find(w("numPr")) if ppr is not None else None
        raw[sid] = {"name": (name_el.get(w("val"), "") if name_el is not None else sid).lower(),
                    "based": based.get(w("val")) if based is not None else None,
                    "outline": int(outline.get(w("val"), "9")) if outline is not None and outline.get(w("val"), "").isdigit() else None,
                    "num": _numpr(num), "bold": _on(rpr.find(w("b"))) if rpr is not None else False,
                    "type": style.get(w("type"), "")}
    styles: dict[str, dict[str, Any]] = {}
    for sid in raw:
        chain, seen, current = [], set(), sid
        while current in raw and current not in seen and len(chain) < 12:
            seen.add(current)
            chain.append(raw[current])
            current = raw[current]["based"]
        name = chain[0]["name"]
        heading = None
        if name == "title":
            heading = 1
        else:
            for item in chain:
                match = re.fullmatch(r"heading\s*([1-9])", item["name"])
                if match:
                    heading = min(int(match.group(1)), 6)
                    break
                if item["outline"] is not None and item["outline"] < 6:
                    heading = item["outline"] + 1
                    break
        list_kind = None
        match = re.fullmatch(r"list (bullet|number)(?:\s*(\d))?", name)
        if match:
            list_kind = ("bullet" if match.group(1) == "bullet" else "number", max(0, int(match.group(2) or 1) - 1))
        styles[sid] = {"name": name, "heading": heading, "list": list_kind,
                       "num": next((item["num"] for item in chain if item["num"]), None),
                       "toc": name.startswith("toc ") or name == "toc heading", "subtitle": name == "subtitle"}
    return styles


def _numpr(num: ET.Element | None) -> tuple[str, int] | None:
    if num is None:
        return None
    num_id = num.find(w("numId"))
    ilvl = num.find(w("ilvl"))
    if num_id is None:
        return None
    level = ilvl.get(w("val"), "0") if ilvl is not None else "0"
    return num_id.get(w("val"), "0"), int(level) if level.isdigit() else 0


def _docx_numbering(zf: zipfile.ZipFile, path: str | None) -> dict[tuple[str, int], str]:
    root = _xml(zf, path, required=False) if path else None
    formats: dict[tuple[str, int], str] = {}
    if root is None:
        return formats
    abstract: dict[str, dict[int, str]] = {}
    for item in root.iter(w("abstractNum")):
        levels = {}
        for lvl in item.findall(w("lvl")):
            fmt = lvl.find(w("numFmt"))
            level = lvl.get(w("ilvl"), "0")
            levels[int(level) if level.isdigit() else 0] = fmt.get(w("val"), "decimal") if fmt is not None else "decimal"
        abstract[item.get(w("abstractNumId"), "")] = levels
    for num in root.iter(w("num")):
        ref = num.find(w("abstractNumId"))
        levels = abstract.get(ref.get(w("val"), "") if ref is not None else "", {})
        for level, fmt in levels.items():
            formats[(num.get(w("numId"), ""), level)] = "none" if fmt == "none" else "bullet" if fmt == "bullet" else "number"
    return formats


def _docx_runs(element: ET.Element, out: list[tuple[str, bool]], state: dict[str, int], bold_styles: set[str]) -> None:
    for child in element:
        tag = child.tag
        if tag == w("r"):
            rpr = child.find(w("rPr"))
            bold = False
            if rpr is not None:
                bold = _on(rpr.find(w("b")))
                rstyle = rpr.find(w("rStyle"))
                if not bold and rstyle is not None and rstyle.get(w("val"), "") in bold_styles:
                    bold = True
            for part in child:
                t = part.tag
                if t == w("t"):
                    out.append((part.text or "", bold))
                elif t in (w("tab"), w("ptab"), w("br"), w("cr")):
                    out.append((" ", bold))
                elif t == w("noBreakHyphen"):
                    out.append(("-", bold))
                elif t in (w("drawing"), w("pict"), w("object"), f"{{{MC}}}AlternateContent"):
                    state["images"] += 1
                    if any(True for _ in part.iter(w("txbxContent"))):
                        state["textboxes"] += 1
        elif tag in SKIP_IN_PARAGRAPH:
            continue
        elif tag in (w("drawing"), w("pict"), f"{{{MC}}}AlternateContent"):
            state["images"] += 1
        elif tag == w("p"):
            continue
        else:  # hyperlink, ins, smartTag, sdt, sdtContent, fldSimple, customXml, moveTo, bdo, dir
            _docx_runs(child, out, state, bold_styles)


def _looks_like_heading(runs: list[tuple[str, bool]]) -> bool:
    """A paragraph that is all bold, short, and not a sentence: how hand-formatted documents mark headings."""
    visible = [(text, bold) for text, bold in runs if text.strip()]
    if not visible or not all(bold for _, bold in visible):
        return False
    text = re.sub(r"\s+", " ", "".join(text for text, _ in runs)).strip()
    return (1 <= len(text.split()) <= 12 and len(text) <= 100 and not text.endswith((".", ",", ";"))
            and re.search(r"[^\W\d_]", text) is not None)


def _docx_blocks(parent: ET.Element) -> Iterable[ET.Element]:
    for child in parent:
        if child.tag in (w("p"), w("tbl")):
            yield child
        elif child.tag in (w("sdt"), w("sdtContent"), w("customXml"), w("ins")):
            yield from _docx_blocks(child)


def _docx(data: bytes) -> tuple[str, dict[str, Any], list[str]]:
    zf = _open_zip(data, ".docx")
    main = _main_part(zf, "word/document.xml")
    doc = _xml(zf, main)
    rels = _rels(zf, main)
    folder = posixpath.dirname(main)
    styles = _docx_styles(zf, _rel_of_type(rels, "/styles") or posixpath.join(folder, "styles.xml"))
    numbering = _docx_numbering(zf, _rel_of_type(rels, "/numbering") or posixpath.join(folder, "numbering.xml"))
    bold_styles = {sid for sid, style in styles.items() if style["name"] in ("strong", "bold")}
    state = {"images": 0, "textboxes": 0, "toc": 0}
    counters: dict[str, dict[int, int]] = {}
    blocks: list[tuple[str, str]] = []
    counts = {"paragraphs": 0, "headings": 0, "tables": 0}
    real_levels: list[int] = []
    pseudo: list[int] = []
    body = doc.find(w("body"))
    for block in _docx_blocks(body if body is not None else doc):
        if block.tag == w("tbl"):
            table = _docx_table(block, state, bold_styles)
            if table:
                counts["tables"] += 1
                blocks.append(("table", table))
            continue
        ppr = block.find(w("pPr"))
        style_el = ppr.find(w("pStyle")) if ppr is not None else None
        style = styles.get(style_el.get(w("val"), "") if style_el is not None else "", {})
        if style.get("toc"):
            state["toc"] += 1
            continue
        runs: list[tuple[str, bool]] = []
        _docx_runs(block, runs, state, bold_styles)
        heading = style.get("heading")
        outline = ppr.find(w("outlineLvl")) if ppr is not None else None
        if heading is None and outline is not None and outline.get(w("val"), "").isdigit() and int(outline.get(w("val"))) < 6:
            heading = int(outline.get(w("val"))) + 1
        if heading:
            text = _plain(runs)
            if text:
                counts["headings"] += 1
                real_levels.append(heading)
                blocks.append(("heading", "#" * heading + " " + text.lstrip("#").strip()))
            continue
        text = _inline(runs)
        if not text:
            continue
        numpr = _numpr(ppr.find(w("numPr")) if ppr is not None else None) or style.get("num")
        kind, level = None, 0
        if numpr and numpr[0] != "0":
            kind, level = numbering.get(numpr, "bullet"), numpr[1]
            if kind == "none":
                kind = None
        elif style.get("list"):
            kind, level = style["list"]
        if not kind and _looks_like_heading(runs):
            pseudo.append(len(blocks))  # its level is set below, once the real headings are known
            blocks.append(("heading", _plain(runs).lstrip("#").strip()))
            continue
        counts["paragraphs"] += 1
        if kind:
            key = numpr[0] if numpr else f"style-{style.get('name')}"
            levels = counters.setdefault(key, {})
            for deeper in [lvl for lvl in levels if lvl > level]:
                del levels[deeper]
            levels[level] = levels.get(level, 0) + 1
            marker = "-" if kind == "bullet" else f"{levels[level]}."
            blocks.append(("list", "    " * min(level, 6) + f"{marker} {text}"))
        else:
            blocks.append(("para", _escape_start(text)))
    warnings = []
    if pseudo:
        # hand-formatted documents use short bold lines as headings; nest them one level below any real ones
        level = min(6, max(real_levels) + 1) if real_levels else 2
        for index in pseudo:
            blocks[index] = ("heading", "#" * level + " " + blocks[index][1])
        counts["headings"] += len(pseudo)
        warnings.append(f"{len(pseudo)} short bold line{'s were' if len(pseudo) != 1 else ' was'} read as heading"
                        f"{'s' if len(pseudo) != 1 else ''}" + ("" if real_levels else " (the file uses no heading styles)"))
    if state["images"]:
        warnings.append(f"{state['images']} picture{'s' if state['images'] != 1 else ''} skipped (text only)")
    if state["textboxes"]:
        warnings.append(f"{state['textboxes']} text box{'es' if state['textboxes'] != 1 else ''} skipped")
    if state["toc"]:
        warnings.append("the table of contents was skipped")
    pages = _docx_pages(zf)
    if pages:
        counts["pages"] = pages
    return _join_blocks(blocks), counts, warnings


def _docx_rows(parent: ET.Element) -> Iterable[ET.Element]:
    """This table's own rows (nested tables stay inside their cell's text)."""
    for child in parent:
        if child.tag == w("tr"):
            yield child
        elif child.tag in (w("sdt"), w("sdtContent"), w("customXml")):
            yield from _docx_rows(child)


def _docx_table(tbl: ET.Element, state: dict[str, int], bold_styles: set[str]) -> str:
    rows = []
    for tr in _docx_rows(tbl):
        cells: list[str] = []
        for tc in tr.findall(w("tc")):
            texts = []
            for para in tc.iter(w("p")):
                runs: list[tuple[str, bool]] = []
                _docx_runs(para, runs, state, bold_styles)
                text = _inline(runs)
                if text:
                    texts.append(text)
            cells.append("; ".join(texts))
            tcpr = tc.find(w("tcPr"))
            span = tcpr.find(w("gridSpan")) if tcpr is not None else None
            if span is not None and span.get(w("val"), "1").isdigit():
                cells.extend([""] * (int(span.get(w("val"))) - 1))
        if cells:
            rows.append(cells)
    return md_table(rows)


def _docx_pages(zf: zipfile.ZipFile) -> int | None:
    root = _xml(zf, "docProps/app.xml", required=False)
    pages = root.find(f"{{{EXT}}}Pages") if root is not None else None
    if pages is not None and (pages.text or "").strip().isdigit() and int(pages.text) > 0:
        return int(pages.text)
    return None


# ---------------------------------------------------------------------------------------------- PowerPoint (.pptx)
SKIP_PLACEHOLDERS = {"dt", "ftr", "sldNum", "hdr", "sldImg"}


def _pptx_paragraphs(tx_body: ET.Element) -> list[tuple[int, str]]:
    out = []
    for para in tx_body.findall(a("p")):
        ppr = para.find(a("pPr"))
        level = int(ppr.get("lvl", "0")) if ppr is not None and ppr.get("lvl", "0").isdigit() else 0
        runs: list[tuple[str, bool]] = []
        for part in para:
            if part.tag == a("r"):
                rpr = part.find(a("rPr"))
                bold = rpr is not None and rpr.get("b", "0") in ("1", "true")
                t = part.find(a("t"))
                runs.append((t.text or "" if t is not None else "", bold))
            elif part.tag == a("br"):
                runs.append((" ", False))
            elif part.tag == a("fld") and part.get("type", "") != "slidenum":
                t = part.find(a("t"))
                runs.append((t.text or "" if t is not None else "", False))
        text = _inline(runs)
        if text:
            out.append((level, text))
    return out


def _pptx_table(tbl: ET.Element) -> str:
    rows = []
    for tr in tbl.findall(a("tr")):
        cells = []
        for tc in tr.findall(a("tc")):
            body = tc.find(a("txBody"))
            cells.append("; ".join(text for _, text in _pptx_paragraphs(body)) if body is not None else "")
        rows.append(cells)
    return md_table(rows)


def _pptx_shapes(tree: ET.Element) -> Iterable[ET.Element]:
    for child in tree:
        if child.tag == p("grpSp"):
            yield from _pptx_shapes(child)
        elif child.tag == f"{{{MC}}}AlternateContent":
            branch = child.find(f"{{{MC}}}Fallback")
            if branch is None:
                branch = child.find(f"{{{MC}}}Choice")
            if branch is not None:
                yield from _pptx_shapes(branch)
        else:
            yield child


def _placeholder(shape: ET.Element) -> str | None:
    for nv in (p("nvSpPr"), p("nvGraphicFramePr"), p("nvPicPr")):
        holder = shape.find(f"{nv}/{p('nvPr')}/{p('ph')}")
        if holder is not None:
            return holder.get("type", "body")
    return None


def _pptx_slide(zf: zipfile.ZipFile, path: str, state: dict[str, int]) -> tuple[str, list[tuple[str, str]], ET.Element]:
    slide = _xml(zf, path)
    tree = slide.find(f"{p('cSld')}/{p('spTree')}")
    title = ""
    blocks: list[tuple[str, str]] = []
    rels = _rels(zf, path)
    for shape in _pptx_shapes(tree if tree is not None else slide):
        kind = _placeholder(shape)
        if shape.tag == p("sp"):
            if kind in SKIP_PLACEHOLDERS:
                continue
            body = shape.find(p("txBody"))
            if body is None:
                continue
            paragraphs = _pptx_paragraphs(body)
            if kind in ("title", "ctrTitle") and not title:
                title = re.sub(r"\*\*", "", " ".join(text for _, text in paragraphs)).strip()
                continue
            for level, text in paragraphs:
                if kind == "subTitle":
                    blocks.append(("para", _escape_start(text)))
                else:
                    blocks.append(("list", "    " * min(level, 6) + f"- {text}"))
        elif shape.tag == p("graphicFrame"):
            table = shape.find(f".//{a('tbl')}")
            if table is not None:
                blocks.append(("table", _pptx_table(table)))
                continue
            # SmartArt keeps its text in a separate diagram data part: each point's <dgm:t> holds a:p paragraphs
            diagram = next((el for el in shape.iter() if el.get(f"{{{R}}}dm")), None)
            if diagram is not None and diagram.get(f"{{{R}}}dm") in rels:
                data = _xml(zf, rels[diagram.get(f"{{{R}}}dm")][1], required=False)
                if data is not None:
                    for holder in data.iter():
                        if holder.tag.endswith("}t") and holder.find(a("p")) is not None:
                            blocks += [("list", f"- {text}") for _, text in _pptx_paragraphs(holder)]
                    continue
            state["charts"] += 1
        elif shape.tag == p("pic"):
            state["images"] += 1
    return title, blocks, slide


def _pptx_notes(zf: zipfile.ZipFile, slide_path: str) -> list[str]:
    notes_path = _rel_of_type(_rels(zf, slide_path), "/notesSlide")
    notes = _xml(zf, notes_path, required=False) if notes_path else None
    if notes is None:
        return []
    lines = []
    tree = notes.find(f"{p('cSld')}/{p('spTree')}")
    for shape in _pptx_shapes(tree if tree is not None else notes):
        if shape.tag != p("sp") or _placeholder(shape) != "body":
            continue
        body = shape.find(p("txBody"))
        if body is not None:
            lines += [text for _, text in _pptx_paragraphs(body)]
    return lines


def _pptx(data: bytes) -> tuple[str, dict[str, Any], list[str]]:
    zf = _open_zip(data, ".pptx")
    main = _main_part(zf, "ppt/presentation.xml")
    presentation = _xml(zf, main)
    rels = _rels(zf, main)
    id_list = presentation.find(p("sldIdLst"))
    paths = [rels[item.get(f"{{{R}}}id")][1] for item in (id_list.findall(p("sldId")) if id_list is not None else [])
             if item.get(f"{{{R}}}id") in rels]
    state = {"images": 0, "charts": 0}
    hidden = missing = 0
    sections = []
    for number, path in enumerate(paths, 1):
        try:
            title, blocks, slide = _pptx_slide(zf, path, state)
        except NotConverted as exc:
            if exc.code == "unsafe":
                raise
            missing += 1
            continue
        heading = f"## Slide {number}: {title}" if title else f"## Slide {number}"
        if slide.get("show") in ("0", "false"):
            hidden += 1
            heading += " (hidden slide)"
        notes = _pptx_notes(zf, path)
        if notes:
            blocks.append(("notes", "> Notes: " + "\n> ".join(notes)))
        sections.append(_join_blocks([("heading", heading)] + blocks))
    if not paths:
        raise NotConverted("no slides were found in this presentation", "no_text")
    warnings = []
    if state["images"]:
        warnings.append(f"{state['images']} picture{'s' if state['images'] != 1 else ''} skipped (text only)")
    if state["charts"]:
        warnings.append(f"{state['charts']} chart{'s' if state['charts'] != 1 else ''} or diagram{'s' if state['charts'] != 1 else ''} skipped")
    if hidden:
        warnings.append(f"{hidden} hidden slide{'s' if hidden != 1 else ''} included and marked")
    if missing:
        warnings.append(f"{missing} slide{'s' if missing != 1 else ''} could not be read")
    return "\n\n".join(sections), {"slides": len(paths)}, warnings


# ---------------------------------------------------------------------------------------------- Excel (.xlsx)
DATE_FORMAT_IDS = set(range(14, 23)) | set(range(27, 37)) | set(range(45, 48)) | set(range(50, 59))


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Za-z]+", ref or "")
    if not letters:
        return 0
    value = 0
    for ch in letters.group(0).upper():
        value = value * 26 + ord(ch) - 64
    return value


def _col_letter(index: int) -> str:
    out = ""
    while index > 0:
        index, rem = divmod(index - 1, 26)
        out = chr(65 + rem) + out
    return out


def _shared_strings(zf: zipfile.ZipFile, path: str | None) -> list[str]:
    root = _xml(zf, path, required=False) if path else None
    if root is None:
        return []
    out = []
    for si in root.findall(s("si")):
        parts = [t.text or "" for t in si.findall(s("t"))]
        parts += [t.text or "" for run in si.findall(s("r")) for t in run.findall(s("t"))]
        out.append("".join(parts))
    return out


def _date_styles(zf: zipfile.ZipFile, path: str | None) -> set[int]:
    root = _xml(zf, path, required=False) if path else None
    if root is None:
        return set()
    custom = {}
    formats = root.find(s("numFmts"))
    for fmt in (formats.findall(s("numFmt")) if formats is not None else []):
        code = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", fmt.get("formatCode", ""))
        custom[fmt.get("numFmtId", "")] = bool(re.search(r"[dmyhs]", code, re.I)) and "General" not in code
    dates = set()
    xfs = root.find(s("cellXfs"))
    for index, xf in enumerate(xfs.findall(s("xf")) if xfs is not None else []):
        fid = xf.get("numFmtId", "0")
        if (fid.isdigit() and int(fid) in DATE_FORMAT_IDS) or custom.get(fid):
            dates.add(index)
    return dates


def _number(text: str, date: bool, date1904: bool) -> str:
    try:
        value = float(text)
    except ValueError:
        return text
    if date and 0 <= value < 2_958_466:
        base = datetime(1904, 1, 1) if date1904 else datetime(1899, 12, 30)
        moment = base + timedelta(days=value)
        if value < 1:
            return moment.strftime("%H:%M")
        return moment.strftime("%Y-%m-%d") if abs(value - round(value)) < 1e-9 else moment.strftime("%Y-%m-%d %H:%M")
    return format(value, ".15g")


def _sheet_rows(zf: zipfile.ZipFile, path: str, shared: list[str], dates: set[int], date1904: bool) -> tuple[list[dict[int, str]], bool, str]:
    """Up to MAX_ROWS non-empty rows as {column: text}, whether more rows exist, and the sheet's stated size."""
    rows: list[dict[int, str]] = []
    more = False
    dimension = ""
    parser = ET.XMLPullParser(events=("end",))
    with zf.open(path) as handle:
        first = True
        for _ in range(MAX_SHEET_CHUNKS):
            chunk = handle.read(65536)
            if not chunk:
                break
            if first:
                _check_prolog(chunk, path)
                first = False
            parser.feed(_strict_to_transitional(chunk))
            for _, element in parser.read_events():
                if element.tag == s("dimension"):
                    dimension = element.get("ref", "")
                elif element.tag == s("row"):
                    values: dict[int, str] = {}
                    next_col = 1
                    for cell in element.findall(s("c")):
                        col = _col_index(cell.get("r", "")) or next_col
                        next_col = col + 1
                        kind = cell.get("t", "n")
                        v = cell.find(s("v"))
                        text = v.text if v is not None and v.text is not None else ""
                        if kind == "s":
                            text = shared[int(text)] if text.isdigit() and int(text) < len(shared) else ""
                        elif kind == "inlineStr":
                            inline = cell.find(s("is"))
                            text = "".join(t.text or "" for t in inline.iter(s("t"))) if inline is not None else ""
                        elif kind == "b":
                            text = "TRUE" if text == "1" else "FALSE"
                        elif kind == "n" and text:
                            style = cell.get("s", "0")
                            text = _number(text, style.isdigit() and int(style) in dates, date1904)
                        if text.strip():
                            values[col] = text
                    element.clear()
                    if values:
                        if len(rows) >= MAX_ROWS:
                            more = True
                            break
                        rows.append(values)
            if more:
                break
        else:
            more = True
    return rows, more, dimension


def _grid_table(rows: list[dict[int, str]]) -> tuple[str, int, bool]:
    """A Markdown table from sparse rows, first 30 used columns. Returns (table, columns in use, cut)."""
    used = sorted({col for row in rows for col in row})
    cut = len(used) > MAX_COLS
    used = used[:MAX_COLS]
    grid = [[row.get(col, "") for col in used] for row in rows]
    if grid:
        grid[0] = [value or f"Column {_col_letter(col)}" for value, col in zip(grid[0], used)]
    return md_table(grid), len(used), cut


def _xlsx(data: bytes) -> tuple[str, dict[str, Any], list[str]]:
    zf = _open_zip(data, ".xlsx")
    main = _main_part(zf, "xl/workbook.xml")
    book = _xml(zf, main)
    rels = _rels(zf, main)
    folder = posixpath.dirname(main)
    shared = _shared_strings(zf, _rel_of_type(rels, "/sharedStrings") or posixpath.join(folder, "sharedStrings.xml"))
    dates = _date_styles(zf, _rel_of_type(rels, "/styles") or posixpath.join(folder, "styles.xml"))
    props = book.find(s("workbookPr"))
    date1904 = props is not None and props.get("date1904", "0") in ("1", "true")
    listed = book.find(s("sheets"))
    sections, warnings = [], []
    sheets = 0
    total_rows = 0
    for sheet in (listed.findall(s("sheet")) if listed is not None else []):
        name = sheet.get("name", "Sheet")
        kind, path = rels.get(sheet.get(f"{{{R}}}id", ""), ("", ""))
        if not kind.endswith("/worksheet"):
            warnings.append(f"sheet '{name}' is a chart or dialog sheet and was skipped")
            continue
        if path not in zf.namelist():
            warnings.append(f"sheet '{name}' could not be found in the file")
            continue
        sheets += 1
        rows, more, dimension = _sheet_rows(zf, path, shared, dates, date1904)
        heading = f"## Sheet: {name}" + (" (hidden sheet)" if sheet.get("state") in ("hidden", "veryHidden") else "")
        if not rows:
            sections.append(heading)
            warnings.append(f"sheet '{name}' is empty")
            continue
        total_rows += len(rows)
        table, _, cut = _grid_table(rows)
        notes = []
        if more:
            size = f" (the sheet says its range is {dimension})" if dimension else ""
            notes.append(f"Only the first {MAX_ROWS} rows with values are shown{size}.")
            warnings.append(f"sheet '{name}' was cut to its first {MAX_ROWS} rows")
        if cut:
            notes.append(f"Only the first {MAX_COLS} columns with values are shown.")
            warnings.append(f"sheet '{name}' was cut to its first {MAX_COLS} columns")
        sections.append("\n\n".join([heading, table] + [f"_{note}_" for note in notes]))
    if not sheets:
        raise NotConverted("no worksheets were found in this workbook", "no_text")
    return "\n\n".join(sections), {"sheets": sheets, "rows": total_rows}, warnings


# ---------------------------------------------------------------------------------------------- text, Markdown, CSV
def decode_text(data: bytes) -> str:
    """UTF-8 (with or without a BOM), UTF-16 with a BOM, else Windows-1252 (what older Notepad saved)."""
    encodings = ("utf-16",) if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",)
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("cp1252", errors="replace")


def _text(data: bytes) -> tuple[str, dict[str, Any], list[str]]:
    text = decode_text(data)
    headings = len(re.findall(r"^#{1,6}\s+\S", text, re.M))
    return text, ({"headings": headings} if headings else {}), []


def _csv(data: bytes, name: str = "Table") -> tuple[str, dict[str, Any], list[str]]:
    text = decode_text(data)
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows, more, cut = [], False, False
    for row in csv.reader(io.StringIO(text), dialect):
        if not any(cell.strip() for cell in row):
            continue
        if len(rows) >= MAX_ROWS:
            more = True
            break
        cut = cut or len(row) > MAX_COLS
        rows.append(row[:MAX_COLS])
    warnings, notes = [], []
    if more:
        notes.append(f"_Only the first {MAX_ROWS} rows are shown._")
        warnings.append(f"cut to the first {MAX_ROWS} rows")
    if cut:
        notes.append(f"_Only the first {MAX_COLS} columns are shown._")
        warnings.append(f"cut to the first {MAX_COLS} columns")
    body = "\n\n".join([f"## Table: {name}", md_table(rows)] + notes)
    return body, {"rows": len(rows)}, warnings


# ---------------------------------------------------------------------------------------------- PDF
BULLET_GLYPHS = re.compile(r"^\s*[•●▪◦‣⁃■□]\s*")


def pdf_available() -> str | None:
    """Which PDF text library this Python can import: "pypdf", then "fitz" (PyMuPDF), else None."""
    try:
        import pypdf  # noqa: F401
        return "pypdf"
    except ImportError:
        pass
    try:
        import fitz  # noqa: F401
        return "fitz"
    except ImportError:
        return None


def _pdf_page_text(text: str) -> str:
    lines = []
    for line in (text or "").splitlines():
        line = BULLET_GLYPHS.sub("- ", line).rstrip()
        lines.append(line if line.startswith("- ") else _escape_start(line.strip()))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _pdf(data: bytes) -> tuple[str, dict[str, Any], list[str]]:
    if b"%PDF" not in data[:1024]:
        raise NotConverted("this is not a valid PDF file. It may be damaged or renamed", "damaged")
    library = pdf_available()
    if library is None:
        raise NotConverted(PDF_MISSING, "pdf_converter_missing",
                           "Ask whoever set up this computer to add pypdf, or save the file from Word or PowerPoint as "
                           ".docx or .pptx and upload that instead.")
    pages, total = _pdf_pypdf(data) if library == "pypdf" else _pdf_fitz(data)
    blank = sum(1 for text in pages if len(text.strip()) < 5)
    if pages and blank == len(pages):
        raise NotConverted("no text layer was found. It looks like scanned images, which need OCR (not set up here)", "no_text")
    # a page with no text keeps its heading (so page numbers stay true) and adds nothing to the word count
    sections = [f"## Page {number}\n\n{text}" if text.strip() else f"## Page {number}" for number, text in enumerate(pages, 1)]
    warnings = []
    if blank:
        warnings.append(f"{blank} page{'s' if blank != 1 else ''} had no text (scanned images need OCR)")
    if total > len(pages):
        warnings.append(f"only the first {len(pages)} of {total} pages were converted")
    return "\n\n".join(sections), {"pages": total}, warnings


def _pdf_pypdf(data: bytes) -> tuple[list[str], int]:
    import pypdf
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    reader = pypdf.PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            if not reader.decrypt(""):
                raise NotConverted("the PDF is password protected", "password")
        except NotConverted:
            raise
        except Exception:
            raise NotConverted("the PDF is password protected", "password") from None
    total = len(reader.pages)
    pages = []
    for index in range(min(total, MAX_PDF_PAGES)):
        try:
            pages.append(_pdf_page_text(reader.pages[index].extract_text() or ""))
        except Exception:
            pages.append("")
    return pages, total


def _pdf_fitz(data: bytes) -> tuple[list[str], int]:
    import fitz
    document = fitz.open(stream=data, filetype="pdf")
    if document.needs_pass and not document.authenticate(""):
        raise NotConverted("the PDF is password protected", "password")
    total = document.page_count
    pages = []
    for index in range(min(total, MAX_PDF_PAGES)):
        try:
            pages.append(_pdf_page_text(document[index].get_text("text")))
        except Exception:
            pages.append("")
    return pages, total


CONVERTERS: dict[str, Callable[[bytes, str], tuple[str, dict[str, Any], list[str]]]] = {
    ".docx": lambda data, name: _docx(data), ".pptx": lambda data, name: _pptx(data), ".xlsx": lambda data, name: _xlsx(data),
    ".pdf": lambda data, name: _pdf(data), ".md": lambda data, name: _text(data), ".markdown": lambda data, name: _text(data),
    ".txt": lambda data, name: _text(data), ".csv": lambda data, name: _csv(data, Path(name).stem),
}


# ---------------------------------------------------------------------------------------------- storage beside the original
MD_DIR = "md"


def md_path(folder: Path, name: str) -> Path:
    return folder / MD_DIR / f"{name}.md"


def status_label(summary: dict[str, Any]) -> str:
    """The one line the Question banks tab shows for a file."""
    if summary.get("status") != "converted":
        return "Stored, not converted: " + str(summary.get("reason") or "unknown reason")
    parts = []
    for key, one in (("slides", "slide"), ("pages", "page"), ("sheets", "sheet")):
        if summary.get(key):
            parts.append(f"{summary[key]:,} {one}{'s' if summary[key] != 1 else ''}")
    if not parts and summary.get("headings"):
        parts.append(f"{summary['headings']:,} heading{'s' if summary['headings'] != 1 else ''}")
    parts.append(f"{summary.get('words', 0):,} word{'s' if summary.get('words', 0) != 1 else ''}")
    return "Converted to Markdown: " + ", ".join(parts)


def summarize(name: str, result: dict[str, Any]) -> dict[str, Any]:
    meta = result.get("meta", {})
    summary: dict[str, Any] = {"status": result["status"], "converter": CONVERTER_VERSION,
                               "converted_at": meta.get("converted_at") or now()}
    if result["ok"]:
        summary["file"] = f"{MD_DIR}/{name}.md"
        for key in ("words", "pages", "slides", "sheets", "rows", "headings"):
            if key in meta:
                summary[key] = meta[key]
        summary["warnings"] = list(meta.get("warnings", []))[:8]
    else:
        summary.update({"reason": result.get("reason", ""), "code": result.get("code", ""), "hint": result.get("hint", ""),
                        "warnings": []})
    summary["label"] = status_label(summary)
    return summary


def convert_and_save(folder: Path, name: str, data: bytes | None = None) -> dict[str, Any]:
    """Convert one stored material and write md/<name>.md next to it. Returns the row's `markdown` summary."""
    target = md_path(folder, name)
    try:
        if data is None:
            data = (folder / name).read_bytes()
    except OSError:
        result = {"ok": False, "status": "not_converted", "meta": {}, "reason": "the stored file is missing", "code": "missing"}
    else:
        result = to_markdown(name, data)
    if result["ok"]:
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(target.name + ".tmp")
        temp.write_text(result["markdown"], encoding="utf-8")
        os.replace(temp, target)
    elif target.exists():
        target.unlink()  # an older conversion of a file that was replaced must not be drafted from
    return summarize(name, result)


def _needs_conversion(folder: Path, row: dict[str, Any], pdf_ready: bool) -> bool:
    summary = row.get("markdown")
    if not isinstance(summary, dict) or summary.get("converter", 0) < CONVERTER_VERSION:
        return True
    if summary.get("status") == "converted":
        return not (folder / summary.get("file", "")).is_file()
    return summary.get("code") == "pdf_converter_missing" and pdf_ready


def ensure_index(folder: Path, rows: list[dict[str, Any]], lock: Any = None) -> list[dict[str, Any]]:
    """Convert anything listed but not yet converted (files uploaded before the converter existed, a missing
    .md, a PDF waiting for a converter that is now installed). Rewrites index.json only when something changed."""
    pdf_ready = pdf_available() is not None
    if not any(_needs_conversion(folder, row, pdf_ready) for row in rows if isinstance(row, dict) and row.get("name")):
        return rows
    if lock is None:
        return _ensure(folder, rows, pdf_ready)
    with lock:
        return _ensure(folder, rows, pdf_ready)


def _ensure(folder: Path, rows: list[dict[str, Any]], pdf_ready: bool) -> list[dict[str, Any]]:
    changed = False
    for row in rows:
        if isinstance(row, dict) and row.get("name") and _needs_conversion(folder, row, pdf_ready):
            row["markdown"] = convert_and_save(folder, row["name"])
            row["status"] = row["markdown"]["label"]
            changed = True
    if changed:
        write_index(folder, rows)
    return rows


def write_index(folder: Path, rows: list[dict[str, Any]]) -> None:
    temp = folder / "index.json.tmp"
    temp.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    os.replace(temp, folder / "index.json")


def reconvert(folder: Path, rows: list[dict[str, Any]], name: str | None = None) -> list[dict[str, Any]]:
    """Convert one material again (or all of them when `name` is empty) and save the index."""
    if name and not any(row.get("name") == name for row in rows):
        raise FileNotFoundError(name)
    for row in rows:
        if row.get("name") and (not name or row["name"] == name):
            row["markdown"] = convert_and_save(folder, row["name"])
            row["status"] = row["markdown"]["label"]
    write_index(folder, rows)
    return rows


def read_markdown(folder: Path, row: dict[str, Any]) -> dict[str, Any]:
    """One material's Markdown for the View Markdown panel (capped), with its summary."""
    summary = row.get("markdown") or {}
    if summary.get("status") != "converted":
        return {"name": row["name"], "markdown": summary, "text": "", "truncated": False}
    path = (folder / summary.get("file", "")).resolve()
    if not path.is_relative_to((folder / MD_DIR).resolve()) or not path.is_file():
        raise FileNotFoundError(row["name"])
    text = path.read_text(encoding="utf-8")
    return {"name": row["name"], "markdown": summary, "text": text[:MAX_VIEW_CHARS], "truncated": len(text) > MAX_VIEW_CHARS}
