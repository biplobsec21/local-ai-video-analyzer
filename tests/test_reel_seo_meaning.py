"""Tests for the SEO's use of the meaning model (app/reelgen/closeness.py) and the note writer (seo.draft_about).

No Ollama: EmbeddingGemma is faked by a model that knows three subjects (covering faults, awrah, anxiety), so texts on
one subject are alike and texts on different ones are not. The text model's answers are canned.

    uv run python -m unittest tests.test_reel_seo_meaning -v
"""

import math
import os
import tempfile
import unittest
from array import array
from typing import ClassVar
from unittest import mock

import httpx

os.environ["ANALYZER_DATA_DIR"] = tempfile.mkdtemp(prefix="seo-meaning-tests-")  # never the real library

from app import config
from app.analyzer import AnalysisError
from app.reelgen import closeness, seo, store

SUBJECTS = [("cover", "fault", "sitr", "conceal"), ("awrah", "hijab", "dress"), ("anxi", "worr", "heart")]
COVER = ("Whoever covers a believer, Allah covers him on the Day of Judgement. Covering a believer means to "
         "conceal his faults and his sins, so when I tell you to cover, I do it for that reward.")


def fake_vector(text: str) -> array:
    """One number per subject (how many of its words appear) and a little of everything, made unit length."""
    t = text.split("query:")[-1].split("text:")[-1].lower()
    v = [sum(t.count(w) for w in words) for words in SUBJECTS] + [0.15]
    n = math.sqrt(sum(x * x for x in v))
    return array("f", [x / n for x in v] + [0.0] * (closeness.SIZE - len(v)))


def fake_embed(texts: list[str]) -> list[array]:
    return [fake_vector(t) for t in texts]


def brief(text: str = COVER, name: str = "") -> dict:
    return seo.brief({"name": name, "duration": 40, "language": "en",
                      "transcript": {"language": "en", "segments": [{"start": 0, "end": 40, "text": text}]}}, [])


def plan(kw: str) -> dict:
    return {"topic": "", "intent": "reminder", "audience": "", "vibe": "calm", "primary_keyword": kw,
            "secondary_keywords": [], "entities": [], "questions": [], "search_seeds": []}


class WithModel(unittest.TestCase):
    """The fake meaning model is on, with nothing remembered from another test."""

    def setUp(self):
        closeness._cache.clear()
        closeness._down_until = 0.0
        patches = [mock.patch.object(config, "SEO_MEANING", True), mock.patch.object(closeness, "_embed", side_effect=fake_embed)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)


class Searches(WithModel):
    def test_a_search_about_what_is_said_ranks_first(self):
        # Neither search uses a word of the narration, and both come up as often: only their meaning differs.
        with mock.patch.object(seo, "_suggest", return_value=["rules of awrah", "sitr of a brother"]):
            r = seo.research(plan("sitr"), brief(), "en")
        texts = [q["text"] for q in r["queries"]]
        self.assertEqual(texts[0], "sitr of a brother")
        near = {q["text"]: q["near"] for q in r["queries"]}
        self.assertGreater(near["sitr of a brother"], closeness.SAID_TO)
        self.assertLess(near["rules of awrah"], closeness.SAID_FROM)

    def test_without_the_model_searches_rank_by_words_as_before(self):
        with mock.patch.object(config, "SEO_MEANING", False), \
                mock.patch.object(seo, "_suggest", return_value=["rules of awrah", "sitr of a brother"]):
            r = seo.research(plan("sitr"), brief(), "en")
        self.assertTrue(all("near" not in q for q in r["queries"]))


class MainSearch(WithModel):
    """Reel 270: the video's own captions say "COVER YOUR AURA" over a talk about the awrah, the model planned "cover
    your aura", and "cover your aura islam" became the main search (aura: spiritual energy)."""

    TALK = "If you saw the awrah of your brother exposed, cover it. Allah covers whoever covers a believer."

    def b(self) -> dict:
        shown = [{"at": 19.4, "lines": ["COVER YOUR AURA,"]}]
        return {**brief(self.TALK), "shown": shown, "about": "Covering a believer's awrah in Islam, and why he tells others to cover"}

    def found(self, *queries: tuple[str, float]) -> dict:
        return {"ok": True, "seeds": [], "queries": [{"text": t, "youtube": True, "google": True, "hits": 2, "fit": 1.0,
                                                       "score": 5, "near": n} for t, n in queries]}

    def test_a_search_on_a_word_only_the_screen_shows_loses_to_one_said(self):
        r = self.found(("cover your aura islam", 0.544), ("cover awrah in islam", 0.561))
        out = seo.settle_keyword(plan("cover your aura to earn reward"), r, self.b())
        self.assertEqual(out["primary_keyword"], "cover awrah in islam")

    def test_a_search_far_below_the_closest_in_meaning_is_left_out(self):
        r = self.found(("cover your aura", 0.426), ("covering awrah hadith", 0.582))
        out = seo.settle_keyword(plan("cover your aura"), r, {**self.b(), "shown": []})
        self.assertEqual(out["keyword_source"], "model")  # not counted as a real search: the heaviest check fails

    def test_without_meaning_the_word_match_stands(self):
        r = self.found(("cover your aura", 0.426), ("covering awrah hadith", 0.582))
        for q in r["queries"]:
            del q["near"]
        out = seo.settle_keyword(plan("cover your aura"), r, {**self.b(), "shown": []})
        self.assertEqual(out["keyword_source"], "search")


class Titles(WithModel):
    def test_the_title_closest_to_what_is_said_comes_first(self):
        titles = ["Why Your Dress Matters in Islam", "Why I Tell You to Cover Up"]  # both 20-70 characters, no phrase
        self.assertEqual(seo.rank_titles(titles, plan(""), None, [], brief())[0], "Why I Tell You to Cover Up")

    def test_without_the_brief_the_order_is_the_rules_order(self):
        titles = ["Why Your Dress Matters in Islam", "Why I Tell You to Cover Up"]
        self.assertEqual(seo.rank_titles(titles, plan(""), None, [])[0], titles[0])

    def test_a_title_that_means_another_reels_title_ranks_lower(self):
        b = brief("When anxiety fills your heart and you worry, Allah tells the anxious heart what to do.")
        titles = ["What Allah Told the Anxious Heart to Do", "Allah's Answer for a Worried Heart Tonight"]
        taken = ["How Do You Overcome Anxiety? Allah Answers"]
        with mock.patch.object(closeness, "twins", return_value=[("How Do You Overcome Anxiety? Allah Answers", 0.9), None]):
            self.assertEqual(seo.rank_titles(titles, plan(""), None, taken, b)[0], titles[1])


class Check(WithModel):
    def test_a_title_that_says_the_same_in_other_words_fails(self):
        seo_ = {"title": "What Allah Told the Anxious Heart to Do", "description": "", "tags": [], "hashtags": []}
        others = ["How Do You Overcome Anxiety? Allah Answers", "Why I Tell You to Cover Up"]
        c = next(x for x in seo.checks(seo_, 40, others, b=brief()) if x["id"] == "title_unique")
        self.assertFalse(c["ok"])
        self.assertIn("in other words", c["tip"])
        self.assertIn("How Do You Overcome Anxiety? Allah Answers", c["tip"])

    def test_a_title_on_another_subject_passes(self):
        seo_ = {"title": "Why I Tell You to Cover Up", "description": "", "tags": [], "hashtags": []}
        c = next(x for x in seo.checks(seo_, 40, ["How Do You Overcome Anxiety? Allah Answers"], b=brief())
                 if x["id"] == "title_unique")
        self.assertTrue(c["ok"])

    def test_a_stopped_model_is_left_alone_for_a_while(self):
        with mock.patch.object(closeness, "_embed", side_effect=httpx.ConnectError("refused")) as call:
            self.assertIsNone(closeness.to_said(brief(), ["sitr"]))
            self.assertIsNone(closeness.to_said(brief(), ["awrah"]))
        self.assertEqual(call.call_count, 1)  # the second time it isn't asked at all
        self.assertFalse(closeness.enabled())

    def test_texts_are_sent_once(self):
        closeness.to_said(brief(), ["sitr of a brother"])
        first = closeness._embed.call_count  # the narration and the search
        closeness.to_said(brief(), ["sitr of a brother"])
        self.assertEqual(closeness._embed.call_count, first)


class Note(WithModel):
    PROJECT: ClassVar[dict] = {"id": 270, "name": "Why I Tell You to Cover Up", "source_name": "Abu Bakr Zoud - hh-cover-your-brother.mp4",
               "duration": 40, "language": "en",
               "transcript": {"language": "en", "segments": [{"start": 0, "end": 40, "text": COVER}]}}

    def draft(self, notes: list[str], others: list[str] | None = None):
        asked = []

        def ask(prompt, schema, temperature, num_predict):
            asked.append(prompt)
            return {"notes": notes}

        with mock.patch.object(seo, "_ask", side_effect=ask), mock.patch.object(seo.onscreen, "read", return_value=[]), \
                mock.patch.object(store, "about_notes", return_value=others or []):
            return seo.draft_about(self.PROJECT), asked[0]

    def test_the_draft_closest_to_what_is_said_comes_first(self):
        out, _ = self.draft(["Rules of awrah and dress for brothers and sisters, explained by Abu Bakr Zoud.",
                             "Covering the faults of others in Islam: Abu Bakr Zoud on why Allah covers whoever covers a believer."])
        self.assertTrue(out["about"].startswith("Covering the faults"))
        self.assertTrue(out["ranked"])
        self.assertEqual(len(out["options"]), 2)

    def test_the_prompt_names_the_speaker_from_the_file_name(self):
        _, prompt = self.draft(["Covering the faults of others in Islam."])
        self.assertIn("File name: Abu Bakr Zoud - hh-cover-your-brother", prompt)
        self.assertIn(COVER[:40], prompt)

    def test_your_own_notes_are_shown_as_examples_and_short_ones_left_out(self):
        mine = ["The speaker name is Dr. Billal philips",
                "Kun faya kun meaning: Abu Bakr Zoud explains the word Kun (Be) in Islam. Everything Allah creates comes from it."]
        _, prompt = self.draft(["Covering the faults of others in Islam."], mine)
        self.assertIn("Kun faya kun meaning", prompt)
        self.assertNotIn("Dr. Billal philips", prompt)

    def test_hype_emojis_and_hashtags_are_cleaned(self):
        out, _ = self.draft(["A powerful journey 🌙 into covering faults #Islam",
                             "Covering the faults of others: Allah covers whoever covers a believer."])
        self.assertNotIn("powerful", out["about"])
        self.assertTrue(all("#" not in n and "🌙" not in n for n in out["options"]))

    def test_without_a_transcript_nothing_is_written(self):
        with self.assertRaises(seo.NoTranscript), mock.patch.object(seo.onscreen, "read", return_value=[]):
            seo.draft_about({**self.PROJECT, "transcript": {"segments": []}})

    def test_an_empty_answer_is_an_error(self):
        with self.assertRaises(AnalysisError):
            self.draft(["", "ok"])

    def test_without_the_model_the_first_draft_is_used(self):
        with mock.patch.object(config, "SEO_MEANING", False):
            out, _ = self.draft(["Rules of awrah for brothers and sisters, explained.", "Covering the faults of others."])
        self.assertTrue(out["about"].startswith("Rules of awrah"))
        self.assertFalse(out["ranked"])


REEL_270 = ("If you saw the awrah of your brother exposed and you said to him, brother, your awrah is exposed, raise "
            "your pants, you enter under this hadith that whoever covers his brother, Allah will cover him. So this has "
            "nothing to do with you. This has everything to do with me and earning a reward.")
SCREEN = [{"at": 15.3, "lines": ["HIS AURA."]}, {"at": 19.4, "lines": ["COVER YOUR AURA,"]}]


def reel_270() -> dict:
    return {**brief(REEL_270), "shown": SCREEN, "chapters": []}  # no chapters: one model answer less to can


class Spelling(unittest.TestCase):
    """Checkpoint 4, without the model: the video's own captions misspell a word the narration says."""

    def test_a_word_only_the_screen_spells_that_way_is_found(self):
        self.assertEqual(seo.respelled_words("Cover Your Aura: Why It Is Rewarded", reel_270()), [("aura", "awrah")])

    def test_a_screen_word_that_is_not_like_a_said_word_is_left_alone(self):
        b = {**brief(REEL_270), "shown": [{"at": 1, "lines": ["SUBSCRIBE"]}]}
        self.assertEqual(seo.respelled_words("subscribe for more", b), [])

    def test_without_text_on_screen_nothing_is_respelled(self):
        self.assertEqual(seo.respelled_words("cover your aura", brief(REEL_270)), [])

    def test_the_fix_keeps_capitals_and_merges_tags(self):
        out = seo.fix_spelling({"title": "Cover Your Aura", "titles": ["Cover Your Aura", "Why Cover?"],
                                "description": "COVER YOUR AURA. Cover your aura for him.",
                                "tags": ["cover your aura", "cover your awrah"], "hashtags": ["coveryouraura"]},
                               [("aura", "awrah")])
        self.assertEqual(out["title"], "Cover Your Awrah")
        self.assertEqual(out["description"], "COVER YOUR AWRAH. Cover your awrah for him.")
        self.assertEqual(out["tags"], ["cover your awrah"])
        self.assertEqual(out["hashtags"], ["coveryourawrah"])

    def test_a_word_inside_another_is_not_touched(self):
        self.assertEqual(seo._respell("auras and aura", "aura", "awrah"), "auras and awrah")

    def test_the_checklist_flags_it(self):
        out = {"title": "Cover Your Aura", "description": "", "tags": [], "hashtags": []}
        c = next(x for x in seo.checks(out, 40, [], b=reel_270()) if x["id"] == "spelling")
        self.assertFalse(c["ok"])
        self.assertIn("awrah", c["tip"])


class PlanCheckpoint(WithModel):
    def test_a_main_phrase_spelled_like_the_screen_is_planned_again(self):
        first = {**plan("cover your aura"), "secondary_keywords": []}
        second = {**plan("cover awrah hadith"), "secondary_keywords": []}
        prompts = []

        def ask(prompt, schema, temperature, num_predict):
            prompts.append(prompt)
            return [first, second][len(prompts) - 1]

        with mock.patch.object(seo, "_ask", side_effect=ask):
            out, _ = seo.plan_and_research(reel_270(), "en", "English", research_on=False)
        self.assertEqual(out["primary_keyword"], "cover awrah hadith")
        self.assertIn('the narration says "awrah"', prompts[1])
        self.assertTrue(out["checkpoints"][0]["ok"])
        self.assertIn("Planned again", out["checkpoints"][0]["note"])

    def test_a_good_plan_is_asked_once(self):
        with mock.patch.object(seo, "_ask", return_value=plan("cover awrah hadith")) as ask:
            out, _ = seo.plan_and_research(reel_270(), "en", "English", research_on=False)
        self.assertEqual(ask.call_count, 1)
        self.assertEqual([c["step"] for c in out["checkpoints"]], ["Plan", "Real searches"])
        self.assertIsNone(out["checkpoints"][1]["ok"])  # not looked up

    def test_the_second_plan_is_kept_only_when_better(self):
        with mock.patch.object(seo, "_ask", return_value=plan("cover your aura")) as ask:
            out, _ = seo.plan_and_research(reel_270(), "en", "English", research_on=False)
        self.assertEqual(ask.call_count, 2)
        self.assertFalse(out["checkpoints"][0]["ok"])


class SearchCheckpoint(WithModel):
    FOUND: ClassVar[dict] = {"ok": True, "seeds": [], "queries": [
        {"text": "prayer to calm anxiety", "youtube": True, "google": True, "hits": 2, "fit": 1.0, "score": 5, "near": 0.6},
        {"text": "anxiety relief music", "youtube": True, "google": True, "hits": 2, "fit": 0.3, "score": 3, "near": 0.3}]}

    def run_with(self, alt: str) -> dict:
        settled = {**plan("how to overcome anxiety with salat"), "keyword_source": "model", "keyword_alt": alt}
        with mock.patch.object(seo, "_ask", return_value=plan("how to overcome anxiety with salat")), \
                mock.patch.object(seo, "plan_problems", return_value=[]), \
                mock.patch.object(seo, "research", return_value=self.FOUND), \
                mock.patch.object(seo, "settle_keyword", return_value=settled):
            return seo.plan_and_research(brief(), "en", "English")[0]

    def test_a_real_search_close_in_meaning_takes_the_place_of_the_guess(self):
        out = self.run_with("prayer to calm anxiety")
        self.assertEqual(out["primary_keyword"], "prayer to calm anxiety")
        self.assertEqual(out["keyword_source"], "search")
        self.assertIn("how to overcome anxiety with salat", out["secondary_keywords"])
        self.assertTrue(out["checkpoints"][1]["ok"])
        self.assertIn("took its place", out["checkpoints"][1]["note"])

    def test_one_far_off_in_meaning_does_not(self):
        out = self.run_with("anxiety relief music")
        self.assertEqual(out["primary_keyword"], "how to overcome anxiety with salat")
        self.assertFalse(out["checkpoints"][1]["ok"])


class Review(WithModel):
    BAD: ClassVar[dict] = {"title": "Cover Your Aura: Why It Is Earned Reward", "titles": ["Cover Your Aura: Why It Is Earned Reward"],
           "description": "Abu Bakr Zoud explains the hadith about covering a brother. "
                          "The narration shows why covering your brother is not a personal act.\n\nWhat do you do?",
           "tags": ["cover awrah hadith", "protect your aura", "cover your aura"], "hashtags": ["coverawrah"]}
    GOOD_DESC = "Abu Bakr Zoud explains the hadith about covering a brother. It is about your own reward.\n\nWhat do you do?"

    def run_review(self, *answers: dict):
        with mock.patch.object(seo, "_ask", side_effect=list(answers)):
            return seo.review(reel_270(), plan("cover awrah hadith"), None, "English", dict(self.BAD), [], [],
                              "Abu Bakr Zoud - cover your brother")

    def test_the_claims_are_numbered_with_names_given(self):
        prompts = []
        with mock.patch.object(seo, "_ask", side_effect=lambda p, *a, **k: prompts.append(p) or {"verdicts": [], "off_topic_tags": []}):
            seo.ask_review(reel_270(), self.BAD, "Abu Bakr Zoud - cover your brother")
        self.assertIn("1. Cover Your Aura: Why It Is Earned Reward", prompts[0])
        self.assertIn("3. The narration shows why covering your brother is not a personal act.", prompts[0])
        self.assertNotIn("What do you do?", prompts[0].split("Sentences:")[1].split("Tags:")[0])
        self.assertIn("Names given with the video (they count as said): Abu Bakr Zoud", prompts[0])

    def test_a_changed_point_is_written_again_and_kept_when_the_second_check_is_clean(self):
        verdict = {"verdicts": [{"n": 3, "verdict": "changed", "said": "it has everything to do with me"}], "off_topic_tags": []}
        rewrite = {"description": self.GOOD_DESC, "chapters": []}
        clean = {"verdicts": [], "off_topic_tags": []}
        out, rv = self.run_review(verdict, rewrite, clean)
        self.assertEqual(out["description"], self.GOOD_DESC)
        self.assertEqual(rv["rewritten"], ["description"])
        self.assertTrue(rv["ok"])
        self.assertEqual(out["title"], "Cover Your Awrah: Why It Is Earned Reward")  # spelled as said
        self.assertNotIn("protect your aura", out["tags"])

    def test_a_rewrite_that_is_no_better_is_not_kept(self):
        verdict = {"verdicts": [{"n": 3, "verdict": "changed", "said": "it has everything to do with me"}], "off_topic_tags": []}
        rewrite = {"description": "The narration shows why covering your brother is not a personal act. Really.", "chapters": []}
        still = {"verdicts": [{"n": 2, "verdict": "changed", "said": "x"}], "off_topic_tags": []}
        out, rv = self.run_review(verdict, rewrite, still, rewrite, still)  # two tries, neither better
        self.assertIn("not a personal act", out["description"])
        self.assertFalse(rv["ok"])
        self.assertEqual(rv["rewritten"], [])

    def test_a_second_try_fixes_what_the_first_rewrite_got_wrong(self):
        verdict = {"verdicts": [{"n": 3, "verdict": "changed", "said": "it has everything to do with me"}], "off_topic_tags": []}
        halfway = {"description": "Abu Bakr Zoud explains the hadith about covering a brother. It is not about faults. "
                                  "It is about him.\n\nWhat do you do?", "chapters": []}
        out, rv = self.run_review(verdict, halfway, {"verdicts": [], "off_topic_tags": []} | {"verdicts": [
            {"n": 3, "verdict": "changed", "said": "faults too"}]}, {"description": self.GOOD_DESC, "chapters": []},
            {"verdicts": [], "off_topic_tags": []})
        self.assertEqual(out["description"], self.GOOD_DESC)
        self.assertEqual(rv["rewritten"], ["description"])
        self.assertTrue(rv["ok"])

    def test_a_verdict_on_a_sentence_that_isnt_there_is_ignored(self):
        _, rv = self.run_review({"verdicts": [{"n": 9, "verdict": "not_said", "said": "x"}], "off_topic_tags": ["not a tag"]})
        self.assertTrue(rv["ok"])

    def test_a_failed_review_keeps_the_fixes_made_without_the_model(self):
        out, rv = self.run_review(AnalysisError("down"))
        self.assertIsNone(rv["ok"])
        self.assertEqual(out["title"], "Cover Your Awrah: Why It Is Earned Reward")

    def test_the_checklist_shows_the_review_until_the_text_is_edited(self):
        verdict = {"verdicts": [{"n": 3, "verdict": "changed", "said": "it has everything to do with me"}], "off_topic_tags": []}
        out, rv = self.run_review(verdict, {"description": "", "chapters": []}, {"description": "", "chapters": []})
        saved = {**out, "strategy": {**plan("cover awrah hadith"), "review": rv}}
        ids = {c["id"]: c for c in seo.checks(saved, 40, [], b=reel_270())}
        self.assertFalse(ids["faithful"]["ok"])
        self.assertIn("everything to do with me", ids["faithful"]["tip"])
        edited = {**saved, "description": saved["description"] + " More."}
        self.assertNotIn("faithful", {c["id"] for c in seo.checks(edited, 40, [], b=reel_270())})


class Store(unittest.TestCase):
    def test_notes_of_other_reels_newest_first(self):
        store.init()
        a = store.create_project("a", "a.mp4", 20, {})
        b = store.create_project("b", "b.mp4", 20, {})
        store.update_project(a, {"about": "Note on reel a"})
        store.update_project(b, {"about": "Note on reel b"})
        self.assertEqual(store.about_notes(a), ["Note on reel b"])
        self.assertEqual(set(store.about_notes()), {"Note on reel a", "Note on reel b"})


if __name__ == "__main__":
    unittest.main()
