"""Speech to text engines for the gateway, behind one interface (Sprint 2 plan, "ASR and TTS interfaces"; added 2026-10-13).

    engine.transcribe(pcm_or_path, speech_only=False) -> {"text", "words": [{"w", "start", "end", "conf"}], "model_id",
                                                          "rtf", "audio_seconds", "seconds"}

pcm_or_path is the uploaded clip's bytes (any container PyAV reads, decoded in memory and never written
to disk), a float32 numpy array of 16 kHz mono samples, or a file path. rtf is processing time divided
by audio length. conf is the engine's own probability for the word, or None when it gives none.

speech_only (2026-11-24) asks the engine to drop what is not speech, so a silent clip transcribes as "". The gateway
sets it only for a hands-free upload the page's speech gate never heard (gate_unheard=1): faster-whisper base.en
with no VAD returns "You" for digital silence (laptop measurement, docs/handbook/known-issues.md KI-43), and that
was saved as the answer. Every engine takes the argument: faster-whisper turns on its Silero VAD and also drops a
segment whose no_speech_prob is above 0.6; Parakeet always cuts the clip with Silero VAD, so it changes nothing.
Before that VAD, faster-whisper raises a quiet clip's level (vad_level, Codex council re-vote 3 "quiet-speech",
2026-11-24): speech at RMS 0.0001 came back empty through the filter, and scaled up it is kept, while digital
silence stays silent and quiet noise scaled up is still dropped (laptop measurement, docs/handbook/latency.md).

- FasterWhisperEngine (the default): faster-whisper on the CPU from the local Hugging Face cache only,
  decoding exactly as the gateway always has (beam 5, no VAD, no conditioning on earlier text), except with
  speech_only (above). Word
  timings need word_timestamps, which the settings turn on (asr.word_timestamps); the laptop profile
  leaves it off so its decode is unchanged, and its records carry no words.
- ParakeetEngine (a flagged upgrade, only when asr.engine is "parakeet"): NVIDIA Parakeet TDT 0.6B v2
  as ONNX through onnx-asr on the CPU, imported lazily. Silero VAD cuts the clip into speech segments
  first, and every word time is clamped into its segment and kept in order (onnx-asr issue 138: token
  times can run past the segment's end). Parakeet is CC-BY-4.0, credited in the docs.

Used by: gateway.py (from_config, then load() in the background and transcribe() per answer).
Writes nothing.
"""

from __future__ import annotations

import io
import math
import os
import time
from pathlib import Path
from typing import Any

SAMPLE_RATE = 16000
WORD_MARK = chr(0x2581)   # SentencePiece's word-start mark
# With speech_only, a segment that gets past the VAD is still dropped when Whisper's no_speech_prob is above this
# (Whisper's own no_speech_threshold). The probability alone, not Whisper's pair with avg_logprob below -1.0: the
# "You" made up for 30 s of digital silence had no_speech_prob 0.94 but avg_logprob -0.50, so the pair kept it.
# Laptop measurement 2026-11-24 (faster-whisper 1.2.1, base.en, int8): synthetic spoken answers at RMS 0.03 to 0.09,
# short ones included ("Yes.", "You."), had no_speech_prob 0.18 or less.
NO_SPEECH_PROB = 0.6
# With speech_only, faster-whisper first scales the clip so its 99.9th percentile of |sample| reaches VAD_LEVEL (one
# click does not set the gain), at most VAD_MAX_GAIN times (60 dB), never down and never digital silence. Only the
# copy the model hears is scaled; the saved recording is the clip as it arrived. Laptop measurement 2026-11-24
# (faster-whisper 1.2.1, base.en, int8, beam 5; Windows SAPI synthetic speech, invented text): sentences and short
# answers at RMS 0.0001 transcribed in full, and digital zeros, white noise at RMS 1e-5 to 1e-3, brown noise and a
# 60 Hz hum still gave "" (docs/handbook/latency.md, "Speech-only filter and quiet speech").
VAD_LEVEL = 0.5
VAD_MAX_GAIN = 1000.0


def decode_16k(audio: Any) -> Any:
    """16 kHz mono float32 samples from bytes, a path or an array (PyAV through faster-whisper)."""
    import numpy as np
    if isinstance(audio, np.ndarray):
        return audio.astype(np.float32, copy=False)
    from faster_whisper import decode_audio
    source = io.BytesIO(audio) if isinstance(audio, (bytes, bytearray)) else str(audio)
    return decode_audio(source, sampling_rate=SAMPLE_RATE)


def vad_level(samples: Any) -> Any:
    """samples scaled up for the VAD (VAD_LEVEL, VAD_MAX_GAIN above), as a new array; the same array when it is
    digital silence or already at that level."""
    import numpy as np
    if samples.size == 0:
        return samples
    reference = float(np.percentile(np.abs(samples), 99.9))
    if reference <= 0.0:
        return samples
    gain = min(VAD_MAX_GAIN, VAD_LEVEL / reference)
    if gain <= 1.0:
        return samples
    return np.clip(samples * gain, -1.0, 1.0).astype(np.float32)


def _result(text: str, words: list[dict[str, Any]], model_id: str, samples: int, started: float) -> dict[str, Any]:
    seconds = time.perf_counter() - started
    audio_seconds = samples / SAMPLE_RATE
    return {"text": text.strip(), "words": words, "model_id": model_id,
            "rtf": round(seconds / audio_seconds, 3) if audio_seconds > 0 else None,
            "audio_seconds": round(audio_seconds, 2), "seconds": round(seconds, 2)}


class FasterWhisperEngine:
    name = "faster-whisper"

    def __init__(self, config: dict[str, Any], word_timestamps: bool = False) -> None:
        self.config = config
        self.word_timestamps = word_timestamps
        self.model: Any = None
        self.model_id = f"faster-whisper/{config.get('model', 'base.en')}"

    def load(self) -> Any:
        if self.model is None:
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            from faster_whisper import WhisperModel
            cfg = self.config
            self.model = WhisperModel(str(cfg.get("model", "base.en")), device=str(cfg.get("device", "cpu")),
                                      compute_type=str(cfg.get("compute_type", "int8")), local_files_only=True)
        return self.model

    def transcribe(self, audio: Any, speech_only: bool = False) -> dict[str, Any]:
        started = time.perf_counter()
        model = self.load()
        samples = decode_16k(audio)
        heard = vad_level(samples) if speech_only else samples  # quiet speech raised before the VAD; the rest as before
        segments, _ = model.transcribe(heard, language=str(self.config.get("language", "en")), beam_size=int(self.config.get("beam_size", 5)),
                                       condition_on_previous_text=False, vad_filter=bool(speech_only), word_timestamps=self.word_timestamps)
        texts, words = [], []
        for segment in segments:
            if speech_only and not_speech(segment):
                continue
            texts.append(segment.text.strip())
            for word in (segment.words or []) if self.word_timestamps else []:
                words.append({"w": word.word.strip(), "start": round(float(word.start), 2), "end": round(float(word.end), 2),
                              "conf": round(float(word.probability), 3)})
        return _result(" ".join(texts), words, self.model_id, len(samples), started)


def not_speech(segment: Any) -> bool:
    """A segment Whisper itself calls silence (no_speech_prob above NO_SPEECH_PROB). Used only with speech_only."""
    no_speech = getattr(segment, "no_speech_prob", None)
    return no_speech is not None and float(no_speech) > NO_SPEECH_PROB


class ParakeetEngine:
    name = "parakeet"

    def __init__(self, config: dict[str, Any], root: Path) -> None:
        cfg = dict(config.get("parakeet") or {})
        self.model_name = str(cfg.get("model", "nemo-parakeet-tdt-0.6b-v2"))
        path = cfg.get("path")
        self.path = (Path(path) if Path(path).is_absolute() else root / path) if path else None
        self.quantization = cfg.get("quantization", "int8")
        self.max_segment = float(cfg.get("max_segment_seconds", 20.0))
        self.threads = int(cfg.get("threads", config.get("threads", 4)))
        self.model: Any = None
        self.model_id = f"parakeet/{self.model_name}" + (f"-{self.quantization}" if self.quantization else "")

    def load(self) -> Any:
        if self.model is None:
            import onnx_asr  # lazy: only the parakeet engine needs it
            import onnxruntime as ort
            options = ort.SessionOptions()
            options.intra_op_num_threads = self.threads
            asr = onnx_asr.load_model(self.model_name, str(self.path) if self.path else None, quantization=self.quantization,
                                      providers=["CPUExecutionProvider"], sess_options=options)
            vad = onnx_asr.load_vad("silero", providers=["CPUExecutionProvider"])
            self.model = asr.with_timestamps().with_vad(vad, max_speech_duration_s=self.max_segment)
        return self.model

    def transcribe(self, audio: Any, speech_only: bool = False) -> dict[str, Any]:
        del speech_only  # the clip is always cut by Silero VAD (load), so non-speech is already dropped
        started = time.perf_counter()
        model = self.load()
        samples = decode_16k(audio)
        duration = len(samples) / SAMPLE_RATE
        texts, words = [], []
        for segment in model.recognize(samples, sample_rate=SAMPLE_RATE):
            texts.append(str(getattr(segment, "text", "")).strip())
            words += segment_words(segment, duration)
        return _result(" ".join(t for t in texts if t), words, self.model_id, len(samples), started)


def segment_words(segment: Any, duration: float) -> list[dict[str, Any]]:
    """Words from one onnx-asr VAD segment's tokens and token start times, clamped (onnx-asr issue 138).

    A token that starts with a space (or SentencePiece's U+2581) begins a new word; a word ends where the
    next one starts, or at the segment's end. Every time stays inside [segment start, segment end] (and
    the clip) and never runs backwards."""
    start = max(0.0, float(getattr(segment, "start", 0.0) or 0.0))
    end = min(duration, float(getattr(segment, "end", duration) or duration)) if duration > 0 else float(getattr(segment, "end", 0.0) or 0.0)
    end = max(start, end)
    tokens = list(getattr(segment, "tokens", None) or [])
    stamps = list(getattr(segment, "timestamps", None) or [])
    probs = list(getattr(segment, "logprobs", None) or [])
    relative = bool(stamps) and min(float(s) for s in stamps) < start - 0.05   # times counted from the segment's start
    pieces: list[list[Any]] = []          # [text, start, logprob list]
    previous = start
    for index, token in enumerate(tokens):
        text = str(token).replace(WORD_MARK, " ")
        stamp = float(stamps[index]) + (start if relative else 0.0) if index < len(stamps) else previous
        stamp = min(max(stamp, previous, start), end)
        previous = stamp
        logprob = float(probs[index]) if index < len(probs) else None
        if not pieces or text.startswith(" "):
            pieces.append([text.strip(), stamp, [logprob]])
        else:
            pieces[-1][0] += text
            pieces[-1][2].append(logprob)
    words = []
    for index, (text, begin, logprobs) in enumerate(pieces):
        if not text:
            continue
        finish = pieces[index + 1][1] if index + 1 < len(pieces) else end
        known = [p for p in logprobs if p is not None]
        conf = round(math.exp(sum(known) / len(known)), 3) if known else None
        words.append({"w": text, "start": round(begin, 2), "end": round(max(begin, min(finish, end)), 2), "conf": conf})
    return words


def from_config(config: dict[str, Any], root: Path, word_timestamps: bool) -> FasterWhisperEngine | ParakeetEngine:
    """The engine the settings name (asr.engine): "parakeet", or faster-whisper for anything else."""
    if str(config.get("engine", "faster-whisper")).strip().lower() == "parakeet":
        return ParakeetEngine(config, root)
    return FasterWhisperEngine(config, word_timestamps=bool(config.get("word_timestamps", word_timestamps)))
