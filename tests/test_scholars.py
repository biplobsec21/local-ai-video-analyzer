"""Scholars: talks kept apart from the footage, read by what is said, with quotes copied from the transcript.

    uv run python -m unittest discover -s tests -v
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="scholar-tests-"))  # never the real library

from fastapi.testclient import TestClient

from app import analyzer, config, db, from_downloads, importer, main, transcribe
from app.downloader import store as downloads
from app.scholars import insight, store
from app.scholars.worker import TalkWorker, languages, listen

SEGMENTS = [
    {"start": 0.0, "end": 4.0, "text": "Peace be upon you all, brothers and sisters."},
    {"start": 4.0, "end": 8.0, "text": "Sabr is not only to wait"},
    {"start": 8.0, "end": 12.0, "text": "but how you behave while you are waiting."},
    {"start": 12.0, "end": 16.0, "text": "Whoever is grateful in hardship has already won."},
    {"start": 16.0, "end": 20.0, "text": "Now, let us move to the next question please."},
]
SPEECH = {"status": "speech", "language": "en", "language_name": "English", "text": " ".join(s["text"] for s in SEGMENTS),
          "segments": SEGMENTS}
ANSWER = {"title": "Patience", "summary": "Patience is how you behave.", "topic": "patience_and_hardship",
          "key_points": ["Behave well while waiting.", "Be grateful in hardship."],
          "quotes": [{"point": "What patience is", "first": 2, "last": 2}, {"point": "Gratitude wins", "first": 3, "last": 3}]}


def answering(answer=ANSWER):
    return mock.patch.object(insight, "_chat", return_value=(answer, {}))


class Reading(unittest.TestCase):
    def test_pieces_are_joined_into_sentences(self):
        lines = insight.sentences(SEGMENTS)
        self.assertEqual(len(lines), 4)
        self.assertEqual((lines[1]["start"], lines[1]["end"]), (4.0, 12.0))

    def test_quotes_are_the_speakers_own_words_with_their_times(self):
        with answering():
            got = insight.analyze(SEGMENTS, 20)
        self.assertEqual(len(got["quotes"]), 1)  # two passages in a row are one thought
        q = got["quotes"][0]
        self.assertEqual((q["start"], q["end"]), (4.0, 16.0))
        self.assertIn(q["text"], SPEECH["text"])

    def test_numbers_that_do_not_exist_give_no_quote(self):
        bad = {**ANSWER, "quotes": [{"point": "", "first": 40, "last": 41}, {"point": "", "first": 3, "last": 2}, {"first": "x"}]}
        with answering(bad):
            self.assertEqual(insight.analyze(SEGMENTS, 20)["quotes"], [])

    def test_a_few_words_heard_in_music_are_not_a_talk(self):
        with answering() as chat:
            self.assertIsNone(insight.analyze(SEGMENTS[:1], 20))
            self.assertIsNone(insight.analyze(SEGMENTS, 600))
        chat.assert_not_called()

    def test_a_long_talk_is_read_in_parts_that_cover_all_of_it(self):
        long = [{"start": n * 4.0, "end": n * 4.0 + 4, "text": f"Sentence number {n} says lesson {n} of day {n} about patience today."}
                for n in range(900)]
        groups = insight.parts(insight.sentences(long))
        self.assertGreater(len(groups), 1)
        self.assertEqual(sum(len(g) for g in groups), 900)
        self.assertLess(max(sum(insight.tokens(s["text"]) for s in g) for g in groups), insight.PART_TOKENS * 1.1)
        with answering():
            got = insight.analyze(long, 3600)
        self.assertEqual(len(got["parts"]), len(groups))
        self.assertGreater(got["quotes"][-1]["start"], groups[-1][0]["start"] - 1)


class Language(unittest.TestCase):
    def order(self, heard, usual=None, sample=("", 0.0, 0)):
        with mock.patch.object(transcribe, "languages_heard", return_value=heard), \
                mock.patch.object(transcribe, "sample", return_value=sample):
            return languages(Path("x"), 60, usual)

    def test_accented_english_is_english_whatever_it_sounded_like(self):
        good = ("If we obey Allah He will put barakah in our community and our businesses", 0.85, 90)
        self.assertEqual(self.order({"ur": 0.97}, sample=good), ["en", "ur"])

    def test_other_languages_are_not_forced_into_english(self):
        self.assertEqual(self.order({"ur": 0.96}, sample=("He has no idea.", 0.5, 89)), ["ur"])  # unsure words
        self.assertEqual(self.order({"ur": 0.98}, sample=("God bless you.", 0.95, 4)), ["ur"])  # hardly any
        self.assertEqual(self.order({"ar": 0.98}, sample=("قل كفى بالله بينكم شهيدا", 0.91, 51)), ["ar"])

    def test_the_usual_language_decides_only_when_it_is_not_clear(self):
        self.assertEqual(self.order({"ur": 0.6}, usual="bn"), ["bn", "ur"])
        self.assertEqual(self.order({"ar": 0.98}, usual="bn"), ["ar"])
        self.assertEqual(self.order({}), [None])

    def test_a_transcript_that_repeats_itself_is_tried_in_the_next_language(self):
        lost = {"status": "speech", "language": "ur", "segments": [{"start": 0, "end": 30, "text": "one two " * 40}]}
        with mock.patch.object(transcribe, "languages_heard", return_value={"ur": 0.5, "hi": 0.2}), \
                mock.patch.object(transcribe, "sample", return_value=("", 0.0, 0)), \
                mock.patch.object(transcribe, "transcribe", side_effect=[lost, SPEECH]) as heard:
            self.assertIs(listen(Path("x"), 30, None), SPEECH)
        self.assertEqual([c.kwargs["language"] for c in heard.call_args_list], ["ur", "hi"])
        self.assertIsNone(insight.analyze(lost["segments"], 30))


class Library(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        for target, name, value in ((config, "DATA_DIR", self.dir), (config, "DB_PATH", self.dir / "library.db")):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        db.init_db()
        downloads.init()
        store.init()
        self.videos = self.dir / "videos"
        self.videos.mkdir()
        self.files = []
        for n in range(3):
            f = self.videos / f"{n}.mp4"
            f.write_bytes(b"video" + bytes([n]) * 100)
            self.files.append(str(f))
        self.api = TestClient(main.app)  # not entered: the background workers don't start
        self.worker = TalkWorker()

    def add(self, **body):
        r = self.api.post("/api/scholars/add", json={"folder": str(self.videos), "scholar": "Abu Bakr Zoud", **body})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def run_one(self, speech=SPEECH, answer=ANSWER):
        with answering(answer), mock.patch.object(transcribe, "transcribe", return_value=speech) as heard, \
                mock.patch.object(transcribe, "languages_heard", return_value={"en": 0.9}), \
                mock.patch.object(transcribe, "available", return_value=(True, "")), \
                mock.patch("app.media.probe", return_value={"duration_sec": 20.0}):
            job = store.claim_next()
            self.worker._process(job)
        return store.talk(job["id"]), heard

    def test_talks_never_enter_the_footage_library(self):
        self.assertEqual(self.add()["added"], 3)
        self.assertEqual(self.api.get("/api/videos").json()["total"], 0)
        (self.videos / "new.mp4").write_bytes(b"footage")
        footage = importer.Importer(on_added=lambda: None)
        footage.job = {"state": "running", "found": 0, "added": 0, "already": 0, "error": None}
        footage._run(self.videos, True, 2, False)  # importing the same folder as footage only takes the new file
        self.assertEqual((footage.job["added"], footage.job["already"]), (1, 3))

    def test_adding_again_adds_nothing(self):
        self.add()
        self.assertEqual(self.add(), {"added": 0, "already": 3, "in_footage": 0, "missing": 0})

    def test_footage_is_left_alone_when_its_folder_is_added(self):
        db.add_video(self.files[0], "0.mp4", "folder", 1, {})
        self.assertEqual(self.add(), {"added": 2, "already": 0, "in_footage": 1, "missing": 0})

    def test_a_name_is_needed(self):
        r = self.api.post("/api/scholars/add", json={"folder": str(self.videos), "scholar": "  "})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(store.summary()["total"], 0)

    def test_a_talk_is_filed_and_found_by_what_was_said(self):
        self.add()
        t, heard = self.run_one()
        self.assertEqual((t["status"], t["title"], t["topic"]), ("done", "Patience", "patience_and_hardship"))
        self.assertEqual(heard.call_args.kwargs["max_seconds"], 0)  # the whole talk, not its start
        r = self.api.get("/api/scholars/talks", params={"q": "wait but how"}).json()  # runs over two pieces
        self.assertEqual((r["total"], r["talks"][0]["found"]["start"]), (1, 4.0))
        self.assertEqual(self.api.get("/api/scholars/talks", params={"q": "100%"}).json()["total"], 0)
        self.assertEqual(self.api.get("/api/scholars/talks", params={"topic": "prayer"}).json()["total"], 0)
        self.assertEqual(self.api.get("/api/scholars/quotes", params={"q": "grateful"}).json()["total"], 1)

    def test_a_saved_quote_stays_when_quotes_are_found_again(self):
        self.add()
        t, _ = self.run_one()
        self.api.post(f"/api/scholars/quotes/{t['quotes'][0]['id']}/save", json={"on": True})
        store.cancel()
        self.assertEqual(self.api.post("/api/scholars/queue", json={"ids": [t["id"]]}).json()["queued"], 1)
        t, heard = self.run_one(answer={**ANSWER, "quotes": [{"point": "", "first": 4, "last": 4}]})
        heard.assert_not_called()  # the transcript is kept
        self.assertEqual([bool(q["saved_at"]) for q in t["quotes"]], [False, True])

    def test_nothing_said_is_done_without_a_summary(self):
        self.add()
        t, _ = self.run_one(speech={"status": "no_speech", "text": "", "segments": []})
        self.assertEqual((t["status"], t["title"]), ("done", None))
        self.assertEqual(store.summary()["silent"], 1)

    def test_the_queue_pauses_when_the_model_is_gone(self):
        self.add()
        with mock.patch.object(insight, "_chat", side_effect=analyzer.EngineUnavailable("Ollama is not running")), \
                mock.patch.object(transcribe, "transcribe", return_value=SPEECH), \
                mock.patch.object(transcribe, "languages_heard", return_value={"en": 0.9}), \
                mock.patch.object(transcribe, "available", return_value=(True, "")), \
                mock.patch("app.media.probe", return_value={"duration_sec": 20.0}):
            self.worker._process(store.claim_next())
        self.assertEqual(self.worker.paused, {"reason": "Ollama is not running"})
        self.assertEqual(store.summary()["counts"]["queued"], 3)

    def test_a_missing_file_fails_after_its_tries(self):
        self.add()
        Path(self.files[0]).unlink()
        for _ in range(config.MAX_ATTEMPTS):
            store.fail(1, "File not found")
        self.assertEqual(store.talk(1)["status"], "failed")

    def test_the_same_video_twice_is_a_copy(self):
        (self.videos / "3.mp4").write_bytes(Path(self.files[0]).read_bytes())
        self.add()
        for _ in range(4):
            self.run_one()
        self.assertEqual(store.summary()["counts"]["copy"], 1)
        self.assertEqual(self.api.get("/api/scholars/talks").json()["total"], 3)

    def test_moving_from_footage_and_back(self):
        video = db.add_video(self.files[0], "0.mp4", "folder", 1, {})
        r = self.api.post("/api/scholars/from-footage", json={"ids": [video], "scholar": "Zakir Naik", "analyze": False})
        self.assertEqual(r.json(), {"moved": 1, "busy": 0})
        self.assertIsNone(db.get_video(video))
        self.assertTrue(Path(self.files[0]).exists())
        talk = self.api.get("/api/scholars/talks").json()["talks"][0]
        self.assertEqual(talk["scholar"], "Zakir Naik")
        self.api.post("/api/scholars/talks/remove", json={"ids": [talk["id"]], "to_footage": True})
        self.assertEqual(self.api.get("/api/videos").json()["total"], 1)
        self.assertEqual(store.summary()["total"], 0)

    def test_downloads_show_talks_as_scholar_not_new(self):
        self.assertEqual(from_downloads._state(None, talk=True), "scholar")
        self.assertEqual(from_downloads._state(None), "new")


if __name__ == "__main__":
    unittest.main()
