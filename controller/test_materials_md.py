"""Checks for the materials converter and question drafting: python controller/test_materials_md.py

No model and no network: the model is a fake route. Every fixture is an invented sample course
("CIS 999 Intro to Widgets") built in memory from hand-written minimal Office Open XML.

Scope, 30 unittest cases: ConverterTests (materials_md.py: Word, PowerPoint, Excel, text, Markdown,
CSV, PDF, the not-converted cases and storage), DraftingTests (question_drafts.py: sections, scoring,
settings, the reply validator, duplicates, accept and reject), WiringTests (catalog.py, interview.py
bank saving, materials_routes.py and the real gateway.Handler served on an ephemeral loopback port,
all against a temporary root folder) and ClipTests (word-safe clipping). Its temporary folders
(sf-*) go under the system temp folder and are removed afterwards. Run it under both environments:
    gateway-venv/Scripts/python.exe controller/test_materials_md.py
    upstream/.venv/Scripts/python.exe controller/test_materials_md.py
"""

from __future__ import annotations

import io
import json
import re
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import materials_md  # noqa: E402
import question_drafts as qd  # noqa: E402

REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
WNS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="' + REL + '"'
PNS = ('xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
       'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="' + REL + '"')
SNS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="' + REL + '"'
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def rels(*items: tuple[str, str, str]) -> str:
    body = "".join(f'<Relationship Id="{i}" Type="{REL}/{t}" Target="{target}"'
                   + (' TargetMode="External"' if target.startswith("http") else "") + "/>" for i, t, target in items)
    return f'{HEAD}<Relationships xmlns="{PKG}">{body}</Relationships>'


def zipped(parts: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, text in parts.items():
            zf.writestr(name, text)
    return out.getvalue()


# ------------------------------------------------------------------------------------------ Word
def _p(text: str, style: str | None = None, num: tuple[int, int] | None = None, bold: bool = False) -> str:
    ppr = ""
    if style or num:
        ppr = "<w:pPr>" + (f'<w:pStyle w:val="{style}"/>' if style else "") + (
            f'<w:numPr><w:ilvl w:val="{num[1]}"/><w:numId w:val="{num[0]}"/></w:numPr>' if num else "") + "</w:pPr>"
    rpr = "<w:rPr><w:b/></w:rPr>" if bold else ""
    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _cell(text: str) -> str:
    return f"<w:tc><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>"


def build_docx(document_prefix: str = "") -> bytes:
    styles = (f"{HEAD}<w:styles {WNS}>"
              '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/></w:style>'
              '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
              '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Heading1"/></w:style>'
              '<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/></w:style>'
              '<w:style w:type="paragraph" w:styleId="ListBullet"><w:name w:val="List Bullet"/></w:style>'
              '<w:style w:type="paragraph" w:styleId="TOC1"><w:name w:val="toc 1"/></w:style>'
              "</w:styles>")
    numbering = (f"{HEAD}<w:numbering {WNS}>"
                 '<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/></w:lvl>'
                 '<w:lvl w:ilvl="1"><w:numFmt w:val="bullet"/></w:lvl></w:abstractNum>'
                 '<w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:numFmt w:val="decimal"/></w:lvl></w:abstractNum>'
                 '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num><w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>'
                 "</w:numbering>")
    body = "".join([
        _p("Gear ratios ..... 2", "TOC1"),
        _p("CIS 999 Intro to Widgets", "Title"),
        _p("Learning objectives", "Heading1", bold=True),
        _p("Explain how a gear ratio changes widget torque.", "ListParagraph", (2, 0)),
        _p("Compare spring widgets and lever widgets.", "ListParagraph", (2, 0)),
        _p("Gear ratios", "Heading1"),
        '<w:p><w:r><w:t xml:space="preserve">A </w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>gear ratio</w:t></w:r>'
        '<w:r><w:t xml:space="preserve"> is the teeth on the driven gear divided by the teeth on the driver.</w:t></w:r>'
        '<w:del><w:r><w:delText>DELETED TEXT</w:delText></w:r></w:del>'
        '<w:r><w:rPr><w:b w:val="0"/></w:rPr><w:t xml:space="preserve"> Not bold.</w:t></w:r></w:p>',
        _p("Choosing a ratio", "Heading2"),
        _p("Higher ratio: more torque", num=(1, 0)),
        _p("Lower output speed", num=(1, 1)),
        _p("Style bullet item", "ListBullet"),
        "<w:tbl><w:tr>" + _cell("Widget") + _cell("Ratio") + _cell("Use") + "</w:tr><w:tr>" + _cell("Spinner") + _cell("3:1")
        + _cell("Toys|Games") + "</w:tr></w:tbl>",
        '<w:p><w:hyperlink r:id="rId9"><w:r><w:t>Widget standards page</w:t></w:r></w:hyperlink></w:p>',
        _p("# not a heading"),
        "<w:sectPr/>",
    ])
    document = f"{HEAD}{document_prefix}<w:document {WNS}><w:body>{body}</w:body></w:document>"
    app = (f'{HEAD}<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
           "<Pages>2</Pages></Properties>")
    return zipped({
        "_rels/.rels": rels(("rId1", "officeDocument", "word/document.xml")),
        "word/document.xml": document,
        "word/_rels/document.xml.rels": rels(("rId1", "styles", "styles.xml"), ("rId2", "numbering", "numbering.xml"),
                                             ("rId9", "hyperlink", "http://example.invalid/widgets")),
        "word/styles.xml": styles, "word/numbering.xml": numbering, "docProps/app.xml": app,
    })


# ------------------------------------------------------------------------------------------ PowerPoint
def _sp(ph: str | None, paragraphs: str, name: str = "Shape") -> str:
    holder = f"<p:ph {ph}/>" if ph else ""
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="{name}"/><p:cNvSpPr/><p:nvPr>{holder}</p:nvPr></p:nvSpPr><p:spPr/>'
            f"<p:txBody><a:bodyPr/>{paragraphs}</p:txBody></p:sp>")


def _ap(text: str, level: int = 0, bold_lead: str = "") -> str:
    ppr = f'<a:pPr lvl="{level}"/>' if level else ""
    lead = f'<a:r><a:rPr b="1"/><a:t>{bold_lead}</a:t></a:r>' if bold_lead else ""
    return f"<a:p>{ppr}{lead}<a:r><a:t>{text}</a:t></a:r></a:p>"


def _atc(text: str) -> str:
    return f"<a:tc><a:txBody><a:bodyPr/><a:p><a:r><a:t>{text}</a:t></a:r></a:p></a:txBody></a:tc>"


def build_pptx() -> bytes:
    tree_head = '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
    table = ('<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="5" name="Table"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
             '<p:xfrm/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table"><a:tbl>'
             f'<a:tr h="1">{_atc("Hazard")}{_atc("Control")}</a:tr><a:tr h="1">{_atc("Pinch point")}{_atc("Guard")}</a:tr>'
             "</a:tbl></a:graphicData></a:graphic></p:graphicFrame>")
    picture = '<p:pic><p:nvPicPr><p:cNvPr id="6" name="Picture"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr><p:blipFill/><p:spPr/></p:pic>'
    slide1 = (f"{HEAD}<p:sld {PNS}><p:cSld><p:spTree>{tree_head}"
              + _sp('type="title"', _ap("Widget safety"), "Title 1")
              + _sp('idx="1"', _ap(" protect your eyes from flying sprockets", bold_lead="Goggles") + _ap("Wear them every time", 1))
              + _sp('type="sldNum"', '<a:p><a:fld type="slidenum"><a:t>1</a:t></a:fld></a:p>')
              + table + picture + "</p:spTree></p:cSld></p:sld>")
    slide2 = (f'{HEAD}<p:sld {PNS} show="0"><p:cSld><p:spTree>{tree_head}' + _sp(None, _ap("Spare slide about sprocket wear"))
              + "</p:spTree></p:cSld></p:sld>")
    notes = (f"{HEAD}<p:notes {PNS}><p:cSld><p:spTree>{tree_head}"
             '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image"/><p:cNvSpPr/><p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>'
             + _sp('type="body" idx="1"', _ap("Remind the class that goggles are required."), "Notes")
             + "</p:spTree></p:cSld></p:notes>")
    presentation = (f'{HEAD}<p:presentation {PNS}><p:sldIdLst><p:sldId id="256" r:id="rId2"/><p:sldId id="257" r:id="rId3"/>'
                    "</p:sldIdLst></p:presentation>")
    return zipped({
        "_rels/.rels": rels(("rId1", "officeDocument", "ppt/presentation.xml")),
        "ppt/presentation.xml": presentation,
        "ppt/_rels/presentation.xml.rels": rels(("rId2", "slide", "slides/slide1.xml"), ("rId3", "slide", "slides/slide2.xml")),
        "ppt/slides/slide1.xml": slide1, "ppt/slides/slide2.xml": slide2,
        "ppt/slides/_rels/slide1.xml.rels": rels(("rId1", "notesSlide", "../notesSlides/notesSlide1.xml")),
        "ppt/notesSlides/notesSlide1.xml": notes,
    })


# ------------------------------------------------------------------------------------------ Excel
def build_xlsx(big_rows: int = 250) -> bytes:
    shared = (f"{HEAD}<sst {SNS}><si><t>Part</t></si><si><t>Cost</t></si><si><t>Sprocket</t></si>"
              "<si><r><t>Wid</t></r><r><rPr><b/></rPr><t>get</t></r></si><si><t>Added</t></si></sst>")
    styles = f'{HEAD}<styleSheet {SNS}><cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>'
    sheet1 = (f'{HEAD}<worksheet {SNS}><dimension ref="A1:E4"/><sheetData>'
              '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>4</v></c></row>'
              '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>4.5</v></c><c r="C2" s="1"><v>46000</v></c></row>'
              '<row r="3"><c r="A3" t="s"><v>3</v></c><c r="B3" t="b"><v>1</v></c><c r="C3" t="inlineStr"><is><t>n/a</t></is></c></row>'
              '<row r="4"><c r="E4"><v>0.30000000000000004</v></c></row>'
              "</sheetData></worksheet>")
    rows = "".join(f'<row r="{i}"><c r="A{i}"><v>{i}</v></c><c r="B{i}" t="inlineStr"><is><t>entry {i}</t></is></c></row>'
                   for i in range(1, big_rows + 1))
    sheet2 = f'{HEAD}<worksheet {SNS}><dimension ref="A1:B{big_rows}"/><sheetData>{rows}</sheetData></worksheet>'
    workbook = (f'{HEAD}<workbook {SNS}><sheets><sheet name="Parts" sheetId="1" r:id="rId1"/>'
                '<sheet name="Log" sheetId="2" r:id="rId2" state="hidden"/></sheets></workbook>')
    return zipped({
        "_rels/.rels": rels(("rId1", "officeDocument", "xl/workbook.xml")),
        "xl/workbook.xml": workbook,
        "xl/_rels/workbook.xml.rels": rels(("rId1", "worksheet", "worksheets/sheet1.xml"), ("rId2", "worksheet", "worksheets/sheet2.xml"),
                                           ("rId3", "sharedStrings", "sharedStrings.xml"), ("rId4", "styles", "styles.xml")),
        "xl/sharedStrings.xml": shared, "xl/styles.xml": styles,
        "xl/worksheets/sheet1.xml": sheet1, "xl/worksheets/sheet2.xml": sheet2,
    })


# ------------------------------------------------------------------------------------------ PDF (hand-built, Helvetica text)
def build_pdf(pages: list[list[str]]) -> bytes:
    def esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").replace("\u2022", "\\225")  # WinAnsi bullet
    count = len(pages)
    font = 3 + 2 * count
    objects = {1: "<< /Type /Catalog /Pages 2 0 R >>",
               2: f"<< /Type /Pages /Kids [{' '.join(f'{3 + 2 * i} 0 R' for i in range(count))}] /Count {count} >>",
               font: "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"}
    for i, lines in enumerate(pages):
        stream = "BT /F1 14 Tf 72 720 Td 18 TL " + " ".join(f"({esc(line)}) Tj T*" for line in lines) + " ET"
        objects[3 + 2 * i] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + 2 * i} 0 R "
                              f"/Resources << /Font << /F1 {font} 0 R >> >> >>")
        objects[4 + 2 * i] = f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"
    out = b"%PDF-1.4\n"
    offsets = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += f"{number} 0 obj\n{objects[number]}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offsets[n]:010d} 00000 n \n".encode() for n in sorted(objects))
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


SAMPLE_NOTES_MD = """# Week 3: Widget maintenance

## Learning objectives

- Describe the three stages of a widget inspection.
- Explain why sprockets wear faster than springs.

## Inspection stages

1. First, power down the widget and remove the guard.
2. Then check each sprocket for worn teeth.
3. Finally, test the spring tension with a gauge.

## Springs versus levers

A **spring widget** stores energy in a coil, whereas a **lever widget** multiplies force around a pivot.
The main difference is that springs return energy over time while levers act at once.
"""


# ------------------------------------------------------------------------------------------ fake model
class FakeRoute:
    """Stands in for model_route.ChatRoute. Answers each [S#] in the prompt the way a well-behaved model would: one
    question per section, built from that section's own words, so the same section always gets the same question."""

    def __init__(self, fail: bool = False, truncate_first: bool = False, bad_first: bool = False) -> None:
        self.fail, self.truncate_first, self.bad_first = fail, truncate_first, bad_first
        self.calls: list[dict] = []

    def chat(self, body, timeout, assist_timeout=None):
        self.calls.append(body)
        if self.fail:
            raise urllib.error.URLError("connection refused")
        assert body["options"]["num_predict"] <= qd.ASSIST_CAP
        prompt = body["messages"][-1]["content"]
        items = []
        for sid, kind, level, excerpt in re.findall(r"^\[(S\d+)\] type: (\w+) \(.*?\)\. difficulty: (\w+) \(.*\n(.*)", prompt, re.M):
            words = re.findall(r"[A-Za-z][A-Za-z']+", excerpt)
            items.append({"section": sid, "type": kind, "difficulty": level,
                          "question": f"Can you explain {' '.join(words[:7]).lower()}?",
                          "follow_up": "Can you give one concrete example from class?",
                          "strong_answer": [" ".join(words[:5]), " ".join(words[5:10]) or " ".join(words[1:6])]})
        content = json.dumps({"questions": items}, indent=2)
        if len(self.calls) == 1 and self.bad_first:
            content = "Sure! Here are some questions for you."
        elif len(self.calls) == 1 and self.truncate_first:
            content = content[: len(content) - 40]
        return {"message": {"content": content}}, "fake-host"


def sample_rows(folder: Path) -> list[dict]:
    """Store the sample materials in `folder` the way Catalog.store_material does, and return index rows."""
    files = {"CIS 999 Widgets Notes.docx": build_docx(), "CIS 999 Widget Safety.pptx": build_pptx(),
             "CIS 999 Parts List.xlsx": build_xlsx(12), "Week 3 Maintenance.md": SAMPLE_NOTES_MD.encode()}
    rows = []
    for name, data in files.items():
        (folder / name).write_bytes(data)
        summary = materials_md.convert_and_save(folder, name, data)
        rows.append({"name": name, "kind": materials_md.KINDS[Path(name).suffix.lower()], "bytes": len(data),
                     "status": summary["label"], "markdown": summary})
    return rows


# ================================================================================================= tests
class ConverterTests(unittest.TestCase):
    def test_docx(self):
        result = materials_md.to_markdown("CIS 999 Widgets Notes.docx", build_docx())
        self.assertTrue(result["ok"], result.get("reason"))
        md = result["markdown"]
        body = materials_md.strip_front_matter(md)
        for line in ["# CIS 999 Intro to Widgets", "# Learning objectives", "1. Explain how a gear ratio changes widget torque.\n"
                     "2. Compare spring widgets and lever widgets.", "# Gear ratios",
                     "A **gear ratio** is the teeth on the driven gear divided by the teeth on the driver. Not bold.",
                     "## Choosing a ratio\n\n- Higher ratio: more torque\n    - Lower output speed\n- Style bullet item",
                     "| Widget | Ratio | Use |\n|---|---|---|\n| Spinner | 3:1 | Toys\\|Games |", "Widget standards page",
                     "\\# not a heading"]:
            self.assertIn(line, body)
        self.assertNotIn("DELETED TEXT", md)
        self.assertNotIn(".....", md)  # table of contents skipped
        self.assertEqual(result["meta"]["pages"], 2)
        self.assertIn("the table of contents was skipped", result["meta"]["warnings"])
        self.assertTrue(md.startswith('---\nsource: "CIS 999 Widgets Notes.docx"\nkind: Word\nconverted_at: '))
        self.assertIn(f"words: {result['meta']['words']}\n", md)

    def test_pptx(self):
        result = materials_md.to_markdown("deck.pptx", build_pptx())
        self.assertTrue(result["ok"], result.get("reason"))
        body = materials_md.strip_front_matter(result["markdown"])
        self.assertIn("## Slide 1: Widget safety\n\n- **Goggles** protect your eyes from flying sprockets\n    - Wear them every time", body)
        self.assertIn("| Hazard | Control |\n|---|---|\n| Pinch point | Guard |", body)
        self.assertIn("> Notes: Remind the class that goggles are required.", body)
        self.assertIn("## Slide 2 (hidden slide)\n\n- Spare slide about sprocket wear", body)
        self.assertLess(body.index("Slide 1"), body.index("Slide 2"))
        self.assertNotRegex(body, r"(?m)^- 1$")  # the slide-number placeholder is skipped
        self.assertEqual(result["meta"]["slides"], 2)
        self.assertTrue(any("picture" in w for w in result["meta"]["warnings"]))

    def test_xlsx(self):
        result = materials_md.to_markdown("parts.xlsx", build_xlsx(250))
        self.assertTrue(result["ok"], result.get("reason"))
        body = materials_md.strip_front_matter(result["markdown"])
        date = (datetime(1899, 12, 30) + timedelta(days=46000)).strftime("%Y-%m-%d")
        self.assertIn("## Sheet: Parts\n\n| Part | Cost | Added | Column E |\n|---|---|---|---|", body)
        self.assertIn(f"| Sprocket | 4.5 | {date} |  |", body)
        self.assertIn("| Widget | TRUE | n/a |  |", body)
        self.assertIn("|  |  |  | 0.3 |", body)
        self.assertIn("## Sheet: Log (hidden sheet)", body)
        self.assertIn("| 200 | entry 200 |", body)
        self.assertNotIn("entry 201", body)
        self.assertIn("_Only the first 200 rows with values are shown (the sheet says its range is A1:B250)._", body)
        self.assertEqual(result["meta"]["sheets"], 2)
        self.assertTrue(any("first 200 rows" in w for w in result["meta"]["warnings"]))

    def test_text_markdown_csv(self):
        md = materials_md.to_markdown("notes.md", SAMPLE_NOTES_MD.encode())
        self.assertTrue(md["ok"])
        self.assertIn("## Inspection stages", md["markdown"])
        self.assertEqual(md["meta"]["kind"], "Markdown")
        txt = materials_md.to_markdown("notes.txt", "Widgets spin.\r\nSprockets wear.".encode("utf-16"))
        self.assertTrue(txt["ok"])
        self.assertIn("Widgets spin.\nSprockets wear.", txt["markdown"])
        csv_result = materials_md.to_markdown("glossary.csv", b"Term,Meaning\nTorque,Turning force\n\"Gear, idler\",Changes direction\n")
        self.assertTrue(csv_result["ok"])
        self.assertIn("## Table: glossary\n\n| Term | Meaning |\n|---|---|\n| Torque | Turning force |\n| Gear, idler | Changes direction |",
                      csv_result["markdown"])

    def test_pdf_without_converter(self):
        original = materials_md.pdf_available
        materials_md.pdf_available = lambda: None
        try:
            result = materials_md.to_markdown("slides.pdf", build_pdf([["Widgets store torque"]]))
        finally:
            materials_md.pdf_available = original
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "the PDF converter is not installed on this computer")
        summary = materials_md.summarize("slides.pdf", result)
        self.assertEqual(summary["label"], "Stored, not converted: the PDF converter is not installed on this computer")
        self.assertEqual(summary["code"], "pdf_converter_missing")

    def test_pdf_with_converter(self):
        """Real text extraction (pypdf in upstream/.venv since 2026-09-29). Skips only on a machine without a PDF library."""
        if materials_md.pdf_available() is None:
            self.skipTest("no PDF library in this Python; the not-installed fallback is covered above")
        data = build_pdf([["Widget torque basics", "Sprockets wear out over time"], [], ["• Check the guard first"]])
        result = materials_md.to_markdown("CIS 999 Widgets Handout.pdf", data)
        self.assertTrue(result["ok"], result.get("reason"))
        body = materials_md.strip_front_matter(result["markdown"])
        self.assertTrue(body.startswith("## Page 1\n\nWidget torque basics"))
        self.assertIn("Sprockets wear out over time", body)
        self.assertIn("## Page 2\n\n## Page 3\n\n- Check the guard first", body)  # blank page kept, bullet glyph becomes a list item
        self.assertEqual(result["meta"]["pages"], 3)
        self.assertEqual(result["meta"]["words"], 12)  # 3 + 5 + 4: the blank page adds nothing
        self.assertIn("1 page had no text (scanned images need OCR)", result["meta"]["warnings"])
        self.assertIn("pages: 3\n", result["markdown"])
        self.assertEqual(materials_md.summarize("h.pdf", result)["label"], "Converted to Markdown: 3 pages, 12 words")
        sections = qd.split_sections(result["markdown"], "CIS 999 Widgets Handout.pdf", "PDF")
        self.assertEqual([s["where"] for s in sections], ["Page 1", "Page 3"])
        scanned = materials_md.to_markdown("scan.pdf", build_pdf([[], []]))
        self.assertEqual((scanned["status"], scanned["code"]), ("not_converted", "no_text"))
        self.assertIn("OCR", scanned["reason"])

    def test_pdf_waiting_for_converter_converts_once_installed(self):
        folder = Path(tempfile.mkdtemp(prefix="sf-pdf-"))
        original = materials_md.pdf_available
        try:
            data = build_pdf([["Widget torque basics"]])
            (folder / "handout.pdf").write_bytes(data)
            materials_md.pdf_available = lambda: None
            waiting = materials_md.convert_and_save(folder, "handout.pdf", data)
            self.assertEqual(waiting["code"], "pdf_converter_missing")
            rows = [{"name": "handout.pdf", "kind": "PDF", "markdown": waiting, "status": waiting["label"]}]
            self.assertEqual(materials_md.ensure_index(folder, rows)[0]["markdown"]["status"], "not_converted")  # still missing: no retry
            materials_md.pdf_available = original
            if original() is None:
                self.skipTest("no PDF library in this Python")
            listed = materials_md.ensure_index(folder, rows)
            self.assertEqual(listed[0]["markdown"]["status"], "converted")  # retried on listing once a converter exists
            self.assertTrue((folder / "md" / "handout.pdf.md").is_file())
        finally:
            materials_md.pdf_available = original
            shutil.rmtree(folder, ignore_errors=True)

    def test_docx_bold_lines_as_headings(self):
        body = (_p("Use cases", bold=True) + _p("A use case describes one goal an actor reaches with the widget system.")
                + _p("This sentence is bold but it is a sentence.", bold=True) + _p("Actors?", bold=True)
                + _p("People or systems outside the widget system."))
        data = zipped({"word/document.xml": f"{HEAD}<w:document {WNS}><w:body>{body}</w:body></w:document>"})
        result = materials_md.to_markdown("plain.docx", data)
        self.assertTrue(result["ok"], result.get("reason"))
        text = materials_md.strip_front_matter(result["markdown"])
        self.assertIn("## Use cases\n\nA use case describes", text)
        self.assertIn("**This sentence is bold but it is a sentence.**", text)
        self.assertIn("## Actors?\n\nPeople or systems", text)
        self.assertIn("2 short bold lines were read as headings (the file uses no heading styles)", result["meta"]["warnings"])
        styled = materials_md.to_markdown("styled.docx", build_docx())
        self.assertFalse(any("bold line" in w for w in styled["meta"]["warnings"]))

    def test_not_converted_cases(self):
        legacy = materials_md.to_markdown("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100)
        self.assertEqual(legacy["code"], "legacy_format")
        self.assertIn("Word Document (.docx)", legacy["reason"])
        self.assertIn("(.pptx)", materials_md.to_markdown("old.ppt", b"x")["reason"])
        self.assertIn("(.xlsx)", materials_md.to_markdown("old.xls", b"x")["reason"])
        self.assertEqual(materials_md.to_markdown("broken.docx", b"not a zip at all")["code"], "damaged")
        self.assertEqual(materials_md.to_markdown("locked.docx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100)["code"],
                         "password_or_legacy")
        unsafe = materials_md.to_markdown("dtd.docx", build_docx('<!DOCTYPE w:document [<!ENTITY x "boom">]>'))
        self.assertEqual(unsafe["code"], "unsafe")
        self.assertEqual(materials_md.to_markdown("empty.txt", b"   \n  ")["code"], "no_text")
        self.assertEqual(materials_md.to_markdown("scan.pdf", b"hello")["code"], "damaged")

    def test_storage_and_lazy_listing(self):
        folder = Path(tempfile.mkdtemp(prefix="sf-md-"))
        try:
            (folder / "old.pptx").write_bytes(build_pptx())
            (folder / "gone.docx").write_bytes(b"")
            (folder / "gone.docx").unlink()
            rows = [{"name": "old.pptx", "kind": "PowerPoint", "status": "Stored on this computer."}, {"name": "gone.docx", "kind": "Word"}]
            (folder / "index.json").write_text(json.dumps(rows), encoding="utf-8")
            listed = materials_md.ensure_index(folder, json.loads((folder / "index.json").read_text()), threading.RLock())
            self.assertEqual(listed[0]["markdown"]["status"], "converted")
            self.assertEqual(listed[0]["status"], "Converted to Markdown: 2 slides, " + f"{listed[0]['markdown']['words']} words")
            self.assertTrue((folder / "md" / "old.pptx.md").is_file())
            self.assertEqual(listed[1]["markdown"]["reason"], "the stored file is missing")
            saved = json.loads((folder / "index.json").read_text())
            self.assertIn("markdown", saved[0])
            again = materials_md.ensure_index(folder, saved)
            self.assertEqual(again, saved)  # nothing left to convert, nothing rewritten
            view = materials_md.read_markdown(folder, saved[0])
            self.assertIn("## Slide 1: Widget safety", view["text"])
            materials_md.reconvert(folder, saved, "old.pptx")
            with self.assertRaises(FileNotFoundError):
                materials_md.reconvert(folder, saved, "nope.pptx")
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_labels(self):
        self.assertEqual(materials_md.status_label({"status": "converted", "slides": 12, "words": 1840}),
                         "Converted to Markdown: 12 slides, 1,840 words")
        self.assertEqual(materials_md.status_label({"status": "converted", "pages": 1, "words": 1}), "Converted to Markdown: 1 page, 1 word")


class DraftingTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="sf-draft-"))
        self.rows = sample_rows(self.folder)

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def sections(self):
        out = []
        for row in self.rows:
            out += qd.split_sections(materials_md.md_path(self.folder, row["name"]).read_text(encoding="utf-8"), row["name"], row["kind"])
        return out

    def test_split_sections(self):
        sections = self.sections()
        wheres = [s["where"] for s in sections]
        self.assertIn("Gear ratios", wheres)
        self.assertIn("Gear ratios > Choosing a ratio", wheres)
        self.assertIn("Slide 1: Widget safety", wheres)
        self.assertIn("Sheet: Parts", wheres)
        self.assertIn("Week 3: Widget maintenance > Inspection stages", wheres)
        slide = next(s for s in sections if s["where"] == "Slide 1: Widget safety")
        self.assertEqual(slide["topic"], "Widget safety")
        self.assertEqual(slide["heading_kind"], "slide")
        self.assertFalse(any(s["words"] == 0 for s in sections))
        long_text = "# Big\n\n" + "\n\n".join(" ".join(["widget"] * 100) for _ in range(6))
        parts = qd.split_sections(long_text, "big.md", "Markdown")
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(p["words"] <= qd.CHUNK_WORDS + 100 for p in parts))
        self.assertEqual(parts[1]["where"], "Big (part 2)")

    def test_scoring_signals_focus_and_avoid(self):
        settings = qd.normalize_settings({})
        scored = [qd.score_section(s, settings, []) for s in self.sections()]
        objectives = next(s for s in scored if s["where"].endswith("> Learning objectives") and s["file"].endswith(".md"))
        self.assertIn("reads like a learning objective", objectives["why"])
        gears = next(s for s in scored if s["where"] == "Gear ratios")
        self.assertIn("gear ratio", gears["bold"])
        focus = qd.normalize_settings({"focus": "sprocket", "avoid": "safety", "count": 3})
        scored = [qd.score_section(s, focus, []) for s in self.sections()]
        picked = qd.pick_candidates(scored, focus)
        self.assertTrue(picked[0]["focus_hits"])
        self.assertFalse(any("Widget safety" in p["where"] for p in picked))
        self.assertTrue(next(s for s in scored if s["where"] == "Slide 1: Widget safety")["excluded"])
        covered = qd.score_section(gears, settings, ["Explain what a gear ratio does to torque."])
        self.assertTrue(covered["covered"])

    def test_plan_and_settings(self):
        self.assertEqual(qd._split_levels(5, qd.MIXES["balanced"]["split"]), ["intro", "intro", "core", "core", "stretch"])
        self.assertEqual(len(qd._split_levels(7, qd.MIXES["harder"]["split"])), 7)
        settings = qd.normalize_settings({"count": 99, "types": ["compare", "bogus"], "identify": ["tables"], "focus": "gears; gears, levers",
                                          "difficulty": "nope", "follow_up": 0})
        self.assertEqual(settings["count"], qd.MAX_COUNT)
        self.assertEqual(settings["types"], ["compare"])
        self.assertEqual(settings["focus"], ["gears", "levers"])
        self.assertEqual(settings["difficulty"], "balanced")
        self.assertFalse(settings["follow_up"])
        self.assertEqual(qd.per_call(qd.DEFAULTS), 1)
        self.assertEqual(qd.per_call({"follow_up": False, "strong_points": False}), 3)
        saved = qd.save_settings(self.folder, {"count": 4, "skip_materials": ["CIS 999 Parts List.xlsx"]})
        self.assertEqual(qd.load_settings(self.folder)["count"], 4)
        self.assertEqual(saved["skip_materials"], ["CIS 999 Parts List.xlsx"])
        chosen = qd.normalize_settings({"count": 5})
        scored = [qd.score_section(s, chosen, []) for s in self.sections()]
        planned = qd.plan(qd.pick_candidates(scored, chosen), chosen)
        self.assertGreaterEqual(len({c["type"] for c in planned}), 3)  # spread across the chosen types
        self.assertEqual(sorted(c["difficulty"] for c in planned), ["core", "core", "intro", "intro", "stretch"])

    def test_validator(self):
        batch = {"S1": {"type": "explain", "difficulty": "core", "text": "Torque is a turning force. The gear ratio links speed and torque."},
                 "S2": {"type": "define", "difficulty": "intro", "text": "A sprocket is a toothed wheel that drives a chain."}}
        settings = qd.normalize_settings({})
        good = json.dumps({"questions": [
            {"section": "S1", "type": "explain", "difficulty": "core", "question": f"Explain torque {qd.EM_DASH} and why does it matter?",
             "follow_up": "What happens when the ratio doubles?",
             "strong_answer": ["turning force", "ratio links speed and torque", "visual inspection finds hidden defects"]},
            {"section": "[S2]", "type": "weird", "question": "What is a sprocket, in your own words?"}]})
        drafts, problems = qd.validate_drafts(good, batch, settings)
        self.assertEqual(len(drafts), 2, problems)
        self.assertEqual(drafts[0]["strong_points"], ["turning force", "ratio links speed and torque"])  # the invented point is dropped
        self.assertIn("a strong-answer point was not in the material", problems)
        unrelated = json.dumps({"questions": [{"section": "S2", "question": "What is the capital city of France today?"}]})
        self.assertEqual(qd.validate_drafts(unrelated, {"S2": batch["S2"]}, settings)[0], [])
        self.assertEqual(qd.schema_for(["S1", "S2"], settings)["properties"]["questions"]["maxItems"], 2)
        self.assertIn("strong_answer", qd.schema_for(["S1"], settings)["properties"]["questions"]["items"]["required"])
        self.assertNotIn("strong_answer", qd.schema_for(["S1"], qd.normalize_settings({"strong_points": False}))
                         ["properties"]["questions"]["items"]["properties"])
        self.assertNotIn(qd.EM_DASH, drafts[0]["question"])
        self.assertEqual(drafts[0]["question"], "Explain torque, and why does it matter?")
        self.assertEqual(drafts[1]["type"], "define")  # unknown type falls back to the planned one
        self.assertEqual(drafts[1]["section"], "S2")
        self.assertEqual(qd.validate_drafts("Sure, here you go!", batch, settings)[0], [])
        cut = '{"questions": [{"section": "S1", "question": "What does a gear ratio change in a widget?"}, {"section": "S2", "question": "Expl'
        drafts, _ = qd.validate_drafts(cut, batch, settings)
        self.assertEqual([d["section"] for d in drafts], ["S1"])
        bad = json.dumps({"questions": [{"section": "S9", "question": "What is a widget made of today?"},
                                        {"section": "S1", "question": "Gear ratios are important for widgets."},
                                        {"section": "S2", "question": "Why?"}, "text"]})
        drafts, problems = qd.validate_drafts(bad, batch, settings)
        self.assertEqual(drafts, [])
        self.assertEqual(len(problems), 4)
        off = qd.normalize_settings({"follow_up": False, "strong_points": False})
        drafts, _ = qd.validate_drafts(good, batch, off)
        self.assertEqual(drafts[0]["follow_up"], "")
        self.assertEqual(drafts[0]["strong_points"], [])
        one = {"S1": batch["S1"]}
        drafts, _ = qd.validate_drafts(json.dumps({"questions": [{"section": "section one", "question": "How does torque relate to speed?"}]}),
                                       one, settings)
        self.assertEqual(drafts[0]["section"], "S1")  # a one-section batch forgives a mangled section id

    def test_duplicates(self):
        self.assertGreaterEqual(qd.similarity("Explain how the gear ratio of a widget affects its torque.",
                                              "How does a widget's gear ratio affect its torque output?"), qd.DUPLICATE_AT)
        self.assertLess(qd.similarity("What is a gear ratio?", "Why do goggles matter near sprockets?"), qd.DUPLICATE_AT)
        self.assertEqual(qd.find_duplicate("What does a gear ratio tell you about widget torque?",
                                           [("bank question 1", "What does a gear ratio tell you about the torque of a widget?")]),
                         "bank question 1")

    def test_draft_run_accept_reject(self):
        route = FakeRoute()
        bank = {"id": "cis-999--widgets-oral", "questions": [{"id": "q1", "topic": "", "text": qd.PLACEHOLDER}]}
        result = qd.run_draft(self.folder, self.rows, {"count": 4}, bank["questions"], route)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(result["written"], 4)
        self.assertEqual(len(route.calls), 4)  # follow-up and strong points on: one question per call
        first = result["drafts"][0]
        self.assertEqual(first["status"], "pending")
        self.assertTrue(first["source"]["file"] and first["source"]["where"])
        self.assertTrue(all(d["strong_points"] for d in result["drafts"]))  # points taken from the section survive grounding
        self.assertIn("Nothing is added to the bank until you accept it", result["message"])
        self.assertEqual(len(qd.pending(self.folder)["drafts"]), 4)

        saved: dict = {}

        def save_bank(data):
            saved.clear()
            saved.update(data)
            return data

        accepted = qd.decide(self.folder, first["id"], "accept", {"strong_points": "names torque\nnames speed"}, lambda: bank, save_bank)
        question = accepted["question"]
        self.assertEqual(question["origin"], "materials")
        self.assertEqual(question["source"]["file"], first["source"]["file"])
        self.assertEqual(question["strong_points"], ["names torque", "names speed"])
        self.assertTrue(accepted["draft"]["edited"])
        self.assertTrue(accepted["removed_placeholder"])
        self.assertEqual([q["text"] for q in saved["questions"]], [first["question"]])
        with self.assertRaises(ValueError):
            qd.decide(self.folder, first["id"], "accept", {}, lambda: bank, save_bank)
        with self.assertRaises(ValueError):
            qd.decide(self.folder, result["drafts"][2]["id"], "accept", {"question": "  "}, lambda: bank, save_bank)
        rejected = qd.decide(self.folder, result["drafts"][1]["id"], "reject", None, lambda: bank, save_bank)
        self.assertEqual(rejected["draft"]["status"], "rejected")
        self.assertEqual(len(qd.pending(self.folder)["drafts"]), 2)

        # a second run against a bank that already holds these questions: nothing new duplicates it,
        # and the sections the bank already covers are marked that way
        bank2 = [{"text": d["question"]} for d in result["drafts"]]
        again = qd.run_draft(self.folder, self.rows, {"count": 4}, bank2, FakeRoute())
        self.assertFalse(any(qd.find_duplicate(d["question"], [("b", q["text"]) for q in bank2]) for d in again["drafts"]))
        # with an empty bank the same sections come back: the accepted and the rejected questions are skipped, the rest return
        third = qd.run_draft(self.folder, self.rows, {"count": 4}, [], FakeRoute())
        self.assertEqual((third["duplicates"], third["written"]), (2, 2))
        self.assertEqual(sorted(s["similar_to"] for s in third["skipped"]), ["a draft you accepted", "a draft you rejected"])
        self.assertIn("similar question", third["message"])

    def test_draft_without_model(self):
        result = qd.run_draft(self.folder, self.rows, {"count": 3}, [], FakeRoute(fail=True))
        self.assertFalse(result["ok"])
        self.assertEqual(result["written"], 0)
        self.assertEqual(len(result["topics"]), 3)
        self.assertTrue(all(t["source"]["file"] and t["why"] is not None for t in result["topics"]))
        self.assertIn("could not be reached", result["message"])
        self.assertFalse(result["model"]["ok"])
        self.assertEqual(result["model"]["calls"], 1)  # stops after the first failure instead of timing out per topic

    def test_draft_salvage_and_retry(self):
        route = FakeRoute(bad_first=True)
        result = qd.run_draft(self.folder, self.rows, {"count": 3, "follow_up": False, "strong_points": False}, [], route)
        self.assertEqual(result["written"], 3, result["message"])  # the unusable first reply is retried one topic at a time
        self.assertEqual(len(route.calls), 4)
        truncated = qd.run_draft(self.folder, self.rows, {"count": 3, "follow_up": False, "strong_points": False}, [], FakeRoute(truncate_first=True))
        self.assertEqual(truncated["written"], 3)

    def test_nothing_to_draft(self):
        none = qd.run_draft(self.folder, self.rows, {"skip_materials": [r["name"] for r in self.rows]}, [], FakeRoute())
        self.assertFalse(none["ok"])
        self.assertIn("No converted materials are selected", none["message"])
        with self.assertRaises(ValueError):
            qd.run_draft(self.folder, self.rows, {"types": []}, [], FakeRoute())

    def test_plain_excerpt(self):
        text = "| Term | Meaning |\n|---|---|\n| Torque | Turning force |\n| Pipe | A\\|B |\n\n## Next\n\n**Bold** words"
        self.assertEqual(qd._plain_excerpt(text), "Term, Meaning; Torque, Turning force; Pipe, A|B; Next Bold words")

    def test_question_extras(self):
        self.assertEqual(qd.clean_text(f"Gears {qd.EN_DASH} levers"), "Gears - levers")
        extras = qd.question_extras({"follow_up": f" Why {qd.EM_DASH} really? ", "strong_points": ["a point here", "", "a point here"],
                                     "origin": "materials", "source": {"file": "deck.pptx", "where": "Slide 2", "junk": "x"},
                                     "type": "apply", "difficulty": "hard", "grade": 10})
        # question_extras now always records the follow-up mode and expected-answer settings (defaults shown)
        self.assertEqual(extras, {"follow_up": "Why, really?", "follow_up_mode": "written", "answer_requirement": "auto",
                                  "follow_up_answer_requirement": "auto", "strong_points": ["a point here"], "origin": "materials",
                                  "source": {"file": "deck.pptx", "where": "Slide 2"}, "type": "apply"})


class WiringTests(unittest.TestCase):
    """Catalog, interview bank saving, the route module and gateway.Handler, against a throwaway root."""

    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="sf-root-"))
        (cls.root / "config" / "question-banks").mkdir(parents=True)
        course = {"id": "cis-999", "title": "CIS 999 Intro to Widgets", "code": "CIS 999", "sample": True,
                  "exams": [{"id": "widgets-oral", "title": "Widgets oral exam", "mode": "oral_exam", "bank_id": "cis-999--widgets-oral"}]}
        (cls.root / "config" / "courses.json").write_text(json.dumps({"courses": [course]}), encoding="utf-8")
        (cls.root / "config" / "question-banks" / "cis-999--widgets-oral.json").write_text(json.dumps({
            "id": "cis-999--widgets-oral", "title": "Widgets oral exam", "mode": "oral_exam", "sample": True,
            "questions": [{"id": "q1", "topic": "", "text": qd.PLACEHOLDER}]}), encoding="utf-8")
        from catalog import Catalog
        from interview import InterviewEngine
        cls.events: list = []
        log = lambda kind, data: cls.events.append((kind, data))  # noqa: E731
        engine = InterviewEngine.__new__(InterviewEngine)  # only the bank methods are used here
        import threading
        engine.lock = threading.RLock()
        engine.bank_dir, engine.log = cls.root / "config" / "question-banks", log

        class Session:
            event = staticmethod(log)

        class Gateway:
            catalog = Catalog(cls.root, log)
            interview = engine
            route = FakeRoute()
            session = Session()
            prewarmed = 0

            def prewarm_bank(self):
                Gateway.prewarmed += 1

        cls.gateway = Gateway()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def test_catalog_and_routes(self):
        catalog = self.gateway.catalog
        row = catalog.store_material("cis-999", "widgets-oral", "CIS 999 Widget Safety.pptx", build_pptx())
        self.assertEqual(row["markdown"]["status"], "converted")
        self.assertTrue(row["status"].startswith("Converted to Markdown: 2 slides"))
        folder = self.root / "runtime" / "materials" / "cis-999" / "widgets-oral"
        self.assertTrue((folder / "md" / "CIS 999 Widget Safety.pptx.md").is_file())
        catalog.store_material("cis-999", "widgets-oral", "old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
        catalog.store_material("cis-999", "widgets-oral", "Week 3 Maintenance.md", SAMPLE_NOTES_MD.encode())
        with self.assertRaises(ValueError):
            catalog.store_material("cis-999", "widgets-oral", "virus.exe", b"MZ")
        rows = catalog.materials("cis-999", "widgets-oral")
        self.assertEqual(len(rows), 3)
        self.assertTrue(next(r for r in rows if r["name"] == "old.doc")["status"].startswith("Stored, not converted: this is the older"))

        import materials_routes as routes
        base = {"course": "cis-999", "exam": "widgets-oral"}
        view = routes.get(self.gateway, "/catalog/materials/markdown", {**base, "name": "CIS 999 Widget Safety.pptx"})
        self.assertIn("## Slide 1: Widget safety", view["text"])
        settings = routes.get(self.gateway, "/catalog/materials/draft-settings", base)
        self.assertEqual(settings["settings"], qd.DEFAULTS)
        self.assertEqual(len(settings["files"]), 3)
        saved = routes.post(self.gateway, "/catalog/materials/draft-settings", {**base, "settings": {"count": 2}})
        self.assertEqual(saved["settings"]["count"], 2)
        result = routes.post(self.gateway, "/catalog/materials/draft", base)
        self.assertEqual(result["written"], 2, result["message"])
        decided = routes.post(self.gateway, "/catalog/materials/draft/decide", {**base, "id": result["drafts"][0]["id"], "action": "accept"})
        bank = self.gateway.interview.bank("cis-999--widgets-oral")
        self.assertEqual(len(bank["questions"]), 1)  # the placeholder was replaced
        self.assertEqual(bank["questions"][0]["origin"], "materials")
        self.assertEqual(bank["questions"][0]["source"]["file"], decided["draft"]["source"]["file"])
        self.assertTrue(bank["questions"][0]["strong_points"])
        self.assertEqual(self.gateway.prewarmed, 1)
        self.assertEqual(len(routes.get(self.gateway, "/catalog/materials/drafts", base)["drafts"]), 1)
        again = routes.post(self.gateway, "/catalog/materials/reconvert", {**base, "name": "old.doc"})
        self.assertEqual(len(again["materials"]), 3)
        with self.assertRaises(ValueError):
            routes.get(self.gateway, "/catalog/materials/drafts", {"course": "cis-999", "exam": "no-such-exam"})
        self.assertIsNone(routes.post(self.gateway, "/catalog/materials/nope", base))

    def test_pdf_through_catalog_and_drafting(self):
        if materials_md.pdf_available() is None:
            self.skipTest("no PDF library in this Python")
        catalog = self.gateway.catalog
        data = build_pdf([["Widget torque basics", "A gear ratio multiplies torque and divides speed at the output shaft",
                           "which is why a spinner with a larger driven gear turns slower but pushes harder"],
                          ["Inspection steps", "First power down the widget, then check each sprocket for worn teeth,",
                           "then test the spring tension with a gauge before restarting the machine"]])
        row = catalog.store_material("cis-999", "widgets-oral", "CIS 999 Handout.pdf", data)
        self.assertEqual(row["markdown"]["status"], "converted", row["status"])
        self.assertEqual(row["markdown"]["pages"], 2)
        self.assertTrue(row["status"].startswith("Converted to Markdown: 2 pages, "))
        folder = self.root / "runtime" / "materials" / "cis-999" / "widgets-oral"
        markdown = (folder / "md" / "CIS 999 Handout.pdf.md").read_text(encoding="utf-8")
        self.assertIn("## Page 2\n\nInspection steps", markdown)
        rows = [r for r in catalog.materials("cis-999", "widgets-oral") if r["name"] == "CIS 999 Handout.pdf"]
        result = qd.run_draft(folder, rows, {"count": 2}, [], FakeRoute())
        self.assertEqual(result["written"], 2, result["message"])
        self.assertEqual(sorted(d["source"]["where"] for d in result["drafts"]), ["Page 1", "Page 2"])
        self.assertTrue(all(d["source"]["file"] == "CIS 999 Handout.pdf" for d in result["drafts"]))

    def test_bank_keeps_new_fields_and_written_follow_up(self):
        engine = self.gateway.interview
        saved = engine.save_bank({"id": "cis-999--extras", "title": "Extras", "questions": [
            {"id": "q1", "text": "What is a widget, in your own words?", "follow_up": "Can you name one you have used?",
             "strong_points": ["names a widget", "says what it does"], "origin": "professor", "score": 5}]})
        question = saved["questions"][0]
        self.assertEqual(question["follow_up"], "Can you name one you have used?")
        self.assertEqual(question["strong_points"], ["names a widget", "says what it does"])
        self.assertEqual(question["origin"], "professor")
        self.assertNotIn("score", question)

        def no_model(*args):
            raise AssertionError("a written follow-up must not call the model")
        engine.generate = no_model
        self.assertEqual(engine._follow_up(question, "It spins."), "Can you name one you have used?")

    def test_gateway_http_routes(self):
        import gateway

        class Handler(gateway.Handler):
            pass
        Handler.gateway = self.gateway
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        query = "course=cis-999&exam=widgets-oral"

        def call(path, data=None, raw=None):
            body = raw if raw is not None else (json.dumps(data).encode() if data is not None else None)
            request = urllib.request.Request(base + path, data=body, method="POST" if body is not None else "GET",
                                             headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=20) as response:
                    return response.status, json.loads(response.read())
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read() or b"{}")
        try:
            status, row = call(f"/catalog/materials/upload?{query}&name=Parts.xlsx", raw=build_xlsx(5))
            self.assertEqual(status, 200)
            self.assertEqual(row["markdown"]["sheets"], 2)
            status, listing = call(f"/catalog/materials?{query}")
            self.assertTrue(any(r["name"] == "Parts.xlsx" for r in listing["materials"]))
            status, view = call(f"/catalog/materials/markdown?{query}&name=Parts.xlsx")
            self.assertEqual(status, 200)
            self.assertIn("## Sheet: Parts", view["text"])
            status, settings = call(f"/catalog/materials/draft-settings?{query}")
            self.assertIn("identify", settings["options"])
            status, saved = call("/catalog/materials/draft-settings", {"course": "cis-999", "exam": "widgets-oral", "settings": {"count": 3}})
            self.assertEqual(saved["settings"]["count"], 3)
            status, result = call("/catalog/materials/draft", {"course": "cis-999", "exam": "widgets-oral"})
            self.assertEqual(status, 200)
            self.assertIn("drafts", result)
            status, missing = call(f"/catalog/materials/markdown?{query}&name=nope.docx")
            self.assertEqual(status, 404)
            status, _ = call(f"/catalog/materials/whatever?{query}")
            self.assertEqual(status, 404)
            status, bad = call("/catalog/materials/draft/decide", {"course": "cis-999", "exam": "widgets-oral", "id": "zzz", "action": "accept"})
            self.assertEqual(status, 400)
            self.assertIn("draft is gone", bad["error"])
        finally:
            server.shutdown()
            server.server_close()


class ClipTests(unittest.TestCase):
    """Long model text is shortened on a word or sentence boundary, never mid-word (2026-09-29)."""

    def test_short_text_is_untouched(self):
        self.assertEqual(qd.clip("Scrum works in sprints.", 200), "Scrum works in sprints.")

    def test_never_cuts_a_word(self):
        text = "The SDLC framework has a clear planning phase followed by analysis and design " * 4
        out = qd.clip(text, 200)
        self.assertLessEqual(len(out), 200)
        self.assertTrue(text.startswith(out))
        self.assertIn(text[len(out)], " ")  # the next character in the original is a space: no half word

    def test_prefers_a_full_sentence(self):
        text = ("SDLC plans the whole system up front and moves through analysis, design and implementation. "
                "In contrast, Scrum delivers in short sprints and revisits the backlog after every review with users.")
        self.assertEqual(qd.clip(text, 150), text.split(" In contrast")[0])

    def test_long_point_survives_the_points_helper(self):
        point = ("Interviews gather detailed and follow-up information from users but take time, while questionnaires reach "
                 "many users quickly and cheaply but give less detail and cannot ask follow-up questions of the people answering")
        self.assertGreater(len(point), 200)
        self.assertEqual(qd._points([point]), [point])


if __name__ == "__main__":
    unittest.main(verbosity=2)
