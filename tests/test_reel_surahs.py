"""Tests for the surah names (app/reelgen/surahs.py) and their use in the SEO review: a surah misheard in the transcript
("Surah Al-Ma'arish", reel 229) is put right; a surah in any usual spelling is left as written.

    uv run python -m unittest tests.test_reel_surahs -v
"""

import os
import tempfile
import unittest
from typing import ClassVar

os.environ["ANALYZER_DATA_DIR"] = tempfile.mkdtemp(prefix="surah-tests-")  # never the real library

from app.reelgen import seo, surahs


class Names(unittest.TestCase):
    def test_there_are_114(self):
        self.assertEqual(len(set(surahs.NAMES)), 114)

    def test_usual_spellings_are_the_surah(self):
        for name, surah in (("Yaseen", "Ya-Sin"), ("Fatiha", "Al-Fatihah"), ("Al Fatihah", "Al-Fatihah"),
                            ("Baqara", "Al-Baqarah"), ("Kahaf", "Al-Kahf"), ("Al-Muminoon", "Al-Mu'minun"),
                            ("Hood", "Hud"), ("Nisaa", "An-Nisa"), ("Tabarak", "Al-Mulk"), ("Ma'arij", "Al-Ma'arij")):
            self.assertEqual(surahs.known(name), surah, name)
            self.assertIsNone(surahs.misheard(name), name)

    def test_a_misheard_name_is_the_surah_it_sounds_like(self):
        self.assertEqual(surahs.misheard("Al-Ma'arish"), "Al-Ma'arij")
        self.assertEqual(surahs.misheard("Zilzal"), "Az-Zalzalah")

    def test_two_real_names_that_look_alike_are_both_left(self):
        for name in ("Al-Falaq", "Al-Alaq", "An-Nas", "An-Nasr"):
            self.assertIsNone(surahs.misheard(name), name)

    def test_a_word_that_is_no_surah_is_left(self):
        self.assertIsNone(surahs.misheard("Prayer"))
        self.assertEqual(surahs.wrong_names("the surah of love and the Surah for prayer"), [])

    def test_put_right_in_text_tags_and_hashtags(self):
        text = "Verses from Surah Al-Ma'arish. #surahalmaarish and Surah Yaseen"
        self.assertEqual(surahs.put_right(text, surahs.wrong_names(text)),
                         "Verses from Surah Al-Ma'arij. #surahalmaarij and Surah Yaseen")


class InTheSeo(unittest.TestCase):
    SEO: ClassVar[dict] = {"title": "Prayer for Anxiety: Surah Al-Ma'arish", "titles": ["Prayer for Anxiety: Surah Al-Ma'arish"],
           "description": "Prayer for anxiety, from Surah Al-Ma'arish.", "tags": ["surah al-ma'arish", "prayer"],
           "hashtags": ["surahalmaarish"]}

    def test_the_review_step_puts_it_right(self):
        out, pairs = seo.fix_surahs(dict(self.SEO))
        self.assertEqual(out["title"], "Prayer for Anxiety: Surah Al-Ma'arij")
        self.assertEqual(out["tags"], ["surah al-ma'arij", "prayer"])
        self.assertEqual(out["hashtags"], ["surahalmaarij"])
        self.assertTrue(pairs)

    def test_the_checklist_flags_it(self):
        b = seo.brief({"name": "", "duration": 30, "language": "en",
                       "transcript": {"language": "en", "segments": [{"start": 0, "end": 30, "text": "Man was created anxious."}]}}, [])
        c = next(x for x in seo.checks(dict(self.SEO), 30, [], b=b) if x["id"] == "spelling")
        self.assertFalse(c["ok"])
        self.assertIn("Al-Ma'arij", c["tip"])

    def test_the_seo_reads_the_transcript_with_the_surah_named_right(self):
        b = seo.brief({"name": "", "duration": 30, "language": "en", "transcript": {"language": "en", "segments": [
            {"start": 0, "end": 30, "text": "Allah said in Surah Al-Ma'arish, the human being was created anxious."}]}}, [])
        self.assertIn("Surah Al-Ma'arij,", b["text"])

    def test_a_line_that_only_repeats_the_main_phrase_is_not_a_claim(self):
        lines = seo.claims({"title": "Prayer to Overcome Anxiety", "description": "Prayer to overcome anxiety.\n\n"
                            "Salat gives strength in hard times. What helps you?"}, "prayer to overcome anxiety")
        self.assertEqual(lines, ["Salat gives strength in hard times."])


if __name__ == "__main__":
    unittest.main()
