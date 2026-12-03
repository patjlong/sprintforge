"""Every other file upload, end to end, and what an upload answers when something unplanned happens (2026-11-11).

    py -3.12 controller/tests/test_uploads_e2e.py

Real files through the real edge and the real gateway handler (sfstack.StackCase), as a professor account made on
the page. The class list and the question list have files of their own (test_upload_class_list.py,
test_upload_question_list.py); the size limits are in test_upload_limits.py. Here:

  * an upload that fails in a way no handler planned for still gets an answer, in one plain sentence;
  * course materials (Question banks, "Choose files to upload"): every offered format, stored and converted, or
    stored with the reason it could not be converted, and one account never listing another's files;
  * exam backgrounds and avatar photos (Avatars and backgrounds): the picture formats, and a file that is not one;
  * the ready sample files in docs/demo-uploads, each uploaded the way docs/demo-uploads/README.md says.

Invented data only.
"""
from __future__ import annotations

import importlib.util
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfenv import ROOT  # noqa: E402
from sfstack import StackCase  # noqa: E402

import gateway  # noqa: E402
import identity  # noqa: E402
import materials_md  # noqa: E402
import test_materials_md as office  # noqa: E402  (build_docx, build_pptx, build_xlsx, build_pdf; a module import)


class UnplannedFailureTests(StackCase):
    """Before 2026-11-11 an error nobody caught ended the request with no answer: the edge said 502 and the page
    told the professor "SprintForge could not be reached", which was not true."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.cookie = await self.new_account("ada.sample")
        self.course, self.exam = await self.course_and_exam(self.cookie)

    async def test_a_reader_that_breaks_answers_in_one_plain_sentence(self) -> None:
        with mock.patch.object(identity, "parse_class_list", side_effect=RuntimeError("line 7 of /srv/secret/path.py")):
            status, body = await self.upload(f"/gw/catalog/roster/upload?course={self.course}&name=list.csv", self.cookie,
                                             b"first_name,last_name,jac_number\nAvery,Sample1,900000001\n", "text/csv")
        self.assertEqual((status, body), (400, {"error": gateway.UPLOAD_NOT_READ}))
        self.assertEqual(gateway.UPLOAD_NOT_READ, "That file could not be read. Check that it is the right kind of file, then try again.")
        self.assertIn(("upload_error", {"route": "/catalog/roster/upload", "error": "RuntimeError"}), self.fake.events)
        self.assertNotIn("secret", str(body) + str(self.fake.events))       # the error's own text goes nowhere
        # the gateway is still answering, and the next upload works
        status, body = await self.upload(f"/gw/catalog/roster/upload?course={self.course}&name=list.csv", self.cookie,
                                         b"first_name,last_name,jac_number\nAvery,Sample1,900000001\n", "text/csv")
        self.assertEqual((status, body["count"]), (200, 1))

    async def test_a_disk_that_cannot_be_written_says_so(self) -> None:
        with mock.patch.object(self.fake.catalog, "store_material", side_effect=OSError(28, "No space left on device")):
            status, body = await self.upload(f"/gw/catalog/materials/upload?course={self.course}&exam={self.exam}&name=notes.txt",
                                             self.cookie, b"Widgets spin because of torque.\n", "text/plain")
        self.assertEqual((status, body), (500, {"error": gateway.UPLOAD_NOT_SAVED}))
        self.assertIn("could not be saved on the server", gateway.UPLOAD_NOT_SAVED)
        self.assertNotIn("No space", str(body))


class CourseMaterialTests(StackCase):
    """Question banks, an open exam, Course materials, "Choose files to upload"."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.cookie = await self.new_account("ada.sample")
        self.course, self.exam = await self.course_and_exam(self.cookie)

    async def send(self, name: str, data: bytes, cookie: dict | None = None):
        return await self.upload(f"/gw/catalog/materials/upload?course={self.course}&exam={self.exam}&name={name}",
                                 cookie or self.cookie, data)

    async def test_every_offered_format_is_stored_and_converted(self) -> None:
        files = {
            "Handout.docx": (office.build_docx(), "Word"),
            "Deck.pptx": (office.build_pptx(), "PowerPoint"),
            "Sheet.xlsx": (office.build_xlsx(), "Excel"),
            "table.csv": (b"\xef\xbb\xbfTopic,Note\r\nWidgets,They spin because of torque\r\n", "CSV"),
            "notes.md": (b"# Widgets\n\nWidgets spin because of torque.\n", "Markdown"),
            "notes.txt": ("Widgets spin because of torque.\r\n".encode("utf-16"), "Text"),
        }
        if materials_md.pdf_available() is not None:
            files["Handout.pdf"] = (office.build_pdf([["Widget torque basics", "Sprockets wear out over time"]]), "PDF")
        for name, (data, kind) in files.items():
            status, row = await self.send(name, data)
            self.assertEqual((status, row["name"], row["kind"], row["bytes"]), (200, name, kind, len(data)), row)
            self.assertTrue(row["status"].startswith("Converted to Markdown"), f"{name}: {row['status']}")
        status, listed = await self.get(f"/gw/catalog/materials?course={self.course}&exam={self.exam}", self.cookie)
        self.assertEqual((status, {m["name"] for m in listed["materials"]}), (200, set(files)))
        status, shown = await self.get(f"/gw/catalog/materials/markdown?course={self.course}&exam={self.exam}&name=notes.txt", self.cookie)
        self.assertEqual(status, 200, shown)
        self.assertIn("Widgets spin because of torque.", str(shown))        # UTF-16 text arrived as text
        courses = (await self.get("/gw/catalog/courses", self.cookie))[1]["courses"]
        exam = next(e for c in courses if c["id"] == self.course for e in c["exams"] if e["id"] == self.exam)
        self.assertEqual(exam["materials"], len(files))                     # the "N files" beside the exam

    async def test_files_that_cannot_be_converted_say_why(self) -> None:
        status, row = await self.send("Old handout.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600))
        self.assertEqual((status, row["kind"]), (200, "Word"))
        self.assertEqual(row["status"], "Stored, not converted: this is the older Word 97-2003 (.doc) format. Open it and use Save As, "
                                        "Word Document (.docx), then upload that copy")
        status, row = await self.send("renamed.xlsx", b"this is not a workbook")
        self.assertEqual((status, row["status"]), (200, "Stored, not converted: this is not a valid .xlsx file. It may be damaged or renamed"))
        status, row = await self.send("blank.txt", b"\r\n")
        self.assertEqual((status, row["status"]), (200, "Stored, not converted: no text was found in this file"))
        for name in ("picture.png", "program.exe", "archive.zip"):
            status, body = await self.send(name, b"\x89PNG\r\n\x1a\n" + bytes(64))
            self.assertEqual((status, body), (400, {"error": "Upload a Word, PowerPoint, Excel, PDF, CSV, Markdown or text file."}), name)

    async def test_another_account_never_sees_or_adds_to_these_files(self) -> None:
        await self.send("notes.txt", b"Widgets spin because of torque.\n")
        other = await self.new_account("ben.sample")
        self.assertEqual((await self.send("planted.txt", b"Planted text here.\n", cookie=other))[0], 404)
        self.assertEqual((await self.get(f"/gw/catalog/materials?course={self.course}&exam={self.exam}", other))[0], 404)
        listed = (await self.get(f"/gw/catalog/materials?course={self.course}&exam={self.exam}", self.cookie))[1]["materials"]
        self.assertEqual([m["name"] for m in listed], ["notes.txt"])


def picture(kind: str) -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (640, 360), (70, 40, 120)).save(out, kind)
    return out.getvalue()


@unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow is not installed in this Python (the gateway needs it for pictures)")
class PictureUploadTests(StackCase):
    """Avatars and backgrounds: "Upload a background", and the photo step of Create an avatar."""

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.cookie = await self.new_account("ada.sample")

    async def test_a_background_in_each_picture_format(self) -> None:
        for kind, name in (("PNG", "Lecture hall.png"), ("JPEG", "Lecture hall.jpg"), ("WEBP", "Lecture hall.webp"), ("BMP", "Lecture hall.bmp")):
            status, row = await self.upload(f"/gw/catalog/background/upload?name={name}", self.cookie, picture(kind), "image/whatever")
            self.assertEqual((status, row["kind"], row["name"]), (200, "custom", name), row)
            image = await self.client.get(f"/gw/catalog/background/image?id={row['id']}")   # the student page reads it
            self.assertEqual((image.status, (await image.read())[:3]), (200, b"\xff\xd8\xff"), name)   # saved as a JPEG
        listed = (await self.get("/gw/catalog/backgrounds", self.cookie))[1]["backgrounds"]
        self.assertEqual(len([b for b in listed if b["kind"] == "custom"]), 4)

    async def test_a_file_that_is_not_a_picture_is_refused_in_plain_words(self) -> None:
        for name, data in (("notes.jpg", b"this is not a picture"), ("drawing.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>"),
                           ("list.csv", b"first_name,last_name,jac_number\n")):
            status, body = await self.upload(f"/gw/catalog/background/upload?name={name}", self.cookie, data, "image/jpeg")
            self.assertEqual((status, body), (400, {"error": "That photo could not be opened. Use a JPEG, PNG or iPhone (HEIC) photo."}), name)
        status, body = await self.upload("/gw/catalog/background/upload?name=empty.png", self.cookie, b"", "image/png")
        self.assertEqual((status, body), (400, {"error": "Choose an image to upload."}))

    async def test_an_avatar_photo(self) -> None:
        status, avatar = await self.post("/gw/catalog/avatar", self.cookie, {"name": "Invented Examiner", "consent": True, "kind": "pixel"})
        self.assertEqual(status, 200, avatar)
        path = f"/gw/catalog/avatar/upload?id={avatar['id']}"
        status, saved = await self.upload(path + "&part=photo", self.cookie, picture("PNG"), "image/png")
        self.assertEqual((status, saved["files"]), (200, {"photo": "photo.jpg"}), saved)
        stored = self.fake.catalog.custom_dir / avatar["id"] / "photo.jpg"
        self.assertEqual(stored.read_bytes()[:3], b"\xff\xd8\xff")           # any format becomes an upright JPEG
        status, body = await self.upload(path + "&part=photo", self.cookie, b"this is not a picture", "image/jpeg")
        self.assertEqual((status, body), (400, {"error": "That photo could not be opened. Use a JPEG, PNG or iPhone (HEIC) photo."}))
        status, body = await self.upload(path + "&part=video", self.cookie, picture("PNG"), "image/png")
        self.assertEqual((status, body), (400, {"error": "Unknown upload."}))
        status, body = await self.post("/gw/catalog/avatar", self.cookie, {"name": "No consent", "kind": "pixel"})
        self.assertEqual((status, body), (400, {"error": "The person in the avatar has to consent before it is created."}))


class DemoUploadFilesTests(StackCase):
    """docs/demo-uploads: the ready files the team uploads on camera. Each goes through the route its README names
    and gives exactly the result the README promises."""

    FOLDER = ROOT / "docs" / "demo-uploads"

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.cookie = await self.new_account("demo.professor")
        self.course, self.oral = await self.course_and_exam(self.cookie, title="Demo Course 101")
        status, exam = await self.post("/gw/catalog/exam", self.cookie, {"course_id": self.course, "title": "Index card exam", "mode": "index_cards"})
        self.assertEqual(status, 200, exam)
        self.cards = exam["id"]

    def data(self, name: str) -> bytes:
        return (self.FOLDER / name).read_bytes()

    async def questions(self, exam: str, name: str):
        return await self.upload(f"/gw/catalog/question-list/upload?course={self.course}&exam={exam}&name={name}", self.cookie, self.data(name))

    async def test_the_folder_holds_exactly_the_files_the_readme_lists(self) -> None:
        readme = (self.FOLDER / "README.md").read_text(encoding="utf-8")
        files = sorted(p.name for p in self.FOLDER.iterdir() if p.name != "README.md")
        self.assertEqual(files, ["class-list-12-students.csv", "class-list-with-problems.csv", "easy-exam-questions.docx",
                                 "easy-exam-questions.pdf", "index-cards-25-questions.docx"])
        for name in files:
            self.assertIn(f"`{name}`", readme)
        self.assertNotRegex(readme, "[\N{EN DASH}\N{EM DASH}]")
        for name in files:                                                 # nothing here is larger than its upload limit
            self.assertLess((self.FOLDER / name).stat().st_size, 1_000_000, name)

    async def test_the_class_lists(self) -> None:
        path = f"/gw/catalog/roster/upload?course={self.course}&name="
        status, body = await self.upload(path + "class-list-12-students.csv", self.cookie, self.data("class-list-12-students.csv"), "text/csv")
        self.assertEqual((status, body["count"], body["skipped"]), (200, 12, []), body)
        for student in body["students"]:                                   # invented: no real card starts like this
            self.assertRegex(student["jac_number"], r"^9000000\d\d$")
        status, body = await self.upload(path + "class-list-with-problems.csv", self.cookie, self.data("class-list-with-problems.csv"), "text/csv")
        self.assertEqual((status, body["count"]), (200, 3), body)
        self.assertEqual(body["skipped"], [{"row": 4, "reason": "JAC card number already listed above"},
                                           {"row": 5, "reason": "JAC card number is not nine digits"},
                                           {"row": 7, "reason": "missing first or last name"}])

    async def test_the_regular_exam_questions_in_word_and_pdf(self) -> None:
        status, body = await self.questions(self.oral, "easy-exam-questions.docx")
        self.assertEqual((status, body["found"], body["added"], body["skipped_total"]), (200, 8, 8, 0), body)
        added = [q for q in body["bank"]["questions"] if q.get("origin") == "professor"]
        self.assertEqual(added[0]["text"], "What color is the sky on a clear day?")
        self.assertEqual([q["follow_up"] for q in added if q.get("follow_up")], ["What color is it at sunset?", "When would you leave it at home?"])
        if materials_md.pdf_available() is None:
            self.skipTest("no PDF library on this computer (the class server has pypdf)")
        status, body = await self.questions(self.oral, "easy-exam-questions.pdf")   # the same eight questions: all already there
        self.assertEqual((status, body["found"], body["added"], body["duplicates"], body["skipped_total"]), (200, 8, 0, 8, 0), body)

    async def test_the_twenty_five_index_card_questions(self) -> None:
        status, body = await self.questions(self.cards, "index-cards-25-questions.docx")
        self.assertEqual((status, body["found"], body["added"], body["visible"], body["skipped_total"]), (200, 25, 25, 25, 0), body)
        texts = [q["text"] for q in body["bank"]["questions"]]
        self.assertEqual(len(set(texts)), 25)
        self.assertEqual(len([t for t in texts if t.startswith("What color")]), 11)
        self.assertEqual(len([t for t in texts if " times " in t]), 14)


if __name__ == "__main__":
    unittest.main()
