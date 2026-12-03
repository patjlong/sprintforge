"""Backfill must never replace a newer database transcript with an older session file
(review finding 5, release 2026.11.10-6): python controller/test_store_backfill_race.py

The race: backfill read a session file, a live answer then finished the exam and mirrored it, and backfill wrote
the older copy over the newer one (done became active, later turns were dropped).
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import db  # noqa: E402
import store  # noqa: E402
from test_db import invented_session  # noqa: E402

CODE = "20261110-100000-aabbccddaabbccddaabbccddaabbccdd"


class BackfillRaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp(prefix="sprintforge-race-"))
        self.path = self.folder / "test.db"
        db.migrate(self.path)
        store.sync_courses(self.path, [{"id": "lab", "title": "Invented Lab", "code": "INV 100"}])
        self.sessions = self.folder / "sessions"
        self.sessions.mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    def mirrored(self):
        conn = db.connect(self.path)
        try:
            return tuple(conn.execute("SELECT s.SessionStatus, s.EndDateTime, (SELECT COUNT(*) FROM SessionTurn_T t WHERE t.SessionID=s.SessionID) "
                                      "FROM Session_T s WHERE s.SessionCode=?", (CODE,)).fetchone())
        finally:
            conn.close()

    def older_file(self):
        """What backfill read before the last answer: one turn, still active, no end time."""
        record = invented_session(status="active", turns=invented_session()["turns"][:1])
        del record["ended"]
        (self.sessions / f"{CODE}.json").write_text(json.dumps(record), encoding="utf-8")

    def test_a_newer_finished_transcript_survives_an_older_file(self):
        self.assertTrue(store.save_attempt(self.path, invented_session(), self.folder))   # the live exam's final save
        self.assertEqual(self.mirrored(), ("done", "2026-11-10T10:09:00Z", 3))
        self.older_file()                                                                   # backfill's stale read
        counts = db.backfill(self.path, self.sessions, self.folder)
        self.assertEqual(self.mirrored(), ("done", "2026-11-10T10:09:00Z", 3))
        self.assertEqual((counts["copied"], counts["failed"], counts.get("newer_kept")), (0, 0, 1))

    def test_backfill_still_fills_an_empty_database_and_moves_an_attempt_forward(self):
        self.older_file()
        self.assertEqual(db.backfill(self.path, self.sessions, self.folder)["copied"], 1)
        self.assertEqual(self.mirrored(), ("active", None, 1))
        (self.sessions / f"{CODE}.json").write_text(json.dumps(invented_session()), encoding="utf-8")
        self.assertEqual(db.backfill(self.path, self.sessions, self.folder), {"copied": 1, "skipped": 0, "failed": 0})
        self.assertEqual(self.mirrored(), ("done", "2026-11-10T10:09:00Z", 3))


if __name__ == "__main__":
    unittest.main(verbosity=2)
