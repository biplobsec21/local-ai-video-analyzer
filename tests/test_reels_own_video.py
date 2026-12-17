"""Reels that keep their own video, and groups of reels (app/reelgen). A temporary data folder, never the real one;
no model: the transcription is canned.

    uv run python -m unittest discover -s tests -v
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["ANALYZER_DATA_DIR"] = tempfile.mkdtemp(prefix="reels-tests-")  # never the real library

import sys

from app import config, db
from app.reelgen import effects, framing, render, routes, store, timeline

worker = sys.modules["app.reelgen.worker"]  # the module (the package's `worker` is the running queue)

FFMPEG = shutil.which("ffmpeg")
FFMPEG_ASS = config.ffmpeg_libass()  # the export's ffmpeg, with the subtitle filter


def make(path: Path, video: bool, seconds: float = 3.0) -> Path:
    """A tiny test file: a coloured picture with a tone, or only the tone."""
    args = [FFMPEG, "-nostdin", "-v", "error", "-y"]
    if video:
        args += ["-f", "lavfi", "-i", f"color=c=green:s=180x320:d={seconds}"]
    args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    args += (["-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p"] if video else []) + ["-c:a", "aac", str(path)]
    subprocess.run(args, check=True, capture_output=True)
    return path


class Groups(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init()

    def reel(self, name="Reel") -> int:
        return store.create_project(name, f"{name}.mp4", 10, effects.clean_settings(None))

    def test_a_reel_in_groups_and_out_again(self):
        a, b = self.reel("a"), self.reel("b")
        self.assertEqual(store.set_tags(a, ["Night duas", " morning  reminders ", "night DUAS", "#dawn,"]),
                         ["dawn", "morning reminders", "Night duas"])
        store.set_tags(b, ["NIGHT DUAS"])  # the same group, whatever the case
        counts = {t["name"]: t["count"] for t in store.list_tags()}
        self.assertEqual(counts["Night duas"], 2)
        self.assertEqual(store.set_tags(b, ["Dawn"], add=True), ["dawn", "Night duas"])
        listed = {p["id"]: p["tags"] for p in store.list_projects()}
        self.assertEqual(listed[a], ["dawn", "morning reminders", "Night duas"])
        store.set_tags(a, [])
        store.delete_project(b)
        self.assertNotIn("morning reminders", {t["name"] for t in store.list_tags()})  # no reel in it: gone
        self.assertNotIn("Night duas", {t["name"] for t in store.list_tags()})

    def test_names_are_tidied_and_limited(self):
        self.assertEqual(store.clean_tags(["x" * 60]), ["x" * store.TAG_MAX])
        self.assertEqual(len(store.clean_tags([f"g{i}" for i in range(30)])), store.TAGS_MAX)
        self.assertEqual(store.clean_tags(["", "  ", "#", ","]), [])

    def test_the_list_says_which_reels_keep_their_own_video(self):
        own = store.create_project("own", "own.mp4", 10, effects.clean_settings({"footage": {"original": True}}))
        matched = self.reel()
        listed = {p["id"]: p["original"] for p in store.list_projects()}
        self.assertTrue(listed[own])
        self.assertFalse(listed[matched])


class OwnVideo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init()

    def test_the_timeline_is_the_video_itself(self):
        clips = timeline.original(12.5)
        self.assertEqual(clips, [{"video_id": timeline.ORIGINAL, "start": 0.0, "end": 12.5, "in_point": 0.0,
                                  "segment": None, "manual": True, **framing.DEFAULT}])  # as it is, not cropped
        self.assertEqual(effects.clean_settings({"footage": {"original": 1}})["footage"]["original"], True)
        self.assertEqual(effects.clean_settings(None)["footage"]["original"], False)

    def test_the_export_reads_the_reels_own_file(self):
        project = {"audio_path": "/tmp/narration.mp4", "duration": 9.0}
        rows = render.sources([{"video_id": 0}], project)
        self.assertEqual(rows[0]["file_path"], "/tmp/narration.mp4")
        self.assertEqual(rows[0]["duration_sec"], 9.0)
        self.assertEqual(render.sources([{"video_id": 0}]), {})

    def transcribe(self, pid: int, speech: bool = True) -> list[dict]:
        segs = [{"start": 0.0, "end": 2.0, "text": "Say this dua after Fajr."}] if speech else []
        result = {"status": "speech" if speech else "no_speech", "language": "en", "language_name": "English",
                  "segments": segs, "model": "test"}
        w = worker.ReelWorker()
        job = {"id": store.add_job(pid, "transcribe"), "project_id": pid, "params": {}}
        with mock.patch.object(worker.transcribe, "available", return_value=(True, "")), \
                mock.patch.object(worker.tx, "run", return_value=result), \
                mock.patch.object(worker.tx, "normalize", side_effect=lambda r, d: r):
            w._transcribe(job)
        with store.connect() as c:
            return [dict(r) for r in c.execute("SELECT kind, status FROM jobs WHERE project_id=?", (pid,))]

    def test_a_reel_that_keeps_its_video_is_ready_after_transcribing_with_no_matching(self):
        pid = store.create_project("own", "own.mp4", 0, effects.clean_settings({"footage": {"original": True}}))
        store.set_audio(pid, Path("/tmp/none.mp4"), 6.0)
        jobs = self.transcribe(pid)
        p = store.get_project(pid)
        self.assertEqual(p["stage"], "ready")
        self.assertEqual([c["video_id"] for c in p["timeline"]], [timeline.ORIGINAL])
        self.assertNotIn("suggest", [j["kind"] for j in jobs])  # no footage matching
        self.assertEqual(len(p["transcript"]["segments"]), 1)   # but transcribed, for its subtitles

    def test_a_matched_reel_still_asks_for_footage(self):
        pid = store.create_project("matched", "m.mp4", 0, effects.clean_settings(None))
        store.set_audio(pid, Path("/tmp/none.mp4"), 6.0)
        self.assertIn("suggest", [j["kind"] for j in self.transcribe(pid)])

    def test_no_speech_still_keeps_the_video(self):
        pid = store.create_project("quiet", "q.mp4", 0, effects.clean_settings({"footage": {"original": True}}))
        store.set_audio(pid, Path("/tmp/none.mp4"), 4.0)
        self.transcribe(pid, speech=False)
        p = store.get_project(pid)
        self.assertEqual((p["stage"], [c["video_id"] for c in p["timeline"]]), ("ready", [timeline.ORIGINAL]))

    def test_suggestions_never_rebuild_a_reel_that_keeps_its_video(self):
        pid = store.create_project("own", "own.mp4", 0, effects.clean_settings({"footage": {"original": True}}))
        store.set_audio(pid, Path("/tmp/none.mp4"), 6.0)
        self.transcribe(pid)
        w = worker.ReelWorker()
        job = {"id": store.add_job(pid, "suggest", {"rebuild": True}), "project_id": pid,
               "params": {"rebuild": True, "replace_manual": True}}
        found = {0: {"keywords": ["mosque"], "category": "religion", "mood": "devotional", "tone": "devotional"}}
        with mock.patch.object(worker.matcher, "keywords", return_value=found), \
                mock.patch.object(worker.matcher, "rank", return_value=[{"video_id": 77, "score": 9, "matched": ["mosque"]}]):
            w._suggest(job)
        self.assertEqual([c["video_id"] for c in store.get_project(pid)["timeline"]], [timeline.ORIGINAL])
        self.assertEqual(store.suggestions(pid)[0][0]["video_id"], 77)  # offered in the footage panel all the same


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class Bulk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()  # the (empty) library the editor's cards are read from
        store.init()
        cls.folder = Path(tempfile.mkdtemp(prefix="reels-bulk-"))
        cls.video = make(cls.folder / "with picture.mp4", video=True)
        cls.sound = make(cls.folder / "only sound.m4a", video=False)

    def test_kept_videos_and_groups_from_the_bulk_panel(self):
        body = routes.BulkBody(name="t", items=[routes.BulkItem(path=str(self.video)), routes.BulkItem(path=str(self.sound))],
                               skip_made=False, original=True, tags=["Duas", "Morning"])
        with mock.patch.object(routes.worker, "wake"):
            r = routes.bulk(body)
        self.assertEqual(len(r["created"]), 2)
        self.assertEqual(r["matched"], ["only sound.m4a"])  # nothing to keep: footage is matched for it
        by_name = {p["source_name"]: p for p in store.list_projects() if p["id"] in r["created"]}
        self.assertTrue(by_name["with picture.mp4"]["original"])
        self.assertFalse(by_name["only sound.m4a"]["original"])
        self.assertEqual(by_name["with picture.mp4"]["tags"], ["Duas", "Morning"])
        p = store.get_project(by_name["with picture.mp4"]["id"])
        self.assertEqual((p["source_width"], p["source_height"]), (180, 320))

    def test_the_editor_gets_a_card_for_the_reels_own_video(self):
        body = routes.BulkBody(name="t", items=[routes.BulkItem(path=str(self.video))], skip_made=False, original=True)
        with mock.patch.object(routes.worker, "wake"):
            pid = routes.bulk(body)["created"][0]
        store.update_project(pid, {"timeline": timeline.original(3.0)})
        p = routes.get_project(pid)
        self.assertTrue(p["has_picture"])
        self.assertEqual(p["videos"]["0"]["file_name"], "Original video")
        self.assertEqual(p["timeline"][0]["video_id"], 0)
        still = routes.original_still(pid)
        self.assertTrue(Path(still.path).is_file())


if __name__ == "__main__":
    unittest.main()


class Blur(unittest.TestCase):
    """A blur area of the footage (Text & shapes → Add blur)."""

    def test_a_blur_layer_is_kept_with_its_box_and_strength(self):
        o = effects.clean_overlays([{"id": "b1", "kind": "blur", "x": 0.7, "y": 0.02, "w": 0.28, "h": 0.06,
                                     "strength": 250, "opacity": 30, "fade": True, "start": 0, "end": 30}])[0]
        self.assertEqual((o["kind"], o["w"], o["h"], o["strength"], o["opacity"], o["fade"]), ("blur", 0.28, 0.06, 100, 100, False))

    def test_the_subtitle_file_leaves_blurs_out(self):
        from app.reelgen import overlays
        ovs = effects.clean_overlays([{"kind": "blur", "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.1},
                                      {"kind": "text", "text": "Hello", "x": 0.5, "y": 0.5}])
        events = overlays.events(ovs, 1080, 1920)
        self.assertEqual(len(events), 1)
        self.assertIn("Hello", events[0])

    def test_the_export_blurs_the_box_only_while_it_shows(self):
        ovs = effects.clean_overlays([{"kind": "blur", "x": 0.7, "y": 0.0, "w": 0.4, "h": 0.05, "strength": 50, "start": 2, "end": 9}])
        steps, out = render.blur_graph("[0:v]", ovs, 1080, 1920)
        self.assertEqual(out, "[bl0]")
        self.assertIn("crop=324:96:756:0", steps)  # off the right edge: cut to the frame, even numbers
        self.assertIn("gblur=sigma=15.00", steps)
        self.assertIn("enable='between(t,2.000,9.000)'", steps)
        self.assertEqual(render.blur_graph("[0:v]", [], 1080, 1920), ("", "[0:v]"))
        off = effects.clean_overlays([{"kind": "blur", "x": 1.5, "y": 0.5, "w": 0.2, "h": 0.1}])
        self.assertEqual(render.blur_graph("[0:v]", off, 1080, 1920), ("", "[0:v]"))  # nothing of it on the frame

    @unittest.skipUnless(FFMPEG, "needs ffmpeg")
    def test_ffmpeg_runs_the_blur_and_the_area_really_blurs(self):
        folder = Path(tempfile.mkdtemp(prefix="blur-test-"))
        src = folder / "src.mp4"
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=360x640:d=1",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)], check=True, capture_output=True)
        ovs = effects.clean_overlays([{"kind": "blur", "x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5, "strength": 100, "start": 0, "end": 1}])
        steps, out = render.blur_graph("[0:v]", ovs, 360, 640)

        def frame(graph: str | None) -> bytes:
            args = [FFMPEG, "-nostdin", "-v", "error", "-i", str(src)]
            args += (["-filter_complex", graph + out.join(["", "null[v]"]), "-map", "[v]"] if graph else [])
            return subprocess.run(args + ["-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                                  check=True, capture_output=True).stdout

        plain, blurred = frame(None), frame(steps)

        def sharp(img: bytes, x0: int, x1: int, y0: int, y1: int) -> int:  # sharp jumps between neighbours
            return sum(abs(img[y * 360 + x] - img[y * 360 + x + 1]) > 12 for y in range(y0, y1, 2) for x in range(x0, x1 - 1))

        self.assertGreater(sharp(plain, 10, 170, 10, 310), 50)
        self.assertLess(sharp(blurred, 10, 170, 10, 310), sharp(plain, 10, 170, 10, 310) / 4)  # inside: no sharp edges
        self.assertEqual(sharp(blurred, 190, 350, 330, 630), sharp(plain, 190, 350, 330, 630))  # outside: untouched


class ImageLayers(unittest.TestCase):
    """Image layers (Text & shapes → Add image), and layers stacking in the order of the list."""

    @classmethod
    def setUpClass(cls):
        store.init()

    def test_an_image_layer_needs_its_picture(self):
        ok = effects.clean_overlays([{"kind": "image", "src": "0123abcd4567.png", "x": 0.1, "y": 0.1, "w": 0.3, "h": 0.2,
                                      "ar": 1.5, "name": "logo"}])
        self.assertEqual((ok[0]["src"], ok[0]["ar"], ok[0]["name"]), ("0123abcd4567.png", 1.5, "logo"))
        for bad in ("../etc/passwd", "x.png", "0123abcd4567.gif", None):
            self.assertEqual(effects.clean_overlays([{"kind": "image", "src": bad}]), [])

    def test_layers_stack_in_the_order_of_the_list(self):
        ovs = [{"kind": "rect", "id": "a"}, {"kind": "text", "id": "b"}, {"kind": "blur", "id": "c"},
               {"kind": "image", "id": "d"}, {"kind": "text", "id": "e"}]
        passes = render.layer_passes(ovs)
        self.assertEqual([(k, [o["id"] for o in run]) for k, run in passes], [("text", ["a", "b"]), ("image", ["d"]), ("text", ["e"])])

    def test_the_picture_is_recognised_by_its_bytes(self):
        self.assertEqual(routes.image_kind(b"\x89PNG\r\n\x1a\n...."), ".png")
        self.assertEqual(routes.image_kind(b"\xff\xd8\xff\xe0...."), ".jpg")
        self.assertEqual(routes.image_kind(b"RIFF\x00\x00\x00\x00WEBPVP8 "), ".webp")
        self.assertIsNone(routes.image_kind(b"GIF89a......"))
        self.assertIsNone(routes.layer_image_path(1, "../reels.db"))

    @unittest.skipUnless(FFMPEG_ASS, "needs the ffmpeg with subtitles (libass)")
    def test_an_image_is_laid_over_a_text_box_and_under_the_next(self):
        pid = store.create_project("layers", "l.mp4", 2, effects.clean_settings(None))
        folder = store.project_dir(pid) / "overlays"
        folder.mkdir(parents=True, exist_ok=True)
        red = folder / "00112233aabbccdd.png"
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=100x100", "-frames:v", "1",
                        str(red)], check=True, capture_output=True)
        work = Path(tempfile.mkdtemp(prefix="layers-"))
        ovs = effects.clean_overlays([
            {"kind": "rect", "x": 0, "y": 0, "w": 1, "h": 0.5, "fill": "#0000FF", "opacity": 100, "start": 0, "end": 2},  # blue, bottom
            {"kind": "image", "src": red.name, "x": 0.25, "y": 0.0, "w": 0.5, "h": 0.25, "ar": 1, "start": 0, "end": 2},  # red over it
            {"kind": "rect", "x": 0.5, "y": 0, "w": 0.5, "h": 0.25, "fill": "#00FF00", "opacity": 100, "start": 0, "end": 2},  # green on top
        ])
        from app.reelgen import subtitles
        lay = {**subtitles.layout(None, effects.clean_settings(None)), "width": 200, "height": 400}
        steps, out, inputs = render.layers_graph("[0:v]", ovs, lay, 200, 400, "en", pid, work, FFMPEG_ASS, 1)
        self.assertEqual(len(inputs), 1)
        args = [FFMPEG_ASS, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=200x400:d=1"]
        args += ["-loop", "1", "-t", "1", "-i", inputs[0], "-filter_complex", steps + out + "null[v]", "-map", "[v]",
                 "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        img = subprocess.run(args, check=True, capture_output=True, cwd=work).stdout

        def at(x, y):
            i = (y * 200 + x) * 3
            return tuple(img[i:i + 3])

        def near(c, want):
            return all(abs(a - b) < 60 for a, b in zip(c, want, strict=True))

        self.assertTrue(near(at(20, 150), (0, 0, 255)), at(20, 150))   # only the blue box
        self.assertTrue(near(at(70, 50), (255, 0, 0)), at(70, 50))     # the picture over the blue box
        self.assertTrue(near(at(130, 50), (0, 255, 0)), at(130, 50))   # the green box over the picture
        self.assertTrue(near(at(100, 300), (0, 0, 0)), at(100, 300))   # nothing below
