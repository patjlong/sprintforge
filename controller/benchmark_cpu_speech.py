"""Benchmark local TTS and ASR with synthetic speech, never student recordings."""
import argparse
import json
import os
import time
from pathlib import Path

os.environ.setdefault('HF_HUB_OFFLINE', '1')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--assets-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    import onnxruntime as ort
    from kokoro_onnx import Kokoro
    from faster_whisper import WhisperModel
    import numpy as np

    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    session = ort.InferenceSession(str(args.assets_root / 'models/kokoro/kokoro-v1.0.int8.onnx'), sess_options=options, providers=['CPUExecutionProvider'])
    kokoro = Kokoro.from_session(session, str(args.assets_root / 'models/kokoro/voices-v1.0.bin'))
    kokoro.create('Ready.', voice='am_michael', lang='en-us')
    text = 'A primary key uniquely identifies each row in a database table. A foreign key references a key in another table. These keys connect related records and help maintain the integrity of the database.'
    results = {'source': 'synthetic Kokoro speech; not a classroom accuracy test', 'expected': text, 'tts': [], 'asr': []}
    for _ in range(2):
        start = time.perf_counter()
        audio, rate = kokoro.create(text, voice='am_michael', lang='en-us')
        results['tts'].append({'seconds': round(time.perf_counter() - start, 3), 'audio_seconds': round(len(audio) / rate, 3)})
    # Resample the generated float waveform to the ASR's required 16 kHz input.
    audio = np.interp(np.arange(int(len(audio) * 16000 / rate)) * rate / 16000, np.arange(len(audio)), audio).astype(np.float32)
    model = WhisperModel('base.en', device='cpu', compute_type='int8', local_files_only=True)
    for beam in [5, 1, 5, 1]:
        start = time.perf_counter()
        segments, _ = model.transcribe(audio, language='en', beam_size=beam, condition_on_previous_text=False, vad_filter=False)
        transcript = ' '.join(segment.text.strip() for segment in segments)
        results['asr'].append({'model': 'base.en', 'beam_size': beam, 'seconds': round(time.perf_counter() - start, 3), 'text': transcript})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2), encoding='utf-8')
    print(json.dumps(results, indent=2), flush=True)


if __name__ == '__main__':
    main()
