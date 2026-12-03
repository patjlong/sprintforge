import json
import unittest
from unittest.mock import Mock
from attainment import suggest
from test_session_details import SessionDetailsTests

QUESTION = {'text': 'What is a primary key?', 'strong_points': ['Identifies a row uniquely', 'Cannot be null']}
ANSWER = 'It uniquely identifies a row and cannot be null.'


def response(statuses):
    return json.dumps({'points': [{'index': i, 'status': status, 'evidence': 'uniquely identifies a row' if i == 0 and status == 'demonstrated' else 'cannot be null' if status == 'demonstrated' else '', 'reason': 'Criterion comparison.'} for i, status in enumerate(statuses)], 'explanation': 'Compared the answer with the expected points.'})


class AttainmentTests(unittest.TestCase):
    def test_levels_follow_criterion_results(self):
        for statuses, expected in [(['demonstrated', 'demonstrated'], 'demonstrated'), (['demonstrated', 'missing'], 'partial'), (['missing', 'missing'], 'not_demonstrated'), (['demonstrated', 'unclear'], 'review')]:
            self.assertEqual(suggest(QUESTION, ANSWER, Mock(return_value=response(statuses)))['level'], expected)

    def test_no_criteria_does_not_call_model(self):
        model = Mock()
        self.assertEqual(suggest({'text': 'Question'}, ANSWER, model)['status'], 'no_criteria')
        model.assert_not_called()

    def test_bad_or_fabricated_output_needs_review(self):
        for raw in ['not json', response(['demonstrated']), response(['demonstrated', 'demonstrated']).replace('cannot be null', 'invented quotation')]:
            result = suggest(QUESTION, ANSWER, Mock(return_value=raw))
            self.assertEqual(result['level'], 'review')
            self.assertEqual(result['status'], 'unavailable')

    def test_naming_question_and_approved_alternatives(self):
        model = Mock(return_value=json.dumps({'points': [{'index': 0, 'status': 'demonstrated', 'evidence': 'connections', 'reason': 'Accepted name.'}], 'explanation': 'Compared.'}))
        question = {'text': 'Name the components.', 'strong_points': ['Associations | connections']}
        self.assertEqual(suggest(question, 'connections', model)['level'], 'demonstrated')
        data = json.loads(model.call_args.args[1])
        self.assertEqual(data['criteria'][0]['requirement'], 'identify')
        self.assertEqual(data['criteria'][0]['accepted_alternatives'], ['connections'])

    def test_false_absence_claim_flagged_for_singular_and_plural(self):
        for criterion, answer in [('Actors:', 'The actor'), ('System Boundary:', 'system boundaries')]:
            raw = json.dumps({'points': [{'index': 0, 'status': 'missing', 'evidence': '', 'reason': 'The transcript does not mention it.'}], 'explanation': 'Compared.'})
            result = suggest({'text': 'Explain the components.', 'strong_points': [criterion]}, answer, Mock(return_value=raw))
            self.assertEqual(result['level'], 'review')
            self.assertEqual(result['points'][0]['evidence'], answer.replace('The ', ''))

    def test_explanation_is_not_credited_by_term_presence(self):
        model = Mock(return_value=json.dumps({'points': [{'index': 0, 'status': 'missing', 'evidence': '', 'reason': 'The term is named but its purpose is not explained.'}], 'explanation': 'Compared.'}))
        result = suggest({'text': 'Name the components.', 'answer_requirement': 'explain', 'strong_points': ['Actors:']}, 'actors', model)
        self.assertEqual(result['level'], 'not_demonstrated')
        self.assertEqual(json.loads(model.call_args.args[1])['criteria'][0]['requirement'], 'explain')

    def test_identification_check_overrides_false_model_contradiction(self):
        raw = json.dumps({'points': [{'index': 0, 'status': 'contradicted', 'evidence': 'connections', 'reason': 'Wrong name.'}], 'explanation': 'Compared.'})
        question = {'text': 'Name the components.', 'strong_points': ['Associations | connections']}
        self.assertEqual(suggest(question, 'connections', Mock(return_value=raw))['level'], 'demonstrated')
        self.assertEqual(suggest(question, 'not connections', Mock(return_value=raw))['level'], 'review')


class AttainmentPersistenceTests(SessionDetailsTests):
    def test_suggestion_and_professor_override_stay_separate(self):
        session_id = self.start()
        record = self.engine.get(session_id)
        record['status'] = 'done'
        record['questions'][0]['strong_points'] = QUESTION['strong_points']
        record['turns'].append({'speaker': 'student', 'kind': 'answer', 'question_id': record['questions'][0]['id'], 'text': ANSWER})
        self.engine._save(record)
        self.engine.generate = Mock(return_value=response(['demonstrated', 'missing']))
        self.engine.decider.model = 'llama3.2:latest'
        index = len(record['turns']) - 1
        self.engine.suggest_attainment(session_id, index)
        saved = self.engine.get(session_id)
        saved['turns'][index]['professor_attainment'] = {'level': 'demonstrated', 'note': 'Legacy decision', 'reviewed_at': '2026-10-13'}
        self.engine._save(saved)
        turn = self.engine.get(session_id)['turns'][index]
        self.assertEqual(turn['attainment']['level'], 'partial')
        self.assertEqual(turn['professor_attainment']['level'], 'demonstrated')
        self.engine.suggest_attainment(session_id, index)
        self.assertEqual(self.engine.get(session_id)['turns'][index]['professor_attainment']['level'], 'demonstrated')

    def test_the_saved_transcript_words_a_suggestion_like_the_screen(self):
        """The Markdown transcript and the professor's screen say the same thing about the same answer, and neither
        states a verdict: the model looked for the expected points in the transcript and found them or did not."""
        import attainment
        from pathlib import Path
        session_id = self.start()
        record = self.engine.get(session_id)
        record['status'] = 'done'
        record['questions'][0]['strong_points'] = QUESTION['strong_points']
        record['turns'].append({'speaker': 'student', 'kind': 'answer', 'question_id': record['questions'][0]['id'], 'text': ANSWER})
        self.engine._save(record)
        self.engine.generate = Mock(return_value=response(['missing', 'missing']))
        self.engine.decider.model = 'llama3.2:latest'
        self.engine.suggest_attainment(session_id, len(record['turns']) - 1)
        text = self.engine.export_markdown(session_id)
        self.assertIn('Suggested coverage of the expected points (not a grade): No expected point found in the transcript.', text)
        self.assertIn('- Identifies a row uniquely: Not found in the transcript. ', text)
        for old in ('Advisory AI attainment', 'Not demonstrated', ': missing.'):
            self.assertNotIn(old, text)
        page = (Path(__file__).resolve().parents[1] / 'upstream' / 'web' / 'src' / 'sprintforge' / 'AttainmentReview.vue').read_text(encoding='utf-8')
        for key, words in {**attainment.COVERAGE, **attainment.POINT_WORDS}.items():
            self.assertIn(f"{key}: '{words}'", page)
        self.assertNotIn('Covers none of the expected points', page)

    def test_active_exam_and_avatar_turn_rejected(self):
        session_id = self.start()
        with self.assertRaises(ValueError):
            self.engine.suggest_attainment(session_id, 0)
        record = self.engine.get(session_id)
        record['status'] = 'done'
        self.engine._save(record)
        with self.assertRaises(ValueError):
            self.engine.suggest_attainment(session_id, 0)


if __name__ == '__main__':
    unittest.main()
