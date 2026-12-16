"""Favourites, and categories made by hand: filled with chosen videos, used as a filter and as a reel's footage focus.

    uv run python -m unittest discover -s tests -v
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="category-tests-"))  # never the real library

from fastapi.testclient import TestClient

from app import config, db, main
from app.reelgen import effects, matcher

RESULT = {"category": "religion", "subcategory": "mosque", "scene": "mosque", "description": "A mosque.",
          "suggested_tags": ["mosque"], "objects": [], "atmosphere": []}


class CustomCategories(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.object(config, "DB_PATH", Path(folder.name) / "library.db")
        patch.start()
        self.addCleanup(patch.stop)
        db.init_db()
        self.ids = [db.add_video(f"/footage/{n}.mp4", f"{n}.mp4", "folder", 1, {}) for n in range(4)]
        for i in self.ids[:3]:  # the last one isn't analyzed
            db.save_analysis(i, RESULT, "model", 6, 1)
        self.api = TestClient(main.app)  # not entered: the app's background workers don't start

    def make(self, name="Kaaba", ids=()):
        r = self.api.post("/api/categories", json={"name": name, "ids": list(ids)})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def listed(self, category):
        videos = self.api.get("/api/videos", params={"category": category}).json()["videos"]
        return sorted(v["id"] for v in videos)

    def test_made_from_selected_videos_and_used_as_a_filter(self):
        made = self.make("  Kaaba   at night ", [self.ids[0], self.ids[3], 9999])
        self.assertEqual((made["name"], made["count"], made["added"]), ("Kaaba at night", 2, 2))
        self.assertEqual(self.listed(made["key"]), [self.ids[0], self.ids[3]])
        self.assertEqual(sorted(db.list_ids(category=made["key"])), [self.ids[0], self.ids[3]])
        self.assertEqual([r["id"] for r in db.export_rows(category=made["key"])], [self.ids[0]])  # analyzed only
        self.assertEqual(len(self.listed("religion")), 3)  # the AI's category is untouched
        self.assertEqual(db.list_videos(q="at night")[1], 2)

    def test_add_again_remove_and_several_categories(self):
        a, b = self.make("A", self.ids[:2]), self.make("B", self.ids[:1])
        again = self.api.post(f"/api/categories/{a['id']}/videos", json={"ids": self.ids[:3]}).json()
        self.assertEqual((again["added"], again["count"]), (1, 3))
        self.assertEqual([c["name"] for c in db.get_video(self.ids[0])["custom_categories"]], ["A", "B"])
        gone = self.api.post(f"/api/categories/{a['id']}/videos/remove", json={"ids": self.ids[:1]}).json()
        self.assertEqual((gone["removed"], gone["count"]), (1, 2))
        self.assertEqual(self.listed(b["key"]), self.ids[:1])

    def test_names(self):
        a, b = self.make("A"), self.make("B")
        self.assertEqual(self.api.post("/api/categories", json={"name": "a"}).status_code, 409)
        self.assertEqual(self.api.post("/api/categories", json={"name": "  "}).status_code, 400)
        self.assertEqual(self.api.post("/api/categories", json={"name": "x" * 41}).status_code, 400)
        self.assertEqual(self.api.patch(f"/api/categories/{b['id']}", json={"name": "A"}).status_code, 409)
        self.assertEqual(self.api.patch(f"/api/categories/{a['id']}", json={"name": "a"}).json()["name"], "a")

    def test_survives_a_new_analysis_and_deleting_keeps_the_videos(self):
        made = self.make(ids=self.ids[:2])
        db.save_analysis(self.ids[0], {**RESULT, "category": "nature"}, "model", 6, 1)
        self.assertEqual(self.listed(made["key"]), self.ids[:2])
        db.delete_video(self.ids[0])
        self.assertEqual(db.custom_category(made["id"])["count"], 1)
        self.assertEqual(self.api.delete(f"/api/categories/{made['id']}").status_code, 200)
        self.assertEqual(self.listed(made["key"]), [])
        self.assertEqual(db.list_videos()[1], 3)
        self.assertNotEqual(self.make()["id"], made["id"])  # ids aren't reused
        self.assertEqual(self.api.post(f"/api/categories/{made['id']}/videos", json={"ids": [1]}).status_code, 404)

    def test_a_filter_that_is_no_category_matches_nothing(self):
        for bad in ("custom:", "custom:x", "custom:1 OR 1=1", "custom:99"):
            self.assertEqual(self.listed(bad), [])

    def test_reel_footage_focus(self):
        made = self.make(ids=[self.ids[1], self.ids[3]])
        with mock.patch.object(matcher, "INDEX", matcher.LibraryIndex()):
            focus = effects.clean_footage({"categories": [made["key"], "custom:x", "nope"], "only": True})
            self.assertEqual(focus["categories"], [made["key"]])
            self.assertTrue(focus["only"])
            self.assertEqual(set(matcher.focus_videos(focus)), {self.ids[1]})  # reels use analyzed footage
            self.assertEqual(matcher.focus_options()["custom"], [{"id": made["key"], "name": "Kaaba", "count": 1}])
            self.api.post(f"/api/categories/{made['id']}/videos", json={"ids": [self.ids[0]]})
            self.assertEqual(set(matcher.focus_videos(focus)), {self.ids[0], self.ids[1]})  # picked up right away

    def test_favourites(self):
        like = lambda ids, on=True: self.api.post("/api/videos/favourite", json={"ids": ids, "on": on}).json()["changed"]
        self.assertEqual(like([self.ids[0], self.ids[3], 9999]), 2)
        self.assertEqual(like([self.ids[0], self.ids[1]]), 1)  # one already was
        self.assertEqual(self.listed("favourites"), [self.ids[0], self.ids[1], self.ids[3]])
        self.assertEqual(db.summary()["favourites"], 3)
        db.save_analysis(self.ids[0], RESULT, "model", 6, 1)  # analyzed again: still one
        self.assertEqual(db.get_video(self.ids[0])["favourite"], 1)
        self.assertEqual(like([self.ids[0]], on=False), 1)
        self.assertEqual(self.listed("favourites"), [self.ids[1], self.ids[3]])
        self.assertEqual(self.api.post("/api/videos/favourite", json={"ids": []}).status_code, 422)

    def test_reels_prefer_favourites(self):
        folder = Path(config.DB_PATH).parent
        with db.connect() as c:  # real files: suggestions skip missing ones
            for i in self.ids:
                (folder / f"{i}.mp4").touch()
                c.execute("UPDATE videos SET file_path=? WHERE id=?", (str(folder / f"{i}.mp4"), i))
        db.set_favourite([self.ids[2], self.ids[3]], True)
        line = {"keywords": ["mosque"], "category": "religion"}
        with mock.patch.object(matcher, "INDEX", matcher.LibraryIndex()):
            liked = effects.clean_footage({"categories": ["favourites"]})
            focus = matcher.focus_videos(liked)
            self.assertEqual(set(focus), {self.ids[2]})  # analyzed ones
            self.assertEqual(matcher.focus_options()["favourites"], 1)
            for seed in range(5):  # first for every line, with the others after it
                ranked = [r["video_id"] for r in matcher.rank(line, "9:16", 5, focus=focus, seed=seed)]
                self.assertEqual((ranked[0], len(ranked)), (self.ids[2], 3))
            # chosen together with a category they are in anyway, they still go first
            both = matcher.focus_videos({"categories": ["religion", "favourites"], "only": True})
            for seed in range(5):
                ranked = matcher.rank(line, "9:16", 5, focus=both, only=True, seed=seed)
                self.assertEqual((ranked[0]["video_id"], len(ranked)), (self.ids[2], 3))
            only = matcher.rank({"keywords": ["car"]}, "9:16", 5, focus=focus, only=True)
            self.assertEqual([r["video_id"] for r in only], [self.ids[2]])
            self.assertTrue(matcher.cards(self.ids)[self.ids[2]]["favourite"])
            db.set_favourite([self.ids[0]], True)
            self.assertEqual(set(matcher.focus_videos(liked)), {self.ids[0], self.ids[2]})  # picked up right away


if __name__ == "__main__":
    unittest.main()
