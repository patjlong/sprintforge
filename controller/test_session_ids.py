"""Exam session ids cannot be guessed. The student routes (answer, reconnect, repeat, end) take only the
session id, so the id is the student's credential: a start time plus 128 random bits, where it used to be a
start time plus 16. Records saved under the old short ids still open."""
import json
import re
import unittest

import numpy as np

from recordings import encode_audio, path_for
import test_session_details

NEW_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{32}")
OLD_ID = "20261013-120000-abcd"


class SessionIdTests(test_session_details.SessionDetailsTests):
    def test_new_id_keeps_the_time_prefix_and_carries_128_random_bits(self):
        first, second = self.start(), self.start()
        for session_id in (first, second):
            self.assertRegex(session_id, NEW_ID)
            self.assertTrue(NEW_ID.fullmatch(session_id), session_id)
        self.assertNotEqual(first.rsplit("-", 1)[1], second.rsplit("-", 1)[1])
        self.assertEqual(self.engine.get(first)["id"], first)
        self.assertTrue((self.engine.session_dir / f"{first}.json").is_file())

    def test_sessions_still_list_newest_first(self):
        session_id = self.start()
        older = self.engine.get(session_id)
        older["id"] = "20200101-000000-" + "f" * 32
        self.engine._save(older)
        self.assertEqual([row["id"] for row in self.engine.list_sessions()], [session_id, older["id"]])

    def test_record_saved_under_an_old_short_id_still_opens(self):
        record = self.engine.get(self.start())
        record["id"] = OLD_ID
        (self.engine.session_dir / f"{OLD_ID}.json").write_text(json.dumps(record), encoding="utf-8")
        self.assertEqual(self.engine.get(OLD_ID)["id"], OLD_ID)
        self.assertTrue(self.engine.end(OLD_ID)["done"])
        self.assertEqual(path_for(self.root, OLD_ID, "a" * 32).name, f"{OLD_ID}-{'a' * 32}.wav")

    def test_a_spoken_answer_is_saved_and_played_back_under_a_new_id(self):
        self.engine.recording_dir = self.root / "answer-recordings"
        session_id = self.start()
        self.engine.answer(session_id, "Please skip this question.", encode_audio(np.zeros(1600, dtype=np.float32)))
        answer = next(t for t in self.engine.get(session_id)["turns"] if t["speaker"] == "student")
        self.assertTrue(self.engine.recording(session_id, answer["recording"]["id"]).startswith(b"RIFF"))

    def test_ids_of_any_other_shape_are_refused(self):
        tail = "0123456789abcdef0123456789abcdef"
        for bad in ("", "../../config/courses", "20261013-120000-", "20261013-120000-abc", "20261013-120000-abcde",
                    "20261013-120000-" + tail[:31], "20261013-120000-" + tail + "0", "20261013-120000-" + tail.upper(),
                    "20261013-120000-" + tail + "/..", "x20261013-120000-" + tail, "20261013-120000-" + tail + "\n"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.engine.get(bad)
                with self.assertRaises(ValueError):
                    path_for(self.root, bad, "a" * 32)


if __name__ == "__main__":
    unittest.main()
