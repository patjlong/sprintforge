import unittest
from unittest.mock import Mock
from interview import InterviewEngine
from question_drafts import question_extras


class FollowupPolicyTests(unittest.TestCase):
    def engine(self):
        engine = InterviewEngine.__new__(InterviewEngine)
        engine._next = Mock(return_value='next_question')
        engine._say = Mock()
        engine.generate = Mock(return_value='Explain that further?')
        return engine

    def session(self, policy):
        return {'settings': {'follow_up_policy': policy, 'max_follow_ups': 1}, 'follow_ups_used': 0}

    def test_global_none_suppresses_written_and_generated(self):
        for question in [{'text': 'Question?', 'follow_up_mode': 'written', 'follow_up': 'Explain?'}, {'text': 'Question?', 'follow_up_mode': 'generated', 'probe_hints': ['examples']}]:
            for label in ['answered', 'partial']:
                engine = self.engine()
                self.assertEqual(engine._act(self.session('none'), question, 'Answer', label), 'next_question')
                engine._say.assert_not_called()
                engine.generate.assert_not_called()

    def test_bank_only_asks_configured_followups(self):
        cases = [({'follow_up_mode': 'none', 'follow_up': 'Dormant?', 'probe_hints': ['dormant']}, False),
                 ({'follow_up_mode': 'generated', 'probe_hints': []}, False),
                 ({'follow_up_mode': 'generated', 'probe_hints': ['examples']}, True),
                 ({'follow_up_mode': 'written', 'follow_up': 'Explain?'}, True)]
        for extras, expected in cases:
            engine = self.engine()
            result = engine._act(self.session('question_bank'), {'text': 'Question?', **extras}, 'Answer', 'answered')
            self.assertEqual(result, 'follow_up' if expected else 'next_question')

    def test_one_per_question_generates_even_without_bank_configuration(self):
        engine = self.engine()
        session = self.session('one_per_question')
        question = {'text': 'Question?', 'follow_up_mode': 'none'}
        self.assertEqual(engine._act(session, question, 'Answer', 'answered'), 'follow_up')
        engine.generate.assert_called_once()
        self.assertEqual(engine._act(session, question, 'Another answer', 'answered'), 'next_question')

    def test_vague_policy_keeps_existing_trigger(self):
        engine = self.engine()
        question = {'text': 'Question?', 'follow_up_mode': 'generated', 'probe_hints': ['examples']}
        self.assertEqual(engine._act(self.session('when_vague'), question, 'Answer', 'answered'), 'next_question')
        self.assertEqual(engine._act(self.session('when_vague'), question, 'Answer', 'partial'), 'follow_up')

    def test_legacy_configuration_and_explicit_none(self):
        self.assertTrue(InterviewEngine.has_configured_followup({'follow_up': 'Explain?'}))
        self.assertTrue(InterviewEngine.has_configured_followup({'probe_hints': ['examples']}))
        self.assertFalse(InterviewEngine.has_configured_followup({}))
        self.assertEqual(question_extras({})['follow_up_mode'], 'none')
        self.assertEqual(question_extras({'follow_up_mode': 'none', 'follow_up': 'Dormant?'})['follow_up_mode'], 'none')


if __name__ == '__main__':
    unittest.main()
