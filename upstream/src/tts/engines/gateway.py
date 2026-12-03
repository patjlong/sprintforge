"""Gateway TTS engine (Pat Avatar POC / SprintForge).

Asks the POC gateway's /tts route for speech. The gateway runs Kokoro-82M on this laptop's CPU
from local model files, so nothing leaves the machine (the Edge engine sent every line to
Microsoft's online voice). The audio comes back as a WAV, is resampled to the 16 kHz the lip-sync
model expects, and is pushed in 20 ms chunks exactly like the Edge engine. The last short chunk is
padded with silence to a full 20 ms (2026-10-13) instead of being dropped, so line endings are not clipped.

There is deliberately no cloud fallback: if the local voice fails, the line is logged and skipped.

Where the gateway is (2026-10-14): POC_TTS_URL when set, else $SF_GATEWAY_URL + "/tts", else the laptop
default. When the box's internal secret is active, the request carries X-SF-Internal.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from io import BytesIO

import numpy as np
import resampy
import soundfile as sf

from src.tts.base import BaseTTS, State
from src.utils import internal_secret
from src.utils.logging import logger

DEFAULT_URL = "http://127.0.0.1:38100/tts"


def gateway_url() -> str:
    """POC_TTS_URL if set; else SF_GATEWAY_URL + "/tts" if that is set; else the laptop default."""
    explicit = os.environ.get("POC_TTS_URL", "").strip()
    if explicit:
        return explicit
    base = os.environ.get("SF_GATEWAY_URL", "").strip().rstrip("/")
    return f"{base}/tts" if base else DEFAULT_URL


class GatewayTTS(BaseTTS):
    def __init__(self, config, parent):
        super().__init__(config, parent)
        self.url = gateway_url()
        voice = str(getattr(config.tts, "ref_file", "") or "")
        self.voice = None if voice in ("", "default") else voice  # None lets the gateway use its current voice

    def txt_to_audio(self, msg: tuple[str, dict]):
        text, textevent = msg
        if not text or not text.strip():
            return
        started = time.time()
        body = json.dumps({"text": text, **({"voice": self.voice} if self.voice else {})}).encode("utf-8")
        headers = {"Content-Type": "application/json", **internal_secret.headers()}
        request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                wav = response.read()
        except Exception as exc:
            logger.error(f"[TTS] local voice unavailable, line skipped: {exc}")
            return
        stream, sample_rate = sf.read(BytesIO(wav), dtype="float32")
        if stream.ndim > 1:
            stream = stream[:, 0]
        if sample_rate != self.sample_rate and stream.shape[0] > 0:
            stream = resampy.resample(x=stream, sr_orig=sample_rate, sr_new=self.sample_rate)
        logger.info(f"[TTS] local voice: {stream.shape[0] / self.sample_rate:.1f}s of audio in {time.time() - started:.2f}s")

        count = -(-stream.shape[0] // self.chunk)  # 20 ms chunks, the last one padded with silence
        if count * self.chunk > stream.shape[0]:
            stream = np.concatenate([stream, np.zeros(count * self.chunk - stream.shape[0], dtype=stream.dtype)])
        for i in range(count):
            if self.state != State.RUNNING:
                break
            eventpoint = {}
            if i == 0:
                eventpoint = {"status": "start", "text": text}
                eventpoint.update(**textevent)
            elif i == count - 1:
                eventpoint = {"status": "end", "text": text}
                eventpoint.update(**textevent)
            self.parent.put_audio_frame(stream[i * self.chunk: (i + 1) * self.chunk], eventpoint)
