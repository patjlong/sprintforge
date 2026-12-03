"""remove_avatar_blinks.py on a small made-up loop: a textured picture that drifts a fraction of a pixel per
frame, with two dark "lids" painted on a few frames the way make_idle_avatar used to. CPU only (numpy, Pillow)."""
import json
import pickle
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

import remove_avatar_blinks as blinks

W, H = 240, 320
FRAMES = 16
BLINK = range(6, 12)          # frames 6..11 carry the painted lids
EYES = ((80, 110), (160, 110))  # eye centres (x, y)


def scene(shift_x: float, shift_y: float) -> np.ndarray:
    """A smooth, textured picture sampled at a sub-pixel offset, so every frame is an exact shifted copy."""
    ys, xs = np.mgrid[0:H, 0:W].astype(np.float32)
    xs, ys = xs - shift_x, ys - shift_y
    red = 150 + 40 * np.sin(xs / 9.0) * np.cos(ys / 13.0)
    green = 120 + 35 * np.sin((xs + ys) / 11.0)
    blue = 100 + 30 * np.cos(xs / 7.0 - ys / 17.0)
    out = np.stack([red, green, blue], axis=2)
    for cx, cy in EYES:  # bright "eyes" with a dark pupil (soft edges, like a photo): what the lids must not leave covered
        white = np.clip((1.0 - np.sqrt(((xs - cx) / 16.0) ** 2 + ((ys - cy) / 7.0) ** 2)) * 4.0, 0.0, 1.0)[..., None]
        out = out * (1 - white) + np.array([235.0, 235.0, 235.0]) * white
        pupil = np.clip((5.0 - np.sqrt((xs - cx) ** 2 + (ys - cy) ** 2)) / 2.0, 0.0, 1.0)[..., None]
        out = out * (1 - pupil) + np.array([30.0, 20.0, 20.0]) * pupil
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def motion(index: int) -> tuple[float, float]:
    return 0.27 * index, -0.11 * index


def painted(frame: np.ndarray, index: int) -> np.ndarray:
    out = frame.copy()
    dx, dy = motion(index)
    ys, xs = np.mgrid[0:H, 0:W].astype(np.float32)
    for cx, cy in EYES:
        out[np.sqrt(((xs - cx - dx) / 17.0) ** 2 + ((ys - cy - dy) / 8.0) ** 2) < 1.0] = (105, 80, 70)
    return out


def eye_box(frame: np.ndarray) -> np.ndarray:
    return frame[95:126, 55:186].astype(np.int16)


class RemoveBlinksTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.avatar = self.root / "avatars" / "duke_mt"
        (self.avatar / "full_imgs").mkdir(parents=True)
        self.clean = [scene(*motion(i)) for i in range(FRAMES)]
        self.original = [painted(f, i) if i in BLINK else f for i, f in enumerate(self.clean)]
        for i, frame in enumerate(self.original):
            Image.fromarray(frame).save(self.avatar / "full_imgs" / f"{i:08d}.png")
        self.lines = []
        self.frames_arg = f"{BLINK.start}-{BLINK.stop - 1}"

    def run_tool(self, *extra, avatar=None):
        return blinks.main(["--avatar-dir", str(avatar or self.avatar), "--frames", self.frames_arg, *extra], log=self.lines.append)

    def frame(self, index, avatar=None):
        return blinks.load((avatar or self.avatar) / "full_imgs" / f"{index:08d}.png")

    def test_looking_changes_nothing_and_writes_a_preview(self):
        self.assertEqual(self.run_tool("--preview", str(self.root / "preview")), 0)
        for i, frame in enumerate(self.original):
            self.assertTrue(np.array_equal(self.frame(i), frame))
        self.assertEqual(len(list((self.root / "preview").glob("duke_mt-*-before-above-after.png"))), len(BLINK))
        self.assertTrue(any("Looked only: 6 files" in line for line in self.lines))

    def test_apply_opens_the_eyes_keeps_the_motion_and_backs_up(self):
        backup = self.root / "backup"
        self.assertEqual(self.run_tool("--apply"), 2)  # no backup folder, no change
        self.assertTrue(np.array_equal(self.frame(8), self.original[8]))
        self.assertEqual(self.run_tool("--apply", "--backup-dir", str(backup)), 0)
        for i in range(FRAMES):
            now = self.frame(i)
            if i not in BLINK:
                self.assertTrue(np.array_equal(now, self.original[i]), f"frame {i} is not a blink frame and must not change")
                continue
            # the eyes are open again and sit where the head is in this frame (the true, unpainted frame)
            before = float(np.abs(eye_box(self.original[i]) - eye_box(self.clean[i])).mean())
            after = float(np.abs(eye_box(now) - eye_box(self.clean[i])).mean())
            self.assertGreater(before, 15.0)
            self.assertLess(after, 1.6, f"frame {i}: eye area is {after:.2f} away from the unpainted frame")
            # nothing outside the eye band was touched
            self.assertTrue(np.array_equal(now[150:], self.original[i][150:]))
            self.assertTrue(np.array_equal(blinks.load(backup / "duke_mt" / "full_imgs" / f"{i:08d}.png"), self.original[i]))
        # a second run finds nothing to do, and never writes over the first backup
        self.lines.clear()
        self.assertEqual(self.run_tool("--apply", "--backup-dir", str(backup)), 0)
        self.assertTrue(any("Nothing to replace" in line for line in self.lines))
        self.assertTrue(np.array_equal(blinks.load(backup / "duke_mt" / "full_imgs" / "00000008.png"), self.original[8]))

    def test_wrong_blink_frames_are_refused_or_left_alone(self):
        self.frames_arg = "2-3"  # open-eyed frames: nothing to repair
        self.assertEqual(self.run_tool("--apply", "--backup-dir", str(self.root / "b1")), 0)
        self.assertTrue(any("no painted blink found" in line for line in self.lines))
        # a change that is not an eye area (a big block low in the picture) is refused outright
        low = self.original[3].copy()
        low[200:300, 40:200] = 0
        Image.fromarray(low).save(self.avatar / "full_imgs" / "00000003.png")
        self.frames_arg = "3-3"
        self.assertEqual(self.run_tool("--apply", "--backup-dir", str(self.root / "b2")), 2)
        self.assertTrue(np.array_equal(self.frame(3), low))
        self.assertFalse((self.root / "b2").exists())

    def test_blink_times_follow_the_builder(self):
        self.assertEqual(blinks.blink_runs(250, 25, blinks.DEFAULT_BLINKS, ""), [(50, 55), (158, 163), (167, 172)])
        self.assertEqual(blinks.blink_runs(20, 25, "", "0-1,18-19"), [(0, 1), (18, 19)])
        self.assertEqual([blinks.mirror(4, i) for i in range(9)], [0, 1, 2, 3, 3, 2, 1, 0, 0])

    def test_wav2lip_face_crops_are_cut_again(self):
        wav = self.root / "avatars" / "duke"
        (wav / "full_imgs").mkdir(parents=True)
        (wav / "face_imgs").mkdir()
        box = (60, 180, 40, 200)  # y1, y2, x1, x2
        for i, frame in enumerate(self.original):
            Image.fromarray(frame).save(wav / "full_imgs" / f"{i:08d}.png")
            Image.fromarray(frame[box[0]:box[1], box[2]:box[3]]).resize((64, 64), Image.BILINEAR).save(wav / "face_imgs" / f"{i:08d}.png")
        with (wav / "coords.pkl").open("wb") as handle:
            pickle.dump([box] * FRAMES, handle)
        self.assertEqual(self.run_tool("--apply", "--backup-dir", str(self.root / "backup"), avatar=wav), 0)
        self.assertTrue(any("6 loop frames and 6 face crops" in line for line in self.lines))
        face = blinks.load(wav / "face_imgs" / "00000008.png").astype(np.int16)
        truth = np.asarray(Image.fromarray(self.clean[8][box[0]:box[1], box[2]:box[3]]).resize((64, 64), Image.BILINEAR)).astype(np.int16)
        self.assertLess(float(np.abs(face - truth).mean()), 3.0)
        self.assertEqual(blinks.load(wav / "face_imgs" / "00000008.png").shape, (64, 64, 3))

    def test_coords_file_cannot_run_code(self):
        wav = self.root / "avatars" / "bad"
        (wav / "full_imgs").mkdir(parents=True)
        (wav / "face_imgs").mkdir()
        for i, frame in enumerate(self.original):
            Image.fromarray(frame).save(wav / "full_imgs" / f"{i:08d}.png")
            Image.fromarray(frame[:64, :64]).save(wav / "face_imgs" / f"{i:08d}.png")
        with (wav / "coords.pkl").open("wb") as handle:
            pickle.dump([Path("x")] * FRAMES, handle)  # any class that is not a plain number is refused
        self.assertEqual(self.run_tool("--apply", "--backup-dir", str(self.root / "backup"), avatar=wav), 2)
        self.assertTrue(np.array_equal(self.frame(8, wav), self.original[8]))

    def test_clips_on_the_loop_are_repaired_and_others_left_alone(self):
        clips = self.root / "clips" / "voice"
        loop_start = 3

        def write_clip(name, meta, frames):
            (clips / name / "frames").mkdir(parents=True)
            for j, frame in enumerate(frames):
                Image.fromarray(frame).save(clips / name / "frames" / f"{j:06d}.png")
            (clips / name / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

        on_loop = [self.original[blinks.mirror(FRAMES, loop_start + j)] for j in range(20)]  # runs past the loop end and back
        for frame in on_loop:
            frame[250:300, 90:150] = (200, 60, 60)  # the mouth area the clip renderer repainted
        write_clip("mine", {"avatar_id": "duke", "loop_start": loop_start, "render": {"musetalk_avatar": "duke_mt"}}, on_loop)
        write_clip("other", {"avatar_id": "somebody_else", "loop_start": 0}, [self.original[j] for j in range(12)])
        write_clip("off-loop", {"avatar_id": "duke_mt", "loop_start": 0}, [np.full((H, W, 3), 90, np.uint8)] * 12)
        self.assertEqual(self.run_tool("--clips-dir", str(self.root / "clips"), "--apply", "--backup-dir", str(self.root / "backup")), 0)
        self.assertTrue(any("clips: 1 with blink frames" in line for line in self.lines))
        self.assertTrue(any("off-loop" in line and "does not sit on loop frame" in line for line in self.lines))
        for j in range(20):
            index = blinks.mirror(FRAMES, loop_start + j)
            now = blinks.load(clips / "mine" / "frames" / f"{j:06d}.png")
            self.assertTrue(np.array_equal(now[250:300, 90:150], on_loop[j][250:300, 90:150]))  # the mouth is the clip's own
            if index in BLINK:
                self.assertLess(float(np.abs(eye_box(now) - eye_box(self.clean[index])).mean()), 1.6)
            else:
                self.assertTrue(np.array_equal(now, on_loop[j]))
        self.assertTrue(np.array_equal(blinks.load(clips / "other" / "frames" / "000008.png"), self.original[8]))
        self.assertTrue((self.root / "backup" / "clips" / "voice" / "mine" / "frames" / "000005.png").is_file())
        self.assertTrue((self.root / "backup" / "avatars" / "duke_mt" / "full_imgs" / "00000008.png").is_file())


if __name__ == "__main__":
    unittest.main()
