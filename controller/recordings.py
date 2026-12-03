"""Local answer WAVs and waveform metadata, outside the source checkout on Windows."""
import hashlib
import io
import os
import re
import wave
from pathlib import Path


def recording_root(root):
    from sf_paths import data_dir
    if data_dir() is not None:
        return data_dir() / 'recordings'
    if os.environ.get('SPRINTFORGE_RECORDINGS_ROOT'):
        return Path(os.environ['SPRINTFORGE_RECORDINGS_ROOT']).expanduser().resolve()
    installation = hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:12]
    return Path(os.environ.get('LOCALAPPDATA', str(root / 'runtime'))) / 'SprintForge' / 'recordings' / installation


# A session id is its start time plus 128 random bits (interview.py makes it). The student routes take only this id,
# so it must not be guessable. Records saved before release 2026.11.10-4 carry 16 random bits and still open.
SESSION_ID = re.compile(r'\d{8}-\d{6}-(?:[a-f0-9]{32}|[a-f0-9]{4})')


def path_for(root, session_id, recording_id):
    if not SESSION_ID.fullmatch(session_id or '') or not re.fullmatch(r'[a-f0-9]{32}', recording_id or ''):
        raise ValueError('Invalid recording identifier.')
    return root / f'{session_id}-{recording_id}.wav'


def encode_audio(samples):
    import numpy as np
    pcm = (np.clip(samples, -1, 1) * 32767).astype('<i2')
    out = io.BytesIO()
    with wave.open(out, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(pcm.tobytes())
    peaks = [float(np.max(np.abs(part))) if len(part) else 0 for part in np.array_split(samples, 48)]
    highest = max(peaks, default=0) or 1
    return {'wav': out.getvalue(), 'duration': round(len(samples) / 16000, 3),
            'waveform': [round(value / highest, 4) for value in peaks]}
