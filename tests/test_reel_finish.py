"""The vintage finish (finish.py): on for new reels and off for reels made before it, the timeline border, where the
subscribe button goes, the ffmpeg steps, and an export with all of it. A temporary data folder, never the real one.

    uv run python -m unittest tests.test_reel_finish -v
"""

import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

os.environ["ANALYZER_DATA_DIR"] = tempfile.mkdtemp(prefix="reels-tests-")  # never the real library

from app import config
from app.reelgen import effects, finish, render, store, timeline

ON = effects.DEFAULT_SETTINGS["finish"]


class Settings(unittest.TestCase):
    def test_a_reel_saved_before_the_finish_keeps_its_look(self):
        self.assertEqual(effects.clean_settings(None)["finish"], effects.FINISH_OFF)
        self.assertEqual(effects.clean_settings({"look": "warm"})["finish"], effects.FINISH_OFF)

    def test_new_reels_get_it_from_the_defaults(self):
        self.assertEqual(effects.clean_settings({}, base=effects.DEFAULT_SETTINGS)["finish"], ON)
        mine = {**effects.DEFAULT_SETTINGS, "finish": {**ON, "grain": 10}}
        self.assertEqual(effects.clean_settings({"look": "cool"}, base=mine)["finish"]["grain"], 10)

    def test_values_are_kept_in_range(self):
        f = effects.clean_finish({"vintage": 300, "grain": -4, "flicker": "x", "flare": 12.4, "border": 0,
                                  "border_color": "red", "subscribe": "dance"}, ON)
        self.assertEqual((f["vintage"], f["grain"], f["flicker"], f["flare"]), (100, 0, ON["flicker"], 12))
        self.assertFalse(f["border"])
        self.assertEqual((f["border_color"], f["subscribe"]), ("auto", "auto"))
        self.assertEqual(effects.clean_finish({"border_color": "#3dd6c6", "subscribe": "row"}, ON)["border_color"], "#3DD6C6")

    def test_auto_picks_differ_between_reels_and_stay_put(self):
        colours = {finish.border_color(ON, pid) for pid in range(10)}
        styles = {finish.subscribe_style(ON, pid) for pid in range(3)}
        self.assertEqual(len(colours), len(effects.BORDER_COLORS))
        self.assertEqual(styles, set(effects.SUBSCRIBE_STYLES))
        self.assertEqual(finish.subscribe_style(ON, 7), finish.subscribe_style(ON, 7))
        self.assertIsNone(finish.subscribe_style({**ON, "subscribe": "off"}, 7))

    def test_every_style_has_its_animation(self):
        for style in effects.SUBSCRIBE_STYLES:
            self.assertTrue((finish.ASSETS / f"subscribe-{style}.mov").is_file(), style)
        self.assertTrue(finish.FLARE.is_file())


class Border(unittest.TestCase):
    def test_off_or_too_short_draws_nothing(self):
        self.assertEqual(finish.border_events({**ON, "border": False}, 1080, 1920, 30, 1), [])
        self.assertEqual(finish.border_events(ON, 1080, 1920, 0.3, 1), [])

    def test_the_pieces_follow_on_and_close_at_the_end(self):
        ev = finish.border_events(ON, 1080, 1920, 40, 3)
        pieces = [e for e in ev if "\\clip(" in e]
        self.assertEqual(len(pieces), 5)
        starts = [e.split(",")[1] for e in pieces]
        self.assertEqual(starts[0], "0:00:00.00")
        self.assertEqual(starts, sorted(starts))
        spans = [int(re.search(r"\\t\(0,(\d+),", e).group(1)) for e in pieces]
        self.assertAlmostEqual(sum(spans) / 1000, 40, delta=0.05)  # the line is whole as the reel ends
        self.assertIn(finish.border_color(ON, 3)[5:7], pieces[0])  # the reel's colour (as &HBBGGRR&)

    def test_the_head_runs_round_the_frame(self):
        heads = [e for e in finish.border_events(ON, 1080, 1920, 40, 3) if "\\move(" in e]
        first = re.search(r"\\move\(([\d.]+),([\d.]+),", heads[0]).groups()
        last = re.search(r"\\move\([\d.]+,[\d.]+,([\d.]+),([\d.]+)\)", heads[-1]).groups()
        self.assertEqual(first, ("540", "26"))   # from the top centre
        self.assertEqual(last, ("540", "26"))    # and back
        self.assertEqual(heads[-1].split(",")[2], "0:00:40.00")


class Subscribe(unittest.TestCase):
    STYLE = {"show": True, "position": "bottom", "margin": 595, "size": 113}  # 31%, 10.5% of 1920 / 1080

    def test_twice_in_a_long_reel_once_in_a_short_one(self):
        long_ = finish.subscribe_plan({**ON, "subscribe": "classic"}, 1, 50, 1080, 1920, self.STYLE)
        self.assertEqual([p["start"] for p in long_], [15.0, 45.0])
        short = finish.subscribe_plan({**ON, "subscribe": "classic"}, 1, 20, 1080, 1920, self.STYLE)
        self.assertEqual([p["start"] for p in short], [15.0])
        self.assertEqual(finish.subscribe_plan({**ON, "subscribe": "classic"}, 1, 5, 1080, 1920, self.STYLE), [])

    def test_below_the_subtitles_when_there_is_room_else_above(self):
        below = finish.subscribe_plan(ON, 1, 50, 1080, 1920, self.STYLE)[0]
        self.assertEqual(below["y"], 1920 - 595 + 20)
        low_subs = {**self.STYLE, "margin": 422}  # 22%: no room under them
        above = finish.subscribe_plan(ON, 1, 50, 1080, 1920, low_subs)[0]
        self.assertLess(above["y"] + above["h"], 1920 - 422 - 113)
        none = finish.subscribe_plan(ON, 1, 50, 1080, 1920, {"show": False})[0]
        self.assertEqual(none["y"], round(1920 * 0.72))

    def test_a_wide_reel_gets_a_button_sized_to_its_height(self):
        p = finish.subscribe_plan(ON, 1, 50, 1920, 1080, {"show": False})[0]
        self.assertEqual((p["w"], p["h"]), (820, 210))
        self.assertEqual(p["x"], (1920 - 820) // 2)


class Steps(unittest.TestCase):
    def test_nothing_when_all_is_off(self):
        self.assertEqual(finish.picture_steps("[0:v]", effects.FINISH_OFF, 1080, 1920, 1), ("", "[0:v]"))
        self.assertEqual(finish.flare_input_args(effects.FINISH_OFF, 1), [])

    def test_every_effect_is_in_the_steps(self):
        steps, out = finish.picture_steps("[0:v]", ON, 1080, 1920, 4)
        self.assertEqual(out, "[fnp]")
        for part in ("curves=", "blend=all_mode=screen", finish.FLARE_IN, "vignette=", "noise=c0s=14", "eq=eval=frame"):
            self.assertIn(part, steps)
        self.assertIn("transpose=2", finish.picture_steps("[0:v]", ON, 1920, 1080, 4)[0])
        self.assertEqual(finish.flare_input_args(ON, 4)[-1], str(finish.FLARE))

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_vintage_warms_a_grey_picture_without_turning_it_pink(self):
        # eq hands the picture back as YUV; the glow's screen blend on YUV lifted both colour planes (pink).
        fin = {**effects.FINISH_OFF, "vintage": 60}
        steps, out = finish.picture_steps("[0:v]", fin, 64, 64, 1)
        raw = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=0x606060:s=64x64:d=0.1",
                              "-filter_complex", f"{steps}{out}format=rgb24,crop=8:8:28:28,scale=1:1[o]",
                              "-map", "[o]", "-frames:v", "1", "-f", "rawvideo", "-"],
                             capture_output=True, check=True).stdout
        r, g, b = raw[:3]
        self.assertGreaterEqual(r, g)
        self.assertGreaterEqual(g + 2, b)  # warm: red over green over blue, never green sunk below both


@unittest.skipUnless(config.ffmpeg_libass(), "needs the ffmpeg with subtitles (libass)")
class Export(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init()

    def test_an_export_with_the_finish(self):
        work = Path(tempfile.mkdtemp(prefix="finish-"))
        self.addCleanup(shutil.rmtree, work, True)
        ffmpeg = config.ffmpeg_libass()
        own = work / "own.mp4"
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x406080:s=180x320:d=8",
                        "-f", "lavfi", "-i", "sine=frequency=400:duration=8", "-shortest", "-c:v", "libx264", "-pix_fmt",
                        "yuv420p", "-c:a", "aac", str(own)], check=True, capture_output=True)
        pid = store.create_project("finish", "own.mp4", 8, effects.clean_settings(None))
        store.project_dir(pid).mkdir(parents=True, exist_ok=True)
        settings = {"footage": {"original": True}, "finish": {**ON, "border_color": "#FF0000", "subscribe": "classic"}}
        project = {"id": pid, "name": "finish", "audio_path": str(own), "duration": 8.0, "transcript": None,
                   "timeline": timeline.original(8.0), "settings": settings}
        out = render.export(project, work / "out.mp4", lambda f, s: None, threading.Event())
        length = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                       str(out)], capture_output=True, text=True).stdout)
        self.assertAlmostEqual(length, 8, delta=0.1)

        def pixel(t, x, y):
            raw = subprocess.run([ffmpeg, "-v", "error", "-ss", str(t), "-i", str(out), "-frames:v", "1", "-vf",
                                  f"crop=2:2:{x - x % 2}:{y - y % 2}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                 capture_output=True, check=True).stdout
            return tuple(raw[:3])

        r, g, b = pixel(7.9, 26, 960)       # the left side of the border, drawn by the end
        self.assertGreater(r, 150)
        self.assertLess(max(g, b), 120)
        r0, _, _ = pixel(0.5, 26, 960)      # not yet at the start
        self.assertLess(r0, 150)
        button = pixel(4.0, 540, 1438)      # the red button (still red a second in), in the lower part
        self.assertGreater(button[0], 150)
        self.assertLess(button[1], 90)


if __name__ == "__main__":
    unittest.main()
