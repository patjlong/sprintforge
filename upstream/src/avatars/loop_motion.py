"""Idle-loop playback order and the pose glide into a pre-rendered clip (SprintForge, 2026-11-11).

numpy only (no cv2, no torch), so the tests run on any laptop.

The idle loop. MuseTalk and Wav2Lip play the avatar's loop frames forward and then backward
(mirror_index): with N frames, counters 0 .. N-1 show frames 0 .. N-1 and counters N .. 2N-1 show
frames N-1 .. 0, so the picture never jumps from the last frame back to frame 0. Each end frame shows
twice in a row (a two-frame hold at the turn), never a jump.

The clip seam. Every bank clip is rendered on the loop: clip frame j sits on loop frame
mirror_index(N, loop_start + j). All of Professor Duke's clips were rendered with loop_start 0, so a
clip always starts on loop frame 0 wherever the idle loop happens to be. The head then jumped by a few
pixels at the start of every question (the owner's "the loop ended or was resetting", 2026-11-11);
the old five-frame crossfade only blurred the jump. The glide below starts the clip where the head
already was and eases it onto its own pose over GLIDE_FRAMES frames. When the clip ends, idle carries
on from the clip's last pose (clips.next_loop_index), so there is no seam there.
"""
from __future__ import annotations

import numpy as np

GLIDE_FRAMES = 12      # about half a second at 25 fps
GLIDE_MAX_PX = 48      # a larger offset means the face boxes disagree (another avatar's coords): no glide


def mirror_index(size: int, counter: int) -> int:
    """Loop frame for an idle-loop counter: forward, then backward, then forward again."""
    if size <= 0:
        raise ValueError("the loop has no frames")
    turn, res = divmod(int(counter), size)
    return res if turn % 2 == 0 else size - res - 1


def clip_loop_frames(size: int, loop_start: int, count: int) -> list[int]:
    """The loop frame each of a clip's first `count` frames was rendered on."""
    return [mirror_index(size, loop_start + j) for j in range(count)]


def face_center(bbox, order: str) -> tuple[float, float]:
    """Centre (x, y) of a face box. MuseTalk stores (x1, y1, x2, y2); Wav2Lip stores (y1, y2, x1, x2)."""
    a, b, c, d = (float(v) for v in bbox)
    if order == "xyxy":
        return (a + c) / 2.0, (b + d) / 2.0
    if order == "yyxx":
        return (c + d) / 2.0, (a + b) / 2.0
    raise ValueError(f"unknown face box order {order!r}")


def _ease(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return t * t * (3.0 - 2.0 * t)


def glide_offsets(dx: float, dy: float, frames: int = GLIDE_FRAMES) -> list[tuple[int, int]]:
    """Whole-pixel shifts for the first `frames` clip frames: the full offset first, easing to (0, 0).

    The last entry is always (0, 0), so the clip ends the glide exactly on its own pose."""
    if frames <= 0:
        return []
    out = []
    for k in range(frames):
        left = 1.0 - _ease(k / max(frames - 1, 1))
        out.append((int(round(dx * left)), int(round(dy * left))))
    out[-1] = (0, 0)
    return out


def shift_frame(frame: np.ndarray, dx: int, dy: int) -> np.ndarray:
    """A copy of the frame moved right by dx and down by dy pixels; the uncovered edge repeats the
    border (the avatars sit on a plain wall, so a few repeated pixels are invisible)."""
    dx, dy = int(dx), int(dy)
    if dx == 0 and dy == 0:
        return frame
    h, w = frame.shape[:2]
    if abs(dx) >= w or abs(dy) >= h:
        return frame
    pad = [(max(dy, 0), max(-dy, 0)), (max(dx, 0), max(-dx, 0))] + [(0, 0)] * (frame.ndim - 2)
    padded = np.pad(frame, pad, mode="edge")
    top, left = max(-dy, 0), max(-dx, 0)
    return np.ascontiguousarray(padded[top:top + h, left:left + w])


class PoseGlide:
    """Eases a clip's first frames from the pose the idle loop was showing onto the clip's own pose."""

    def __init__(self, frames: int = GLIDE_FRAMES, max_px: float = GLIDE_MAX_PX):
        self.frames = frames
        self.max_px = max_px
        self._steps: list[tuple[int, int]] = []

    def start(self, shown_center, clip_center, clip_frames: int | None = None) -> None:
        """Begin a glide from the face centre on screen to the face centre of the clip's first frame.

        A clip shorter than the glide (clip_frames) glides over its own length, so it still ends on its own
        pose and idle carries on from there without a jump."""
        self._steps = []
        if shown_center is None or clip_center is None:
            return
        dx = shown_center[0] - clip_center[0]
        dy = shown_center[1] - clip_center[1]
        if abs(dx) > self.max_px or abs(dy) > self.max_px:
            return
        frames = self.frames if clip_frames is None else max(1, min(self.frames, int(clip_frames)))
        self._steps = glide_offsets(dx, dy, frames)

    def stop(self) -> None:
        self._steps = []

    @property
    def active(self) -> bool:
        return bool(self._steps)

    def apply(self, frame: np.ndarray) -> np.ndarray:
        """The next clip frame, shifted by the next step of the glide (unchanged once it is over)."""
        if not self._steps:
            return frame
        dx, dy = self._steps.pop(0)
        return shift_frame(frame, dx, dy)
