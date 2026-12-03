"""Every save of a spoken answer is bound to what was checked before speech recognition, and no session is read,
changed and saved outside the engine lock (Codex council re-vote 4 BLOCKING, 2026-11-24).

    py -3.12 controller/tests/test_post_asr_binding.py

Codex reproduced four orderings with loopback probes; each is replayed here with threading.Event pauses at
the exact point (no sleeps as synchronisation; an Event wait has a bound only so a broken test cannot hang the run):

- autoclose-snapshot: a reader (get, peek, export) paused after it read the session file, an upload that saves its
  turn and is acknowledged, then the reader resumes. Its auto-close wrote back the old snapshot with no student turn.
- unheard-wrong-question: a Q1 upload held in speech recognition, the exam moves to Q2, an empty result. nothing_heard
  answered 200 and the recording was kept under Q2.
- late-empty-hold: after End, a hold-to-talk upload that hears nothing answered answer_saved_after_close with only a
  text placeholder; the page then released a recording the server had not kept.
- late-draft: a review draft (draft=1) whose empty result arrived after End became a student turn and used up the
  late-answer slot, and with gate_unheard=1 an active draft kept a playable recording without Submit.

Also the same classes found while fixing them: a resend whose first upload saved meanwhile answered nothing_heard
instead of replaying the saved turn; an empty hold-to-talk upload whose turn moved on answered nothing_heard for the
wrong turn; and an upload without a submission id whose session closed while it was transcribed answered 200 with
nothing saved. Checked through the real gateway.Handler on a loopback port with stub recognizers. Invented data only.
"""
from __future__ import annotations

import json
import sys
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_gate_unheard as gate  # noqa: E402

import interview  # noqa: E402
from recordings import path_for  # noqa: E402

QUIET = gate.QUIET
TYPED = "An invented typed answer about cog ratios"
HANG_GUARD = 20                     # seconds: only so a broken test cannot hang the run, never for ordering


class Harness(gate.Harness):
    def hold_asr(self, *texts: str) -> list[tuple[threading.Event, threading.Event]]:
        """Speech recognition that stops on its nth call until the test releases it, then hears texts[n]."""
        gates = [(threading.Event(), threading.Event(), text) for text in texts]
        order = iter(gates)
        guard = threading.Lock()

        def asr(data: bytes, retain: bool = False, speech_only: bool = False) -> dict:
            with guard:
                held, release, text = next(order)
            held.set()
            release.wait(HANG_GUARD)
            return gate.recognized(text)

        self.heard.side_effect = asr
        for _, release, _ in gates:
            self.addCleanup(release.set)
        return [(held, release) for held, release, _ in gates]

    def upload_thread(self, sid: str, **fields) -> tuple[threading.Thread, dict]:
        replies: dict = {}
        thread = threading.Thread(target=lambda: replies.update(reply=self.upload(sid, **fields)))
        thread.start()
        return thread, replies

    def end(self, sid: str) -> tuple[int, dict]:
        return self.call("/interview/end", json.dumps({"session_id": sid}).encode())

    def recordings_of(self, sid: str) -> list[Path]:
        folder = self.fake.interview.recording_dir
        return sorted(folder.glob(f"*{sid}*")) if folder.exists() else []


class AutoCloseSnapshotTests(Harness):
    """Codex: _load read the session before it took the lock, so its auto-close could save a stale copy."""

    def test_codex_ordering_a_paused_reader_never_writes_back_its_old_snapshot(self) -> None:
        engine = self.fake.interview
        readers = {"get": engine.get, "peek": engine.peek, "export": engine.export_markdown}
        for name, read in readers.items():
            with self.subTest(reader=name):
                state = self.started()
                sid = state["session_id"]
                real_clock = engine.clock
                later = real_clock() + timedelta(days=3)          # far past the idle close
                in_flight = engine.uploading(sid, f"s-{name}")    # Codex: the upload is in flight
                in_flight.__enter__()
                engine.clock = lambda: later
                paused, resume = threading.Event(), threading.Event()
                real_loads = json.loads
                reader_name = f"snapshot-reader-{name}"

                def loads(text, *args, **kwargs):
                    value = real_loads(text, *args, **kwargs)
                    if threading.current_thread().name == reader_name and not paused.is_set():
                        paused.set()                              # the reader has read the session file
                        resume.wait(HANG_GUARD)
                    return value

                fake_json = SimpleNamespace(loads=loads, dumps=json.dumps, JSONDecodeError=json.JSONDecodeError)
                saved: dict = {}

                def upload() -> None:
                    try:
                        saved["state"] = engine.answer(sid, QUIET, submission_id=f"s-{name}",
                                                       expected_turn=state["audio_turn"])
                    finally:
                        in_flight.__exit__(None, None, None)

                try:
                    with mock.patch.object(interview, "json", fake_json):
                        reader = threading.Thread(target=lambda: read(sid), name=reader_name)
                        reader.start()
                        self.assertTrue(paused.wait(10), "the reader read the session")
                        reader_holds_lock = not engine.lock.acquire(blocking=False)
                        if not reader_holds_lock:
                            engine.lock.release()
                        writer = threading.Thread(target=upload)
                        writer.start()
                        if not reader_holds_lock:          # Codex's order: the upload saves and is acknowledged
                            writer.join(10)
                            self.assertIn("state", saved)
                        resume.set()
                        reader.join(10)
                        writer.join(10)
                finally:
                    engine.clock = real_clock
                self.assertIn("state", saved, "the upload was acknowledged")
                turns = [t for t in engine.get(sid)["turns"] if t["speaker"] == "student"]
                self.assertEqual([t["submission_id"] for t in turns], [f"s-{name}"],
                                 "an acknowledged answer is never overwritten by an older copy")


class UnheardBindingTests(Harness):
    """Codex: a Q1 upload held in speech recognition while the exam moved to Q2 was kept under Q2."""

    def test_codex_ordering_an_empty_q1_upload_is_never_filed_under_q2(self) -> None:
        for gate_unheard in (1, 0):
            with self.subTest(gate_unheard=gate_unheard):
                ((held, release),) = self.hold_asr("")
                state = self.started()
                sid = state["session_id"]
                engine = self.fake.interview
                upload, replies = self.upload_thread(sid, gate_unheard=gate_unheard, expected_turn=state["audio_turn"],
                                                     submission_id="q1-quiet")
                self.assertTrue(held.wait(10))
                # Q1 is answered (a typed answer at its time limit) and the examiner asks Q2
                moved = engine.time_up(sid, TYPED, expected_turn=state["audio_turn"], submission_id="typed-1")
                self.assertEqual(moved["question_number"], 2)
                release.set()
                upload.join(10)
                status, body = replies["reply"]
                self.assertEqual((status, body.get("code")), (409, "stale_turn"), body)
                session = engine.get(sid)
                self.assertEqual(session.get("unheard", []), [], "Q1 has its answer: nothing is filed under Q2")
                self.assertEqual([t["text"] for t in self.student_turns(sid)], [TYPED])

    def test_an_empty_upload_whose_question_has_no_answer_yet_is_kept_against_that_question(self) -> None:
        ((held, release),) = self.hold_asr("")
        state = self.started()
        sid = state["session_id"]
        engine = self.fake.interview
        upload, replies = self.upload_thread(sid, gate_unheard=1, expected_turn=state["audio_turn"], submission_id="q1-k")
        self.assertTrue(held.wait(10))
        engine.repeat(sid)                       # the turn moves on (a repeat line), the answer slot is still empty
        release.set()
        upload.join(10)
        status, body = replies["reply"]
        self.assertEqual((status, body.get("code")), (409, "stale_turn"), body)
        self.assertEqual(body["error"], interview.STALE_UNHEARD_KEPT)
        session = engine.get(sid)
        kept = session["unheard"]
        self.assertEqual(len(kept), 1)
        self.assertEqual((kept[0]["question_id"], kept[0]["turn"], kept[0]["submission_id"]),
                         (session["question_ids"][0], state["audio_turn"], "q1-k"))
        self.assertEqual(kept[0]["audio_check"], interview.NO_SPEECH_CHECK)
        self.assertTrue(path_for(engine.recording_dir, sid, kept[0]["recording"]["id"]).is_file())

    def test_an_old_empty_upload_is_kept_even_while_a_draft_is_held_for_the_new_turn(self) -> None:
        """Round-6 panel minor (2026-11-25): nothing_heard checked the held draft before the turn, so a gate_unheard
        recording for an old turn came back as a plain 400 (DRAFT_WAITING) and the page released it."""
        (held1, release1), (held2, release2) = self.hold_asr("", "An invented draft answer.")
        state = self.started()
        sid = state["session_id"]
        engine = self.fake.interview
        old, old_reply = self.upload_thread(sid, gate_unheard=1, expected_turn=state["audio_turn"], submission_id="q1-o")
        self.assertTrue(held1.wait(10))
        engine.repeat(sid)                       # the turn moves on; the first question still has no answer
        new_turn = len(engine.get(sid)["turns"])
        draft, draft_reply = self.upload_thread(sid, draft=1, expected_turn=new_turn, submission_id="q1-d")
        self.assertTrue(held2.wait(10))
        release2.set()
        draft.join(10)
        self.assertEqual(draft_reply["reply"][0], 200, draft_reply["reply"])
        release1.set()
        old.join(10)
        status, body = old_reply["reply"]
        self.assertEqual((status, body.get("code")), (409, "stale_turn"), body)
        self.assertEqual(body["error"], interview.STALE_UNHEARD_KEPT)
        self.assertEqual([k["submission_id"] for k in engine.get(sid)["unheard"]], ["q1-o"])

    def test_a_resend_whose_first_upload_saved_meanwhile_replays_the_saved_turn(self) -> None:
        (first_held, first_go), (second_held, second_go) = self.hold_asr(QUIET, "")
        state = self.started()
        sid = state["session_id"]
        fields = {"expected_turn": state["audio_turn"], "submission_id": "r-1"}
        first, first_reply = self.upload_thread(sid, **fields)
        self.assertTrue(first_held.wait(10))
        second, second_reply = self.upload_thread(sid, **fields)            # the page resent: the first reply was lost
        self.assertTrue(second_held.wait(10))
        first_go.set()
        first.join(10)
        self.assertEqual(first_reply["reply"][0], 200, first_reply)
        second_go.set()
        second.join(10)
        status, body = second_reply["reply"]
        self.assertEqual(status, 200, body)
        self.assertNotIn("nothing_heard", body)
        self.assertTrue(body.get("answer_replayed"), body)
        self.assertEqual(body["audio_turn"], first_reply["reply"][1]["audio_turn"])
        self.assertEqual([t["submission_id"] for t in self.student_turns(sid)], ["r-1"])


class LateEmptyTests(Harness):
    """Codex: after End, an empty hold-to-talk upload claimed success while its recording was dropped."""

    def test_codex_ordering_a_late_empty_upload_keeps_its_recording_for_every_kind(self) -> None:
        self.heard.side_effect = lambda data, retain=False, speech_only=False: gate.recognized("")
        for kind in ({}, {"gate_unheard": 1}, {"timed_out": 1}):
            with self.subTest(kind=kind):
                state = self.started()
                sid = state["session_id"]
                self.assertEqual(self.end(sid)[0], 200)
                status, body = self.upload(sid, expected_turn=state["audio_turn"], submission_id="late-e", **kind)
                self.assertEqual(status, 200, body)
                self.assertTrue(body.get("answer_saved_after_close"), body)
                turns = self.student_turns(sid)
                self.assertEqual(len(turns), 1)
                self.assertEqual(turns[0]["audio_check"], interview.NO_SPEECH_CHECK)
                self.assertTrue(path_for(self.fake.interview.recording_dir, sid, turns[0]["recording"]["id"]).is_file(),
                                "a success reply means the recording is on disk")

    def test_a_late_upload_whose_session_save_fails_leaves_no_orphan_recording(self) -> None:
        """Codex council re-vote 5 MAJOR (KI-30): _late writes the WAV before the JSON commit. A failed commit returned
        500 and left a WAV that delete_session could not find. The WAV is now removed unless the JSON names it; a
        failure of only the later Markdown export keeps it, because the turn was committed."""
        self.heard.side_effect = lambda data, retain=False, speech_only=False: gate.recognized("")
        engine = self.fake.interview
        state = self.started()
        sid = state["session_id"]
        self.assertEqual(self.end(sid)[0], 200)
        before = self.recordings_of(sid)
        with mock.patch.object(interview.sf_paths, "atomic_write_text", side_effect=OSError("disk full")):
            status, _ = self.upload(sid, expected_turn=state["audio_turn"], submission_id="late-f")
        self.assertNotEqual(status, 200)
        self.assertEqual(self.recordings_of(sid), before, "no orphan WAV after a failed JSON commit")
        self.assertEqual(self.student_turns(sid), [])

        state = self.started()
        sid = state["session_id"]
        self.assertEqual(self.end(sid)[0], 200)
        with mock.patch.object(engine, "export_markdown", side_effect=OSError("export failed")):
            self.upload(sid, expected_turn=state["audio_turn"], submission_id="late-m")
        turns = self.student_turns(sid)
        self.assertEqual(len(turns), 1, "the JSON commit succeeded")
        self.assertTrue(path_for(engine.recording_dir, sid, turns[0]["recording"]["id"]).is_file())

    def test_an_upload_without_a_submission_id_closed_during_recognition_is_refused_not_acknowledged(self) -> None:
        for timed_out in (0, 1):
            with self.subTest(timed_out=timed_out):
                ((held, release),) = self.hold_asr(QUIET)
                state = self.started()
                sid = state["session_id"]
                upload, replies = self.upload_thread(sid, timed_out=timed_out)   # an older page: no guard fields
                self.assertTrue(held.wait(10))
                self.assertEqual(self.end(sid)[0], 200)
                release.set()
                upload.join(10)
                status, body = replies["reply"]
                self.assertEqual((status, body.get("code")), (400, "exam_closed"), body)
                self.assertEqual(self.student_turns(sid), [])


class LateDraftTests(Harness):
    """Codex: a review draft never submitted became a saved turn after End, or a kept recording while active."""

    def test_codex_ordering_a_draft_finished_after_end_is_refused_and_saves_nothing(self) -> None:
        """Codex's ordering (empty, with and without gate_unheard), and the same with words heard (draft())."""
        for text, gate_unheard in (("", 0), ("", 1), (QUIET, 0)):
            with self.subTest(heard=bool(text), gate_unheard=gate_unheard):
                ((held, release),) = self.hold_asr(text)
                state = self.started()
                sid = state["session_id"]
                upload, replies = self.upload_thread(sid, draft=1, gate_unheard=gate_unheard,
                                                     expected_turn=state["audio_turn"], submission_id="draft-1")
                self.assertTrue(held.wait(10))
                self.assertEqual(self.end(sid)[0], 200)     # End does not wait for a review draft
                release.set()
                upload.join(10)
                status, body = replies["reply"]
                self.assertEqual((status, body.get("code")), (400, "exam_closed"), body)   # the page keeps it
                self.assertNotIn("answer_saved_after_close", body)
                self.assertIsNone(self.fake.interview.drafts.get(sid), "nothing is held for review either")
                session = self.fake.interview.get(sid)
                self.assertEqual(self.student_turns(sid), [])
                self.assertEqual(session.get("unheard", []), [])
                self.assertNotIn("late_answer", session["ended"], "the late-answer slot is not used up")
                self.assertEqual(self.recordings_of(sid), [])
                self.heard.side_effect = lambda data, retain=False, speech_only=False: gate.recognized(QUIET)
                status, body = self.upload(sid, timed_out=1, expected_turn=state["audio_turn"], submission_id="real-1")
                self.assertEqual(status, 200, body)
                self.assertTrue(body.get("answer_saved_after_close"), "the real answer can still be saved late")

    def test_a_draft_marked_timed_out_is_still_only_held_for_review(self) -> None:
        """draft=1 with timed_out=1 (the page never sends both) used to be saved at once as a time_up turn."""
        self.heard.side_effect = lambda data, retain=False, speech_only=False: gate.recognized(QUIET)
        state = self.started()
        sid = state["session_id"]
        status, body = self.upload(sid, draft=1, timed_out=1, expected_turn=state["audio_turn"], submission_id="d-t")
        self.assertEqual(status, 200, body)
        self.assertTrue(body.get("draft_id"), body)
        self.assertEqual(self.student_turns(sid), [], "nothing is saved without Submit")
        self.assertEqual(self.end(sid)[0], 200)
        calls = self.heard.call_count
        status, body = self.upload(sid, draft=1, timed_out=1, expected_turn=state["audio_turn"], submission_id="d-t2")
        self.assertEqual((status, body.get("code")), (400, "exam_closed"), body)
        self.assertEqual(self.heard.call_count, calls, "refused before speech recognition")
        self.assertEqual(self.student_turns(sid), [])

    def test_an_active_unheard_draft_hands_the_turn_back_and_keeps_nothing(self) -> None:
        self.heard.side_effect = lambda data, retain=False, speech_only=False: gate.recognized("")
        state = self.started()
        sid = state["session_id"]
        status, body = self.upload(sid, draft=1, gate_unheard=1, expected_turn=state["audio_turn"], submission_id="d-u")
        self.assertEqual((status, body.get("nothing_heard")), (200, True), body)
        self.assertEqual(self.fake.interview.get(sid).get("unheard", []), [], "a draft is never kept without Submit")
        self.assertEqual(self.recordings_of(sid), [])


if __name__ == "__main__":
    unittest.main()
