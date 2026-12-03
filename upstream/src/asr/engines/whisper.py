# Modified for SprintForge (2026-09-24): decode_audio() and a transcribe() override decode each clip in
# memory with PyAV (no temp file, no ffmpeg binary), and the transformers pipeline gets torch_dtype.
# With asr.type gateway in config/config_poc.yaml this engine runs only as GatewayASR's fallback.
"""
Whisper ASR 引擎实现
支持 openai-whisper 和 transformers 两种实现
"""

import io

import numpy as np
import torch
from typing import Dict, Any

from src.utils.logging import logger
from src.asr.base import BaseASR


def decode_audio(audio_bytes: bytes, rate: int = 16000) -> np.ndarray:
    """Decode any container PyAV understands (browser webm/opus, wav) to mono float32 at `rate`.

    Runs in memory, so the clip never touches disk, and needs no ffmpeg binary: PyAV is
    already installed as a dependency of the WebRTC stack.
    """
    import av

    container = av.open(io.BytesIO(audio_bytes))
    try:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
        chunks = []
        for frame in container.decode(audio=0):
            chunks.extend(out.to_ndarray() for out in resampler.resample(frame))
        chunks.extend(out.to_ndarray() for out in resampler.resample(None))
    finally:
        container.close()
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks, axis=1).reshape(-1).astype(np.float32) / 32768.0


class WhisperASR(BaseASR):
    """
    Whisper ASR 引擎
    
    支持两种实现方式：
    1. openai-whisper（推荐）
    2. transformers pipeline（备用）
    """
    
    def __init__(self, config=None, model_size: str = "base"):
        """
        初始化 Whisper ASR
        
        Args:
            config: 配置对象
            model_size: 模型大小 ('tiny', 'base', 'small', 'medium', 'large')
        """
        super().__init__(config)
        
        self.model_size = model_size
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model = None
        self.model_type = None
        
        logger.info(f'[Whisper] 模型大小: {model_size}, 设备: {self.device}')
    
    def _load_model(self):
        """加载 Whisper 模型"""
        try:
            # 优先尝试 openai-whisper
            import whisper
            logger.info(f'[Whisper] 正在加载 openai-whisper 模型: {self.model_size}')
            self.model = whisper.load_model(self.model_size, device=self.device)
            self.model_type = "openai-whisper"
            logger.info('[Whisper] openai-whisper 模型加载成功')
            
        except ImportError:
            logger.warning('[Whisper] openai-whisper 未安装，尝试使用 transformers')
            try:
                from transformers import pipeline
                model_name = f"openai/whisper-{self.model_size}"
                logger.info(f'[Whisper] 正在加载 transformers 模型: {model_name}')
                self.model = pipeline(
                    "automatic-speech-recognition",
                    model=model_name,
                    device=0 if self.device == "cuda" else -1,
                    torch_dtype=torch.float16 if self.device == "cuda" else torch.float32,
                )
                self.model_type = "transformers-whisper"
                logger.info('[Whisper] transformers whisper 模型加载成功')
                
            except Exception as e:
                logger.error(f'[Whisper] transformers whisper 加载失败: {e}')
                raise ImportError(
                    "请安装 Whisper 依赖:\n"
                    "  方式1: pip install openai-whisper\n"
                    "  方式2: pip install transformers torch"
                )
    
    def transcribe(self, audio_bytes: bytes) -> Dict[str, Any]:
        """Transcribe from memory. Replaces the base class path, which wrote each clip to a
        temp file and, for the transformers engine, needed an ffmpeg binary this laptop lacks."""
        if not self._initialized:
            self._load_model()
            self._initialized = True
        audio = decode_audio(audio_bytes)
        if audio.size == 0:
            return {"text": "", "language": self.language}
        language = None if self.language in (None, "", "auto") else self.language
        if self.model_type == "openai-whisper":
            result = self.model.transcribe(audio, language=language, fp16=(self.device == "cuda"))
            return {"text": result["text"].strip(), "language": result.get("language", self.language), "segments": result.get("segments", [])}
        generate_kwargs = {"task": "transcribe", **({"language": language} if language else {})}
        result = self.model({"raw": audio, "sampling_rate": 16000}, generate_kwargs=generate_kwargs)
        text = result["text"].strip()
        logger.info(f'[ASR] local whisper: {len(audio) / 16000:.1f}s of audio -> {len(text)} chars')
        return {"text": text, "language": self.language}

    def _transcribe(self, audio_path: str) -> Dict[str, Any]:
        """
        使用 Whisper 识别音频
        
        Args:
            audio_path: 音频文件路径
            
        Returns:
            识别结果字典
        """
        if self.model_type == "openai-whisper":
            return self._transcribe_openai(audio_path)
        else:
            return self._transcribe_transformers(audio_path)
    
    def _transcribe_openai(self, audio_path: str) -> Dict[str, Any]:
        """使用 openai-whisper 识别"""
        language = None if self.language == "auto" else self.language
        
        result = self.model.transcribe(
            audio_path,
            language=language,
            fp16=(self.device == "cuda")
        )
        
        return {
            "text": result["text"].strip(),
            "language": result.get("language", self.language),
            "segments": result.get("segments", [])
        }
    
    def _transcribe_transformers(self, audio_path: str) -> Dict[str, Any]:
        """使用 transformers pipeline 识别"""
        result = self.model(audio_path)
        
        return {
            "text": result["text"].strip(),
            "language": self.language
        }
    
    def get_info(self) -> Dict[str, Any]:
        """获取引擎信息"""
        info = super().get_info()
        info.update({
            "model_size": self.model_size,
            "model_type": self.model_type,
            "device": self.device
        })
        return info