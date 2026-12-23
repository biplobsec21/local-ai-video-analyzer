"""Scholars on the Reel Generator's list: which talks can become a reel, the reel each makes, and the draft that is cut later.

    uv run python -m unittest discover -s tests -v
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="scholar-reel-tests-"))  # never the real library

from fastapi.testclient import TestClient

from app import config, main, media, transcribe
from app.reelgen import routes as reel_routes
from app.reelgen import store as reels
from app.reelgen.worker import ReelWorker
from app.scholars import reel, store


def hook(start, end, part=(None, None), text="how you behave"):
    return {"start": start, "end": end, "text": text, "kind": "surprise", "part_start": part[0], "part_end": part[1]}


def talk(duration, *found, segments=()):
    return {"duration_sec": duration, "segments_json": json.dumps(list(segments)), "hooks": [
        {"start_sec": h["start"], "end_sec": h["end"], "text": h["text"], "hook": h["kind"], "part_start": h["part_start"], "part_end": h["part_end"]}
        for h in found]}


class Best(unittest.TestCase):
    def test_a_short_talk_follows_its_hook_whole(self):
        got = reel.best(talk(60, hook(20, 25)))
        self.assertEqual((got["parts"], got["seconds"], got["text"]), ([(20, 25), (0, 60)], 65, "how you behave"))

    def test_a_long_talk_gives_the_part_around_the_hook(self):
        self.assertEqual(reel.best(talk(1500, hook(700, 706, (690, 750))))["parts"], [(700, 706), (690, 750)])

    def test_a_talk_just_too_long_with_its_hook_is_cut_at_sentences(self):
        said = [{"start": n * 5.0, "end": n * 5.0 + 5, "text": f"Sentence {n}."} for n in range(36)]
        got = reel.best(talk(178, hook(100, 105), segments=said))
        self.assertEqual(got["parts"][0], (100, 105))
        self.assertLess(got["seconds"], reel.SHORT)
        self.assertEqual([x % 5 for x in got["parts"][1]], [0, 0])

    def test_the_opening_of_the_talk_is_not_used_when_there_is_another_hook(self):
        self.assertEqual(reel.best(talk(60, hook(0, 4), hook(30, 34)))["parts"][0], (30, 34))

    def test_nothing_to_cut_plays_the_talk_as_it_is(self):
        self.assertIsNone(reel.best(talk(60)))
        self.assertIsNone(reel.best(talk(60, hook(0, 4))))
        self.assertIsNone(reel.best(talk(None, hook(10, 14))))


class OnTheList(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        (self.dir / "reels").mkdir()
        for target, name, value in ((config, "DATA_DIR", self.dir), (config, "REELS_DIR", self.dir / "reels"), (reels, "DB_PATH", self.dir / "reels.db"),
                                    (reel_routes, "_audio_info", lambda p: (True, 60.0)), (reel_routes, "_picture", lambda p: (720, 1280)),
                                    (reel_routes.worker, "wake", lambda: None)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        store.init()
        reels.init()
        self.talks = []
        for who, topic, found in (("Abu Bakr Zoud", "prayer", [hook(20, 25)]), ("Abu Bakr Zoud", "character", []), ("Mufti Menk", "prayer", [hook(30, 33)])):
            f = self.dir / f"{len(self.talks)}.mp4"
            f.write_bytes(b"video" + bytes([len(self.talks)]) * 100)
            sid = store.scholar_id(who)
            store.add_talks([{"path": str(f), "size_bytes": 105, "duration_sec": 60, "fingerprint": media.fingerprint(f)}], sid, False)
            tid = len(self.talks) + 1
            store.save_insight(tid, {"title": f"Talk {tid}", "topic": topic, "hooks": found}, "m", 1)
            self.talks.append(str(f))
        self.api = TestClient(main.app)  # not entered: the background workers don't start

    def listed(self, **p):
        r = self.api.get("/api/scholars/for-reels", params=p)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def generate(self, *items, **body):
        r = self.api.post("/api/reel-generator/bulk", json={"source_kind": "scholars", "original": True, "items": list(items), **body})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_talks_by_scholar_and_topic(self):
        who = {s["name"]: s for s in self.api.get("/api/scholars/speakers").json()["scholars"]}
        self.assertEqual([(s["name"], s["talks"]) for s in who.values()], [("Abu Bakr Zoud", 2), ("Mufti Menk", 1)])
        zoud, menk = who["Abu Bakr Zoud"]["id"], who["Mufti Menk"]["id"]
        self.assertEqual([t["title"] for t in self.listed(scholar=[zoud])["talks"]], ["Talk 2", "Talk 1"])
        self.assertEqual(self.listed(scholar=[zoud, menk])["total"], 3)
        got = self.listed(scholar=[zoud, menk], topic="prayer")
        self.assertEqual((got["total"], got["topics"]), (2, [{"id": "prayer", "count": 2}, {"id": "character", "count": 1}]))
        self.assertEqual([t["title"] for t in self.listed(offset=1, size=1)["talks"]], ["Talk 2"])
        self.assertEqual(self.listed(scholar=[zoud])["talks"][1]["best"]["parts"], [[20, 25], [0, 60]])

    def test_a_talk_that_is_not_read_yet_or_says_nothing_is_left_out(self):
        store.set_fields(1, status="queued")
        store.set_fields(2, title=None)
        self.assertEqual([t["title"] for t in self.listed()["talks"]], ["Talk 3"])

    def test_a_talk_that_is_a_reel_leaves_the_list(self):
        made = self.generate({"path": self.talks[0], "title": "Talk 1", "parts": [[20, 25], [0, 60]]}, batch=False)
        self.assertIsNone(made["batch_id"])
        self.assertEqual(reels.list_batches(), [])
        self.assertEqual([t["title"] for t in self.listed()["talks"]], ["Talk 3", "Talk 2"])
        self.assertEqual(self.api.get("/api/scholars/speakers").json()["reels"], {str(made["created"][0]): 1})

    def test_a_reel_cut_elsewhere_is_known_by_its_file_name(self):
        pid = reels.create_project("Dua", "Abu Bakr Zoud - dua.mp4", 0, {})
        reels.create_project("Rain", "rain.mp4", 0, {})
        self.assertEqual(reel.speakers(), {pid: 1})

    def run_job(self, cut):
        worker = ReelWorker()
        heard = {"status": "speech", "language": "en", "language_name": "English", "segments": [{"start": 0, "end": 3, "text": "Behave.", "words": []}]}
        with mock.patch.object(transcribe, "available", return_value=(True, "")), mock.patch("app.reelgen.worker.tx.run", return_value=heard) as run, \
                mock.patch.object(reel, "cut", side_effect=cut), mock.patch.object(media, "probe", return_value={"width": 720, "height": 1280, "duration_sec": 65.0}):
            worker._transcribe(reels.claim_next_job())
        return run

    def test_the_queue_cuts_the_video_before_it_listens(self):
        pid = self.generate({"path": self.talks[0], "title": "Talk 1", "language": "en", "parts": [[20, 25], [0, 99]]})["created"][0]
        self.assertEqual((reels.get_project(pid)["duration"], reels.get_project(pid)["audio_path"]), (65, ""))
        cuts = []
        run = self.run_job(lambda source, parts, out: (cuts.append((source, parts)), out.write_bytes(b"cut")))
        self.assertEqual(cuts, [(Path(self.talks[0]), [(20, 25), (0, 60)])])  # 99 is past the end of the file
        p = reels.get_project(pid)
        self.assertEqual((p["stage"], p["duration"], Path(p["audio_path"]).read_bytes()), ("ready", 65.0, b"cut"))
        self.assertEqual(run.call_args.args, (Path(p["audio_path"]), "en"))
        self.assertEqual(Path(self.talks[0]).read_bytes()[:5], b"video")  # the talk's own file is untouched

    def test_a_cut_that_failed_can_be_tried_again(self):
        pid = self.generate({"path": self.talks[0], "parts": [[20, 25], [0, 60]]})["created"][0]
        self.run_job(media.MediaError("the drive is gone"))
        self.assertEqual(reels.get_project(pid)["stage"], "failed")
        self.api.post(f"/api/reel-generator/projects/{pid}/transcribe", json={"replace": True})
        self.run_job(lambda source, parts, out: out.write_bytes(b"cut"))
        self.assertEqual(reels.get_project(pid)["stage"], "ready")
        self.api.post(f"/api/reel-generator/projects/{pid}/transcribe", json={"replace": True})
        self.run_job(AssertionError("cut twice"))  # it has its video now
        self.assertEqual(reels.get_project(pid)["stage"], "ready")

    def test_a_reel_deleted_while_it_is_cut_leaves_nothing(self):
        pid = self.generate({"path": self.talks[0], "parts": [[20, 25], [0, 60]]})["created"][0]
        self.run_job(lambda source, parts, out: (out.write_bytes(b"cut"), reels.delete_project(pid)))
        self.assertEqual(list((self.dir / "reels").iterdir()), [])

    def test_parts_that_make_no_reel_are_left_out(self):
        for parts in ([[70, 80]], [[5, 5.1]], [[-1, 5]], [[0, 0.5]]):
            got = self.generate({"path": self.talks[0], "parts": parts})
            self.assertEqual((got["created"], got["batch_id"], len(got["skipped"])), ([], None, 1), parts)
        self.assertEqual(reels.list_projects(), [])


if __name__ == "__main__":
    unittest.main()
