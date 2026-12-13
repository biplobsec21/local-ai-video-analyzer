"""Footage for a line by what it says and how it feels (app/reelgen/matcher.py). No model, no library: the model's
answer is canned and the library is a handful of made-up videos.

    uv run python -m unittest discover -s tests -v
"""

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="matcher-tests-"))  # never the real library

from app.reelgen import matcher


def video(vid: int, category: str, subcategory: str, tags: str, atmosphere: str, time: str = "daytime") -> dict:
    w = matcher.words
    return {"id": vid, "file_path": __file__, "file_name": f"{vid}.mp4", "duration_sec": 20, "width": 1080, "height": 1920,
            "category": category, "subcategory": subcategory, "scene": subcategory, "description": "", "time": time,
            "moods": frozenset(x for a in atmosphere.split() for x in w(a)),
            "fields": {"category": [w(category)], "subcategory": [w(subcategory)], "scene": [w(subcategory)], "description": [],
                       "suggested": [w(t) for t in tags.split(",")], "object": [], "atmosphere": [w(a) for a in atmosphere.split()]}}


LIBRARY = [
    video(1, "nature", "mountain_sunrise", "sunrise,mountain,sky", "peaceful serene bright"),
    video(2, "nature", "storm_coast", "storm,sea,waves", "dramatic moody stormy"),
    video(3, "nature", "night_rain", "rain,street,night", "moody cold rainy", "night"),
    video(4, "nature", "flower_field", "flowers,field,spring", "vibrant colorful playful"),
    video(5, "religion", "mosque_interior", "mosque,prayer,dome", "sacred solemn peaceful"),
    video(6, "nature", "forest_stream", "forest,stream,trees", "peaceful calm serene"),
    video(7, "nature", "sunrise_festival", "sunrise,crowd,festival", "energetic celebratory"),
    video(8, "nature", "forest_stream", "forest,stream,trees", "peaceful calm serene"),  # just like 6
]


class Library(unittest.TestCase):
    def setUp(self):
        index = matcher.INDEX
        self._saved = (index.videos, index.postings, index.refresh)
        index.videos = {v["id"]: v for v in LIBRARY}
        index.postings = {}
        for v in LIBRARY:
            for phrases in v["fields"].values():
                for phrase in phrases:
                    for word in phrase:
                        index.postings.setdefault(word, set()).add(v["id"])
        index.refresh = lambda: None
        self.addCleanup(self._restore)

    def _restore(self):
        matcher.INDEX.videos, matcher.INDEX.postings, matcher.INDEX.refresh = self._saved

    def top(self, info: dict, seed: int = 0) -> list[int]:
        return [r["video_id"] for r in matcher.rank(info, "9:16", 5, seed=seed)]


class Mood(Library):
    def test_the_mood_decides_between_clips_of_the_same_subject(self):
        calm = self.top({"keywords": ["sunrise"], "mood": "hopeful"})
        self.assertEqual(calm[0], 1)  # the bright, peaceful sunrise, not the festival
        joyful = self.top({"keywords": ["sunrise"], "mood": "joyful"})
        self.assertEqual(joyful[0], 7)

    def test_a_clip_of_the_opposite_mood_loses_points(self):
        ranked = {r["video_id"]: r["score"] for r in matcher.rank({"keywords": ["flowers"], "mood": "heavy"}, "9:16", 5)}
        plain = {r["video_id"]: r["score"] for r in matcher.rank({"keywords": ["flowers"]}, "9:16", 5)}
        self.assertLess(ranked[4], plain[4] - 1)  # vibrant, playful flowers under a heavy line

    def test_clips_of_the_mood_fill_in_when_no_keyword_matches(self):
        ranked = matcher.rank({"keywords": ["broken bridge", "sad face"], "mood": "heavy"}, "9:16", 5)
        ids = [r["video_id"] for r in ranked]
        self.assertEqual(set(ids[:2]), {2, 3})  # the storm and the night rain: nothing shows a bridge or a face
        self.assertIn("heavy mood", ranked[0]["matched"])
        self.assertEqual(self.top({"keywords": ["broken bridge", "sad face"]}), [])  # without a mood: nothing at all

    def test_what_the_line_names_still_comes_first(self):
        self.assertEqual(self.top({"keywords": ["mosque", "prayer"], "mood": "heavy", "category": "religion"})[0], 5)

    def test_the_narrations_tone_holds_the_reel_together(self):
        no_tone = {r["video_id"]: r["score"] for r in matcher.rank({"keywords": ["forest", "mosque"], "mood": "calm"}, "9:16", 5)}
        toned = {r["video_id"]: r["score"] for r in matcher.rank({"keywords": ["forest", "mosque"], "mood": "calm", "tone": "devotional"}, "9:16", 5)}
        self.assertAlmostEqual(toned[5] - no_tone[5], matcher.TONE_BONUS, places=2)
        self.assertAlmostEqual(toned[6], no_tone[6], places=2)

    def test_a_clip_against_the_narrations_tone_loses_points(self):
        festival, info = LIBRARY[6], {"keywords": ["sunrise"], "mood": "awe"}  # energetic, celebratory: not awe either
        self.assertEqual(matcher.mood_fit(festival, {**info, "tone": "devotional"})[0] - matcher.mood_fit(festival, info)[0],
                         -matcher.TONE_CLASH)

    def test_old_reels_without_a_mood_rank_as_before(self):
        self.assertEqual(self.top({"keywords": ["storm"], "category": "nature"})[0], 2)
        self.assertEqual(matcher.mood_fit(LIBRARY[0], {"keywords": ["x"]}), (0.0, False))

    def test_every_mood_is_one_the_model_can_choose_and_has_atmospheres(self):
        self.assertEqual(matcher.KEYWORD_SCHEMA["properties"]["tone"]["enum"], list(matcher.MOODS))
        for name, m in matcher.MOODS.items():
            self.assertTrue(m["words"] and m["scenery"] and m["guide"], name)
            self.assertFalse(m["words"] & m["clash"], name)


class Variety(Library):
    def test_a_reel_does_not_reuse_a_clip_while_others_fit(self):
        info = {"keywords": ["sunrise", "forest", "storm", "rain"], "mood": "calm"}
        ranked = {i: matcher.rank(info, "9:16", 5, seed=i) for i in range(4)}
        picks = matcher.pick(ranked, 4, {})
        self.assertEqual(len(set(picks.values())), 4)

    def test_lines_of_one_mood_do_not_all_start_with_the_same_clip(self):
        info = {"keywords": ["nothing here"], "mood": "calm"}
        firsts = {self.top(info, seed=seed)[0] for seed in range(40)}
        self.assertGreater(len(firsts), 1)


class Prompt(Library):
    def test_the_model_is_told_what_the_library_has(self):
        text = matcher.library_words()
        self.assertIn("nature (7 videos)", text)
        for word in ("sunrise", "forest"):  # what at least two videos show
            self.assertIn(word, text)
        self.assertNotIn("peaceful", text)  # a mood, not something to show

    def test_mood_and_tone_come_back_with_the_keywords(self):
        raw = {"tone": "hopeful", "segments": [{"index": 0, "mood": "heavy", "keywords": ["Storm", "storm", "rain"], "category": "nature"},
                                                 {"index": 1, "mood": "nonsense", "keywords": ["sunrise"], "category": "nature"}]}
        with mock.patch.object(matcher.seo, "_chat", return_value=(raw, {})) as chat:
            out = matcher.keywords([{"text": "The days when we were broken."}, {"text": "Then relief comes to you."}])
        self.assertEqual(out[0], {"keywords": ["storm", "rain"], "category": "nature", "mood": "heavy", "tone": "hopeful"})
        self.assertEqual((out[1]["mood"], out[1]["tone"]), ("hopeful", "hopeful"))  # an unknown mood: the narration's tone
        prompt = chat.call_args.args[1]
        self.assertIn("heavy: hardship", prompt)
        self.assertIn("nature (7 videos)", prompt)

    def test_a_line_of_two_or_three_words_keeps_the_narrations_tone(self):
        raw = {"tone": "devotional", "segments": [{"index": 0, "mood": "urgent", "keywords": ["city"], "category": "city"},
                                                    {"index": 1, "mood": "heavy", "keywords": ["rain"], "category": "nature"}]}
        with mock.patch.object(matcher.seo, "_chat", return_value=(raw, {})):
            out = matcher.keywords([{"text": "Ease our affairs"}, {"text": "The days when we thought we were broken."}])
        self.assertEqual((out[0]["mood"], out[1]["mood"]), ("devotional", "heavy"))

    def test_a_line_the_model_left_out_is_asked_again(self):
        first = {"tone": "calm", "segments": [{"index": 0, "mood": "calm", "keywords": ["forest"], "category": "nature"}]}
        second = {"tone": "calm", "segments": [{"index": 1, "mood": "awe", "keywords": ["mountain"], "category": "nature"}]}
        with mock.patch.object(matcher.seo, "_chat", side_effect=[(first, {}), (second, {})]) as chat:
            out = matcher.keywords([{"text": "The forest is quiet today."}, {"text": "Look at the mountains above."}])
        self.assertEqual(chat.call_count, 2)
        self.assertEqual((out[1]["keywords"], out[1]["mood"], out[1]["tone"]), (["mountain"], "awe", "calm"))

    def test_a_line_never_answered_gets_its_own_words_and_the_tone(self):
        only = {"tone": "devotional", "segments": [{"index": 0, "mood": "devotional", "keywords": ["mosque"], "category": "religion"}]}
        with mock.patch.object(matcher.seo, "_chat", side_effect=[(only, {}), ({"tone": "calm", "segments": []}, {})]):
            out = matcher.keywords([{"text": "One."}, {"text": "We worship one God."}])
        self.assertEqual((out[1]["mood"], out[1]["category"]), ("devotional", None))
        self.assertIn("worship", out[1]["keywords"])


if __name__ == "__main__":
    unittest.main()
