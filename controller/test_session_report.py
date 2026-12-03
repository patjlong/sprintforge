"""The professor's exam report (session_report.py): the whiteboard layout's data, its links, and never a grade.

Run from the controller folder:  python -m unittest test_session_report
"""
import html
import io
import json
import re
import shutil
import tempfile
import threading
import unittest
import wave
import http.client
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urljoin, urlsplit

import numpy as np

import gateway
import session_report
from catalog import Catalog
from interview import InterviewEngine
from recordings import encode_audio, path_for
from test_consent import acceptance
from test_http_api import FakeGateway, ModelDown

STUDENT = {"first_name": "Test", "last_name": "Student", "jac_number": "001234567"}
LECTURE = "Requirements lecture.md"


def speech(seconds, pause=None, f0=150.0):
    """A voiced tone with an optional silent gap (start, end) in seconds, as a saved answer recording."""
    t = np.arange(int(16000 * seconds)) / 16000
    signal = 0.3 * np.sin(2 * np.pi * f0 * t) * (1 + 0.4 * np.sin(2 * np.pi * 3 * t))
    if pause:
        signal[int(16000 * pause[0]):int(16000 * pause[1])] = 0
    return encode_audio(signal.astype(np.float32))


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        for key in ("href", "src"):
            if attrs.get(key):
                self.links.append(attrs[key])


class ReportFixture(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        shutil.copytree(Path(__file__).resolve().parents[1] / "config", self.root / "config")
        self.catalog = Catalog(self.root, Mock())
        self.engine = InterviewEngine(self.root, ModelDown(), Mock(return_value="Can you give an example?"), Mock(), Mock(), Mock(),
                                      self.catalog, moves={"enabled": False})
        self.engine.recording_dir = self.root / "answer-recordings"
        setup = self.engine.setup()
        self.catalog.store_material(setup["course"]["id"], setup["exam"]["id"], LECTURE,
                                    b"# Requirements\n\nFunctional requirements say what a system does.\n")
        bank = self.engine.bank(setup["exam"]["bank_id"])
        bank["questions"][0].update({"origin": "materials", "source": {"file": LECTURE, "where": "Requirements"},
                                     "strong_points": ["Functional requirement describes behavior|what the system does",
                                                       "Nonfunctional requirement describes quality"]})
        bank["questions"][1].update({"origin": "materials", "source": {"file": "Removed slides.pptx", "where": "Slide 2"}})
        self.engine.save_bank(bank)

    def tearDown(self):
        self.folder.cleanup()

    def start(self):
        with patch("interview.threading.Thread.start"):
            return self.engine.start(None, "", acceptance(), STUDENT)["session_id"]

    def exam(self):
        """Two spoken answers to question 1 (the model is down, so a follow-up comes first), then a typed one."""
        sid = self.start()
        self.engine.answer(sid, "Um, I think a functional requirement is what the system does. I'm not sure about the other.",
                           speech(5, pause=(1.5, 3.0)))
        self.engine.answer(sid, "Maybe uptime, kind of.", speech(3))
        self.engine.answer(sid, "A use case is a goal.")
        return sid


class ReportDataTests(ReportFixture):
    def test_rows_follow_the_whiteboard_columns(self):
        sid = self.exam()
        report = session_report.build(self.engine.get(sid), self.engine.recording_dir, self.catalog)
        first = report["rows"][0]
        self.assertEqual(first["number"], 1)
        self.assertTrue(first["question"]["text"].startswith("What is the difference"))
        self.assertEqual([a["kind"] for a in first["asked"]][:2], ["question", "follow_up"])
        self.assertTrue(all(a["clock"] and a["elapsed"] is not None for a in first["asked"]))
        self.assertEqual(len(first["responses"]), 2)
        one, two = first["responses"]
        self.assertTrue(one["recording"]["link"].startswith(f"recording?session_id={sid}&recording_id="))
        # QE, QA and R all open the question's page; R also starts that answer playing
        self.assertEqual(first["question"]["link"], f"report_question?id={sid}&n=1")
        self.assertEqual(first["asked"][0]["link"], f"report_question?id={sid}&n=1#asked")
        self.assertEqual(one["link"], f"report_question?id={sid}&n=1&play={one['turn_index']}#a{one['turn_index']}")
        self.assertEqual(one["full_recording_at"], 0.0)
        self.assertEqual(two["full_recording_at"], 6.0)          # 5 s answer + the 1 s gap
        self.assertEqual(first["documents"][0]["link"], f"report_material?id={sid}&name=Requirements%20lecture.md")
        gone = report["rows"][1]["documents"][0]
        self.assertFalse(gone["available"])
        self.assertIsNone(gone["link"])
        typed = report["rows"][1]["responses"][0]
        self.assertEqual(typed["input"], "text")
        self.assertIsNone(typed["recording"])
        self.assertFalse(report["rows"][2]["reached"])
        self.assertEqual(report["full_recording"]["answers"], 2)

    def test_voice_and_content_are_measured(self):
        sid = self.exam()
        response = session_report.build(self.engine.get(sid), self.engine.recording_dir, self.catalog)["rows"][0]["responses"][0]
        voice, content = response["voice"], response["content"]
        self.assertEqual(voice["seconds"], 5.0)
        self.assertEqual(voice["pauses_over_1s"], 1)
        self.assertAlmostEqual(voice["longest_pause"], 1.5, delta=0.1)
        self.assertAlmostEqual(voice["pitch"]["median_hz"], 150, delta=5)
        self.assertEqual(content["fillers"], {"um": 1})
        self.assertEqual(content["hedges"], {"i think": 1, "i'm not sure": 1})   # "not sure" is not counted twice
        self.assertIn("functional", content["expected_points"][0]["words_heard"])
        self.assertIn("behavior", content["expected_points"][0]["words_not_heard"])

    def test_silence_is_reported_as_no_speech(self):
        facts = session_report.voice_facts([0] * 32000)
        self.assertEqual(facts, {"seconds": 2.0, "speech_heard": False})

    def test_table_chips_match_what_was_heard(self):
        sid = self.exam()
        rows = session_report.build(self.engine.get(sid), self.engine.recording_dir, self.catalog)["rows"]
        paused, steady = (session_report._chips(r) for r in rows[0]["responses"])
        self.assertIn("1 long pause", paused)
        self.assertNotIn("No speech heard", steady)               # speech with no long pause is still speech
        self.assertFalse(any("pause" in chip for chip in steady))
        silent = dict(rows[0]["responses"][1], voice=session_report.voice_facts([0] * 32000))
        self.assertIn("No speech heard", session_report._chips(silent))

    def test_counts_are_named_for_what_was_counted(self):
        sid = self.exam()
        report = session_report.build(self.engine.get(sid), self.engine.recording_dir, self.catalog)
        chips = session_report._chips(report["rows"][0]["responses"][0])
        self.assertIn("Filler sounds: um", chips)
        self.assertTrue(any(chip.startswith("Phrases such as maybe or I think: ") for chip in chips), chips)
        page = session_report.render_html(report) + session_report.render_question_page(report, 1)
        for label in ("Filler sounds, counted", "Phrases such as maybe or I think, counted"):
            self.assertIn(label, page)
        for old in ("Fillers:", "Hedges:", "Filler words", "Hedging words", "Hedging"):
            self.assertNotIn(old, page)
            self.assertFalse(any(old in chip for chip in chips), chips)
        session_report.assert_no_grade(report)                    # still nothing that reads like a grade

    def test_speaking_speed_needs_five_seconds_of_answer(self):
        words = "one two three four five six seven eight"
        self.assertIsNone(session_report.content_facts(words, {}, 4)["words_per_minute"])
        self.assertIsNone(session_report.content_facts(words, {}, 4.9)["words_per_minute"])
        self.assertEqual(session_report.content_facts(words, {}, 5)["words_per_minute"], 96)
        self.assertEqual(session_report.content_facts(words, {}, 6)["words_per_minute"], 80)
        self.assertIsNone(session_report.content_facts(words, {}, None)["words_per_minute"])
        sid = self.exam()
        rows = session_report.build(self.engine.get(sid), self.engine.recording_dir, self.catalog)["rows"]
        five, three = rows[0]["responses"]                         # a 5 second answer, then a 3 second one
        self.assertTrue(any(chip.endswith("words/min") for chip in session_report._chips(five)))
        self.assertFalse(any(chip.endswith("words/min") for chip in session_report._chips(three)))

    def test_never_a_grade(self):
        sid = self.exam()
        session = self.engine.get(sid)
        answer = next(t for t in session["turns"] if t["speaker"] == "student")
        answer["attainment"] = {"level": "partial", "status": "ready", "explanation": "AI COVERAGE TEXT", "points": []}
        answer["professor_attainment"] = {"level": "demonstrated", "note": "PROFESSOR DECISION TEXT"}
        session["professor_notes"] = "B+ PRIVATE NOTE"
        self.engine._save(session)
        report = session_report.build(self.engine.get(sid), self.engine.recording_dir, self.catalog)
        page = session_report.render_html(report) + "".join(session_report.render_question_page(report, row["number"])
                                                            for row in report["rows"])
        dumped = json.dumps(report)
        for text in ("AI COVERAGE TEXT", "PROFESSOR DECISION TEXT", "B+ PRIVATE NOTE", "Partially demonstrated", '"partial"'):
            self.assertNotIn(text, dumped)
            self.assertNotIn(text, page)
        self.assertNotIn("Demonstrated", page)
        self.assertNotIn("routing", page.lower())
        with self.assertRaises(AssertionError):
            session_report.assert_no_grade({"rows": [{"responses": [{"score": 3}]}]})

    def test_full_recording_joins_answers_and_skips_a_missing_file(self):
        sid = self.exam()
        session = self.engine.get(sid)
        with wave.open(io.BytesIO(session_report.full_recording(session, self.engine.recording_dir))) as wav:
            self.assertEqual((wav.getframerate(), wav.getnframes()), (16000, 16000 * (5 + 1 + 3)))
        first = next(t for t in session["turns"] if t.get("recording"))
        path_for(self.engine.recording_dir, sid, first["recording"]["id"]).unlink()
        report = session_report.build(session, self.engine.recording_dir, self.catalog)
        self.assertEqual((report["full_recording"]["answers"], report["full_recording"]["missing"]), (1, 1))
        self.assertFalse(report["rows"][0]["responses"][0]["recording"]["available"])
        with wave.open(io.BytesIO(session_report.full_recording(session, self.engine.recording_dir))) as wav:
            self.assertEqual(wav.getnframes(), 16000 * 3)

    def test_no_recordings_means_no_full_recording(self):
        sid = self.start()
        self.engine.answer(sid, "Typed only.")
        session = self.engine.get(sid)
        self.assertFalse(session_report.build(session, self.engine.recording_dir, self.catalog)["full_recording"]["available"])
        with self.assertRaises(FileNotFoundError):
            session_report.full_recording(session, self.engine.recording_dir)

    def test_documents_are_limited_to_this_sessions_sources(self):
        sid = self.exam()
        session = self.engine.get(sid)
        body, kind, name = session_report.material_file(self.catalog, session, LECTURE, False)
        self.assertIn(b"Functional requirements", body)
        self.assertEqual((kind, name), ("text/plain; charset=utf-8", None))
        body, _, _ = session_report.material_file(self.catalog, session, LECTURE, True)
        self.assertIn(b"source:", body)                          # the converted Markdown with its front matter
        for name in ("index.json", "../index.json", "Removed slides.pptx", ""):
            with self.subTest(name=name), self.assertRaises(FileNotFoundError):
                session_report.material_file(self.catalog, session, name, False)

    def test_question_page_plays_the_answer_and_shows_its_transcript(self):
        sid = self.exam()
        report = session_report.build(self.engine.get(sid), self.engine.recording_dir, self.catalog)
        one, two = report["rows"][0]["responses"]
        page = session_report.render_question_page(report, 1, play=two["turn_index"])
        self.assertIn(f'<audio controls preload="metadata" autoplay src="{html.escape(two["recording"]["link"])}"', page)
        self.assertEqual(page.count(" autoplay "), 1)                      # only the answer that was clicked
        self.assertIn(f'id="a{two["turn_index"]}"', page)
        self.assertIn(html.escape(one["text"]), page)                      # every transcript in full
        self.assertIn("Maybe uptime, kind of.", page)
        self.assertNotIn(" autoplay ", session_report.render_question_page(report, 1))
        typed = session_report.render_question_page(report, 2)
        self.assertIn("The student typed this answer", typed)
        self.assertIn("A use case is a goal.", typed)
        with self.assertRaises(FileNotFoundError):
            session_report.render_question_page(report, 99)

    def test_student_text_is_escaped(self):
        sid = self.start()
        self.engine.answer(sid, '<script>alert("x")</script> & "quotes"')
        report = session_report.build(self.engine.get(sid), self.engine.recording_dir, self.catalog)
        page = session_report.render_html(report) + session_report.render_question_page(report, 1)
        self.assertNotIn("<script>", page)
        self.assertNotIn("_blank", page)                                  # the box's WebKit window ignores new-window links
        self.assertIn(html.escape('<script>alert("x")</script>'), page)


class ReportHttpTests(ReportFixture):
    """Every link on the page answers through the real gateway handler, resolved the way a browser would."""

    def setUp(self):
        super().setUp()
        self.fake = FakeGateway(self.root)
        self.fake.catalog, self.fake.interview = self.catalog, self.engine
        gateway.Handler.gateway = self.fake
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), gateway.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def get(self, path, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        connection.request("GET", path, headers=headers or {})
        response = connection.getresponse()
        self.last_headers = response
        return response.status, response.getheader("Content-Type"), response.read()

    def test_page_and_every_link_answer(self):
        """Open the report the way a browser on the server does, then every page and file it links to, two levels deep."""
        sid = self.exam()
        start = f"/interview/report_page?id={sid}"
        seen, queue, pages = set(), [start], 0
        while queue:
            path = queue.pop(0)
            if path in seen:
                continue
            seen.add(path)
            status, kind, body = self.get(path)
            self.assertEqual(status, 200, path)
            if not kind.startswith("text/html"):
                continue
            pages += 1
            text = body.decode("utf-8")
            parser = Links()
            parser.feed(text)
            for link in parser.links:
                if link == session_report.APP_LINK:   # Back to Sessions: from the real /gw/ address it opens the app
                    self.assertEqual(urljoin("https://box/gw" + path, link), "https://box/?mode=live#/professor")
                    continue
                target = urljoin("http://box" + path, html.unescape(link))
                parts = urlsplit(target)
                self.assertEqual(parts.netloc, "box", "every link stays on the same machine")
                self.assertTrue(parts.path.startswith("/interview/"), target)   # under /gw/interview/ behind the proxy
                if parts.fragment and not parts.fragment.startswith("t="):
                    _, _, linked = self.get(parts.path + ("?" + parts.query if parts.query else ""))
                    self.assertIn(f'id="{parts.fragment}"', linked.decode("utf-8", "replace"), target)
                queue.append(parts.path + ("?" + parts.query if parts.query else ""))
        self.assertGreaterEqual(pages, 4)              # the report and its question pages
        self.assertTrue(any("report_question" in p and "play=" in p for p in seen))
        self.assertTrue(any(p.startswith("/interview/recording?") for p in seen))
        self.assertTrue(any(p.startswith("/interview/report_material?") for p in seen))

    def test_audio_seeks_with_byte_ranges(self):
        sid = self.exam()
        status, _, whole = self.get(f"/interview/report_audio?id={sid}")
        self.assertEqual(status, 200)
        self.assertEqual(self.last_headers.getheader("Accept-Ranges"), "bytes")
        status, _, part = self.get(f"/interview/report_audio?id={sid}", {"Range": "bytes=100-199"})
        self.assertEqual((status, part), (206, whole[100:200]))
        self.assertEqual(self.last_headers.getheader("Content-Range"), f"bytes 100-199/{len(whole)}")
        status, _, tail = self.get(f"/interview/report_audio?id={sid}", {"Range": "bytes=-50"})
        self.assertEqual((status, tail), (206, whole[-50:]))
        status, _, rest = self.get(f"/interview/report_audio?id={sid}", {"Range": f"bytes={len(whole) - 10}-"})
        self.assertEqual((status, rest), (206, whole[-10:]))
        self.assertEqual(self.get(f"/interview/report_audio?id={sid}", {"Range": f"bytes={len(whole)}-"})[0], 416)

    def test_json_audio_and_refusals(self):
        sid = self.exam()
        status, _, body = self.get(f"/interview/report?id={sid}")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["session"]["id"], sid)
        status, kind, _ = self.get(f"/interview/report_audio?id={sid}")
        self.assertEqual((status, kind), (200, "audio/wav"))
        self.assertEqual(self.get("/interview/report_page?id=../../config")[0], 400)
        self.assertEqual(self.get(f"/interview/report_material?id={sid}&name=index.json")[0], 404)
        self.assertEqual(self.get("/interview/report?id=20260101-000000-abcd")[0], 404)
        self.assertEqual(self.get(f"/interview/report_question?id={sid}&n=99")[0], 404)
        self.assertEqual(self.get(f"/interview/report_question?id={sid}&n=one")[0], 400)


if __name__ == "__main__":
    unittest.main()
