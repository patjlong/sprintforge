import io
import wave
from pathlib import Path
import numpy as np
from test_session_details import SessionDetailsTests
from recordings import encode_audio, path_for


class RecordingTests(SessionDetailsTests):
    def setUp(self):
        super().setUp()
        self.engine.recording_dir = self.root / 'answer-recordings'
        self.sample = encode_audio(np.sin(np.arange(16000) * .1).astype(np.float32) * .2)

    def test_spoken_answer_player_metadata_and_wav(self):
        session_id = self.start()
        self.engine.answer(session_id, 'Please skip this question.', self.sample)
        answer = next(t for t in self.engine.get(session_id)['turns'] if t['speaker'] == 'student')
        self.assertEqual(answer['input_kind'], 'audio')
        self.assertEqual(len(answer['recording']['waveform']), 48)
        self.assertEqual(answer['recording']['duration'], 1)
        with wave.open(io.BytesIO(self.engine.recording(session_id, answer['recording']['id']))) as wav:
            self.assertEqual(wav.getframerate(), 16000)
            self.assertEqual(wav.getnframes(), 16000)
        other = self.start()
        with self.assertRaises(FileNotFoundError):
            self.engine.recording(other, answer['recording']['id'])
        self.engine.delete_session(session_id)
        self.assertFalse(list(self.engine.recording_dir.glob('*.wav')))

    def test_typed_answer_has_no_audio(self):
        session_id = self.start()
        self.engine.answer(session_id, 'Please skip this question.')
        answer = next(t for t in self.engine.get(session_id)['turns'] if t['speaker'] == 'student')
        self.assertEqual(answer['input_kind'], 'text')
        self.assertNotIn('recording', answer)

    def test_old_consent_cannot_retain_audio(self):
        session_id = self.start()
        session = self.engine.get(session_id)
        session['consent']['audio_saved'] = False
        self.engine._save(session)
        with self.assertRaises(ValueError):
            self.engine.answer(session_id, 'Skip.', self.sample)
        self.assertFalse(self.engine.recording_dir.exists())

    def test_recording_paths_reject_traversal(self):
        with self.assertRaises(ValueError):
            path_for(self.root, '../../outside', 'a' * 32)
        with self.assertRaises(ValueError):
            path_for(self.root, '20261013-120000-abcd', '../outside')


if __name__ == '__main__':
    import unittest
    unittest.main()
