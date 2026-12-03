"""Optional Piper CPU voice behind the same small interface as Kokoro."""
import threading


class PiperCPU:
    voice_id = 'en_lessac'

    def __init__(self, model_path):
        from piper import PiperVoice
        self.voice = PiperVoice.load(str(model_path), use_cuda=False)
        self.lock = threading.Lock()

    def get_voices(self):
        return [self.voice_id]

    def create(self, text, voice=None, speed=1.0, lang='en-us'):
        import numpy as np
        from piper import SynthesisConfig
        # One installed English voice. Avatar-specific Kokoro voices map to this voice.
        with self.lock:
            chunks = list(self.voice.synthesize(text, syn_config=SynthesisConfig(length_scale=1.0 / speed)))
        audio = np.concatenate([chunk.audio_float_array for chunk in chunks]) if chunks else np.zeros(0, dtype=np.float32)
        return audio, self.voice.config.sample_rate
