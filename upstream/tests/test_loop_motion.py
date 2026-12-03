"""Idle-loop order and the clip pose glide (src/avatars/loop_motion.py, 2026-11-11). numpy only.

Runs without cv2, torch or a GPU (cv2 and soundfile are stubbed when they are missing, only so that
src/avatars/clips.py imports for next_loop_index):
    python -m unittest discover -s upstream/tests -p test_loop_motion.py -v
"""
import sys
import types
import unittest
from pathlib import Path

import numpy as np

UPSTREAM = Path(__file__).resolve().parents[1]
if str(UPSTREAM) not in sys.path:
    sys.path.insert(0, str(UPSTREAM))

for _name in ("cv2", "soundfile"):
    try:
        __import__(_name)
    except ImportError:
        sys.modules[_name] = types.ModuleType(_name)

from src.avatars.clips import CLIP_AUDIOTYPE, next_loop_index  # noqa: E402
from src.avatars.loop_motion import (GLIDE_FRAMES, PoseGlide, clip_loop_frames, face_center,  # noqa: E402
                                     glide_offsets, mirror_index, shift_frame)


def old_mirror(size, index):
    """The upstream formula the players used before 2026-11-11 (clips were rendered against it)."""
    turn = index // size
    res = index % size
    return res if turn % 2 == 0 else size - res - 1


def idle_pair():
    return [(None, 1, None), (None, 1, None)]


def clip_pair(loop):
    return [(None, CLIP_AUDIOTYPE, {"loop": loop}), (None, CLIP_AUDIOTYPE, {"loop": loop})]


class MirrorIndexTest(unittest.TestCase):
    def test_never_jumps_more_than_one_frame(self):
        for size in (1, 2, 3, 10, 250, 251):
            frames = [mirror_index(size, c) for c in range(size * 7 + 3)]
            steps = [abs(b - a) for a, b in zip(frames, frames[1:])]
            self.assertLessEqual(max(steps, default=0), 1, f"size {size}")
            self.assertTrue(all(0 <= f < size for f in frames))

    def test_turns_hold_the_end_frame_instead_of_wrapping(self):
        size = 250
        seq = [mirror_index(size, c) for c in range(size - 2, size + 2)]
        self.assertEqual(seq, [248, 249, 249, 248])  # forward end: hold, then back
        seq = [mirror_index(size, c) for c in range(2 * size - 2, 2 * size + 2)]
        self.assertEqual(seq, [1, 0, 0, 1])  # backward end: hold, then forward; never 249 -> 0

    def test_same_order_the_clips_were_rendered_against(self):
        for size in (7, 250):
            for c in range(size * 5):
                self.assertEqual(mirror_index(size, c), old_mirror(size, c))

    def test_empty_loop_is_an_error(self):
        with self.assertRaises(ValueError):
            mirror_index(0, 3)


class ClipLandingTest(unittest.TestCase):
    """Walks the counter the way both inference loops do (index -> mirror_index -> next_loop_index)."""

    def walk(self, size, idle_before, loop_start, clip_len, idle_after):
        counter, shown, kinds = 0, [], []
        pairs = [idle_pair()] * idle_before + [clip_pair(loop_start + j) for j in range(clip_len)] + [idle_pair()] * idle_after
        for pair in pairs:
            if pair[0][1] == CLIP_AUDIOTYPE:
                shown.append(mirror_index(size, pair[0][2]["loop"]))  # the clip shows its own frame
                kinds.append("clip")
            else:
                shown.append(mirror_index(size, counter))
                kinds.append("idle")
            counter = next_loop_index(counter, pair)
        return shown, kinds

    def test_clip_frames_land_on_their_loop_frames(self):
        size, start, length = 250, 0, 150
        shown, kinds = self.walk(size, 37, start, length, 40)
        clip_frames = [f for f, k in zip(shown, kinds) if k == "clip"]
        self.assertEqual(clip_frames, clip_loop_frames(size, start, length))
        self.assertEqual(clip_frames[:3], [0, 1, 2])

    def test_clip_past_the_turn_plays_backward(self):
        self.assertEqual(clip_loop_frames(10, 8, 5), [8, 9, 9, 8, 7])

    def test_idle_resumes_from_the_clip_without_a_jump(self):
        for start in (0, 3, 240, 260):
            shown, kinds = self.walk(250, 37, start, 30, 40)
            end = kinds.index("idle", kinds.index("clip"))
            self.assertLessEqual(abs(shown[end] - shown[end - 1]), 1, f"loop_start {start}")
            after = shown[end:]
            self.assertLessEqual(max(abs(b - a) for a, b in zip(after, after[1:])), 1)

    def test_the_clip_start_is_the_only_seam(self):
        # Idle sits on frame 37 when a loop_start-0 clip begins: the clip shows frame 0. This is the jump
        # the pose glide hides (see PoseGlideTest); it cannot be removed from the index order itself.
        shown, kinds = self.walk(250, 38, 0, 20, 5)
        first = kinds.index("clip")
        self.assertEqual((shown[first - 1], shown[first]), (37, 0))


class FaceCenterTest(unittest.TestCase):
    def test_box_orders(self):
        self.assertEqual(face_center((10, 20, 110, 220), "xyxy"), (60.0, 120.0))   # MuseTalk x1, y1, x2, y2
        self.assertEqual(face_center((20, 220, 10, 110), "yyxx"), (60.0, 120.0))   # Wav2Lip y1, y2, x1, x2
        with self.assertRaises(ValueError):
            face_center((0, 0, 1, 1), "xy")


class PoseGlideTest(unittest.TestCase):
    def test_offsets_start_full_and_end_on_the_clip_pose(self):
        steps = glide_offsets(6.0, -4.0)
        self.assertEqual(len(steps), GLIDE_FRAMES)
        self.assertEqual(steps[0], (6, -4))
        self.assertEqual(steps[-1], (0, 0))
        xs = [abs(x) for x, _ in steps]
        self.assertEqual(xs, sorted(xs, reverse=True))  # never overshoots or comes back
        moves = [max(abs(a[0] - b[0]), abs(a[1] - b[1])) for a, b in zip(steps, steps[1:])]
        self.assertLessEqual(max(moves), 2)  # a few pixels in half a second, at most 2 px a frame

    def test_shift_frame_moves_content_and_repeats_the_edge(self):
        frame = np.arange(5 * 6 * 3, dtype=np.uint8).reshape(5, 6, 3)
        moved = shift_frame(frame, 2, 1)
        self.assertEqual(moved.shape, frame.shape)
        np.testing.assert_array_equal(moved[1:, 2:], frame[:-1, :-2])
        np.testing.assert_array_equal(moved[0, 2:], frame[0, :-2])     # top edge repeated
        np.testing.assert_array_equal(moved[1:, 0], frame[:-1, 0])     # left edge repeated
        back = shift_frame(frame, -2, -1)
        np.testing.assert_array_equal(back[:-1, :-2], frame[1:, 2:])
        self.assertIs(shift_frame(frame, 0, 0), frame)

    def test_glide_hides_the_clip_start_jump(self):
        h, w = 40, 60
        base = np.zeros((h, w), np.uint8)
        idle = base.copy(); idle[20:24, 33:37] = 255   # face at x 35, y 22 on the idle frame shown last
        clip = base.copy(); clip[17:21, 29:33] = 255   # the clip's first frame has it at x 31, y 19
        glide = PoseGlide()
        glide.start((35.0, 22.0), (31.0, 19.0))
        self.assertTrue(glide.active)
        first = glide.apply(clip)
        np.testing.assert_array_equal(first, idle)     # starts exactly where the head was
        last = first
        for _ in range(GLIDE_FRAMES - 1):
            frame = glide.apply(clip)
            ys, xs = np.nonzero(frame)
            pys, pxs = np.nonzero(last)
            self.assertLessEqual(abs(xs.mean() - pxs.mean()), 2)
            self.assertLessEqual(abs(ys.mean() - pys.mean()), 2)
            last = frame
        np.testing.assert_array_equal(last, clip)      # and ends on the clip's own pose
        self.assertFalse(glide.active)
        self.assertIs(glide.apply(clip), clip)

    def test_short_clip_glides_over_its_own_length(self):
        glide = PoseGlide()
        glide.start((20.0, 10.0), (14.0, 10.0), clip_frames=4)
        frame = np.zeros((3, 30), np.uint8); frame[:, 14] = 255
        xs = [int(np.argmax(glide.apply(frame)[1])) for _ in range(4)]
        self.assertEqual(xs[0], 20)
        self.assertEqual(xs[-1], 14)  # on the clip's own pose by its last frame
        self.assertFalse(glide.active)

    def test_no_glide_without_a_trustworthy_offset(self):
        glide = PoseGlide()
        glide.start(None, (1.0, 1.0))
        self.assertFalse(glide.active)
        glide.start((0.0, 0.0), (300.0, 200.0))  # a placeholder box: far too large to be head motion
        self.assertFalse(glide.active)
        glide.start((10.0, 10.0), (10.0, 10.0))
        self.assertTrue(glide.active)            # zero offset: harmless steps of (0, 0)
        glide.stop()
        self.assertFalse(glide.active)


if __name__ == "__main__":
    unittest.main()
