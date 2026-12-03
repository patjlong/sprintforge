# Modified for SprintForge (2026-09-24): also exports GatewayASR (gateway.py in this folder), which
# sends each clip to the laptop gateway at 127.0.0.1:38100 /asr.
"""
ASR 引擎实现集中入口

对外只需要从这里 import 对应的引擎类即可，例如：
    from src.asr.engines import WhisperASR, FunASR
"""

from .whisper import WhisperASR
from .funasr import FunASR
from .gateway import GatewayASR

__all__ = [
    "WhisperASR",
    "FunASR",
    "GatewayASR",
]
