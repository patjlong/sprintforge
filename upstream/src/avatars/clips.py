"""Pre-rendered clip playback for SprintForge (2026-10-13, deploy/ubuntu/CONTRACT.md sections 6-7).

A clip is a question-bank line rendered ahead of time on the laptop (MuseTalk 1.5 on the avatar's idle
loop). It lives in $SF_CLIPS_DIR/<voice>/<clip id>/:
- audio16k.wav   16 kHz mono PCM16 (other rates are resampled, extra channels dropped)
- frames/        000000.jpg ... (JPG or PNG, numbered from 0), or video.mp4 instead
- meta.json      {text, engine, voice, model, avatar_id, frames, fps: 25, samples, duration_s, ...}
                 optional "loop_start": the idle-loop counter of frame 0 (default 0). Frame j is
                 expected to sit on idle-loop frame mirror(loop_start + j), so idle carries on from
                 the clip's last pose.

POST /play_clip loads a clip on first use (load_clip, kept in a small LRU) and queues it on the avatar's
TTS queue, the same queue /human echo uses, so lines keep their order. When the TTS thread reaches it,
BaseAvatar.queue_clip_audio pushes its audio in 20 ms chunks tagged with the clip. Those chunks have
audio type CLIP_AUDIOTYPE, so inference treats them as silence (skipped), and process_frames shows the
clip's own frames for them.
"""
from __future__ import annotations

import glob
import itertools
import json
import os
import re
import threading
from collections import OrderedDict
from pathlib import Path

import cv2
import numpy as np
import soundfile as sf

from src.utils.logging import logger

# Audio-frame type of clip chunks: 0 is speech (lip sync), 1 silence, above 1 a custom_video state.
CLIP_AUDIOTYPE = -1
# Key in a clip chunk's datainfo. Its value is the ClipPlay id (an int), so the chunk stays small:
# audio frames go through multiprocessing queues, which pickle them.
CLIP_KEY = "sf_clip"

CLIP_FPS = 25
SAMPLE_RATE = 16000
_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")  # contract section 6: [A-Za-z0-9._-]+ on both sides
_CACHE_BYTES = 512 * 1024 * 1024  # decoded clips kept in memory; JPG frames stay encoded, so most are small
_ROOT = Path(__file__).resolve().parents[3]  # the dev tree root: two levels above upstream/src


class ClipNotFound(Exception):
    pass


class ClipIncompatible(Exception):
    pass


def clips_dir() -> Path:
    """$SF_CLIPS_DIR, else $SF_DATA_DIR/clips, else ROOT/runtime/clips (contract section 4)."""
    explicit = os.environ.get("SF_CLIPS_DIR", "").strip()
    if explicit:
        return Path(explicit)
    data = os.environ.get("SF_DATA_DIR", "").strip()
    if data:
        return Path(data) / "clips"
    return _ROOT / "runtime" / "clips"


def valid_id(value) -> bool:
    """A voice or clip id: letters, digits, '.', '_' and '-' (1 to 64). A dot is allowed inside an id (for
    example "name.v2") but never at the start and never twice in a row, so an id cannot be '.' or '..' or
    climb out of the clips folder."""
    return (isinstance(value, str) and bool(_ID_RE.fullmatch(value))
            and not value.startswith(".") and ".." not in value)


class Clip:
    """One loaded clip: float32 audio at 16 kHz, frames (encoded bytes or BGR arrays) and meta."""

    def __init__(self, key, audio, frames, meta):
        self.key = key
        self.audio = audio
        self.frames = frames
        self.meta = meta
        self.duration_s = round(audio.shape[0] / SAMPLE_RATE, 3)
        self.loop_start = int(meta.get("loop_start", 0) or 0)
        first = self.frame(0)
        self.size = first.shape[:2]  # (height, width)
        self.nbytes = audio.nbytes + sum(len(f) if isinstance(f, bytes) else f.nbytes for f in frames)

    def frame(self, i: int) -> np.ndarray:
        """BGR frame i (clamped to the clip). Arrays are shared, so callers must not draw on them."""
        f = self.frames[min(max(int(i), 0), len(self.frames) - 1)]
        if isinstance(f, bytes):
            return cv2.imdecode(np.frombuffer(f, np.uint8), cv2.IMREAD_COLOR)
        return f


class ClipPlay:
    """One queued playback of a clip. The id tags its audio chunks; /interrupt_talk drops the id."""

    _ids = itertools.count(1)

    def __init__(self, clip: Clip):
        self.id = next(self._ids)
        self.clip = clip


def _read_audio(path: Path) -> np.ndarray:
    audio, rate = sf.read(str(path), dtype="float32")
    if audio.ndim > 1:
        audio = audio[:, 0]
    if rate != SAMPLE_RATE and audio.shape[0] > 0:
        import resampy
        logger.warning(f"[clip] {path.parent.name}: audio is {rate} Hz, resampling to {SAMPLE_RATE}")
        audio = resampy.resample(x=audio, sr_orig=rate, sr_new=SAMPLE_RATE).astype(np.float32)
    return np.ascontiguousarray(audio, dtype=np.float32)


def _read_frames(folder: Path) -> list:
    frames_dir = folder / "frames"
    if frames_dir.is_dir():
        files = glob.glob(os.path.join(str(frames_dir), "*.[jpJP][pnPN]*[gG]"))
        files = [x for x in files if os.path.splitext(os.path.basename(x))[0].isdigit()]
        files = sorted(files, key=lambda x: int(os.path.splitext(os.path.basename(x))[0]))
        frames = []
        for name in files:
            with open(name, "rb") as f:
                frames.append(f.read())
        return frames
    video = folder / "video.mp4"
    if video.is_file():
        try:
            import av
            with av.open(str(video)) as container:
                return [frame.to_ndarray(format="bgr24") for frame in container.decode(video=0)]
        except ImportError:
            capture = cv2.VideoCapture(str(video))
            frames = []
            while True:
                ok, frame = capture.read()
                if not ok:
                    break
                frames.append(frame)
            capture.release()
            return frames
    return []


_cache: "OrderedDict[str, Clip]" = OrderedDict()
_cache_lock = threading.Lock()


def load_clip(voice: str, clip_id: str) -> Clip:
    """Load $SF_CLIPS_DIR/<voice>/<clip_id>/ (cached). Raises ClipNotFound or ClipIncompatible."""
    if not valid_id(voice) or not valid_id(clip_id):
        raise ClipNotFound("no such clip")
    key = f"{voice}/{clip_id}"
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    folder = clips_dir() / voice / clip_id
    wav = folder / "audio16k.wav"
    if not wav.is_file():
        raise ClipNotFound("no such clip")
    meta = {}
    if (folder / "meta.json").is_file():
        try:
            with open(folder / "meta.json", encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError) as exc:
            raise ClipIncompatible(f"unreadable meta.json: {exc}")
        if not isinstance(meta, dict):
            raise ClipIncompatible("meta.json is not an object")
    try:
        fps = int(meta.get("fps", CLIP_FPS) or CLIP_FPS)
        int(meta.get("loop_start", 0) or 0)
    except (TypeError, ValueError):
        raise ClipIncompatible("meta.json has a bad fps or loop_start")
    if fps != CLIP_FPS:
        raise ClipIncompatible(f"clip is {fps} fps; the stream runs at {CLIP_FPS}")
    frames = _read_frames(folder)
    if not frames:
        raise ClipNotFound("no such clip")
    audio = _read_audio(wav)
    if audio.shape[0] == 0:
        raise ClipIncompatible("clip audio is empty")
    clip = Clip(key, audio, frames, meta)
    expected = -(-audio.shape[0] // (SAMPLE_RATE // CLIP_FPS))
    if abs(len(frames) - expected) > 2:
        logger.warning(f"[clip] {key}: {len(frames)} frames for {expected} frames of audio; frames are clamped")
    logger.info(f"[clip] loaded {key}: {clip.duration_s:.2f}s, {len(frames)} frames")
    with _cache_lock:
        _cache[key] = clip
        _cache.move_to_end(key)
        while len(_cache) > 1 and sum(c.nbytes for c in _cache.values()) > _CACHE_BYTES:
            _cache.popitem(last=False)
    return clip


def next_loop_index(index: int, pair) -> int:
    """Idle-loop counter for the video frame after this one (pair = its two audio frames).

    A frame that shows a clip moves the counter to the clip's own place on the loop, so idle resumes
    from the clip's last pose, after a clip ends or is interrupted.
    """
    positions = [ep["loop"] for _chunk, atype, ep in pair if atype == CLIP_AUDIOTYPE and isinstance(ep, dict)]
    return max(positions) + 1 if positions else index + 1
