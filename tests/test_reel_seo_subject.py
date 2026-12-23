"""SEO for a reel whose narration doesn't name its subject: the creator's note, the text on screen, and the checks that
say when a result is weak. The case is reel 30: it teaches five words of Surah Al-Fatihah, shows "Al-Fatihah 1:2"
and the Arabic, and says neither. No model and no network; frames are read only where macOS can.

    uv run python -m unittest discover -s tests -v
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["ANALYZER_DATA_DIR"] = tempfile.mkdtemp(prefix="seo-subject-tests-")  # never the real library

from app import config, screentext
from app.reelgen import effects, onscreen, routes, seo, store, timeline

config.SEO_MEANING = False  # canned model answers: no live meaning model (tests/test_reel_seo_meaning.py fakes it)

SEGMENTS = [{"start": a, "end": b, "text": t} for a, b, t in (
    (0.1, 3.44, "You say these words 17 times every single day."), (3.64, 4.56, "Do you know what they mean?"),
    (5.94, 7.99, "Praise and thanks."), (8.31, 9.69, "All of it belongs to Allah."),
    (10.99, 14.14, "Lord, the one who made you and takes care of you."), (15.51, 16.95, "The most merciful."),
    (17.33, 19.15, "His mercy reaches everything."), (20.47, 22.59, "You may know it as religion."),
    (23.03, 24.89, "Here, it means judgment."), (26.55, 27.77, "It means we worship."),
    (27.77, 29.53, "You don't say, I worship."), (29.9, 31.94, "You say, we even when you pray alone."),
    (32.55, 35.99, "In your next prayer, slow down and mean every word."))]
SHOWN = [{"at": at, "lines": lines} for at, lines in (  # as the reader gave it
    (6.9, ["ٱلْحَمْدُ", "al-hamd", "Praise & thanks", "الْحَمْدُ لِلَّهِ رَبِّ الْعَٰلَمِينَ", "Al-Fatihah 1:2", "Praise, and thanks."]),
    (8.9, ["ٱلْحَمْدُ", "al-hamd", "Praise & thanks", "الْحَمْدُ لِلَّهِ رَبِ الْعَالَمِينَ", "Al-Fatihah 1:2", "All of it belongs to Allah."]),
    (12.9, ["رَبِّ", "rabb", "Lord", "Al-Fatihah 1:2", "and takes care of you."]),
    (16.8, ["ar-rahmān", "The Most Merciful", "Al-Fatihah 1:3"]), (22.8, ["ad-din", "The Judgment", "Al-Fatihah 1:4"]),
    (26.7, ["نَعْبُدُ", "na'budu", "We worship"]), (28.7, ["na'budu", "We worship", "Al-Fatihah 1:5"]),
    (36.6, ["Save this for your next salah"]))]
NOTE = "The meaning of 5 Arabic words from Surah Fatiha we say in salah"
OLD = {"title": "Daily Praise Words Meaning: Praise & Thanks to Allah", "language": "en", "edited": False,  # what reel 30 had
       "description": "Daily praise words meaning: Praise and thanks belong to Allah.\n\nLord, the most merciful. Worship is ‘we’ — "
                      "even when alone. Slow down. Mean every word.\n\nWhich of these words do you say in your next prayer?\n\n"
                      "0:00 Praise and Thanks to Allah\n0:11 Worship Means ‘We’\n0:27 Mean Every Word in Prayer",
       "tags": ["daily praise words meaning", "we worship allah", "prayer words meaning", "prayer meaning in urdu",
                "prayer meaning in hindi", "pray word meaning in english"],
       "hashtags": ["dailypraise", "praise", "worship"],
       "strategy": {"topic": "Daily words of praise", "primary_keyword": "daily praise words meaning", "keyword_source": "model",
                    "secondary_keywords": [], "entities": [], "questions": [], "search_seeds": [], "rules": store.SEO_RULES}}


def brief(about: str = "", shown: list | None = None, segments: list | None = None, language: str = "en") -> dict:
    segments = SEGMENTS if segments is None else segments
    return seo.brief({"name": "", "about": about, "duration": 37.6, "language": language,
                      "transcript": {"language": language, "segments": segments}}, shown or [])


def plan(kw: str, **more) -> dict:
    return {"topic": "", "intent": "learn", "audience": "", "vibe": "calm", "primary_keyword": kw,
            "secondary_keywords": [], "entities": [], "questions": [], "search_seeds": [], **more}


def found(*texts: str) -> dict:
    return {"ok": True, "seeds": [], "queries": [
        {"text": t, "youtube": True, "google": True, "hits": 1, "fit": 1.0, "score": 3.0} for t in texts]}


def planned(b: dict, **raw) -> tuple[dict, str]:
    """strategy() with a canned answer: (the plan, the prompt the model got)."""
    prompts = []
    with mock.patch.object(seo, "_ask", side_effect=lambda p, *a, **k: prompts.append(p) or plan("x", **raw)):
        return seo.strategy(b, "English"), prompts[0]


def by_id(result: dict, b: dict) -> dict:
    return {c["id"]: c for c in seo.checks(result, 37.6, [], b=b)}


class Subject(unittest.TestCase):
    """The note and the text on screen reach the plan, and count as support for it."""

    RAW = {"primary_keyword": "surah fatiha meaning", "secondary_keywords": ["surah fatiha word by word", "surah yasin meaning"],
           "entities": ["Surah Fatiha", "Salah", "Arabic words", "Ramadan"], "search_seeds": ["surah fatiha words"]}

    def test_without_either_the_subject_is_dropped_as_before(self):
        s, prompt = planned(brief(), **self.RAW)
        self.assertNotIn("Surah Fatiha", s["entities"])
        self.assertNotIn("creator", prompt)
        self.assertNotIn("on screen", prompt)

    def test_the_note_is_given_to_the_model_and_its_words_are_kept(self):
        s, prompt = planned(brief(NOTE), **self.RAW)
        self.assertIn(NOTE, prompt)
        self.assertEqual(s["entities"], ["Surah Fatiha", "Salah", "Arabic words"])  # Ramadan is still nowhere
        self.assertEqual(s["secondary_keywords"], ["surah fatiha word by word"])    # and so is Yasin

    def test_the_text_on_screen_does_the_same(self):
        b = brief(shown=SHOWN)
        s, prompt = planned(b, **self.RAW)
        self.assertIn("ar-rahmān", prompt)
        self.assertIn("الحمد", prompt)
        self.assertIn("Surah Al-Fatihah: the surah is its subject", prompt)
        self.assertEqual(s["entities"][:2], ["Surah Fatiha", "Salah"])
        self.assertNotIn("Ramadan", s["entities"])
        self.assertEqual(s["secondary_keywords"], ["surah fatiha word by word"])  # written "Al-Fatihah" on screen
        self.assertEqual(s["search_seeds"][0], "surah al-fatihah meaning")        # looked up whatever the model proposes

    def test_the_writer_gets_no_arabic_the_reader_may_have_misread_and_no_verse_numbers(self):
        context = seo._context(brief(shown=SHOWN), writer=True)
        self.assertNotRegex(context, "[؀-ۿ]")
        self.assertIn("al-hamd", context)
        self.assertNotIn("1:3", context)

    def test_captions_of_what_is_said_are_not_repeated(self):
        lines = [x["text"] for x in seo.shown_lines(SHOWN, " ".join(s["text"] for s in SEGMENTS))]
        self.assertNotIn("All of it belongs to Allah.", lines)
        self.assertIn("Lord", lines)  # short, beside "rabb": its meaning
        self.assertEqual(sum("لله" in x for x in lines), 1)  # one verse read in two spellings
        said = [{"at": 1, "lines": ["You say these words"]}]
        self.assertFalse(seo._subject_known(brief(shown=said)))  # plain subtitles say nothing new

    def test_a_verse_reference_means_the_quran_and_a_time_does_not(self):
        self.assertEqual(seo.verses("Al-Fatihah 1:2 and Al-Fajr 89:27 and Quran 2:255"), ["Al-Fatihah", "Al-Fajr", "Quran"])
        self.assertEqual(seo.verses("Al-Fajr 5:30, Fajr 5:30, At Mecca 10:15, Starts 8:30"), [])
        self.assertEqual(seo.surah_taught({"shown": SHOWN}), "Al-Fatihah")
        self.assertEqual(seo.surah_taught({"shown": [{"at": 1, "lines": ["Al-Baqarah 2:153"]}]}), "")  # quoted once

    def test_spellings_of_a_name_are_one_word(self):
        known = seo.topic_words(brief(shown=SHOWN), plan("x"))
        for good in ("surah fatiha meaning", "sura al faatiha", "quran word by word"):
            self.assertTrue(seo.on_topic(good, known), good)
        for bad in ("surah yasin", "isha prayer words", "good morning words"):
            self.assertFalse(seo.on_topic(bad, known), bad)

    def test_a_real_search_about_the_named_subject_replaces_a_guess(self):
        b, r = brief(shown=SHOWN), found("quran prayer", "surah fatiha meaning", "al fatihah verse 5")
        s = seo.settle_keyword(plan("Al-Fatihah meaning daily recitation"), r, b)
        self.assertEqual((s["primary_keyword"], s["keyword_source"]), ("surah fatiha meaning", "search"))
        s = seo.settle_keyword(plan("meaning of Surah Fatiha words in salah"), r, brief(NOTE))  # the note names it
        self.assertEqual(s["primary_keyword"], "surah fatiha meaning")
        friday = brief("Dua for the first Friday of Muharram")
        s = seo.settle_keyword(plan("first friday muharram dua for healing"), found("friday dua"), friday)
        self.assertEqual(s["keyword_source"], "model")  # any Friday is another subject
        s = seo.settle_keyword(plan("mean every word you pray"), r, b)  # doesn't name it: nothing is swapped
        self.assertEqual((s["primary_keyword"], s["keyword_source"]), ("mean every word you pray", "model"))


class Languages(unittest.TestCase):
    """A tag must not name a language the video isn't in."""

    def test_english_narration(self):
        b = brief()
        self.assertTrue(seo.other_language("prayer meaning in urdu", b))
        self.assertTrue(seo.other_language("fatiha in english and tamil", b))
        self.assertFalse(seo.other_language("prayer meaning in english", b))
        self.assertTrue(seo.other_language("arabic words", b))
        self.assertFalse(seo.other_language("arabic words", brief(shown=SHOWN)))  # written on screen
        self.assertFalse(seo.other_language("arabic words", brief(NOTE)))         # named in the note
        self.assertFalse(seo.other_language("salah bangla", b, allowed="more Bangla searches"))  # asked for

    def test_arabic_narration_with_an_english_translation_on_screen(self):
        segs = [{"start": 0, "end": 30, "text": "اللهم إني أسألك علما نافعا"}]
        self.assertTrue(seo.other_language("dua in english", brief(segments=segs, language="ar")))
        shown = [{"at": 2, "lines": ["O Allah I ask You for beneficial knowledge"]}]
        self.assertFalse(seo.other_language("dua in english", brief(segments=segs, language="ar", shown=shown)))

    def test_such_tags_are_not_written(self):
        raw = {"tags": ["prayer words meaning", "prayer words meaning in urdu", "prayer words in english"], "hashtags": []}
        with mock.patch.object(seo, "_ask", return_value=raw):
            out = seo.write(brief(), plan("prayer words meaning"), None, "English", ["tags"], {"title": "Prayer Words"})
        self.assertEqual(out["tags"], ["prayer words meaning", "prayer words in english"])


class Chapters(unittest.TestCase):
    """A chapter is named after what is said from its time on."""

    def test_a_sentence_that_only_starts_in_a_part_belongs_to_the_next(self):
        slots = brief()["chapters"]
        self.assertEqual([c["start"] for c in slots], [0, 11, 27])
        self.assertNotIn("worship", slots[1]["text"])  # said at 0:26.55, the part ends at 0:27
        self.assertIn("It means we worship.", slots[2]["text"])

    def test_the_writer_replaces_a_name_that_belongs_elsewhere(self):
        b = brief(shown=SHOWN)
        with mock.patch.object(seo, "name_chapters", return_value=["", "Lord, the Most Merciful", ""]):
            names = seo.chapter_names(b["chapters"], ["Praise and Thanks", "Worship Means We", "Asking for healing"], "English", "", b)
        self.assertEqual(names, ["Praise and Thanks", "Lord, the Most Merciful", "Asking for healing"])
        with mock.patch.object(seo, "name_chapters", return_value=["", "We Worship", ""]):  # wrong again: its own words
            names = seo.chapter_names(b["chapters"], ["Praise and Thanks", "Worship Means We", "Asking for healing"], "English", "", b)
        self.assertEqual(names[1], "Lord, the one who made")

    def test_a_long_name_is_cut_where_a_clause_ends(self):
        self.assertEqual(seo.chapter_title("Lord, the Most Merciful — what it means"), "Lord, the Most Merciful")
        self.assertEqual(seo.chapter_title("Asking for healing and mercy for parents"), "Asking for healing and mercy")


class Score(unittest.TestCase):
    """A result built on a phrase nobody searches must not look fine."""

    def test_reel_30s_old_result_is_weak(self):
        c = by_id(OLD, brief(shown=SHOWN))
        self.assertEqual({i for i, x in c.items() if not x["ok"]}, {"kw_real", "chapters_match", "tags_language"})
        self.assertLess(seo.score(list(c.values())), 50)  # 14 of 17 checks pass
        self.assertIn("0:11 “Worship Means ‘We’” is about what is said at 0:26", c["chapters_match"]["tip"])
        self.assertIn("Lord", c["chapters_match"]["tip"])
        self.assertNotIn("0:00", c["chapters_match"]["tip"])
        self.assertIn("prayer meaning in urdu, prayer meaning in hindi", c["tags_language"]["tip"])
        self.assertNotIn("english", c["tags_language"]["tip"])

    def test_the_main_phrase_outweighs_the_rest_together(self):
        c = list(by_id(OLD, brief(shown=SHOWN)).values())
        self.assertGreater(seo.WEIGHTS["kw_real"], sum(x["weight"] for x in c if x["id"] != "kw_real"))
        real = [{**x, "ok": x["id"] not in ("hashtags", "title_len")} for x in c]
        self.assertGreater(seo.score(real), 90)  # two cosmetic ones
        self.assertEqual(seo.score([]), 0)

    def test_right_chapters_and_labels_pass(self):
        good = OLD["description"].replace("Worship Means ‘We’", "Lord, the Most Merciful")
        self.assertTrue(by_id({**OLD, "description": good}, brief(shown=SHOWN))["chapters_match"]["ok"])
        label = OLD["description"].replace("Worship Means ‘We’", "When to say it")
        self.assertTrue(by_id({**OLD, "description": label}, brief())["chapters_match"]["ok"])

    def test_nothing_to_compare_with_is_not_a_failure(self):
        ids = {c["id"] for c in seo.checks(OLD, 37.6, [], "a narration without times")}
        self.assertFalse({"chapters_match", "tags_language"} & ids)


class Saved(unittest.TestCase):
    """The note is kept with the reel; its video is read once and kept."""

    @classmethod
    def setUpClass(cls):
        store.init()

    def reel(self, original: bool = True) -> int:
        pid = store.create_project("own", "own.mp4", 37.6, effects.clean_settings({"footage": {"original": original}}))
        clips = timeline.original(37.6) if original else [{"video_id": 5, "start": 0, "end": 37.6}]
        folder = store.project_dir(pid)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "narration.mp4").write_bytes(b"video")
        store.set_audio(pid, folder / "narration.mp4", 37.6)
        store.update_project(pid, {"timeline": clips, "language": "en", "transcript": {
            "status": "speech", "language": "en", "language_name": "English", "model": "m",
            "segments": [{**s, "words": []} for s in SEGMENTS]}})
        return pid

    def read(self, pid: int, lines: list[dict] | None = None):
        reader = mock.MagicMock()
        reader.__enter__.return_value.read.side_effect = lambda frames: [{"lines": lines or []} for _ in frames]
        with mock.patch.object(onscreen.media, "grab", return_value=True) as grab, \
                mock.patch.object(onscreen.screentext, "Reader", return_value=reader):
            return onscreen.read(store.get_project(pid)), grab.call_count

    def test_the_note_is_saved_without_touching_the_seo_or_the_version(self):
        pid = self.reel()
        store.seo_save(pid, OLD)
        before, version = store.seo_get(pid), store.get_project(pid)["version"]
        out = routes.seo_about(pid, routes.AboutBody(about=f"  {NOTE}\n"))
        self.assertEqual(out["about"], NOTE)
        self.assertEqual(out["seo"]["score"], seo.score(out["seo"]["checks"]))
        self.assertEqual(store.get_project(pid)["about"], NOTE)
        self.assertEqual(store.get_project(pid)["version"], version)  # the open editor isn't refused its next save
        self.assertEqual(store.seo_get(pid), before)
        self.assertEqual(seo.brief(store.get_project(pid))["about"], NOTE)
        self.assertEqual(routes.seo_about(pid, routes.AboutBody(about=" "))["about"], "")

    def test_its_own_video_is_read_once(self):
        pid = self.reel()
        lines = [{"text": "Al-Fatihah 1:2", "conf": 1}, {"text": "ٱلْحَمْدُ", "conf": 0.3}, {"text": "xqzt", "conf": 0.3},
                 {"text": "@muslimcompass", "conf": 1}, {"text": "17", "conf": 1}]
        shown, taken = self.read(pid, lines)
        self.assertEqual(taken, 19)
        self.assertEqual(shown[0]["lines"], ["Al-Fatihah 1:2", "ٱلْحَمْدُ"])  # not noise, a channel's mark or a number
        again, taken = self.read(pid, [])
        self.assertEqual((again, taken), (shown, 0))
        self.assertEqual(routes.seo_get(pid)["on_screen"][0]["text"], "Al-Fatihah 1:2")
        (store.project_dir(pid) / "narration.mp4").write_bytes(b"another video")
        self.assertEqual(onscreen.cached(store.get_project(pid)), [])  # changed: read again

    def test_library_footage_is_never_read(self):
        pid = self.reel(original=False)
        self.assertEqual(self.read(pid, [{"text": "Stock caption", "conf": 1}]), ([], 0))

    def test_only_where_the_own_video_is_on_the_timeline(self):
        pid = self.reel()
        own = {"video_id": timeline.ORIGINAL, "start": 0, "end": 10, "in_point": 3}
        store.update_project(pid, {"timeline": [own, {"video_id": 5, "start": 10, "end": 37.6}]})
        samples = onscreen.samples(store.get_project(pid))
        self.assertEqual(len(samples), 5)
        self.assertTrue(all(at < 10 and source == round(at + 3, 2) for at, source in samples))

    def test_the_seo_is_written_without_a_reader(self):
        pid = self.reel()
        with mock.patch.object(onscreen.media, "grab", return_value=True), \
                mock.patch.object(onscreen.screentext, "Reader", side_effect=RuntimeError("not a Mac")):
            self.assertEqual(onscreen.read(store.get_project(pid)), [])
        self.assertFalse((store.project_dir(pid) / "onscreen.json").exists())  # tried again next time

    def test_run_plans_with_what_is_on_screen(self):
        pid, prompts = self.reel(), []
        raw = {**plan("surah fatiha meaning", entities=["Surah Fatiha", "Salah"]), "titles": ["Surah Fatiha Meaning: 5 Words You Say"],
               "description": "Surah Fatiha meaning, word by word.", "tags": ["surah fatiha meaning"], "hashtags": ["surahfatiha"],
               "chapters": ["Praise and Thanks", "Lord, the Most Merciful", "Worship Him Together"]}
        with mock.patch.object(onscreen, "read", return_value=SHOWN), mock.patch.object(seo, "_suggest", return_value=["surah fatiha meaning"]), \
                mock.patch.object(seo, "_ask", side_effect=lambda p, *a, **k: prompts.append(p) or raw):
            saved = seo.run(store.get_project(pid))
        self.assertIn("Save this for your next salah", prompts[0])
        self.assertEqual(saved["strategy"]["entities"], ["Surah Fatiha", "Salah"])
        self.assertEqual(saved["strategy"]["keyword_source"], "search")


FFMPEG_ASS = config.ffmpeg_libass()  # draws the test text, Arabic letters joined


@unittest.skipUnless(FFMPEG_ASS and shutil.which("ffmpeg") and screentext.helper(), "needs ffmpeg and macOS text recognition")
class Reader(unittest.TestCase):
    def test_the_reader_gives_the_text_itself_in_latin_and_arabic(self):
        """screentext.Reader returns every line it read (only its verdict() is cut to 12)."""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "t.srt").write_text("1\n00:00:00,000 --> 00:00:03,000\nAl-Fatihah 1:2\nالحمد لله رب العالمين\n", encoding="utf-8")
            video = Path(tmp) / "v.mp4"
            subprocess.run([FFMPEG_ASS, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=720x1280:d=3:r=10",
                            "-vf", "subtitles=t.srt:force_style='FontSize=13,MarginV=120'", "-pix_fmt", "yuv420p", str(video)],
                           check=True, capture_output=True, cwd=tmp)
            store.init()
            pid = store.create_project("v", "v.mp4", 3, effects.clean_settings(None))
            store.project_dir(pid).mkdir(parents=True, exist_ok=True)
            store.set_audio(pid, video, 3)
            store.update_project(pid, {"timeline": timeline.original(3)})
            shown = onscreen.read(store.get_project(pid))
        lines = [seo.unmarked(x) for x in shown[0]["lines"]]
        self.assertIn("Al-Fatihah 1:2", lines)
        self.assertTrue(any("الحمد" in x for x in lines), lines)


if __name__ == "__main__":
    unittest.main()
