"""Regression tests for the Reel Generator's YouTube SEO (app/reelgen/seo.py).

Each group pins one finding of the audit in docs/seo-audit.md, so the fault can't come back unnoticed. No model and
no network: the model's answers are canned (the bad answers it really gave), and the search lookup is faked.

    uv run python -m unittest discover -s tests -v
"""

import os
import tempfile
import unittest
from typing import ClassVar
from unittest import mock

os.environ["ANALYZER_DATA_DIR"] = tempfile.mkdtemp(prefix="seo-tests-")  # never the real library

from app import config as _config
from app.reelgen import seo, store

_config.SEO_MEANING = False  # canned model answers: no live meaning model (tests/test_reel_seo_meaning.py fakes it)

EN = ("Say this dua after the Fajr prayer. O Allah, I ask You for beneficial knowledge, pure provision and "
      "accepted deeds. The Prophet taught us to say it once the Fajr prayer is finished.")
AR = ("اللهم في ليلة أول جمعة من شهر محرم اللهم نسألك وندعوك أن تشفي جميع مرضانا وترحم موتانا وأن تشرح صدورنا "
      "وتيسر أمورنا واستجابة لكل دعاء اللهم آمين")


def brief(text: str, language: str = "en", duration: float = 20, name: str = "", segments: list | None = None) -> dict:
    segs = segments or [{"start": 0, "end": duration, "text": text}]
    return seo.brief({"name": name, "duration": duration, "language": language,
                      "transcript": {"language": language, "segments": segs}})


def plan(kw: str, **more) -> dict:
    return {"topic": "", "intent": "reminder", "audience": "", "vibe": "calm", "primary_keyword": kw,
            "secondary_keywords": [], "entities": [], "questions": [], "search_seeds": [], **more}


def found(*queries: tuple) -> dict:
    """A research result: (text, youtube, fit) per query."""
    return {"ok": True, "seeds": [], "queries": [
        {"text": t, "youtube": yt, "google": True, "hits": 1, "fit": fit, "score": 1 + 2 * fit} for t, yt, fit in queries]}


def answers(*raw: dict):
    """Patch the model: each request gets the next canned answer."""
    return mock.patch.object(seo, "_ask", side_effect=list(raw))


class Footage(unittest.TestCase):
    """Finding 1: the footage's labels became tags and topics."""

    def test_the_model_is_never_told_what_the_footage_shows(self):
        b = brief(EN)
        self.assertNotIn("footage", b)
        prompts = []
        with mock.patch.object(seo, "_ask", side_effect=lambda p, *a, **k: prompts.append(p) or {}):
            seo.strategy(b, "English")
        self.assertNotIn("Footage", prompts[0])
        self.assertFalse(hasattr(seo, "footage_labels"))

    def test_a_named_thing_that_is_never_said_is_left_out(self):
        raw = {"topic": "t", "intent": "reminder", "audience": "a", "vibe": "calm", "primary_keyword": "dua after fajr",
               "secondary_keywords": [], "entities": ["Fajr prayer", "mosque interior", "storm night", "beneficial knowledge"],
               "questions": [], "search_seeds": []}
        with answers(raw):
            s = seo.strategy(brief(EN), "English")
        self.assertEqual(s["entities"], ["Fajr prayer", "beneficial knowledge"])

    def test_tags_about_the_picture_are_dropped(self):
        raw = {"titles": ["Dua After Fajr for Knowledge"], "description": "Dua after Fajr: ask for beneficial knowledge.",
               "tags": ["dua after fajr", "fajr dua", "mosque interior", "storm night", "sunrise"], "hashtags": ["dua", "mosque"]}
        with answers(raw):
            out = seo.write(brief(EN), plan("dua after fajr"), None, "English", ["title", "description", "tags"])
        self.assertEqual(out["tags"], ["dua after fajr", "fajr dua"])
        self.assertNotIn("mosque", out["hashtags"])


class MainPhrase(unittest.TestCase):
    """Finding 2: the main phrase was the model's guess and never compared with the real searches."""

    def test_a_real_search_that_says_the_same_replaces_the_guess(self):
        b = brief("trust Allah for everything no matter what you lose you trust Allah")
        r = found(("trust allah everything", False, 1.0), ("trust allah for everything", True, 1.0),
                  ("trust allah for everything status", True, 0.8))
        s = seo.settle_keyword(plan("Trust Allah everything"), r, b)
        self.assertEqual((s["primary_keyword"], s["keyword_source"]), ("trust allah for everything", "search"))
        self.assertIn("Trust Allah everything", s["secondary_keywords"])

    def test_a_broader_search_does_not_replace_it(self):
        b = brief(AR, "ar")
        s = seo.settle_keyword(plan("دعاء ليلة أول جمعة محرم"), found(("دعاء في ليلة الجمعة", True, 1.0)), b)
        self.assertEqual(s["primary_keyword"], "دعاء ليلة أول جمعة محرم")  # "first" and "Muharram" are the subject
        self.assertEqual((s["keyword_source"], s["keyword_alt"]), ("model", "دعاء في ليلة الجمعة"))

    def test_nothing_looked_up_is_not_called_a_guess(self):
        self.assertEqual(seo.settle_keyword(plan("dua after fajr"), None, brief(EN))["keyword_source"], "unchecked")

    def test_the_checklist_reports_it(self):
        base = {"title": "Dua After Fajr", "description": "Dua after fajr.", "tags": ["dua after fajr"], "hashtags": ["dua"]}
        ids = lambda src: {c["id"]: c["ok"] for c in seo.checks({**base, "strategy": plan("dua after fajr", keyword_source=src)})}
        self.assertTrue(ids("search")["kw_real"])
        self.assertFalse(ids("model")["kw_real"])
        self.assertNotIn("kw_real", ids("unchecked"))


class PlanTrust(unittest.TestCase):
    """Finding 3: every word of the model's plan counted as the video's subject (Ramadan tags on a Muharram reel)."""

    def test_a_one_off_word_of_the_plan_is_not_the_subject(self):
        s = plan("دعاء ليلة أول جمعة محرم", secondary_keywords=["دعاء ليلة أول جمعة محرم في رمضان", "دعاء في ليلة أول جمعة"])
        known = seo.topic_words(brief(AR, "ar"), s)
        self.assertFalse(seo.on_topic("دعاء في رمضان", known))
        self.assertTrue(seo.on_topic("دعاء ليلة الجمعة", known))

    def test_other_spellings_and_repeated_synonyms_still_count(self):
        s = plan("dua after fajr prayer", secondary_keywords=["dua after fajr salah", "fajar ki dua", "isha prayer dua",
                                                              "morning prayer dua", "dua after morning prayer"])
        known = seo.topic_words(brief("Dua after Salat al-Fajr. Say it after the Fajr prayer."), s)
        self.assertTrue(seo.on_topic("dua after fajr salah", known))   # salah / salat
        self.assertTrue(seo.on_topic("fajar ki dua", known))           # fajar / fajr
        self.assertTrue(seo.on_topic("morning prayer dua", known))     # in two of the plan's phrases
        self.assertFalse(seo.on_topic("isha prayer dua", known))       # another prayer, said nowhere

    def test_the_plan_loses_phrases_about_something_else(self):
        raw = {"topic": "t", "intent": "reminder", "audience": "a", "vibe": "calm", "primary_keyword": "دعاء ليلة أول جمعة محرم",
               "secondary_keywords": ["دعاء ليلة أول جمعة محرم في رمضان", "دعاء في ليلة أول جمعة"], "entities": [],
               "questions": [], "search_seeds": ["دعاء رمضان"]}
        with answers(raw):
            s = seo.strategy(brief(AR, "ar"), "Arabic")
        self.assertEqual(s["secondary_keywords"], ["دعاء في ليلة أول جمعة"])
        self.assertEqual(s["search_seeds"], [])

    def test_another_month_prayer_or_day_never_counts_however_often_the_plan_says_it(self):
        s = plan("دعاء ليلة أول جمعة محرم", secondary_keywords=["دعاء رمضان", "دعاء ليلة رمضان", "ramadan dua", "dua ramadan night",
                                                                 "dua first friday muharram"])
        known = seo.topic_words(brief(AR, "ar"), s)
        self.assertFalse(seo.on_topic("دعاء رمضان", known))
        self.assertFalse(seo.on_topic("ramadan dua", known))            # nor in another script
        self.assertTrue(seo.on_topic("muharram first friday dua", known))  # the plan's English for what is said
        english = seo.topic_words(brief(EN), plan("dua after fajr", secondary_keywords=["isha dua", "dua after isha", "fajar dua"]))
        self.assertFalse(seo.on_topic("dua after isha", english))
        self.assertTrue(seo.on_topic("fajar dua", english))

    def test_the_main_phrase_cannot_name_an_occasion_that_is_not_said(self):
        raw = {"topic": "t", "intent": "reminder", "audience": "a", "vibe": "calm", "primary_keyword": "dua after isha prayer",
               "secondary_keywords": ["dua for beneficial knowledge", "isha dua"], "entities": [], "questions": [], "search_seeds": []}
        with answers(raw):
            s = seo.strategy(brief(EN), "English")
        self.assertEqual(s["primary_keyword"], "dua for beneficial knowledge")
        self.assertEqual(s["secondary_keywords"], [])
        with answers({**raw, "primary_keyword": "dua after fajr prayer"}):  # Fajr is said: it stays
            self.assertEqual(seo.strategy(brief(EN), "English")["primary_keyword"], "dua after fajr prayer")

    def test_a_search_for_a_song_is_not_a_tag_for_a_reminder(self):
        said = "Good days will always come after the difficult days. Allah Almighty suddenly opens doors."
        known = seo.topic_words(brief(said), plan("good days after hard days"))
        self.assertFalse(seo.on_topic("good days lyrics", known))   # the song "Good Days", found by the lookup
        self.assertTrue(seo.on_topic("good days video", known))     # a format word changes nothing
        raw = {"tags": ["good days after hard days", "good days lyrics", "good days video", "allah opens doors"],
               "hashtags": ["gooddayslyrics", "gooddaysvideo", "allahopensdoors"]}
        with answers(raw):
            out = seo.write(brief(said), plan("good days after hard days"), None, "English", ["tags"], {"title": "Good Days After Hard Days", "description": said})
        self.assertNotIn("good days lyrics", out["tags"])
        self.assertNotIn("gooddayslyrics", out["hashtags"])
        self.assertNotIn("gooddaysvideo", out["hashtags"])  # a search with an add-on is not a topic to browse
        self.assertIn("allahopensdoors", out["hashtags"])

    def test_the_real_search_offered_is_the_most_specific(self):
        b = brief("Good days will always come after the difficult days. Allah Almighty suddenly opens doors.")
        r = found(("good days", True, 1.0), ("allah opens doors", True, 1.0))
        self.assertEqual(seo.settle_keyword(plan("good days after hard days"), r, b)["keyword_alt"], "allah opens doors")

    def test_a_year_counts_only_when_it_is_said(self):
        known = seo.topic_words(brief(EN), plan("dua after fajr", secondary_keywords=["dua after fajr 2025", "fajr dua 2025"]))
        self.assertFalse(seo.on_topic("dua after fajr 2025", known))


class NonLatin(unittest.TestCase):
    """Finding 4: the model misspells Arabic it types again ("تشرح صدورنا" -> "تشرف صدورنا")."""

    RAW: ClassVar[dict] = {"titles": ["دعاء ليلة أول جمعة محرم"],
           "description": "دعاء ليلة أول جمعة محرم: اللهم في ليلة أول جمعة.\n\nاللهم نسألك تشفي مرضانا وتشرف صَدْرَانَا.\n\nما الذي يُقال في هذه الليلة؟",
           "tags": ["دعاء ليلة أول جمعة محرم", "دعاء مُحَرَّم"], "hashtags": ["دعاء"]}

    def test_the_description_quotes_the_narration_as_transcribed(self):
        b = brief(AR, "ar")
        with answers(self.RAW):
            out = seo.write(b, plan("دعاء ليلة أول جمعة محرم"), None, "Arabic", ["title", "description", "tags"])
        first, body, ask = out["description"].split("\n\n")
        self.assertEqual(body, b["text"])
        self.assertNotIn("تشرف", out["description"])
        self.assertEqual(first, "دعاء ليلة أول جمعة محرم.")  # the opening words are not said twice
        self.assertTrue(ask.endswith("؟"))

    def test_the_first_line_does_not_retype_the_narration(self):
        ur = "اے اللہ ہمارے گناہ معاف فرما ہمارے دلوں کو سکون عطا فرما ہماری مشکلات آسان فرما آمین"
        raw = {"description": "دعا گناہ معاف کرے۔ اللہ ہمارے گناہ معاف فرما، ہمارے دلوں کو سکون عطا فرما، ہماری مشکلات آسان فرما آمین۔\n\nکیا آپ یہ دعا کہتے ہیں؟"}
        with answers(raw):
            out = seo.write(brief(ur, "ur"), plan("دعا گناہ معاف"), None, "Urdu", ["description"])
        self.assertEqual(out["description"].split("\n\n"), ["دعا گناہ معاف کرے۔", ur, "کیا آپ یہ دعا کہتے ہیں؟"])  # "۔" ends a sentence
        raw = {"description": "اے اللہ ہمارے گناہ معاف فرما ہمارے دلوں کو سکون عطا فرما۔\n\nکیا آپ یہ دعا کہتے ہیں؟"}
        with answers(raw):
            out = seo.write(brief(ur, "ur"), plan("دعا گناہ معاف"), None, "Urdu", ["description"])
        self.assertEqual(out["description"].split("\n\n"), ["دعا گناہ معاف", ur, "کیا آپ یہ دعا کہتے ہیں؟"])  # the main phrase leads
        short = {"title": "دعا گناہ معاف", "description": out["description"], "tags": [], "hashtags": [], "strategy": plan("دعا گناہ معاف")}
        passing = {c["id"]: c["ok"] for c in seo.checks(short, 24, [], ur)}
        self.assertTrue(passing["desc_first"] and passing["desc_len"])  # short, but the whole narration is there

    def test_a_word_in_a_third_script_is_taken_out(self):
        self.assertEqual(seo.own_letters("دلوں کو سکون عطا فرما دुआ", "Urdu"), "دلوں کو سکون عطا فرما")
        self.assertEqual(seo.own_letters("دعاء Fajr بعد الصلاة", "Arabic"), "دعاء Fajr بعد الصلاة")   # Latin is fine
        self.assertEqual(seo.own_letters("Dua After Fajr: علما نافعا", "English"), "Dua After Fajr: علما نافعا")
        ur = "اے اللہ ہمارے دلوں کو سکون عطا فرما"
        with answers({"titles": ["دلوں کو سکون عطا فرما دुआ"], "tags": ["سکون دुआ", "دلوں کو سکون"], "hashtags": ["सुकून"]}):
            out = seo.write(brief(ur, "ur"), plan("دلوں کو سکون"), None, "Urdu", ["title", "tags"], {"description": ur})
        self.assertEqual(out["titles"], ["دلوں کو سکون عطا فرما"])
        self.assertNotIn("सुकून", out["hashtags"])
        self.assertFalse(any("दुआ" in t for t in out["tags"]))

    def test_vowel_marks_the_model_adds_are_removed(self):
        with answers(self.RAW):
            out = seo.write(brief(AR, "ar"), plan("دعاء ليلة أول جمعة محرم"), None, "Arabic", ["title", "description", "tags"])
        text = " ".join([*out["titles"], out["description"], *out["tags"], *out["hashtags"]])
        self.assertIsNone(seo.MARKS.search(text))
        self.assertIn("دعاء محرم", out["tags"])

    def test_latin_narrations_and_translations_are_still_written_by_the_model(self):
        self.assertFalse(seo.quotes_narration(brief(EN), "English", ""))
        self.assertFalse(seo.quotes_narration(brief(AR, "ar"), "English", ""))      # a translation
        self.assertFalse(seo.quotes_narration(brief(AR, "ar"), "Arabic", "shorter"))  # the creator asked for something
        self.assertFalse(seo.quotes_narration(brief(AR * 8, "ar"), "Arabic", ""))    # too long to quote whole
        self.assertTrue(seo.quotes_narration(brief(AR, "ar"), "Arabic", ""))

    def test_a_misspelled_chapter_name_becomes_the_transcripts_own_words(self):
        segs = [{"start": 0, "end": 10, "text": "اللهم في ليلة أول جمعة من شهر محرم"},
                {"start": 10, "end": 20, "text": "نسألك أن تشفي جميع مرضانا وترحم موتانا"},
                {"start": 20, "end": 30, "text": "واستجابة لكل دعاء اللهم آمين"}]
        b = brief(" ".join(s["text"] for s in segs), "ar", 30, segments=segs)
        slots = b["chapters"]
        self.assertEqual(len(slots), 3)
        with mock.patch.object(seo, "name_chapters", return_value=["x", "y", "وستجابة لكل دعاء"]):
            names = seo.chapter_names(slots, ["ليلة أول جمعة", "Requesting Healing", "وستجابة لكل دعاء"], "Arabic", "دعاء", b)
        self.assertEqual(names[0], "ليلة أول جمعة")
        self.assertEqual(names[1], seo.chapter_title(segs[1]["text"]))  # was English
        self.assertEqual(names[2], seo.chapter_title(segs[2]["text"]))  # was misspelled
        for n in names:
            self.assertTrue(seo.typed_right(n, b, "Arabic"))

    def test_no_chapters_rather_than_a_wrong_name(self):
        b = brief(AR, "ar", 30)  # one long sentence: nothing opens the later parts
        with mock.patch.object(seo, "name_chapters", return_value=["Healing", "Mercy", "Amen"]):
            names = seo.chapter_names(b["chapters"], ["Healing", "Mercy", "Amen"], "Arabic", "دعاء", b)
        self.assertIn("", names)
        self.assertEqual(seo.with_chapters("x", b["chapters"], names), "x")

    def test_a_misspelled_thumbnail_text_is_not_offered(self):
        b = brief(AR, "ar")
        s = {"title": "دعاء ليلة أول جمعة محرم", "strategy": plan("دعاء ليلة أول جمعة محرم")}
        out = seo.thumbnail_clean(["وتشرف صدورنا", "تشرح صُدورنا", "شهر محرم"], b, "Arabic", s)
        self.assertNotIn("وتشرف صدورنا", out)
        self.assertIn("تشرح صدورنا", out)  # spelled as said, the guessed vowel mark removed
        self.assertIn("دعاء ليلة أول جمعة محرم", out)  # the main phrase is offered too
        self.assertEqual(seo.thumbnail_clean(["Say This After Fajr"], brief(EN), "English", {}), ["Say This After Fajr"])
        english = {"strategy": plan("dua after fajr")}  # nothing usable from the model: the main phrase fills in
        self.assertEqual(seo.thumbnail_clean(["An Amazing Must Watch Reminder"], brief(EN), "English", english), ["dua after fajr"])


class Titles(unittest.TestCase):
    """Findings 5, 11, 15: the first title was used whatever it was; titles repeated across reels; headline case."""

    def test_the_title_that_meets_the_rules_comes_first(self):
        titles = ["A Morning Reminder You Should Not Miss Today", "Dua After Fajr for Beneficial Knowledge"]
        self.assertEqual(seo.rank_titles(titles, plan("dua after fajr"), None, [])[0], titles[1])

    def test_another_reels_title_is_not_used_again(self):
        titles = ["Dua After Fajr for Knowledge", "Dua After Fajr: What the Prophet Taught"]
        self.assertEqual(seo.rank_titles(titles, plan("dua after fajr"), None, ["Dua after Fajr for knowledge"])[0], titles[1])
        checks = {c["id"]: c["ok"] for c in seo.checks({"title": titles[0], "strategy": plan("dua after fajr")}, None, ["Dua after Fajr for knowledge"])}
        self.assertFalse(checks["title_unique"])

    def test_the_writer_is_shown_the_other_titles(self):
        prompts = []
        raw = {"titles": ["Dua After Fajr"]}
        with mock.patch.object(seo, "_ask", side_effect=lambda p, *a, **k: prompts.append(p) or raw):
            seo.write(brief(EN), plan("dua after fajr"), None, "English", ["title"], taken=["Dua After Fajr for Knowledge"])
        self.assertIn("- Dua After Fajr for Knowledge", prompts[0])

    def test_when_every_option_is_too_long_a_shorter_one_is_made(self):
        long = "Good Days After Hard Days: Allah Opens Door When You Think There’s No Way Out"
        self.assertEqual(seo.shorten_title(long), "Good Days After Hard Days")
        self.assertEqual(seo.shorten_title("Why You Should Always Trust Allah With Everything You Have Even When You Lose It All Today"),
                         "Why You Should Always Trust Allah With Everything You Have Even")
        with answers({"titles": [long]}):
            out = seo.write(brief(EN), plan("good days after hard days"), None, "English", ["title"])
        self.assertEqual(out["titles"], ["Good Days After Hard Days", long])
        with answers({"titles": ["Dua After Fajr for Knowledge", long]}):  # one fits: nothing is made up
            self.assertEqual(len(seo.write(brief(EN), plan("dua after fajr"), None, "English", ["title"])["titles"]), 2)

    def test_headline_case_for_english_only(self):
        self.assertEqual(seo.headline("Good days after hard days: Allah opens doors", True), "Good Days After Hard Days: Allah Opens Doors")
        self.assertEqual(seo.headline("Pourquoi faire confiance à Allah", False), "Pourquoi faire confiance à Allah")


class Repair(unittest.TestCase):
    """Finding 6: a result that failed its rules was only reported."""

    B = brief(EN)
    PLAN = plan("dua after fajr", keyword_source="search")
    GOOD = ("Dua after Fajr: ask Allah for beneficial knowledge, pure provision and accepted deeds.\n\nThe Prophet taught "
            "us to say it once the Fajr prayer is finished. It asks for knowledge that helps, provision that is pure "
            "and deeds that are accepted.\n\nWhich dua do you say after Fajr?")
    FIRST: ClassVar[dict] = {"title": "A Morning Reminder You Should Hear", "titles": ["A Morning Reminder You Should Hear"], "description": "Short.",
             "tags": ["dua after fajr", "fajr dua", "fajr prayer dua", "beneficial knowledge", "dua"], "hashtags": ["dua", "fajr", "fajrdua"]}

    def run_with(self, writer):
        calls = []

        def fake(b, s, r, lang, parts, current=None, instruction="", taken=None, **kw):
            calls.append((parts, instruction))
            return writer(parts)

        with mock.patch.object(seo, "write", side_effect=fake):
            return seo.repair(self.B, self.PLAN, None, "English", dict(self.FIRST), [], []), calls

    def test_a_failing_part_is_written_again_and_kept_when_it_passes(self):
        out, calls = self.run_with(lambda parts: {"titles": ["Dua After Fajr for Beneficial Knowledge"]} if parts == ["title"] else {"description": self.GOOD})
        self.assertEqual([c[0] for c in calls], [["title"], ["description"]])
        self.assertIn('"dua after fajr"', calls[0][1])  # it asks for exactly what failed
        self.assertEqual((out["title"], out["description"]), ("Dua After Fajr for Beneficial Knowledge", self.GOOD))

    def test_a_rewrite_that_is_no_better_is_not_kept(self):
        out, _ = self.run_with(lambda parts: {"titles": ["Still Nothing About It"]} if parts == ["title"] else {"description": "Tiny."})
        self.assertEqual((out["title"], out["description"]), (self.FIRST["title"], "Short."))

    def test_nothing_extra_runs_when_the_first_result_is_fine(self):
        fine = {**self.FIRST, "title": "Dua After Fajr for Beneficial Knowledge", "description": self.GOOD}
        with mock.patch.object(seo, "write") as write:
            seo.repair(self.B, self.PLAN, None, "English", fine, [], [])
        write.assert_not_called()


class Hashtags(unittest.TestCase):
    """Finding 7: hashtags were whole sentences joined together."""

    def test_only_topics_of_one_to_three_words(self):
        out = seo.connect({"titles": ["Dua After Fajr Prayer for Knowledge"], "description": "Dua after Fajr prayer.",
                           "tags": ["dua after fajr prayer", "fajr dua", "dua after fajr", "salat al fajr dua"],
                           "hashtags": ["duaafterfajrprayer", "fajrdua", "viral"]}, plan("dua after fajr prayer"))
        self.assertNotIn("duaafterfajrprayer", out["hashtags"])
        self.assertNotIn("viral", out["hashtags"])
        self.assertGreaterEqual(len(out["hashtags"]), 3)

    def test_filled_from_named_things_not_from_filler_words(self):
        s = plan("good days after hard days", entities=["Allah Almighty"], keyword_alt="allah opens doors")
        out = seo.connect({"titles": ["Allah Opens Doors After Hard Days"], "description": "Good days come. Allah Almighty opens doors.",
                           "tags": ["good days after hard days", "good days will come after hard times"],
                           "hashtags": ["gooddaysafterharddays"]}, s)
        self.assertEqual(out["hashtags"][:2], ["AllahAlmighty", "allahopensdoors"])


class Research(unittest.TestCase):
    """Finding 8: the lookup gave up on a long phrase nobody types."""

    def test_a_silent_seed_is_tried_again_with_fewer_words(self):
        asked = []

        def suggest(q, youtube, hl):
            asked.append(q)
            return ["دعاء للراحة النفسية"] if q == "دعاء للراحة" else []

        s = plan("دعاء للراحة في كل خطوات الحياة")
        with mock.patch.object(seo, "_suggest", side_effect=suggest):
            r = seo.research(s, brief("اللهم إني تركت كل الأشياء بين يديك", "ar"), "ar")
        self.assertIn("دعاء للراحة", asked)
        self.assertNotIn("دعاء للراحة في", asked)  # never ends on a hanging word
        self.assertTrue(r["ok"])
        self.assertEqual([q["text"] for q in r["queries"]], ["دعاء للراحة النفسية"])

    def test_no_answer_is_not_the_same_as_no_suggestions(self):
        with mock.patch.object(seo, "_suggest", return_value=None):
            self.assertFalse(seo.research(plan("dua after fajr"), brief(EN), "en")["ok"])
        with mock.patch.object(seo, "_suggest", return_value=[]):
            self.assertTrue(seo.research(plan("dua after fajr"), brief(EN), "en")["ok"])


class Context(unittest.TestCase):
    """Finding 9: a prompt longer than the context window lost its start (the narration) without a word."""

    def test_the_window_grows_with_the_prompt(self):
        self.assertEqual(seo.context_for("a" * 5000, 1600), 4096)                 # a short English reel
        self.assertEqual(seo.context_for("a" * 4760 + "ب" * 851, 1600), 4096)      # a 25 s Urdu reel, as measured
        self.assertGreater(seo.context_for("a" * 5000 + "ب" * 5400, 1600), 8192)   # a long Arabic narration
        self.assertLessEqual(seo.context_for("ب" * 100000, 1600), 16384)

    def test_the_request_carries_it(self):
        with mock.patch.object(seo, "_chat", return_value=({}, {})) as chat:
            seo._ask("ب" * 6000, {}, 0.3, 1600)
        self.assertGreaterEqual(chat.call_args.kwargs["num_ctx"], 8192)


class Cleanup(unittest.TestCase):
    """Findings 10, 12, 13, 14: wrong-language chapter names, list lines, repeated paragraphs, filler tags, file names."""

    def test_a_line_that_is_a_list_of_keywords_goes(self):
        text = "Good days come after hard days.\n\nAllah Almighty. Mosque. Sunrise. Storm. Mountain. Fajr. Dua.\n\nWhich day was yours?"
        self.assertNotIn("Mosque", seo.deslop(text))
        self.assertIn("Talk to Him", seo.deslop("First line.\n\nTalk to Him. Thank Him. He wants to hear you."))
        self.assertFalse(seo.keyword_list("اللهم ارزقني، واشفني، وارحمني، واهدني"))  # short clauses of a dua are sentences

    def test_a_short_line_with_nothing_new_goes(self):
        text = ("Good days will come after hard days. Allah Almighty suddenly opens doors. Tomorrow, you will even forget what happened.\n\n"
                "Allah Almighty opens doors after hard days.\n\nYou are not broken. Keep going.\n\nYou will forget it tomorrow.\n\n"
                "What will Allah open for you after your hardest day?")
        out = seo.deslop(text)
        self.assertNotIn("Allah Almighty opens doors after hard days.", out)
        self.assertNotIn("You will forget it tomorrow.", out)
        self.assertIn("You are not broken. Keep going.", out)  # says something new
        self.assertTrue(out.endswith("your hardest day?"))      # the question stays, whatever its words
        tail = ("Good days will always come after difficult days.\n\nAllah Almighty suddenly opens doors. If you are going through that "
                "today, don’t worry. Allah opens doors after hard days. Allah opens doors after suffering.\n\nWhich day will be your good day?")
        self.assertEqual(seo.deslop(tail).split("\n\n")[1], "Allah Almighty suddenly opens doors. If you are going through that today, don’t worry.")

    def test_the_narration_pasted_a_second_time_goes(self):
        line = "O Allah heal our sick and have mercy on our dead and open our hearts and make our affairs easy on this Friday."
        out = seo.deslop(f"Dua for the first Friday.\n\n{line}\n\n{line.replace('this Friday', 'this blessed Friday')}\n\nWhat do you ask for?")
        self.assertEqual(out.count("heal our sick"), 1)

    def test_an_english_chapter_name_under_arabic_text_is_wrong(self):
        self.assertTrue(seo.wrong_script("Requesting Healing and Mercy", "Arabic"))
        self.assertFalse(seo.wrong_script("الشفاء والرحمة", "Arabic"))
        self.assertFalse(seo.wrong_script("When to say it", "English"))

    def test_one_word_tags_only_when_people_search_the_word(self):
        raw = {"tags": ["dua after fajr", "dua", "fajr", "knowledge", "provision"], "hashtags": ["dua"]}
        with answers(raw):
            out = seo.write(brief(EN), plan("dua after fajr"), None, "English", ["tags"], {"title": "Dua After Fajr", "description": EN})
        self.assertEqual(out["tags"], ["dua after fajr", "dua", "fajr"])

    def test_file_numbers_are_not_sent_as_the_reels_name(self):
        self.assertEqual(seo.reel_name("[73K_views][1005542272324459]"), "")
        self.assertEqual(seo.reel_name("Trust Allah ✨💚 [1066227280538925593]"), "Trust Allah")

    def test_few_good_tags_pass_the_check(self):
        s = {"title": "Dua After Fajr", "description": "x", "tags": ["dua after fajr", "fajr dua", "dua", "fajr", "fajar ki dua"],
             "hashtags": [], "strategy": plan("dua after fajr")}
        self.assertTrue({c["id"]: c["ok"] for c in seo.checks(s)}["tags"])


class Checklist(unittest.TestCase):
    """Finding 16: the checklist judged a tag without the narration, and disagreed with the writer."""

    def test_a_tag_is_judged_with_the_narration(self):
        s = {"title": "Trust Allah for Everything", "description": "Trust Allah.", "tags": ["allah hears you cry"], "hashtags": [],
             "strategy": plan("trust allah for everything", secondary_keywords=["allah knows your pain"])}
        said = "he wants to hear it from you so cry to him tell Allah"
        fit = lambda text: {c["id"]: c["ok"] for c in seo.checks(s, None, None, text)}["tags_fit"]
        self.assertTrue(fit(said))
        self.assertFalse(fit("a narration about something else entirely"))


class Rules(unittest.TestCase):
    """SEO written with older rules is found again, so a fix reaches the reels made before it."""

    def test_older_results_are_outdated(self):
        self.assertTrue(seo.outdated({"title": "T", "strategy": {"primary_keyword": "x"}}))                  # before versions
        self.assertTrue(seo.outdated({"title": "T", "strategy": {"rules": store.SEO_RULES - 1}}))
        self.assertFalse(seo.outdated({"title": "T", "strategy": {"rules": store.SEO_RULES}}))
        self.assertFalse(seo.outdated(None))
        self.assertEqual(seo.checks({"title": "T", "strategy": {"primary_keyword": "x"}})[0]["id"], "rules")

    def test_a_full_run_is_saved_with_todays_rules(self):
        strategy = {"topic": "t", "intent": "reminder", "audience": "a", "vibe": "calm", "primary_keyword": "dua after fajr",
                    "secondary_keywords": ["fajr dua"], "entities": ["Fajr prayer"], "questions": [], "search_seeds": ["fajr dua"]}
        written = {"titles": ["Dua After Fajr for Beneficial Knowledge"], "description": Repair.GOOD,
                   "tags": ["dua after fajr", "fajr dua", "fajr prayer dua", "dua", "fajr"], "hashtags": ["dua", "fajr", "fajrdua"]}
        saved = {}
        project = {"id": 1, "name": "", "duration": 20, "language": "en",
                   "transcript": {"language": "en", "segments": [{"start": 0, "end": 20, "text": EN}]}}
        reviewed = {"verdicts": [], "off_topic_tags": []}
        with answers(strategy, written, reviewed), mock.patch.object(seo, "_suggest", return_value=["dua after fajr", "fajr dua"]), \
                mock.patch.object(store, "seo_get", return_value=None), mock.patch.object(store, "seo_titles", return_value=[]), \
                mock.patch.object(store, "seo_save", side_effect=lambda pid, s: saved.update(s) or s):
            seo.run(project)
        self.assertEqual(saved["strategy"]["rules"], store.SEO_RULES)
        self.assertEqual([c["step"] for c in saved["strategy"]["checkpoints"]], ["Plan", "Real searches", "Rules", "Review"])
        self.assertTrue(all(c["ok"] for c in saved["strategy"]["checkpoints"]))
        self.assertEqual(saved["strategy"]["keyword_source"], "search")
        self.assertFalse(seo.outdated(saved))
        self.assertEqual(saved["title"], "Dua After Fajr for Beneficial Knowledge")
        failing = [c["id"] for c in seo.checks(saved, 20, [], EN) if not c["ok"]]
        self.assertEqual(failing, [])


if __name__ == "__main__":
    unittest.main()
