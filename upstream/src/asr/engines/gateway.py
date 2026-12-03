"""
Gateway ASR engine (Pat Avatar POC)

Sends the clip to the POC gateway's /asr route, which runs faster-whisper on this laptop's
CPU from the local model cache. Transcribing there instead of in this process keeps speech
recognition out of the render loop's way (transformers' Python-level decode loop was starved
for the GIL here: 112 s for a 4.6 s clip) and leaves the GPU to lip sync.
If the gateway cannot be reached, it falls back to the in-process Whisper engine.

Where the gateway is (2026-10-14): POC_ASR_URL when set, else $SF_GATEWAY_URL + "/asr", else the laptop
default. When the box's internal secret is active, the request carries X-SF-Internal.
"""

import json
import os
import urllib.request
from typing import Any, Dict

from src.utils import internal_secret
from src.utils.logging import logger
from src.asr.base import BaseASR

DEFAULT_URL = "http://127.0.0.1:38100/asr"


def gateway_url() -> str:
    """POC_ASR_URL if set; else SF_GATEWAY_URL + "/asr" if that is set; else the laptop default."""
    explicit = os.environ.get("POC_ASR_URL", "").strip()
    if explicit:
        return explicit
    base = os.environ.get("SF_GATEWAY_URL", "").strip().rstrip("/")
    return f"{base}/asr" if base else DEFAULT_URL


class GatewayASR(BaseASR):
    def __init__(self, config=None, **kwargs):
        super().__init__(config)
        self.url = gateway_url()
        self.fallback = None
        logger.info(f'[ASR] gateway engine -> {self.url}')

    def _load_model(self):
        return None  # nothing to load here; the gateway owns the model

    def _transcribe(self, audio_path: str) -> Dict[str, Any]:
        raise NotImplementedError("GatewayASR transcribes from memory; use transcribe(bytes)")

    def transcribe(self, audio_bytes: bytes) -> Dict[str, Any]:
        headers = {"Content-Type": "application/octet-stream", **internal_secret.headers()}
        request = urllib.request.Request(self.url, data=audio_bytes, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                payload = json.loads(response.read().decode("utf-8"))
            logger.info(f'[ASR] gateway whisper: {payload.get("audio_seconds")}s audio in {payload.get("seconds")}s')
            return {"text": str(payload.get("text", "")).strip(), "language": self.language}
        except Exception as exc:
            logger.warning(f'[ASR] gateway unavailable ({exc}); using in-process whisper')
            if self.fallback is None:
                from src.asr.engines.whisper import WhisperASR
                self.fallback = WhisperASR(model_size="base")
            self.fallback.set_language(self.language)
            return self.fallback.transcribe(audio_bytes)
