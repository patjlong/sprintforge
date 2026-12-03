"""The class list upload, end to end: Setup, "Upload class list (CSV)" (2026-11-11).

    py -3.12 controller/tests/test_upload_class_list.py

Real files through the real edge and the real gateway handler (sfstack.StackCase), as a professor account made on
the page: POST /gw/catalog/roster/upload with the file as the body, then GET /gw/catalog/roster. Checked: a plain
CSV; the CSV Excel saves (UTF-8 with its marker, CR LF, a trailing blank line, quoted commas, extra columns, the
header in another case and order); 30 students; duplicates and bad JAC card numbers, each reported with its row;
Excel's other text exports (Unicode Text, the older Windows encoding, semicolons, tabs, a Mac CSV); a workbook, a
picture, an empty file and a header with no students, each refused in plain words and never with a dropped
connection; a second upload replacing the first; and two accounts whose courses have the same title, each
keeping its own list. Every name and number is invented (the numbers start with 9000000, which no card has).
"""
from __future__ import annotations

import csv
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sfstack import StackCase  # noqa: E402

FIRST = ["Avery", "Blake", "Casey", "Devon", "Emery", "Finley", "Gray", "Harper", "Indigo", "Jules", "Kai", "Logan",
         "Marlow", "Noel", "Oakley", "Parker", "Quinn", "Reese", "Sage", "Tatum", "Uma", "Vale", "Wren", "Xen", "Yael",
         "Zion", "Arden", "Briar", "Cove", "Dale"]


def people(count: int) -> list[tuple[str, str, str]]:
    """Invented students: (first name, last name, a nine-digit number that is obviously made up)."""
    return [(FIRST[i], f"Sample{i + 1}", f"9000000{i + 1:02d}") for i in range(count)]


def plain_csv(rows: list[tuple[str, str, str]], end: str = "\n", sep: str = ",") -> str:
    return sep.join(("first_name", "last_name", "jac_number")) + end + "".join(sep.join(row) + end for row in rows)


def excel_csv(rows: list[tuple[str, str, str]]) -> bytes:
    """What Excel writes with Save As, CSV UTF-8: the marker, CR LF, quotes around a cell with a comma, and here
    also extra columns, another header spelling and order, and blank lines at the end."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(["Section", "JAC Number", "LAST NAME", "First Name", "Email", "Notes"])
    for index, (first, last, jac) in enumerate(rows):
        writer.writerow(["0001", jac, last + (", Jr." if index == 2 else ""), first, f"{first.lower()}@example.invalid",
                         "likes, commas" if index == 4 else ""])
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8") + b"\r\n\r\n"


class ClassListUploadTests(StackCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.cookie = await self.new_account("ada.sample")
        self.course, self.exam = await self.course_and_exam(self.cookie)

    async def send(self, data: bytes, name: str = "class-list.csv", cookie: dict | None = None, course: str | None = None):
        return await self.upload(f"/gw/catalog/roster/upload?course={course or self.course}&name={name}",
                                 cookie or self.cookie, data, "text/csv")

    async def saved(self, cookie: dict | None = None, course: str | None = None) -> dict:
        status, body = await self.get(f"/gw/catalog/roster?course={course or self.course}", cookie or self.cookie)
        self.assertEqual(status, 200, body)
        return body

    async def test_a_plain_csv(self) -> None:
        status, body = await self.send(plain_csv(people(12)).encode())
        self.assertEqual((status, body["count"], body["skipped"], body["source"]), (200, 12, [], "class-list.csv"))
        self.assertEqual(body["students"][0], {"first_name": "Avery", "last_name": "Sample1", "preferred_name": "",
                                               "jac_number": "900000001"})
        self.assertEqual((await self.saved())["count"], 12)                # and it is there on the next read

    async def test_the_csv_excel_saves(self) -> None:
        status, body = await self.send(excel_csv(people(12)), "Class List (Excel).csv")
        self.assertEqual((status, body["count"], body["skipped"]), (200, 12, []), body)
        self.assertEqual([s["jac_number"] for s in body["students"]], [jac for _, _, jac in people(12)])
        self.assertEqual(body["students"][2]["last_name"], "Sample3, Jr.")  # the quoted comma stayed in its cell
        self.assertEqual(body["students"][0]["first_name"], "Avery")        # the marker did not hide the first header

    async def test_thirty_students(self) -> None:
        status, body = await self.send(plain_csv(people(30)).encode())
        self.assertEqual((status, body["count"], body["skipped"]), (200, 30, []))
        self.assertEqual(len({s["jac_number"] for s in body["students"]}), 30)

    async def test_duplicates_and_bad_numbers_are_reported_by_row(self) -> None:
        text = ("first_name,last_name,jac_number\n"
                "Avery,Sample1,900000001\n"          # row 2
                "Blake,Sample2,900000002\n"          # row 3
                "Avery,Sample1,900000001\n"          # row 4: the same number again
                "Casey,Sample3,90000003\n"           # row 5: eight digits (Excel dropped a zero)
                "Devon,Sample4,9000-00004\n"         # row 6: a dash is fine
                ",Sample5,900000005\n"               # row 7: no first name
                "Finley,Sample6,ABCDEFGHI\n"         # row 8: not a number
                "Gray,Sample7,012345678\n")          # row 9: a leading zero is kept
        status, body = await self.send(text.encode())
        self.assertEqual(status, 200, body)
        self.assertEqual([s["jac_number"] for s in body["students"]], ["900000001", "900000002", "900000004", "012345678"])
        self.assertEqual(body["skipped"], [{"row": 4, "reason": "JAC card number already listed above"},
                                           {"row": 5, "reason": "JAC card number is not nine digits"},
                                           {"row": 7, "reason": "missing first or last name"},
                                           {"row": 8, "reason": "JAC card number is not nine digits"}])
        self.assertEqual((await self.saved())["skipped"], body["skipped"])   # the page can show them again later

    async def test_excels_other_text_exports(self) -> None:
        rows = people(12)
        accented = [("José", "Muñoz-Sample", "900000001"), ("Zoë", "Sample2", "900000002")]
        cases = {
            "Unicode Text (UTF-16, tabs)": (plain_csv(rows, "\r\n", "\t").encode("utf-16"), 12),
            "UTF-16 with commas": (plain_csv(rows, "\r\n").encode("utf-16"), 12),
            "the older Windows encoding": (plain_csv(accented, "\r\n").encode("cp1252"), 2),
            "semicolons": (plain_csv(rows, "\r\n", ";").encode(), 12),
            "tabs": (plain_csv(rows, "\n", "\t").encode(), 12),
            "a Mac CSV (carriage returns only)": (plain_csv(rows, "\r").encode(), 12),
            "UTF-8 with accents": (plain_csv(accented).encode("utf-8"), 2),
        }
        for label, (data, count) in cases.items():
            status, body = await self.send(data)
            self.assertEqual((status, body.get("count"), body.get("skipped")), (200, count, []), f"{label}: {body}")
            if count == 2:
                self.assertEqual((body["students"][0]["first_name"], body["students"][0]["last_name"]),
                                 ("José", "Muñoz-Sample"), label)

    async def test_a_canvas_gradebook_export(self) -> None:
        text = ('Student,ID,SIS User ID,SIS Login ID,Section,Quiz 1\n    Points Possible,,,,,10\n'
                '"Sample1, Avery",1001,900000001,asample,0001,9\n"Sample2, Blake",1002,900000002,bsample,0001,8\n')
        status, body = await self.send(text.encode())
        self.assertEqual((status, body["count"]), (200, 2), body)
        self.assertEqual([(s["first_name"], s["last_name"]) for s in body["students"]], [("Avery", "Sample1"), ("Blake", "Sample2")])

    async def test_files_that_are_not_a_class_list_are_refused_in_plain_words(self) -> None:
        await self.send(plain_csv(people(3)).encode())
        workbook = "That is a workbook or document, not a CSV file. In Excel choose File, Save As, CSV UTF-8 (Comma delimited), then upload that file."
        not_csv = ("That file could not be read as a class list. Save it as CSV (in Excel: File, Save As, CSV UTF-8), then "
                   "upload that file. Download the sample to see the layout.")
        cases = {
            "an Excel workbook (.xlsx)": (b"PK\x03\x04" + bytes(300), workbook),
            "an old Excel workbook (.xls)": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600), workbook),
            "a picture": (b"\x89PNG\r\n\x1a\n" + bytes(200), not_csv),
            "UTF-16 with no marker": ("first_name,last_name,jac_number\r\n".encode("utf-16-le"), not_csv),
            "a broken UTF-16 file": (b"\xff\xfe\x00\xd8\x00", not_csv),
            "an empty file": (b"", "That file is empty."),
            "only blank lines": (b"\r\n\r\n", "That file is empty."),
            "the header and no students": (b"first_name,last_name,jac_number\r\n", "That file has the column names but no students under them."),
            "no JAC column": (b"first_name,last_name,email\nAvery,Sample1,a@example.invalid\n",
                              "The class list needs a JAC card number column and either first_name and last_name columns or one "
                              "name column. Download the sample to see the layout."),
            "numbers Excel turned into something else": (b"first_name,last_name,jac_number\nAvery,Sample1,12345678\nBlake,Sample2,9.00E+08\n",
                                                         "No usable students were found in that file. Check the JAC card numbers have nine digits."),
        }
        for label, (data, message) in cases.items():
            status, body = await self.send(data)
            self.assertEqual((status, body), (400, {"error": message}), label)
        self.assertEqual((await self.saved())["count"], 3)                 # a refused file leaves the saved list alone
        self.assertNotIn(("upload_error", {"route": "/catalog/roster/upload", "error": "Error"}), self.fake.events)

    async def test_a_second_upload_replaces_the_first(self) -> None:
        await self.send(plain_csv(people(30)).encode(), "old.csv")
        status, body = await self.send(plain_csv(people(5)).encode(), "new.csv")
        self.assertEqual((status, body["count"], body["source"]), (200, 5, "new.csv"))
        self.assertEqual((await self.saved())["count"], 5)

    async def test_each_account_keeps_its_own_list_even_with_the_same_course_title(self) -> None:
        other = await self.new_account("ben.sample")
        other_course, _ = await self.course_and_exam(other)                 # the same title as ada's course
        self.assertNotEqual(other_course, self.course)
        await self.send(plain_csv(people(12)).encode(), "ada.csv")
        status, body = await self.send(plain_csv(people(3)).encode(), "ben.csv", cookie=other, course=other_course)
        self.assertEqual((status, body["count"]), (200, 3))
        self.assertEqual(((await self.saved())["count"], (await self.saved())["source"]), (12, "ada.csv"))
        self.assertEqual((await self.saved(other, other_course))["count"], 3)
        # ben cannot upload into, read or remove ada's list: her course does not exist for him
        self.assertEqual((await self.send(plain_csv(people(1)).encode(), cookie=other))[0], 404)
        self.assertEqual((await self.get(f"/gw/catalog/roster?course={self.course}", other))[0], 404)
        self.assertEqual((await self.post("/gw/catalog/roster/delete", other, {"course": self.course}))[0], 404)
        self.assertEqual((await self.saved())["count"], 12)


if __name__ == "__main__":
    unittest.main()
