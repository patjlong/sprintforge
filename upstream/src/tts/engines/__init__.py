# Modified for SprintForge (2026-09-24): also exports GatewayTTS (gateway.py in this folder), the local
# Kokoro voice served by the laptop gateway at 127.0.0.1:38100 /tts.
# Modified for SprintForge (2026-10-13): engines are imported on first use (PEP 562 module __getattr__),
# so the backend starts without the cloud SDKs (azure, edge_tts, websockets, ...) of engines it never runs.
"""TTS 引擎实现集中入口。

对外只需要从这里 import 对应的引擎类即可，例如：

    from src.tts.engines import EdgeTTS, SovitsTTS
"""

import importlib

from src.tts.base import BaseTTS, State

# class name -> module in this package; a module is imported only when its class is first asked for
_ENGINE_MODULES = {
    "EdgeTTS": ".edge",
    "FishTTS": ".fish",
    "SovitsTTS": ".sovits",
    "CosyVoiceTTS": ".cosyvoice",
    "CosyVoiceAPITTS": ".cosyvoice_api",
    "TencentTTS": ".tencent",
    "DoubaoTTS": ".doubao",
    "IndexTTS2": ".indextts2",
    "XTTS": ".xtts",
    "AzureTTS": ".azure",
    "GatewayTTS": ".gateway",
}


def __getattr__(name):
    module = _ENGINE_MODULES.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module, __name__), name)
    globals()[name] = value
    return value


__all__ = [
    "BaseTTS",
    "State",
    "EdgeTTS",
    "FishTTS",
    "SovitsTTS",
    "CosyVoiceTTS",
    "CosyVoiceAPITTS",
    "TencentTTS",
    "DoubaoTTS",
    "IndexTTS2",
    "XTTS",
    "AzureTTS",
    "GatewayTTS",
]
