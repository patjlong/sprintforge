import unittest
from unittest.mock import Mock
from interview import InterviewEngine
from question_drafts import question_extras


class FollowupSettingsTests(unittest.TestCase):
    def test_legacy_written_followup_and_separate_expected_answer(self):
        extras = question_extras({'follow_up': 'Explain each component.', 'strong_points': ['Names components'], 'follow_up_strong_points': ['Defines actors']})
        self.assertEqual(extras['follow_up_mode'], 'written')
        self.assertEqual(extras['follow_up_strong_points'], ['Defines actors'])

    def test_generated_mode_ignores_dormant_written_question(self):
        engine = InterviewEngine.__new__(InterviewEngine)
        engine.generate = Mock(return_value='Can you give an example?')
        question = {'text': 'Name components.', 'follow_up': 'Unused question?', 'follow_up_mode': 'generated', 'probe_hints': ['examples']}
        self.assertEqual(engine._follow_up(question, 'Actors.'), 'Can you give an example?')
        self.assertIn('examples', engine.generate.call_args.args[1])

    def test_written_mode_does_not_call_model(self):
        engine = InterviewEngine.__new__(InterviewEngine)
        engine.generate = Mock()
        self.assertEqual(engine._follow_up({'follow_up_mode': 'written', 'follow_up': 'Explain each component.'}, 'Actors.'), 'Explain each component.')
        engine.generate.assert_not_called()

    def test_empty_written_question_rejected(self):
        with self.assertRaises(ValueError):
            question_extras({'follow_up_mode': 'written', 'follow_up': ' '})

    def test_followup_uses_own_question_and_criteria_including_repeat(self):
        parent = {'id': 'q1', 'text': 'Name components.', 'strong_points': ['Names actors'], 'follow_up_mode': 'written', 'follow_up': 'Explain actors.', 'follow_up_strong_points': ['Actors are external entities']}
        session = {'questions': [parent], 'turns': [{'speaker': 'avatar', 'kind': 'question', 'text': parent['text']}, {'speaker': 'student', 'question_id': 'q1', 'text': 'Actors'}, {'speaker': 'avatar', 'kind': 'follow_up', 'text': 'Explain actors.'}, {'speaker': 'avatar', 'kind': 'repeat', 'text': 'Explain actors.'}, {'speaker': 'student', 'question_id': 'q1', 'text': 'External entities'}]}
        self.assertEqual(InterviewEngine.assessment_question(session, 1)['strong_points'], ['Names actors'])
        follow = InterviewEngine.assessment_question(session, 4)
        self.assertEqual(follow['text'], 'Explain actors.')
        self.assertEqual(follow['strong_points'], ['Actors are external entities'])
        parent['follow_up_mode'] = 'generated'
        self.assertEqual(InterviewEngine.assessment_question(session, 4)['strong_points'], [])


if __name__ == '__main__':
    unittest.main()
