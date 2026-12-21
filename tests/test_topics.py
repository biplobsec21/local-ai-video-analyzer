"""Topic Search: what a search is understood as, what is found for it, and in which order. Small databases in a temporary
folder; the AI is never asked.

    uv run python -m unittest tests.test_topics -v
"""

import importlib.util
import json
import os
import sqlite3
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="topics-tests-"))  # never the real library

from fastapi import HTTPException

from app import config, db
from app.scholars.insight import TOPICS as FILED
from app.topics import dictionary, index as index_mod, listen, meaning as meaning_mod, routes, search, store, think, used as used_mod
from app.topics.understand import understand

PEOPLE = [{"id": 1, "name": "Abu Bakr Zoud", "talks": 9}, {"id": 3, "name": "Dr Zakir Naik", "talks": 5}]
PLAIN = {"waterfall", "night", "people", "killed", "afraid", "job", "man"}

TABLES = {
    "scholars.db": """
        CREATE TABLE scholars (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE talks (id INTEGER PRIMARY KEY, scholar_id INT, status TEXT DEFAULT 'done', title TEXT, summary TEXT, points_json TEXT,
          parts_json TEXT, topic TEXT, transcript TEXT, origin_json TEXT, created_at REAL DEFAULT 5, file_name TEXT, duration_sec REAL, language TEXT,
          file_path TEXT, fingerprint TEXT, segments_json TEXT, updated_at TEXT DEFAULT '1');
        CREATE TABLE quotes (id INTEGER PRIMARY KEY, talk_id INT, start_sec REAL, end_sec REAL, text TEXT, point TEXT, hook TEXT);""",
    "library.db": """
        CREATE TABLE videos (id INTEGER PRIMARY KEY, updated_at TEXT DEFAULT '1', file_name TEXT, category TEXT, subcategory TEXT, scene TEXT,
          description TEXT, transcript TEXT, duration_sec REAL, width INT, height INT, favourite_at TEXT, audio_lang TEXT, created_at REAL, status TEXT DEFAULT 'done',
          file_path TEXT);
        CREATE TABLE video_tags (video_id INT, tag TEXT, pos INT);""",
    "downloads.db": """
        CREATE TABLE files (id INTEGER PRIMARY KEY, media_ref INT, kind TEXT, path TEXT, fingerprint TEXT, file_name TEXT, duration_ms INT);
        CREATE TABLE media (id INTEGER PRIMARY KEY, author_id INT, updated_at TEXT DEFAULT '1', title TEXT, description TEXT, page_url TEXT,
          view_count INT, duration_ms INT, published_at REAL, created_at REAL, language TEXT);
        CREATE TABLE media_tags (media_ref INT, kind TEXT, tag TEXT);
        CREATE TABLE media_stats (media_ref INT, view_count INT);
        CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT, username TEXT);""",
    "reels.db": """
        CREATE TABLE projects (id INTEGER PRIMARY KEY, name TEXT, about TEXT, duration REAL, updated_at REAL, stage TEXT DEFAULT 'ready',
          source_path TEXT, source_fingerprint TEXT, source_download_id INT, created_at REAL DEFAULT 1);
        CREATE TABLE reel_seo (project_id INT, title TEXT, description TEXT, tags_json TEXT);
        CREATE TABLE segments (project_id INT, idx INT, text TEXT);
        CREATE TABLE clips (project_id INT, video_id INT);""",
    "platforms.db": """
        CREATE TABLE accounts (id INTEGER PRIMARY KEY, title TEXT);
        CREATE TABLE uploads (id INTEGER PRIMARY KEY, account_id INT, video_id TEXT, title TEXT, description TEXT, tags_json TEXT, file_name TEXT,
          fingerprint TEXT, project_id INT, publish_at REAL, status TEXT DEFAULT 'done');
        CREATE TABLE videos (account_id INT, id TEXT, title TEXT, published_at TEXT, thumbnail TEXT, privacy TEXT, views INT, duration REAL,
          removed_at REAL);""",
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
    @classmethod
    def setUpClass(cls):
        db.init_db()  # how long this Mac rests between jobs is a setting there

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        for p in (mock.patch.object(config, "DATA_DIR", self.data), mock.patch.object(routes, "index", index_mod.Index())):
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(routes, "used", used_mod.Used())
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(search, "index", routes.index)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(listen, "index", routes.index)
        p.start()
        self.addCleanup(p.stop)
        self.meaning = meaning_mod.Meaning()
        for target, name, value in ((meaning_mod, "index", routes.index), (routes, "meaning", self.meaning),
                                    (meaning_mod, "embed", mock.Mock(side_effect=meaning_mod.EngineUnavailable("Ollama is not running.")))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        meaning_mod._asked.cache_clear()
        search._counts.cache_clear()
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

    def post(self, fid, title, print_=None, sec=40):
        self.put("downloads.db", "INSERT INTO media (id, title, description, duration_ms) VALUES (?, ?, '', ?)", (fid, title, sec * 1000))
        self.put("downloads.db", "INSERT INTO files VALUES (?, ?, 'video', ?, ?, ?, ?)",
                 (fid, fid, f"/d/{fid}.mp4", print_, f"[77{fid}00000]. mp4", sec * 1000))

    def find(self, q="", **kw):
        return routes.find(**{"q": q, "topic": "", "also": "", "without": "", "language": "", **kw})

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

    def test_what_was_used_already(self):
        def state(kind, i):
            x = next(x for x in self.find("dajjal friday ramadan", kind=kind)["items"][kind] if x["id"] == i)
            return x["used"] and x["used"]["state"]
        self.post(1, "Ramadan night")
        self.post(2, "Friday reminder")
        self.put("reels.db", "INSERT INTO projects (id, name, source_path) VALUES (?, ?, ?)", (1, "R1", "/v/2.mp4"), (2, "R2", "/d/1.mp4"))
        self.assertEqual((state("talks", 2), state("talks", 3), state("posts", 1), state("posts", 2)), ("reel", None, "reel", None))
        self.put("platforms.db", "INSERT INTO uploads (video_id, title, file_name, project_id, publish_at) VALUES (?, ?, ?, ?, ?)",
                 ("aaa", "Up", "x.mp4", 1, None), ("bbb", "Later", "Friday [9030000000" + "3].mp4", None, time.time() + 9999))
        self.assertEqual((state("talks", 2), state("talks", 3)), ("uploaded", "scheduled"))  # 3: by the number, its reel is gone
        self.put("platforms.db", "INSERT INTO videos (id, title, removed_at) VALUES (?, ?, ?)", ("aaa", "Up", 1.0))
        self.assertEqual(state("talks", 2), "reel")  # taken off YouTube again
        self.assertEqual([x["id"] for x in self.find("ramadan friday", new=True)["items"]["talks"]], [])

    def test_filters(self):
        def ids(kind="talks", **kw):
            return [x["id"] for x in self.find("laylatul qadr friday ramadan", kind=kind, **kw)["items"][kind]]
        self.put("scholars.db", "UPDATE talks SET language=? WHERE id=?", ("en", 1), ("ar", 2), ("en", 3))
        self.put("scholars.db", "INSERT INTO quotes VALUES (?, ?, ?, ?, ?, ?, ?)", (1, 1, 5, 10, "Laylatul Qadr is better", "Qadr", "surprise"),
                 (2, 3, 0, 5, "Friday is the best day", "Friday", None))
        self.assertEqual(set(ids()), {1, 2, 3})
        self.assertEqual((ids(length="short"), set(ids(length="medium")), ids(length="long")), ([], {1, 2, 3}, []))
        self.assertEqual(ids(language="ar"), [2])
        self.assertEqual((set(ids("moments")), ids("moments", hooks=True), ids(hooks=True)), ({1, 2}, [1], []))
        self.assertEqual([x["id"] for x in routes.browse()["languages"]], ["en", "ar"])

    def test_newest_and_most_viewed(self):
        self.talk(6, 3, "Friday again", "Friday prayer.", "Friday is the best day. Friday has an hour too.", 80)
        self.put("scholars.db", "UPDATE talks SET origin_json=? WHERE id=?", ('{"views": 900, "published_at": 10}', 3), ('{"views": 5, "published_at": 99}', 6))
        order = lambda by: [x["id"] for x in self.find("friday", sort=by)["items"]["talks"]]
        self.assertEqual((order("date"), order("views")), ([6, 3], [3, 6]))
        self.assertIsNone(self.find("friday", sort="views")["best"])  # the order says what is first
        self.put("downloads.db", "INSERT INTO files (id, media_ref, kind, path) VALUES (?, ?, ?, ?)", (7, 7, "video", "/v/6.mp4"))
        self.put("downloads.db", "INSERT INTO media_stats VALUES (?, ?)", (7, 100), (7, 8000))
        self.put("scholars.db", "UPDATE talks SET origin_json=? WHERE id=?", ('{"views": null, "published_at": 99}', 6))
        self.assertEqual(order("views"), [6, 3])  # the count from when the post was collected

    def test_how_ready_a_date_is(self):
        plan = lambda: routes.plan("friday,muharram,no-such-topic")["topics"]
        self.assertEqual({k: (v["talks"], v["state"]) for k, v in plan().items()}, {"friday": (1, "few"), "muharram": (0, "none")})
        for i in range(10, 18):
            self.talk(i, 3, f"Friday number {i}", "About Friday.", f"This is Friday talk {i} with its own words {i * 7}.", i * 11)
        self.assertEqual((plan()["friday"]["talks"], plan()["friday"]["state"]), (9, "ready"))
        routes.mark(routes.Mark(kind="talks", id=3, on=True))
        self.assertEqual(plan()["friday"]["talks"], 8)  # used ones don't count

    def test_marking_by_hand_outlives_the_row(self):
        self.assertEqual(routes.mark(routes.Mark(kind="talks", id=1, on=True))["used"]["state"], "marked")
        self.put("scholars.db", "UPDATE talks SET id=? WHERE id=?", (50, 1))  # removed and added again
        self.assertEqual([x["id"] for x in self.find("laylatul qadr", new=True)["items"]["talks"]], [2])
        self.assertIsNone(routes.mark(routes.Mark(kind="talks", id=50, on=False))["used"])
        with self.assertRaises(HTTPException):
            routes.mark(routes.Mark(kind="talks", id=999, on=True))

    def test_a_download_is_found_by_what_is_said(self):
        self.post(1, "✨✨✨", sec=50)
        self.post(2, "Nature", sec=20)
        self.post(3, "Loop", sec=6)
        ear = listen.Listener()
        self.assertEqual([d.id for d in ear.waiting()], [])  # not read yet
        routes.index.refresh()
        self.assertEqual([d.id for d in ear.waiting()], [2, 1, 3])  # the likely ones first, then the shortest
        self.assertFalse(ear.status()["on"])
        speech = {"language": "en", "segments": [{"start": 0.0, "end": 4.0, "text": "Listen to this well."},
                                                 {"start": 4.0, "end": 9.0, "text": "The Dajjal will come with fire and with water, so be ready."}]}
        with mock.patch.object(ear, "_check_file"), mock.patch.object(listen.transcribe, "available", return_value=(True, None)), \
                mock.patch.object(listen, "listen", side_effect=[{"segments": []}, speech, listen.transcribe.TranscribeError("odd file")]) as heard:
            first = ear.waiting()
            self.assertFalse(ear._listen(first[0]))  # it is off: nothing is listened to
            ear.resume()
            for d in first:
                self.assertTrue(ear._listen(d))
            self.assertTrue(ear._listen(first[0]))  # known already
            self.assertEqual(heard.call_count, 3)
        s = ear.status()
        self.assertEqual((s["on"], s["left"], s["done"], s["speech"], s["failed"]), (True, 0, 3, 1, 1))
        x = self.find("dajjal", kind="posts", language="en")["items"]["posts"][0]
        self.assertEqual((x["id"], x["said"]["start"], x["why"][0]), (1, 4.0, "Said once"))
        ear.resume()
        self.assertEqual(ear.status()["left"], 1)  # the one that failed gets another try

    def test_listening_stops_when_the_drive_is_gone(self):
        self.post(1, "Ramadan night")
        routes.index.refresh()
        ear = listen.Listener()
        ear.resume()
        with mock.patch.object(ear, "_check_file", side_effect=listen.AutoPause("The drive is not connected.")):
            self.assertFalse(ear._listen(ear.waiting()[0]))
        s = ear.status()
        self.assertEqual((s["on"], s["reason"], s["left"]), (False, "The drive is not connected.", 1))

    def test_search_by_meaning(self):
        self.talk(71, 1, "The Heart That Wandered", "Turn back to your Lord.", "Come closer. He is near", 40)
        self.talk(72, 1, "Wudu Made Easy", "Washing before prayer.", "Start with the hands", 40)
        self.post(5, "Come home to Him", sec=40)
        q = "distance creeping between us"
        self.assertEqual(self.find(q)["totals"]["talks"], 0)  # by words alone
        self.assertFalse(self.meaning.make())
        s = self.meaning.status()
        self.assertEqual((s["ready"], s["left"], s["error"]), (False, s["all"], "Ollama is not running."))

        def embed(texts):
            return [meaning_mod.array("f", [1.0, 0.0] if "query" in x else [0.8, 0.6] if "Wandered" in x or "Come home" in x else [0.0, 1.0]) for x in texts]
        with mock.patch.object(meaning_mod, "embed", side_effect=embed) as made:
            self.assertTrue(self.meaning.make())
            self.assertTrue(self.meaning.make())
            self.assertEqual(made.call_count, 1)  # nothing is made twice
            got = self.find(q)
            self.assertEqual([x["id"] for x in got["items"]["talks"]], [71])
            self.assertEqual(got["items"]["talks"][0]["why"], ["Similar meaning"])
            self.assertEqual([x["id"] for x in got["items"]["posts"]], [5])
            self.assertEqual(self.find(q, scholar=2)["totals"]["talks"], 0)  # the filters still count
            self.assertEqual(made.call_count, 2)  # the question is asked once
        self.assertTrue(self.meaning.status()["ready"])
        again = meaning_mod.Meaning()
        self.assertEqual(again.missing(), {})  # kept in topics.db

    def test_the_model_of_homebrew_is_repaired(self):
        spec = importlib.util.spec_from_file_location("fix", Path(__file__).parent.parent / "scripts" / "fix_embeddinggemma.py")
        fix = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fix)
        src, dst, again = (config.DATA_DIR / n for n in ("a.gguf", "b.gguf", "c.gguf"))
        number = lambda k, v: fix.text(k) + struct.pack("<II", 4, v)
        head = b"GGUF" + struct.pack("<IQQ", 3, 1, 3) + fix.text(b"general.architecture") + struct.pack("<I", 8) + fix.text(b"gemma3")
        head += number(b"gemma3.block_count", 24) + fix.text(b"tags") + struct.pack("<IIQ", 9, 8, 2) + fix.text(b"a") + fix.text(b"bc")
        head += fix.text(b"dense.0.weight") + struct.pack("<IQIQ", 1, 4, 0, 0)
        src.write_bytes(head + b"\0" * (-len(head) % 32) + b"0123456789abcdef")
        self.assertTrue(fix.repair(src, dst))
        new = dst.read_bytes()
        self.assertTrue(new.endswith(b"0123456789abcdef") and (len(new) - 16) % 32 == 0)
        for name in (b"gemma-embedding.block_count", b"gemma-embedding.dense_2_feat_out", b"dense_2.weight", b"bc"):
            self.assertIn(name, new)
        self.assertNotIn(b"gemma3", new)
        self.assertFalse(fix.repair(dst, again))  # only once

    def test_quoting_a_chapter_is_not_about_the_topic(self):
        self.talk(81, 1, "Be Good to Your Parents", "Allah says so in Surah Al-Isra.", "In Surah Isra, chapter 17. In Surat At-Tawbah too. Listen to your mother", 40)
        self.talk(82, 1, "Up Through the Heavens", "The Prophet's night journey.", "This was Isra and Mi'raj. He rode the Buraq", 40)
        self.talk(83, 1, "Open the Book", "Why we recite Surah Al-Kahf.", "Read Surah Al-Kahf. Every week", 40)
        ids = lambda q: [x["id"] for x in self.find(q)["items"]["talks"]]
        self.assertEqual(ids("Shab-e-Meraj (Isra and Miraj)"), [82])
        self.assertFalse(self.find("shab e meraj")["thin"])
        self.assertTrue(self.find("divorce")["thin"])
        self.assertEqual(ids("isra"), [82])  # still understood when it is searched
        self.assertNotIn(81, ids("tawbah"))
        self.talk(84, 1, "A Word From Omar Suleiman", "Good advice.", "It is in Abu Dawud. Remember it", 40)
        self.assertNotIn(84, ids("umar") + ids("prophet sulaiman"))
        self.assertIn(83, ids("surah kahf"))  # there the chapter is the topic
        self.assertEqual(search.counts()["shab-e-meraj"], 1)

    def test_collections(self):
        self.post(1, "Ramadan night")
        self.put("scholars.db", "INSERT INTO quotes VALUES (?, ?, ?, ?, ?, ?, ?)", (9, 1, 5, 10, "Laylatul Qadr is better", "Qadr", None))
        cid = routes.new_collection(routes.Name(name="  Ramadan   2027 "))["id"]
        self.assertEqual(routes.collections()["collections"][0]["name"], "Ramadan 2027")
        with self.assertRaises(HTTPException) as e:
            routes.new_collection(routes.Name(name="ramadan 2027"))
        self.assertEqual(e.exception.status_code, 409)
        for kind, i in (("talks", 2), ("posts", 1), ("moments", 9)):
            self.assertEqual(routes.keep(cid, routes.Keep(kind=kind, id=i))["kept"], [cid])
        self.assertEqual(next(x for x in self.find("ramadan", kind="talks")["items"]["talks"] if x["id"] == 2)["kept"], [cid])
        with mock.patch.object(routes.reels, "bucket_add", return_value={"count": 3}) as add:
            self.assertEqual(routes.to_bucket(cid)["added"], 3)
        self.assertEqual({i.path for i in add.call_args.args[0].items}, {"/v/2.mp4", "/d/1.mp4", "/v/1.mp4"})
        self.put("scholars.db", "UPDATE quotes SET id=? WHERE id=?", (77, 9))  # read again: the same quote has a new number
        self.put("scholars.db", "DELETE FROM talks WHERE id=?", (2,))
        c = routes.open_collection(cid)
        self.assertEqual(([(x["kind"], x["id"]) for x in c["items"]], [m["title"] for m in c["missing"]]), ([("moments", 77), ("posts", 1)], ["Ramadan habits"]))
        self.assertEqual(routes.tidy(cid)["missing"], [])
        routes.keep(cid, routes.Keep(kind="posts", id=1, on=False))
        self.assertEqual(routes.collections()["collections"][0]["items"], 1)
        other = routes.new_collection(routes.Name(name="Other"))["id"]
        self.assertRaises(HTTPException, routes.rename_collection, other, routes.Name(name="Ramadan 2027"))
        routes.delete_collection(cid)
        self.assertRaises(HTTPException, routes.open_collection, cid)
        self.assertEqual(self.find("laylatul qadr", kind="moments")["items"]["moments"][0]["kept"], [])

    def test_a_reel_of_a_download(self):
        self.post(1, "Ramadan night")
        with mock.patch.object(routes.reels, "bulk", return_value={"created": [8], "skipped": []}) as bulk:
            self.assertEqual(routes.make_reel(routes.MakeReel(id=1, own=True)), {"reel": 8, "made": True})
        body = bulk.call_args.args[0]
        self.assertEqual((body.items[0].path, body.original, body.skip_made), ("/d/1.mp4", True, True))
        with mock.patch.object(routes.reels, "bulk", return_value={"created": [], "skipped": [{"file": "x", "reason": "Already a reel", "reel_id": 4}]}):
            self.assertEqual(routes.make_reel(routes.MakeReel(id=1, own=True)), {"reel": 4, "made": False})
        with mock.patch.object(routes.reels, "bulk", return_value={"created": [], "skipped": [{"file": "x", "reason": "No sound in this file"}]}):
            self.assertRaises(HTTPException, routes.make_reel, routes.MakeReel(id=1, own=True))

    def test_no_databases_yet(self):
        (self.data / "empty").mkdir()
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
