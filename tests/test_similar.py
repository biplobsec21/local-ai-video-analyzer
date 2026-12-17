"""Footage found by what a search means, below what has its words: in Footage Analyzer and in Reel Generator's footage panel.

    uv run python -m unittest discover -s tests -v
"""

import importlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="similar-tests-"))  # never the real library

from fastapi.testclient import TestClient

from app import config, db, main, similar
from app.reelgen import matcher
from app.topics import index as index_mod
from app.topics.meaning import Meaning

meaning_mod = importlib.import_module("app.topics.meaning")  # the package's `meaning` is the one object in it

# What each text is like: 1 means the same as the search, 0 has nothing to do with it
CLIPS = {"Ocean at sunset": 0.70, "Calm sea": 0.65, "Beach with gentle waves": 0.60, "River at noon": 0.50, "Busy road": 0.10}


def embed(texts):
    def one(x):
        a = 1.0 if "query:" in x else next(v for k, v in CLIPS.items() if k in x)
        return meaning_mod.array("f", [a, (1 - a * a) ** 0.5])
    return [one(x) for x in texts]


class SimilarTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        index, self.meaning = index_mod.Index(), Meaning()
        self.embed = mock.Mock(side_effect=embed)
        for target, name, value in ((config, "DATA_DIR", self.dir), (config, "DB_PATH", self.dir / "library.db"),
                                    (similar, "index", index), (meaning_mod, "index", index),
                                    (similar, "meaning", self.meaning), (meaning_mod, "embed", self.embed),
                                    (main, "_attach_origins", lambda videos: None)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        meaning_mod._asked.cache_clear()
        db.init_db()
        self.id = {}
        for n, text in enumerate(CLIPS):
            path = self.dir / f"{n}.mp4"
            path.touch()
            self.id[text] = i = db.add_video(str(path), path.name, "road" if "road" in text else "nature", 1, {})
            db.save_analysis(i, {"category": "nature", "subcategory": "", "scene": "", "description": text,
                                 "suggested_tags": [], "objects": [], "atmosphere": []}, "model", 6, 1)
        index.refresh(("footage",))
        self.assertTrue(self.meaning.make())
        self.api = TestClient(main.app)  # not entered: the app's background workers don't start

    def similar(self, q, **more):
        r = self.api.get("/api/videos/similar", params={"q": q, **more})
        self.assertEqual(r.status_code, 200, r.text)
        texts = {i: t for t, i in self.id.items()}
        return [texts[v["id"]] for v in r.json()["videos"]]

    def test_the_closest_first_and_not_what_the_words_found(self):
        self.assertEqual(self.similar("sea in the evening"), ["Ocean at sunset", "Calm sea", "Beach with gentle waves"])
        self.assertEqual(self.similar("calm sea"), ["Ocean at sunset", "Beach with gentle waves"])
        self.assertEqual(self.api.get("/api/videos", params={"q": "calm sea"}).json()["total"], 1)  # the exact list stays exact
        self.assertEqual(self.api.get("/api/videos/ids", params={"q": "calm sea"}).json()["ids"], [self.id["Calm sea"]])

    def test_the_filters_count(self):
        self.assertEqual(self.similar("sea in the evening", folder="road"), [])
        self.assertEqual(self.similar("sea in the evening", category="city"), [])
        self.assertEqual(self.similar("sea in the evening", status="failed"), [])
        db.set_favourite([self.id["Calm sea"]], True)
        self.assertEqual(self.similar("sea in the evening", category=db.FAVOURITES), ["Calm sea"])

    def test_numbers_are_not_asked(self):
        self.embed.reset_mock()
        for q in ("", "  ", "7", "1628040185583066", "a", "#"):
            self.assertEqual(self.similar(q), [], q)
        self.embed.assert_not_called()

    def test_without_the_model_searching_by_words_stays(self):
        self.embed.side_effect = meaning_mod.EngineUnavailable("Ollama is not running.")
        self.assertEqual(self.similar("sea in the evening"), [])
        with mock.patch.object(similar.index, "refresh", side_effect=RuntimeError("broken")), self.assertLogs("app.similar"):
            self.assertEqual(self.similar("calm sea"), [])
            self.assertEqual(matcher.search("calm sea")["total"], 1)

    def test_kept_vectors_are_used_right_after_a_start(self):
        with mock.patch.object(similar, "meaning", Meaning()):
            self.assertEqual(len(self.similar("sea in the evening")), 3)

    def test_reel_footage_lists_them_after_the_exact_ones(self):
        got = matcher.search("calm sea")
        self.assertEqual([(v["id"], v["similar"]) for v in got["items"]],
                         [(self.id["Calm sea"], False), (self.id["Ocean at sunset"], True), (self.id["Beach with gentle waves"], True)])
        self.assertEqual(got["total"], 3)
        pages = [matcher.search("calm sea", limit=1, offset=n)["items"] for n in range(4)]
        self.assertEqual([[v["id"] for v in p] for p in pages], [[v["id"]] for v in got["items"]] + [[]])
        self.assertEqual(matcher.search()["total"], len(CLIPS))  # no search: the whole library, as it was


if __name__ == "__main__":
    unittest.main()
