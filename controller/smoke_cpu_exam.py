"""Exercise a two-question CPU exam with synthetic answer WAVs against a test gateway.

Start a separate test gateway first; defaults to port 38200, not the installed app's port.
Never use real student data. Writes a labeled synthetic session into that gateway's runtime.
"""
import argparse
import io
import json
import time
import urllib.request
import wave
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:38200')
    parser.add_argument('--output', type=Path, default=Path('runtime/cpu-smoke-results.json'))
    args = parser.parse_args()

    def request(path, data=None, binary=False):
        body = data if isinstance(data, bytes) else json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(args.url + path, data=body, headers={'Content-Type': 'audio/wav' if isinstance(data, bytes) else 'application/json'})
        with urllib.request.urlopen(req, timeout=120) as response:
            raw = response.read()
            return raw if binary else json.loads(raw)

    print('HEALTH', request('/health'), flush=True)
    original = request('/interview/config')
    session_id = None
    try:
        request('/interview/config', {'questions': 2, 'follow_up_policy': 'none'})
        setup = request('/interview/setup')
        assert setup['audio_transport'] == 'browser'
        from datetime import datetime, timezone
        notice = request('/interview/consent')
        state = request('/interview/start', {'backend_session': None, 'setup_revision': setup.get('revision'), 'student': {'first_name': 'Synthetic', 'last_name': 'Test', 'jac_number': '000000001'}, 'consent': {
            'document_version': notice['version'], 'information_accepted': True, 'start_confirmed': True,
            'information_accepted_at': datetime.now(timezone.utc).isoformat(), 'typed_name': 'Synthetic Test', 'age_attested': True
        }})
        session_id = state['session_id']
        results = []
        for index in range(2):
            start = time.perf_counter()
            audio = request('/tts', {'text': state['utterance']}, True)
            with wave.open(io.BytesIO(audio), 'rb') as wav:
                assert wav.getnframes() > 0
            row = {'question': index + 1, 'tts_seconds': round(time.perf_counter() - start, 3)}
            answer = request('/tts', {'text': 'I do not know. Please skip this question.'}, True)
            start = time.perf_counter()
            state = request('/interview/answer_audio?session_id=' + session_id, answer)
            row.update({'answer_seconds': round(time.perf_counter() - start, 3), 'transcript': state.get('transcript')})
            assert row['transcript'], state
            results.append(row)
            print(row, flush=True)
        assert state['done'], state
        session = request('/interview/session?id=' + session_id)
        assert sum(turn['speaker'] == 'student' for turn in session['turns']) == 2
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(results, indent=2), encoding='utf-8')
        print('PASS: complete two-question exam, valid speech, two transcripts saved.', flush=True)
    finally:
        if session_id:
            request('/interview/end', {'session_id': session_id})
        request('/interview/config', original)


if __name__ == '__main__':
    main()
