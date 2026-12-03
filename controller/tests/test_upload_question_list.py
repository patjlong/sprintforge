"""The question list upload, end to end: "Upload question list" on Question banks and on Setup (2026-11-11).

    py -3.12 controller/tests/test_upload_question_list.py

Real files through the real edge and the real gateway handler (sfstack.StackCase), as a professor account made on
the page: POST /gw/catalog/question-list/upload with the file as the body, then the bank is read back. Checked,
for every format the picker offers (text, Markdown, CSV, Word, PowerPoint, PDF): numbered and bulleted lists,
blank lines, follow-ups, topics from headings; smart quotes and letters outside ASCII in UTF-8, in UTF-8 with
Excel's marker, in UTF-16 and in the older Windows encoding; CSV with and without a header, with semicolons,
tabs and Mac line ends; 25 questions filling an Index cards table; the 60-question limit; a second upload of the
same file; and the refusals (empty, the wrong type, an old .doc, no questions, a scanned PDF), each in plain
words. Two accounts never reach each other's bank. Invented, very easy questions only.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfstack import StackCase  # noqa: E402

import materials_md  # noqa: E402
import question_rules  # noqa: E402
import test_index_cards as cards  # noqa: E402  (guide_docx; a module import, so its tests do not run twice)
import test_materials_md as office  # noqa: E402  (build_pdf, build_pptx)

EASY = ["What color is the sky on a clear day?", "What color is grass?", "What color is a ripe banana?",
        "What color is a stop sign?", "What color is snow?", "What is two times three?", "What is four times two?",
        "What is three times three?", "What is five times one?", "What is two times two?", "What color is an orange?",
        "What color is coal?", "What is one times seven?", "What is six times one?", "What is two times four?",
        "What color is a ripe strawberry?", "What color is milk?", "What is three times two?", "What is nine times one?",
        "What is two times five?", "What color is a carrot?", "What color is a lemon?", "What is one times one?",
        "What is four times one?", "What is three times one?"]
OPEN, CLOSE, APOSTROPHE, DASH = "\N{LEFT DOUBLE QUOTATION MARK}", "\N{RIGHT DOUBLE QUOTATION MARK}", "\N{RIGHT SINGLE QUOTATION MARK}", "\N{EM DASH}"
E_ACUTE, I_DIAERESIS, TIMES, INVERTED = "\N{LATIN SMALL LETTER E WITH ACUTE}", "\N{LATIN SMALL LETTER I WITH DIAERESIS}", "\N{MULTIPLICATION SIGN}", "\N{INVERTED QUESTION MARK}"
SMART = f"What does {OPEN}scope{CLOSE} mean in a project{APOSTROPHE}s plan?"
ACCENT = f"Why is caf{E_ACUTE} spelled with an accent, and na{I_DIAERESIS}ve too?"


class QuestionListUploadTests(StackCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.cookie = await self.new_account("ada.sample")
        self.course, self.exam = await self.course_and_exam(self.cookie, mode="index_cards")
        self.bank_id = self.fake.catalog.find_exam(self.course, self.exam)[1]["bank_id"]

    async def send(self, name: str, data: bytes, cookie: dict | None = None):
        return await self.upload(f"/gw/catalog/question-list/upload?course={self.course}&exam={self.exam}&name={name}",
                                 cookie or self.cookie, data)

    async def texts(self) -> list[str]:
        status, bank = await self.get(f"/gw/interview/bank?id={self.bank_id}", self.cookie)
        self.assertEqual(status, 200, bank)
        return [q["text"] for q in bank["questions"]]

    async def added(self, name: str, data: bytes) -> list[dict]:
        """Upload into a bank that is back to a new exam's one stand-in question; the questions the file added."""
        bank = self.fake.interview.bank(self.bank_id)
        self.fake.interview.save_bank({**bank, "questions": [{"id": "q1", "topic": "", "text": question_rules.PLACEHOLDER_TEXT}]})
        status, body = await self.send(name, data)
        self.assertEqual(status, 200, f"{name}: {body}")
        self.assertEqual(body["added"], body["found"], name)
        return [q for q in body["bank"]["questions"] if q.get("origin") == "professor"]

    async def test_a_numbered_text_file_with_blank_lines(self) -> None:
        text = "Easy questions\r\n\r\n" + "\r\n\r\n".join(f"{i + 1}. {q}" for i, q in enumerate(EASY[:10])) + "\r\n\r\n"
        status, body = await self.send("easy.txt", text.encode())
        self.assertEqual((status, body["found"], body["added"], body["duplicates"], body["over_limit"]), (200, 10, 10, 0, 0), body)
        self.assertEqual(body["skipped"], ["Easy questions"])               # the title line is not a question
        self.assertEqual(await self.texts(), EASY[:10])                     # the new exam's placeholder is gone
        saved = self.fake.interview.bank(self.bank_id)["questions"][0]
        self.assertEqual((saved["origin"], saved["source"]), ("professor", {"file": "easy.txt"}))

    async def test_smart_quotes_and_letters_outside_ascii_in_every_encoding(self) -> None:
        lines = [f"1. {SMART}", "", f"2. Why is caf{E_ACUTE} spelled with an accent {DASH} and na{I_DIAERESIS}ve too?",
                 "   Follow-up: Name one more word like that.", f"\N{BULLET} What is 2 {TIMES} 3?"]
        text = "\r\n".join(lines) + "\r\n"
        want = [SMART, ACCENT, f"What is 2 {TIMES} 3?"]                     # the dash became a comma (house rule)
        for label, data in (("UTF-8", text.encode("utf-8")), ("UTF-8 with a marker", b"\xef\xbb\xbf" + text.encode("utf-8")),
                            ("UTF-16", text.encode("utf-16")), ("the older Windows encoding", text.encode("cp1252"))):
            found = await self.added("smart.txt", data)
            self.assertEqual([q["text"] for q in found], want, label)
            self.assertEqual(found[1]["follow_up"], "Name one more word like that.", label)
            self.assertNotIn("\N{REPLACEMENT CHARACTER}", "".join(q["text"] for q in found), label)
        spanish = await self.added("spanish.txt", f"1. {INVERTED}Qu{E_ACUTE} es un sprint?\n".encode("utf-8"))
        self.assertEqual(spanish[0]["text"], f"{INVERTED}Qu{E_ACUTE} es un sprint?")

    async def test_markdown_headings_become_topics(self) -> None:
        text = ("# Colors\n\n1. What color is the sky on a clear day?\n2. What color is grass?\n\n## Multiplication\n\n"
                "- What is two times three?\n- **What is four times two?**\n  Follow-up: How do you know?\n")
        found = await self.added("easy.md", text.encode())
        self.assertEqual([(q["topic"], q["text"]) for q in found], [("Colors", EASY[0]), ("Colors", EASY[1]),
                                                                   ("Multiplication", EASY[5]), ("Multiplication", EASY[6])])
        self.assertEqual((found[3]["follow_up"], found[3]["follow_up_mode"]), ("How do you know?", "written"))

    async def test_csv_in_the_shapes_excel_writes(self) -> None:
        header = b"\xef\xbb\xbf" + b'Topic,Question,Follow-Up,Notes\r\nColors,"What color is the sky, on a clear day?",Why is that?,x\r\nMath,What is two times three?,,\r\n\r\n'
        found = await self.added("list.csv", header)
        self.assertEqual([(q["topic"], q["text"], q.get("follow_up", "")) for q in found],
                         [("Colors", "What color is the sky, on a clear day?", "Why is that?"), ("Math", "What is two times three?", "")])
        plain = await self.added("list.csv", b"What color is the sky on a clear day?,Why is that?\nWhat is two times three?\n")
        self.assertEqual([(q["text"], q.get("follow_up", "")) for q in plain], [(EASY[0], "Why is that?"), (EASY[5], "")])
        for label, data in (("semicolons", b"question;follow_up\r\nWhat color is grass?;Why?\r\nWhat is two times two?;\r\n"),
                            ("tabs", b"Question\tFollow-up\r\nWhat color is grass?\tWhy?\r\nWhat is two times two?\t\r\n"),
                            ("Mac line ends", b"question,follow_up\rWhat color is grass?,Why?\rWhat is two times two?,\r"),
                            ("UTF-16 tabs", "question\tfollow_up\r\nWhat color is grass?\tWhy?\r\nWhat is two times two?\t\r\n".encode("utf-16"))):
            found = await self.added("list.csv", data)
            self.assertEqual([(q["text"], q.get("follow_up", "")) for q in found], [(EASY[1], "Why?"), (EASY[9], "")], label)
        # a list with no header keeps a semicolon that belongs to the question
        kept = await self.added("list.csv", b"What is a sprint; and who plans it?,Why?\n")
        self.assertEqual(kept[0]["text"], "What is a sprint; and who plans it?")

    async def test_word_powerpoint_and_pdf(self) -> None:
        word = cards.guide_docx(["Easy questions", *[f"{i + 1}. {q}" for i, q in enumerate(EASY[:8])],
                                 "Follow up: How do you know?", f"\N{BULLET} {SMART}"])
        found = await self.added("Study guide.docx", word)
        self.assertEqual([q["text"] for q in found], [*EASY[:8], SMART])
        self.assertEqual(found[7]["follow_up"], "How do you know?")
        if materials_md.pdf_available() is None:
            self.skipTest("no PDF library on this computer (the class server has pypdf)")
        pdf = office.build_pdf([["Easy questions", *[f"{i + 1}. {q}" for i, q in enumerate(EASY[:6])]],
                                [f"{i + 7}. {q}" for i, q in enumerate(EASY[6:10])]])
        found = await self.added("Study guide.pdf", pdf)
        self.assertEqual([q["text"] for q in found], EASY[:10])
        self.assertEqual({q["topic"] for q in found}, {""})                 # never "Page 1" or "Page 2"
        deck = await self.added("Deck.pptx", office.build_pptx())           # bullets on slides, one of them hidden
        self.assertEqual([(q["topic"], q["text"]) for q in deck], [
            ("Widget safety", "Goggles protect your eyes from flying sprockets"), ("Widget safety", "Wear them every time"),
            ("", "Spare slide about sprocket wear")])                       # the slide title is the topic, never "Slide 1"

    async def test_twenty_five_questions_fill_the_index_card_table(self) -> None:
        self.assertEqual(len(EASY), 25)
        word = cards.guide_docx([f"{i + 1}. {q}" for i, q in enumerate(EASY)])
        status, body = await self.send("Index cards.docx", word)
        self.assertEqual((status, body["found"], body["added"], body["visible"]), (200, 25, 25, 25), body)
        courses = (await self.get("/gw/catalog/courses", self.cookie))[1]["courses"]
        exam = next(e for c in courses if c["id"] == self.course for e in c["exams"] if e["id"] == self.exam)
        self.assertEqual((exam["mode"], exam["visible_questions"]), ("index_cards", 25))   # one card per question: a full table
        self.assertEqual(await self.texts(), EASY)

    async def test_the_same_file_twice_and_the_sixty_question_limit(self) -> None:
        text = "\n".join(f"{i + 1}. {q}" for i, q in enumerate(EASY)).encode()
        await self.send("easy.txt", text)
        status, body = await self.send("easy.txt", text)
        self.assertEqual((status, body["found"], body["added"], body["duplicates"]), (200, 25, 0, 25), body)
        self.assertEqual(len(await self.texts()), 25)
        many = "\n".join(f"{i + 1}. What is {i + 1} plus one, said out loud?" for i in range(70)).encode()
        status, body = await self.send("many.txt", many)
        self.assertEqual((status, body["found"], body["added"], body["over_limit"], body["visible"]), (200, 70, 35, 35, 60), body)
        self.assertEqual(len(await self.texts()), 60)

    async def test_lines_that_were_not_read_as_questions_are_reported(self) -> None:
        text = "Study guide\n1. Why?\n2. How so?\n3. What color is grass?\nRead chapter four.\n"
        status, body = await self.send("short.txt", text.encode())
        self.assertEqual((status, body["found"], body["added"]), (200, 1, 1), body)
        self.assertEqual((body["skipped"], body["skipped_total"]), (["Study guide", "Why?", "How so?", "Read chapter four."], 4))
        notes = "\n".join(f"Note number {i} of the syllabus" for i in range(31)) + "\n1. What color is snow?\n"
        status, body = await self.send("notes.txt", notes.encode())
        self.assertEqual((status, body["added"], len(body["skipped"]), body["skipped_total"]), (200, 1, 20, 31), body)

    async def test_refusals_say_why_in_plain_words(self) -> None:
        await self.send("easy.txt", b"1. What color is grass?\n")
        wrong_type = "Upload the question list as a Word, PowerPoint, PDF, CSV, Markdown or text file."
        cases = [
            ("empty.txt", b"", "That file is empty."),
            ("blank.txt", b"\r\n  \r\n", "That file is empty."),
            ("empty.docx", b"", "That file is empty."),
            ("notes.txt", b"Syllabus\nWeek one\nWeek two\n", "No questions were found. Put one question per numbered or bulleted line, or end "
                                                              "each one with a question mark."),
            ("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600), "This is the older Word 97-2003 (.doc) format. Open it and use Save As, "
                                                                           "Word Document (.docx), then upload that copy."),
            ("old.ppt", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600), "This is the older PowerPoint 97-2003 (.ppt) format. Open it and use "
                                                                           "Save As, PowerPoint Presentation (.pptx), then upload that copy."),
            ("sheet.xlsx", b"PK\x03\x04" + bytes(100), wrong_type),
            ("picture.png", b"\x89PNG\r\n\x1a\n" + bytes(200), wrong_type),
            ("program.exe", b"MZ" + bytes(100), wrong_type),
            ("renamed.docx", b"this is not a Word file", "The question list could not be read: this is not a valid .docx file. It may be "
                                                         "damaged or renamed."),
        ]
        if materials_md.pdf_available() is not None:
            cases.append(("scan.pdf", office.build_pdf([[], []]), "The question list could not be read: no text layer was found. It looks "
                                                                   "like scanned images, which need OCR (not set up here)."))
        for name, data, message in cases:
            status, body = await self.send(name, data)
            self.assertEqual((status, body), (400, {"error": message}), name)
        self.assertEqual(await self.texts(), ["What color is grass?"])      # a refused file changes nothing

    async def test_another_account_cannot_add_to_this_exam(self) -> None:
        await self.send("easy.txt", b"1. What color is grass?\n")
        other = await self.new_account("ben.sample")
        status, body = await self.send("planted.txt", b"1. What is planted here today?\n", cookie=other)
        self.assertEqual((status, body), (404, {"error": "not found"}))
        self.assertEqual(await self.texts(), ["What color is grass?"])
        # ben's own exam with the same titles is a different exam with a different bank
        course, exam = await self.course_and_exam(other, mode="index_cards")
        status, body = await self.upload(f"/gw/catalog/question-list/upload?course={course}&exam={exam}&name=ben.txt", other,
                                         b"1. What color is snow?\n")
        self.assertEqual((status, body["added"]), (200, 1))
        self.assertNotEqual(body["bank"]["id"], self.bank_id)
        self.assertEqual(await self.texts(), ["What color is grass?"])


if __name__ == "__main__":
    unittest.main()
