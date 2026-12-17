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
from app.reelgen import store as reels
from app.scholars import hooks, insight, reel, store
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


def hooking(*found):
    return mock.patch.object(insight, "_chat", return_value=({"hooks": [dict(zip(("first", "last", "kind"), f, strict=True)) for f in found]}, {}))


class Hooks(unittest.TestCase):
    def test_lines_are_cut_at_full_stops_inside_them(self):
        got = hooks.lines([{"start": 0, "end": 10, "text": "of water. Wow. Did you ever"}, {"start": 10, "end": 12, "text": "think of that?"}])
        self.assertEqual([s["text"] for s in got], ["of water.", "Wow.", "Did you ever think of that?"])
        self.assertEqual(got[-1]["end"], 12)
        self.assertTrue(all(a["end"] == b["start"] for a, b in zip(got, got[1:])))

    def test_a_pause_ends_a_sentence_without_a_full_stop(self):
        got = hooks.lines([{"start": 0, "end": 4, "text": "what would you do if this was it"},
                           {"start": 5, "end": 8, "text": "nobody knows the hour"}])
        self.assertEqual([s["whole"] for s in got], [True, True])

    def test_a_hook_is_copied_from_the_transcript(self):
        with hooking((4, 4, "promise"), (90, 91, "story"), (4, 4, "promise"), (3, 2, "story")):
            got = hooks.pick(SEGMENTS, [], 20)
        self.assertEqual([(h["start"], h["end"], h["kind"]) for h in got], [(16.0, 20.0, "promise")])
        self.assertEqual(got[0]["text"], SEGMENTS[4]["text"])

    def test_a_hook_that_is_too_long_loses_its_last_sentences(self):
        long = [{"start": n * 5.0, "end": n * 5.0 + 5, "text": f"This is sentence number {n}."} for n in range(6)]
        with hooking((2, 6, "story")):
            self.assertEqual([(h["start"], h["end"]) for h in hooks.pick(long, [], 30)], [(5.0, 15.0)])

    def test_half_sentences_only_when_there_is_nothing_better(self):
        run = {"start": 20.0, "end": 30.0, "text": " ".join(["word"] * insight.SENTENCE_WORDS)}
        more = [*SEGMENTS, run, {"start": 30.0, "end": 34.0, "text": "and so on it went."}]
        with hooking((5, 5, "story"), (3, 3, "promise")):
            self.assertEqual([h["start"] for h in hooks.pick(more, [], 34)], [12.0])
        with hooking((5, 5, "story")):
            self.assertEqual([h["start"] for h in hooks.pick(more, [], 34)], [20.0])

    def test_the_edges_are_found_among_the_heard_words(self):
        heard = [("whoever", 1.0, 1.4), ("is", 1.4, 1.5), ("whoever", 6.0, 6.4), ("is", 6.4, 6.5), ("grateful", 6.5, 7.0), ("won", 7.0, 7.5)]
        words = hooks._plain("Whoever is grateful won.")
        self.assertEqual(hooks._find(words, heard, 5.5, False), 6.0)
        self.assertEqual(hooks._find(words, heard, 8.0, True), 7.5)
        self.assertIsNone(hooks._find(["something", "else", "entirely"], heard, 5.5, False))

    def test_silence_at_the_ends_is_left_out(self):
        tone = [3000 if n % 20 < 10 else -3000 for n in range(hooks.RATE * 4)]
        sound = hooks.array("h", [5] * hooks.RATE * 2 + tone + [5] * hooks.RATE * 2)
        start, end = hooks._tighten(sound, 0.5, 7.5)
        self.assertAlmostEqual(start, 1.9, delta=0.05)
        self.assertAlmostEqual(end, 6.2, delta=0.05)
        blip = sound[:]
        blip[hooks.RATE // 2:hooks.RATE * 3 // 4] = hooks.array("h", tone[:hooks.RATE // 4])  # the end of the word before
        self.assertAlmostEqual(hooks._tighten(blip, 0.5, 7.5)[0], 1.9, delta=0.05)
        self.assertAlmostEqual(hooks._tighten(blip, 0.5, 7.5, True)[0], 0.5, delta=0.05)

    def test_a_long_talk_gets_the_part_around_the_hook_in_whole_sentences(self):
        long = [{"start": n * 5.0, "end": n * 5.0 + 5, "text": f"This is sentence number {n}."} for n in range(100)]
        with hooking((41, 41, "story")), mock.patch.object(hooks, "exact_times"):
            got = hooks.find(Path("x.mp4"), long, [], 500, "en")[0]
        self.assertEqual((got["start"], got["part_start"], got["part_end"]), (200.0, 180.0, 250.0))

    def test_unreadable_sound_keeps_the_times_of_the_transcript(self):
        with hooking((4, 4, "promise")), mock.patch.object(hooks, "exact_times", side_effect=transcribe.TranscribeError("x")):
            self.assertEqual(hooks.find(Path("x.mp4"), SEGMENTS, [], 20, "en")[0]["start"], 16.0)


class HookReel(unittest.TestCase):
    def test_the_hook_comes_first_then_the_talk(self):
        self.assertEqual(reel.plan((30, 36), (0, 60), True), [(30, 36), (0, 60)])
        self.assertEqual(reel.plan((30, 36), (0, 60), False), [(30, 36), (0, 30), (36, 60)])
        self.assertEqual(reel.plan((30, 36), (40, 60), False), [(30, 36), (40, 60)])

    def test_a_hook_that_opens_the_talk_is_not_cut_in_two(self):
        self.assertEqual(reel.plan((0, 6), (0, 60), False), [(0, 60)])

    def test_cut_joins_the_stretches_in_order(self):
        import subprocess

        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "a.mp4", Path(tmp) / "b.mp4"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=red:s=91x160:r=25:d=4", "-f", "lavfi", "-i",
                            "color=blue:s=91x160:r=25:d=4", "-f", "lavfi", "-i", "sine=d=8", "-filter_complex", "[0][1]concat[v]",
                            "-map", "[v]", "-map", "2:a", "-pix_fmt", "yuv444p", str(src)], check=True)
            reel.cut(src, [(5, 7), (0, 8)], out)
            info = reel.media.probe(out)
            self.assertAlmostEqual(info["duration_sec"], 10, delta=0.1)
            self.assertEqual((info["width"] % 2, info["height"] % 2), (0, 0))
            def color(at):
                raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", str(at), "-i", str(out), "-frames:v", "1", "-vf", "scale=1:1",
                                      "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
                return "red" if raw[0] > raw[2] else "blue"
            self.assertEqual([color(t) for t in (1, 3, 8)], ["blue", "red", "blue"])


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
        for page in ("talks", "quotes"):  # by the file's name too
            self.assertGreater(self.api.get(f"/api/scholars/{page}", params={"q": t["file_name"]}).json()["total"], 0)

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

    def hooked(self):
        """A talk that was read, with one quote and one hook."""
        self.add()
        found = [{"start": 8.0, "end": 12.0, "text": "how you behave", "kind": "surprise", "part_start": None, "part_end": None}]
        with mock.patch.object(hooks, "find", return_value=found):
            return self.run_one()[0]

    def test_hooks_are_kept_apart_from_quotes(self):
        t = self.hooked()
        self.assertEqual((len(t["quotes"]), len(t["hooks"]), t["hooks"][0]["hook"]), (1, 1, "surprise"))
        listed = [self.api.get("/api/scholars/quotes", params=p).json()["total"] for p in ({}, {"hooks": True}, {"saved": True})]
        self.assertEqual(listed, [1, 1, 0])
        self.assertEqual((store.summary()["quotes"], store.summary()["hooks"], store.summary()["without_hooks"]), (1, 1, 0))
        self.api.post(f"/api/scholars/quotes/{t['hooks'][0]['id']}/save", json={"on": True})
        self.assertEqual(self.api.get("/api/scholars/quotes", params={"saved": True}).json()["total"], 1)
        self.api.post("/api/scholars/queue", json={"ids": [t["id"]]})
        store.set_fields(2, status="pending")
        store.set_fields(3, status="pending")
        t, _ = self.run_one()  # no hook found this time: the saved one stays a hook
        self.assertEqual([h["text"] for h in t["hooks"]], ["how you behave"])

    def test_a_talk_read_before_gets_its_hooks_once(self):
        self.add()
        t, _ = self.run_one()
        store.set_fields(t["id"], hooks_at=None)
        self.assertEqual(store.summary()["without_hooks"], 1)
        found = [{"start": 8.0, "end": 12.0, "text": "how you behave", "kind": "surprise"}]
        with mock.patch.object(hooks, "find", return_value=found):
            self.worker._find_hooks(store.next_without_hooks())
        self.assertIsNone(store.next_without_hooks())
        after = store.talk(t["id"])
        self.assertEqual((len(after["hooks"]), after["quotes"], after["status"]), (1, t["quotes"], "done"))

    def test_hooks_wait_when_the_model_is_gone(self):
        self.add()
        t, _ = self.run_one()
        store.set_fields(t["id"], hooks_at=None)
        with mock.patch.object(hooks, "find", side_effect=analyzer.EngineUnavailable("Ollama is not running")):
            self.worker._find_hooks(store.next_without_hooks())
        self.assertEqual(self.worker.paused, {"reason": "Ollama is not running"})
        self.assertIsNotNone(store.next_without_hooks())

    def test_a_database_from_before_hooks_is_brought_up_to_date(self):
        with store.connect() as c:
            for table, column, _ in store.ADDED:
                c.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
        store.init()
        self.add()
        self.assertEqual(self.run_one()[0]["status"], "done")

    def make(self, talk, **body):
        made = {"width": 720, "height": 1280, "duration_sec": 24.0}
        with mock.patch.object(config, "REELS_DIR", self.dir), mock.patch.object(reel.media, "probe", return_value=made), \
                mock.patch.object(transcribe, "has_audio", return_value=True), \
                mock.patch.object(reel, "cut", side_effect=lambda source, parts, out: out.write_bytes(b"cut")) as cut:
            reels.init()
            return self.api.post(f"/api/scholars/talks/{talk['id']}/reel", json={"hook_start": 8, "hook_end": 12, **body}), cut

    def test_a_reel_is_a_draft_that_keeps_the_video(self):
        t = self.hooked()
        r, cut = self.make(t, repeat=False, subtitles=False)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(cut.call_args.args[1], [(8, 12), (0, 8), (12, 20)])
        project = reels.get_project(r.json()["reel"])
        self.assertEqual((project["name"], project["duration"]), ("Patience", 24.0))
        self.assertEqual((project["settings"]["footage"]["original"], project["settings"]["subtitles"]["show"]), (True, False))
        self.assertEqual(Path(project["audio_path"]).read_bytes(), b"cut")
        self.assertEqual(reels.latest_job(project["id"], "transcribe")["params"], {"language": "en"})
        self.assertEqual([x["id"] for x in self.api.get(f"/api/scholars/talks/{t['id']}").json()["reels"]], [project["id"]])
        self.assertEqual(Path(self.files[0]).read_bytes()[:5], b"video")  # the talk's own file is untouched

    def test_a_reel_needs_times_that_make_sense(self):
        t = self.hooked()
        for body in ({"hook_end": 8.1}, {"hook_start": 0, "hook_end": 19, "start": 5, "end": 5.5}, {"hook_start": 50, "hook_end": 60}):
            self.assertEqual(self.make(t, **body)[0].status_code, 400, body)

    def download(self):
        """The three videos as one download list, by two accounts."""
        with downloads.connect() as c:
            for table in ("items", "files", "batches", "sources"):  # every test here shares the downloads database
                c.execute(f"DELETE FROM {table}")
            c.execute("INSERT INTO sources (id, platform, slug, name, created_at, updated_at) VALUES (1, 'facebook', 'mix', 'Mixture', 1, 1)")
            c.execute("INSERT INTO batches (id, source_id, created_at) VALUES (1, 1, 1)")
            for n, path in enumerate(self.files, 1):
                c.execute("INSERT INTO items (batch_id, platform, media_id, status, file_path) VALUES (1, 'facebook', ?, 'done', ?)", (str(n), path))
                c.execute("INSERT INTO files (id, kind, path, file_name, folder, size_bytes, duration_ms, created_at, updated_at) "
                          "VALUES (?, 'video', ?, ?, '', 105, 20000, 1, 1)", (n, path, Path(path).name))

    def test_only_the_chosen_videos_of_a_list_are_added(self):
        self.download()
        db.add_videos_bulk([(self.files[2], 1)], queue_them=False)
        seen = lambda: {v["file_id"]: v["state"] for v in self.api.get("/api/scholars/sources/1").json()["videos"]}
        self.assertEqual(seen(), {1: "new", 2: "new", 3: "footage"})

        def add(**pick):
            return self.api.post("/api/scholars/add", json={"lists": [{"batch_id": 1, **pick}], "analyze": False})
        r = add(scholar="First Speaker", file_ids=[1, 3, 999])  # 3 is footage, 999 isn't in the list
        self.assertEqual(r.json(), {"added": 1, "already": 0, "in_footage": 1, "missing": 0})
        self.assertEqual(seen(), {1: "here", 2: "new", 3: "footage"})
        self.assertEqual(add(scholar="Nobody", file_ids=[]).json()["added"], 0)
        self.assertEqual(add(scholar="Second Speaker").json()["added"], 1)  # no choice: the rest of the list
        self.assertEqual({s["name"]: s["talks"] for s in store.scholars()}, {"First Speaker": 1, "Second Speaker": 1})
        self.assertEqual(self.api.get("/api/scholars/sources/2").status_code, 404)

    def test_a_download_is_found_by_its_number(self):
        self.download()
        with downloads.connect() as c:
            c.execute("INSERT INTO media (id, platform, media_id, title, created_at, updated_at) "
                      "VALUES (7, 'facebook', '1628040185583066', 'Never tired', 1, 1)")
            c.execute("UPDATE items SET media_id='1628040185583066', media_ref=7 WHERE id=(SELECT MIN(id) FROM items)")
            c.execute("UPDATE files SET media_ref=7, file_name='By hand 100%.mp4' WHERE id=1")
        self.addCleanup(lambda: self.forget(7))

        def find(q):
            return [(i["media_id"], i["batch_id"], i["m_title"]) for i in
                    self.api.get("/api/download/find", params={"q": q}).json()["items"]]
        one = [("1628040185583066", 1, "Never tired")]
        for q in ("1628040185583066", "[1628040185583066].mp4", " 1628040185583066.mp4 ", "0185583", "by hand 100%", "By hand 100%.mp4"):
            self.assertEqual(find(q), one, q)
        for q in ("1628", "", "9999999", "16280%066", "16280_0185583066"):  # too short, not there, no wildcards
            self.assertEqual(find(q), [], q)
        self.assertEqual([v["file_name"] for v in self.api.get("/api/scholars/sources/1").json()["videos"]],
                         [Path(f).name for f in self.files])

    def forget(self, media_ref):
        with downloads.connect() as c:
            c.execute("UPDATE items SET media_ref=NULL WHERE media_ref=?", (media_ref,))
            c.execute("UPDATE files SET media_ref=NULL WHERE media_ref=?", (media_ref,))
            c.execute("DELETE FROM media WHERE id=?", (media_ref,))

    def test_a_chosen_video_whose_file_is_gone_says_so(self):
        self.download()
        Path(self.files[0]).unlink()
        videos = self.api.get("/api/scholars/sources/1").json()["videos"]
        self.assertEqual([v["state"] for v in videos], ["missing", "new", "new"])

    def test_downloads_show_talks_as_scholar_not_new(self):
        self.assertEqual(from_downloads._state(None, talk=True), "scholar")
        self.assertEqual(from_downloads._state(None), "new")


if __name__ == "__main__":
    unittest.main()
