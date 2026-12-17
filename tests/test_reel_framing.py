"""A clip's crop, zoom and position in the frame (framing.py) and trimming on the timeline (timeline.py): the sums,
the ffmpeg filters the export builds from them, and that they are saved with the reel. A temporary data folder,
never the real one.

    uv run python -m unittest tests.test_reel_framing -v
"""

import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

os.environ["ANALYZER_DATA_DIR"] = tempfile.mkdtemp(prefix="reels-tests-")  # never the real library

from app import config
from app.reelgen import effects, framing, render, schema, store, timeline

FFMPEG = config.ffmpeg_libass() or shutil.which("ffmpeg")

# a test picture in four colours: top-left red, top-right green, bottom-left blue, bottom-right white
SRC_W, SRC_H = 320, 180
QUADS = {(0, 0): (255, 0, 0), (1, 0): (0, 255, 0), (0, 1): (0, 0, 255), (1, 1): (255, 255, 255)}


def frame(**kw) -> dict:
    return framing.clean(kw)


class Sums(unittest.TestCase):
    def test_clean_keeps_values_in_range(self):
        self.assertEqual(framing.clean({}), framing.DEFAULT)
        f = framing.clean({"scale": 99, "pos_x": -9, "pos_y": "x", "crop_x": 0.9, "crop_w": 0.5, "crop_h": 0})
        self.assertEqual(f["scale"], framing.MAX_SCALE)
        self.assertEqual(f["pos_x"], -framing.MAX_POS)
        self.assertEqual(f["pos_y"], 0)
        self.assertEqual((f["crop_x"], f["crop_w"]), (0.5, 0.5))  # the crop stays on the picture
        self.assertEqual(f["crop_h"], framing.MIN_CROP)

    def test_default_fill_covers_the_frame_like_before(self):
        # a 16:9 source in a 9:16 frame: the middle of it, full height (what scale=increase,crop did)
        g = framing.geometry(frame(), 1920, 1080, 1080, 1920, "fill")
        self.assertTrue(g["full"])
        self.assertEqual(g["size"], (1080, 1920))
        x, y, w, h = g["src"]
        self.assertEqual((y, h), (0, 1080))
        self.assertAlmostEqual(x + w / 2, 960, delta=1)
        self.assertAlmostEqual(w, 1080 * 1080 / 1920, delta=2)

    def test_blur_fit_puts_the_whole_clip_in_the_middle(self):
        g = framing.geometry(frame(), 1920, 1080, 1080, 1920, "blur")
        self.assertFalse(g["full"])
        self.assertEqual(g["src"], (0, 0, 1920, 1080))
        self.assertEqual(g["size"], (1080, 608))
        self.assertEqual(g["at"], (0, 656))

    def test_zoom_and_move_show_the_right_part(self):
        # zoomed in 2x on a 1080x1920 source in the same frame, moved left by a quarter of the frame
        g = framing.geometry(frame(scale=2, pos_x=-0.25), 1080, 1920, 1080, 1920, "fill")
        self.assertTrue(g["full"])
        # the clip's centre is at x=270 on the frame, so the frame's left edge is 270 px (135 source px) left of it
        x, y, w, _h = g["src"]
        self.assertEqual(x, 540 - 135)
        self.assertEqual(w, 540)
        self.assertEqual(y, 480)

    def test_zoomed_out_clip_sits_on_black(self):
        g = framing.geometry(frame(scale=0.5), 1080, 1920, 1080, 1920, "fill")
        self.assertEqual(g["size"], (540, 960))
        self.assertEqual(g["at"], (270, 480))
        self.assertIn("pad=1080:1920:270:480:black", framing.steps(frame(scale=0.5), 1080, 1920, 1080, 1920, "fill"))

    def test_crop_is_fitted_to_the_frame(self):
        # the left half of a square source, in a square frame: fills by width, its middle shown
        g = framing.geometry(frame(crop_w=0.5), 1000, 1000, 1080, 1080, "fill")
        x, y, w, h = g["src"]
        self.assertEqual((x, w), (0, 500))
        self.assertAlmostEqual(y + h / 2, 500, delta=1)
        self.assertAlmostEqual(h, 500, delta=2)

    def test_off_the_frame(self):
        self.assertIsNone(framing.geometry(frame(pos_x=2), 1080, 1920, 1080, 1920, "fill"))
        self.assertIn("drawbox", framing.steps(frame(pos_x=2), 1080, 1920, 1080, 1920, "fill"))
        self.assertNotIn("overlay", framing.steps(frame(pos_x=2), 1080, 1920, 1080, 1920, "blur"))

    def test_sizes_are_even_and_inside(self):
        for f in (frame(scale=1.37, pos_x=0.113, pos_y=-0.071), frame(scale=0.73, crop_x=0.1, crop_w=0.61),
                  frame(scale=3.1, pos_x=0.31, crop_y=0.2, crop_h=0.5)):
            for fit in ("fill", "blur"):
                g = framing.geometry(f, 1918, 1078, 1080, 1920, fit)
                self.assertEqual([v % 2 for v in (*g["size"], *g["at"])], [0, 0, 0, 0])
                self.assertLessEqual(g["at"][0] + g["size"][0], 1080)
                self.assertLessEqual(g["at"][1] + g["size"][1], 1920)
                x, y, w, h = g["src"]
                self.assertTrue(0 <= x and 0 <= y and x + w <= 1918 and y + h <= 1078)
                self.assertGreaterEqual(g["scaled"][0], g["inner"][0] + g["size"][0])
                self.assertGreaterEqual(g["scaled"][1], g["inner"][1] + g["size"][1])


@unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
class Export(unittest.TestCase):
    """Stage 1 of the export, one frame, against the sums: each pixel shows the source point the preview puts there."""

    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix="framing-"))
        cls.src = cls.work / "quads.mp4"
        draw = ",".join(f"drawbox=x={qx * SRC_W // 2}:y={qy * SRC_H // 2}:w={SRC_W // 2}:h={SRC_H // 2}:"
                        f"color=0x{r:02X}{g:02X}{b:02X}:t=fill" for (qx, qy), (r, g, b) in QUADS.items())
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"color=c=black:s={SRC_W}x{SRC_H}:d=1:r=30,{draw}", "-c:v", "libx264", "-qp", "0",
                        "-pix_fmt", "yuv444p", str(cls.src)], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work, ignore_errors=True)

    def render(self, f: dict, fit: str, aspect: str = "1:1") -> tuple[bytes, int, int]:
        settings = effects.clean_settings({"aspect": aspect, "fit": fit})
        w, h = effects.size_of(settings)
        graph = render._clip_filter(settings, 1.0, 1.0, f, (SRC_W, SRC_H))
        out = subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-i", str(self.src), "-filter_complex", graph,
                              "-map", "[v]", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
                             capture_output=True, check=True).stdout
        self.assertEqual(len(out), w * h * 3)
        return out, w, h

    def expect(self, f: dict, fit: str, w: int, h: int, X: int, Y: int):
        """The colour the preview shows at output pixel (X, Y), or None near an edge (where rounding may differ)."""
        r = framing.rect(f, SRC_W, SRC_H, w, h, fit)
        u = f["crop_x"] * SRC_W + (X + 0.5 - r["left"]) / r["s"]
        v = f["crop_y"] * SRC_H + (Y + 0.5 - r["top"]) / r["s"]
        margin = 4 / r["s"] + 2  # source px
        inside_x = f["crop_x"] * SRC_W + margin < u < (f["crop_x"] + f["crop_w"]) * SRC_W - margin
        inside_y = f["crop_y"] * SRC_H + margin < v < (f["crop_y"] + f["crop_h"]) * SRC_H - margin
        if inside_x and inside_y:
            if abs(u - SRC_W / 2) < margin or abs(v - SRC_H / 2) < margin:
                return None
            return QUADS[(int(u >= SRC_W / 2), int(v >= SRC_H / 2))]
        near_x = abs(u - f["crop_x"] * SRC_W) < margin or abs(u - (f["crop_x"] + f["crop_w"]) * SRC_W) < margin
        near_y = abs(v - f["crop_y"] * SRC_H) < margin or abs(v - (f["crop_y"] + f["crop_h"]) * SRC_H) < margin
        if near_x or near_y:
            return None
        return (0, 0, 0) if fit == "fill" else None  # outside the clip: black, or the blurred background

    def check(self, f: dict, fit: str = "fill", aspect: str = "1:1"):
        f = frame(**f)
        pix, w, h = self.render(f, fit, aspect)
        checked = 0
        for Y in range(5, h, 37):
            for X in range(5, w, 37):
                want = self.expect(f, fit, w, h, X, Y)
                if want is None:
                    continue
                k = (Y * w + X) * 3
                got = tuple(pix[k:k + 3])
                self.assertTrue(all(abs(a - b) < 40 for a, b in zip(got, want, strict=True)),
                                f"{f} {fit} at ({X},{Y}): got {got}, want {want}")
                checked += 1
        self.assertGreater(checked, 50)

    def test_plain(self):
        self.check({})
        self.check({}, "blur", "9:16")

    def test_zoomed_in_and_moved(self):
        self.check({"scale": 2.5, "pos_x": 0.18, "pos_y": -0.12})

    def test_zoomed_out_and_moved(self):
        self.check({"scale": 0.6, "pos_x": -0.2, "pos_y": 0.25})
        self.check({"scale": 0.6, "pos_x": -0.2, "pos_y": 0.25}, "blur")

    def test_cropped(self):
        self.check({"crop_x": 0.3, "crop_y": 0.2, "crop_w": 0.45, "crop_h": 0.6})
        self.check({"crop_x": 0.3, "crop_y": 0.2, "crop_w": 0.45, "crop_h": 0.6, "scale": 1.6, "pos_y": 0.1}, "fill",
                   "9:16")

    def test_cropped_on_blur(self):
        self.check({"crop_x": 0.1, "crop_w": 0.5, "scale": 0.8}, "blur", "9:16")

    def test_gentle_zoom_and_look_still_build(self):
        settings = effects.clean_settings({"motion": "zoom", "look": "warm", "fit": "blur"})
        graph = render._clip_filter(settings, 0.8, 2.0, frame(scale=1.5, crop_w=0.5), (SRC_W, SRC_H))
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-i", str(self.src), "-filter_complex", graph, "-map", "[v]",
                        "-frames:v", "2", "-f", "null", "-"], check=True, capture_output=True)


class Trim(unittest.TestCase):
    def clips(self):
        return timeline.normalize([
            {"video_id": 1, "start": 0, "end": 4, "in_point": 1, "scale": 1.5},
            {"video_id": 2, "start": 4, "end": 7, "in_point": 0, "crop_w": 0.5},
            {"video_id": 3, "start": 7, "end": 10, "in_point": 2},
        ], 10)

    def test_normalize_keeps_the_frame(self):
        c = self.clips()
        self.assertEqual(c[0]["scale"], 1.5)
        self.assertEqual(c[1]["crop_w"], 0.5)
        self.assertEqual(c[2]["crop_w"], 1.0)

    def test_cut_inside_one_clip_skips_that_part_of_its_footage(self):
        c = timeline.cut_range(self.clips(), 1.0, 2.5, 10)
        self.assertEqual([(x["video_id"], x["start"], x["end"], x["in_point"]) for x in c],
                         [(1, 0, 1.0, 1), (1, 1.0, 4, 3.5), (2, 4, 7, 0), (3, 7, 10, 2)])
        self.assertEqual(c[1]["scale"], 1.5)  # both pieces keep the clip's frame

    def test_cut_across_clips(self):
        c = timeline.cut_range(self.clips(), 3.0, 8.0, 10)
        # clip 1 stops at 3, clip 2 is gone, clip 3 starts at 3 from the point that played at 8
        self.assertEqual([(x["video_id"], x["start"], x["end"], x["in_point"]) for x in c],
                         [(1, 0, 3.0, 1), (3, 3.0, 10, 3.0)])

    def test_cut_at_a_clip_start(self):
        c = timeline.cut_range(self.clips(), 4.0, 5.0, 10)
        self.assertEqual([(x["video_id"], x["start"], x["end"], x["in_point"]) for x in c],
                         [(1, 0, 4, 1), (2, 4.0, 7, 1.0), (3, 7, 10, 2)])

    def test_tiny_range_changes_nothing(self):
        self.assertEqual(timeline.cut_range(self.clips(), 2.0, 2.05, 10), self.clips())

    def test_slowdown_follows_the_trim(self):
        # a 5 s source trimmed to start 2 s in has 3 s left for a 4 s clip: slowed to 75%
        clip = {"start": 0, "end": 4, "in_point": 2}
        self.assertEqual(timeline.playback(clip, 5), {"speed": 0.75, "loop": False})


class Saved(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init()

    def test_the_frame_is_saved_with_the_reel(self):
        pid = store.create_project("Framed", "f.mp4", 10, effects.clean_settings(None))
        clips = timeline.normalize([{"video_id": 0, "start": 0, "end": 10, "in_point": 0.5, "scale": 1.8,
                                     "pos_x": 0.1, "pos_y": -0.2, "crop_x": 0.1, "crop_y": 0.05, "crop_w": 0.6,
                                     "crop_h": 0.7}], 10)
        store.update_project(pid, {"timeline": clips})
        got = store.get_project(pid)["timeline"][0]
        for k, v in framing.DEFAULT.items():
            self.assertAlmostEqual(got[k], clips[0][k], msg=k)
            self.assertIn(k, got, v)

    def test_upgrade_adds_the_columns_to_an_older_database(self):
        path = Path(tempfile.mkdtemp(prefix="reels-v8-")) / "reels.db"
        conn = sqlite3.connect(path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            for number, step in schema.MIGRATIONS:
                if number <= 8:
                    conn.execute("BEGIN")
                    step(conn)
                    conn.execute(f"PRAGMA user_version = {number}")
                    conn.execute("COMMIT")
            conn.execute("INSERT INTO projects(name, source_name, audio_path, duration, created_at, updated_at) "
                         "VALUES('old', 'a.mp4', '/x', 5, 0, 0)")
            conn.execute("INSERT INTO clips(project_id, position, start_sec, end_sec, video_id) VALUES(1, 0, 0, 5, 3)")
        finally:
            conn.close()
        self.assertEqual(schema.migrate(path), schema.MIGRATIONS[-1][0])
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute("SELECT * FROM clips").fetchone()
            self.assertEqual({k: row[k] for k in framing.KEYS}, framing.DEFAULT)  # old clips: as they were
            self.assertIn("crop_w", [r[1] for r in conn.execute("PRAGMA table_info(export_clips)")])
        finally:
            conn.close()
        self.assertTrue((path.parent / "reels.db.bak-v8").exists())


if __name__ == "__main__":
    unittest.main()
