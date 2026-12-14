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

from app import db
from app.reelgen import effects, render, routes, store, timeline

worker = sys.modules["app.reelgen.worker"]  # the module (the package's `worker` is the running queue)

FFMPEG = shutil.which("ffmpeg")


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
                                  "segment": None, "manual": True}])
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
