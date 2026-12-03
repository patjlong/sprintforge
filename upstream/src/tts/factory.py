# Modified for SprintForge (2026-09-24): adds the gateway engine (GatewayTTS), chosen by
# tts.type: gateway in config/config_poc.yaml.
"""TTS 工厂类

统一根据字符串类型创建不同的 TTS 引擎实例。
"""

from .engines import BaseTTS

# tts.type -> engine class name in src.tts.engines. The class (and its SDK) is imported only when that
# engine is created (SprintForge 2026-10-13), so the box backend needs only the gateway engine's packages.
_ENGINE_MAP: dict[str, str] = {
    "edgetts": "EdgeTTS",
    "gpt-sovits": "SovitsTTS",
    "xtts": "XTTS",
    "cosyvoice": "CosyVoiceTTS",
    "cosyvoice_api": "CosyVoiceAPITTS",
    "fishtts": "FishTTS",
    "tencent": "TencentTTS",
    "doubao": "DoubaoTTS",
    "indextts2": "IndexTTS2",
    "azuretts": "AzureTTS",
    "gateway": "GatewayTTS",  # Pat Avatar POC: local Kokoro voice in the gateway
}


def create_tts_engine(tts_type: str, config, parent) -> BaseTTS:
    """
    根据类型创建 TTS 引擎
    """
    # 统一入口，便于扩展不同 TTS 提供方
    engine_name = _ENGINE_MAP.get(tts_type)
    if engine_name is None:
        raise ValueError(f"未知的 TTS 类型: {tts_type!r}")
    from . import engines
    engine_cls = getattr(engines, engine_name)
    return engine_cls(config, parent)
