"""Topic Search: what a search is understood as, what is found for it, and in which order. Small databases in a temporary
folder; the AI is never asked.

    uv run python -m unittest tests.test_topics -v
"""

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="topics-tests-"))  # never the real library

from fastapi import HTTPException

from app import config
from app.scholars.insight import TOPICS as FILED
from app.topics import dictionary, index as index_mod, routes, search, think
from app.topics.understand import understand

PEOPLE = [{"id": 1, "name": "Abu Bakr Zoud", "talks": 9}, {"id": 3, "name": "Dr Zakir Naik", "talks": 5}]
PLAIN = {"waterfall", "night", "people", "killed", "afraid", "job", "man"}

TABLES = {
    "scholars.db": """
        CREATE TABLE scholars (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE talks (id INTEGER PRIMARY KEY, scholar_id INT, status TEXT DEFAULT 'done', title TEXT, summary TEXT, points_json TEXT,
          parts_json TEXT, topic TEXT, transcript TEXT, origin_json TEXT, file_name TEXT, duration_sec REAL, language TEXT,
          file_path TEXT, segments_json TEXT, updated_at TEXT DEFAULT '1');
        CREATE TABLE quotes (id INTEGER PRIMARY KEY, talk_id INT, start_sec REAL, end_sec REAL, text TEXT, point TEXT, hook TEXT);""",
    "library.db": """
        CREATE TABLE videos (id INTEGER PRIMARY KEY, updated_at TEXT DEFAULT '1', file_name TEXT, category TEXT, subcategory TEXT, scene TEXT,
          description TEXT, transcript TEXT, duration_sec REAL, width INT, height INT, favourite_at TEXT, status TEXT DEFAULT 'done',
          file_path TEXT);
        CREATE TABLE video_tags (video_id INT, tag TEXT, pos INT);""",
}


def heard(q: str):
    return understand(q, lambda w: w in PLAIN, PEOPLE)


class DictionaryTest(unittest.TestCase):
    def test_every_topic_is_whole_and_found_by_its_own_names(self):
        for t in dictionary.TOPICS.values():
            with self.subTest(t.id):
                self.assertIn(t.group, dictionary.GROUPS)
                self.assertLessEqual(set(t.filed), set(FILED))
                for name in (*t.names, *t.asks):
                    self.assertEqual(understand(name, lambda w: True).topics[:1], [t.id], name)


class UnderstandTest(unittest.TestCase):
    def test_spellings(self):
        for q, want in {
            "friday": "friday", "sabe e kdr": "laylat-al-qadr", "sobe kodor": "laylat-al-qadr", "শবে কদরের ফজিলত": "laylat-al-qadr",
            "ليلة القدر": "laylat-al-qadr", "sobe borat": "shab-e-barat", "romjan": "ramadan", "ma baba": "parents",
            "tahajjod": "tahajjud", "forgivness": "istighfar",
        }.items():
            with self.subTest(q):
                self.assertEqual(heard(q).topics[:1], [want])

    def test_a_scholar_in_the_search(self):
        u = heard("dajjal by jakir nayek")
        self.assertEqual((u.topics, u.scholar, u.words), (["dajjal"], 3, []))

    def test_plain_words_are_not_forced_into_a_topic(self):
        u = heard("waterfall at night")
        self.assertEqual((u.topics, u.words), ([], ["waterfall", "night"]))
        self.assertEqual(heard("the").words, [])


class SearchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        for p in (mock.patch.object(config, "DATA_DIR", self.data), mock.patch.object(routes, "index", index_mod.Index())):
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(search, "index", routes.index)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(routes.scholars, "scholars", lambda: PEOPLE)
        p.start()
        self.addCleanup(p.stop)
        for name, sql in TABLES.items():
            c = sqlite3.connect(self.data / name)
            c.executescript(sql)
            c.close()
        self.put("scholars.db", "INSERT INTO scholars VALUES (?, ?)", *((p["id"], p["name"]) for p in PEOPLE))
        self.talk(1, 1, "Seek Laylatul Qadr", "It is in the last ten nights.", "Welcome all. Laylatul Qadr is better than a thousand months.", 60)
        self.talk(2, 1, "Ramadan habits", "Keep fasting well.", "In Ramadan we fast, and some ask about laylatul qadr once.", 90)
        self.talk(3, 3, "Friday sermon", "The virtue of Friday.", "Friday is the best day. Friday has an hour.", 120)

    def put(self, db, sql, *rows):
        c = sqlite3.connect(self.data / db)
        with c:
            c.executemany(sql, rows)
        c.close()

    def talk(self, tid, scholar, title, summary, said, sec):
        parts = [{"start": i * 5.0, "end": i * 5.0 + 5, "text": f"{s.strip('. ')}."} for i, s in enumerate(said.split(". "))]
        self.put("scholars.db", "INSERT INTO talks (id, scholar_id, title, summary, points_json, transcript, file_name, duration_sec, file_path, "
                 "segments_json) VALUES (?, ?, ?, ?, '[]', ?, ?, ?, ?, ?)",
                 (tid, scholar, title, summary, said, f"[90{tid}0000000{tid}].mp4", sec, f"/v/{tid}.mp4", json.dumps(parts)))

    def clip(self, vid, scene, tags):
        self.put("library.db", "INSERT INTO videos (id, file_name, scene, description, file_path) VALUES (?, ?, ?, '', ?)", (vid, f"{vid}.mp4", scene, f"/f/{vid}.mp4"))
        self.put("library.db", "INSERT INTO video_tags VALUES (?, ?, ?)", *((vid, t, i) for i, t in enumerate(tags)))

    def find(self, q="", **kw):
        return routes.find(**{"q": q, "topic": "", "also": "", "without": "", **kw})

    def test_the_best_match_and_where_it_is_said(self):
        r = self.find("sabe e kdr")
        self.assertEqual(r["understood"]["topics"][0]["from"], "sabe e kdr")
        self.assertEqual([x["id"] for x in r["items"]["talks"]], [1, 2])
        self.assertEqual((r["best"]["id"], r["best"]["level"]), (1, "strong"))
        self.assertEqual(r["best"]["said"]["start"], 5.0)
        self.assertNotIn("path", r["best"])  # where files are on this Mac is not the page's business

    def test_a_scholar_is_kept_to(self):
        self.assertEqual(self.find("laylatul qadr", scholar=3)["totals"]["talks"], 0)
        self.assertEqual([x["id"] for x in self.find("friday by zakir naik")["items"]["talks"]], [3])
        self.assertEqual(self.find(scholar=1, kind="talks")["totals"]["talks"], 2)

    def test_the_same_talk_twice_is_shown_once(self):
        self.talk(4, 1, "Seek Laylatul Qadr", "It is in the last ten nights.", "Welcome all. Laylatul Qadr is better than a thousand months.", 61)
        self.assertEqual(self.find("laylatul qadr")["totals"]["talks"], 2)

    def test_new_talks_are_found_without_a_restart(self):
        self.assertEqual(self.find("dajjal")["totals"]["talks"], 0)
        self.talk(5, 1, "The Dajjal", "How to be safe from Dajjal.", "The Dajjal will come.", 50)
        self.assertEqual(self.find("dajjal")["best"]["id"], 5)

    def test_both_words_of_a_picture_win(self):
        self.clip(1, "forest waterfall", ["waterfall", "trees"])
        self.clip(2, "night waterfall", ["waterfall", "night"])
        self.assertEqual(self.find("waterfall at night")["items"]["footage"][0]["id"], 2)

    def test_file_number(self):
        r = self.find("[9030000000" + "3].mp4")
        self.assertEqual([x["id"] for x in r["items"]["talks"]], [3])
        self.assertFalse(r["unsure"])

    def test_topics_by_hand_and_taken_off(self):
        r = self.find(topic="friday")
        self.assertEqual(r["items"]["talks"][0]["id"], 3)
        self.assertEqual(self.find("friday ramadan", without="friday")["understood"]["topics"][0]["id"], "ramadan")
        self.assertEqual(self.find(topic="no-such-topic")["totals"]["talks"], 0)

    def test_any_suggested_topic_will_do_but_is_never_a_strong_match(self):
        r = self.find("afraid man", also="dajjal,friday")
        self.assertEqual([(x["id"], x["level"]) for x in r["items"]["talks"]], [(3, "good")])
        self.assertTrue(r["understood"]["topics"][0]["suggested"])

    def test_browse_counts_follow_the_scholar(self):
        def talks(tid, **kw):
            return next(t["talks"] for g in routes.browse(**kw)["groups"] for t in g["topics"] if t["id"] == tid)
        self.assertEqual((talks("friday"), talks("friday", scholar=1), talks("friday", scholar=3)), (1, 0, 1))

    def test_no_databases_yet(self):
        with mock.patch.object(config, "DATA_DIR", self.data / "empty"):
            self.assertEqual(sum(self.find("ramadan")["totals"].values()), 0)


class ThinkTest(unittest.TestCase):
    def setUp(self):
        think._known.clear()

    def test_only_topics_that_exist_and_asked_once(self):
        with mock.patch.object(think, "_chat", return_value=({"topics": ["Repentance (tawbah)", "Comedy"]}, {})) as chat:
            self.assertEqual(think.think("I keep sinning"), ["repentance"])
            self.assertEqual(think.think("i keep  sinning"), ["repentance"])
        chat.assert_called_once()

    def test_a_busy_or_stopped_ai_says_so(self):
        with mock.patch.object(think, "WAIT", 0.01), think.gpu.model_lock, self.assertRaises(HTTPException) as e:
            routes.ask(routes.Ask(q="busy"))
        self.assertEqual(e.exception.status_code, 503)
        with mock.patch.object(think, "_chat", side_effect=think.EngineUnavailable("Ollama is not running.")), self.assertRaises(HTTPException) as e:
            routes.ask(routes.Ask(q="stopped"))
        self.assertEqual(e.exception.status_code, 503)


if __name__ == "__main__":
    unittest.main()
