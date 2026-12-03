# Ready files to upload on camera

Written 2026-11-11. Every name, number and question here is invented. The JAC card numbers start with `9000000`,
which no real card has. Nothing in this folder is student data.

`controller/tests/test_uploads_e2e.py` uploads each file through the real edge and gateway handlers, as a professor
account made with **Create account**, and checks the result written below.

## Before you start

1. Open the class server page and pick **Professor**, or press **Create account** under Professor and make an account.
2. A new account has no course. Open **Question banks**, press **New course** (for example `Demo Course 101`), then
   **+ New exam in this course** twice: one exam with the mode **Oral exam**, one with the mode **Index cards**.

## The files

| File | Screen and button | What you should see |
|---|---|---|
| `class-list-12-students.csv` | **Setup**, pick the course, scroll to **Student check-in**, **Class list for ...**, press **Upload class list (CSV)** | `Imported 12 students.` and `12 students · from class-list-12-students.csv`. **View the class list** shows the 12 rows. |
| `class-list-with-problems.csv` | the same button (it now says **Replace class list**) | `Imported 3 students. Skipped 3 rows: row 4 (JAC card number already listed above); row 5 (JAC card number is not nine digits); row 7 (missing first or last name).` |
| `easy-exam-questions.docx` | **Question banks**, open the **Oral exam** exam, in the **Questions** section press **Upload question list** | `Added 8 of 8 questions from easy-exam-questions.docx.` The eight questions appear in the list, two of them with a written follow-up. |
| `easy-exam-questions.pdf` | the same button, after the Word file | `Added 0 of 8 questions from easy-exam-questions.pdf (skipped: 8 already in the exam).` It holds the same eight questions, so this shows that a PDF is read and that nothing is added twice. Upload it first instead to see `Added 8 of 8`. |
| `index-cards-25-questions.docx` | **Setup**, pick the **Index cards** exam (press **Use the exam's mode** if it is offered), then **Upload question list** in the cards panel under Mode. **Question banks**, **Upload question list** on that exam works too. | `Added 25 of 25 questions from index-cards-25-questions.docx.` and `25 of 25 cards have questions`: a full table. |

After uploading, press **Save setup** on Setup when you want students to get that exam.

## What each upload accepts

| Upload | Where | File types | Size limit |
|---|---|---|---|
| Class list | Setup, Student check-in | CSV text. Columns `first_name`, `last_name`, `jac_number`, optional `preferred_name`, in any order and any case; extra columns are ignored. Also one `Name` column (`Last, First` or `First Last`) and a Canvas gradebook export. Excel's **CSV UTF-8**, **CSV**, **Unicode Text** and **CSV (Macintosh)** all work, with commas, semicolons or tabs. | 5 MB, 5000 students |
| Question list | Question banks (any exam) and Setup (Index cards) | `.docx`, `.pptx`, `.pdf`, `.csv`, `.md`, `.txt`. One question per numbered or bulleted line, or per line ending with a question mark; at least three words. A line starting with `Follow-up:` belongs to the question above it. A heading (or a slide title) is the topic. CSV: a `question` column, optional `follow_up` and `topic`; without a header, column 1 is the question and column 2 its follow-up. | 20 MB; a bank holds 60 questions, an Index cards table shows 25 |
| Course material | Question banks, Course materials, **Choose files to upload** | `.docx`, `.pptx`, `.xlsx`, `.pdf`, `.csv`, `.md`, `.txt`. Old `.doc`, `.ppt` and `.xls` files are stored but not read; the row says to save them in the new format. | 60 MB |
| Exam background | Avatars and backgrounds, **Upload a background** | a photo: JPEG, PNG, WebP or iPhone HEIC | 20 MB |
| Avatar photo and voice | Avatars and backgrounds, **Create a pixel avatar** | a photo (the same formats) or a webcam snapshot; the voice is recorded in the page | 15 MB photo, 25 MB voice |

There is no separate upload for JAC cards: the JAC card numbers come in with the class list, and a student types
their own number at check-in.

A file that is too large or empty is refused by the page at once. Any other refusal is one sentence from the
server that says what to do (the wrong kind of file, an old Word format, a workbook instead of a CSV, no questions
found, a scanned PDF with no text).
