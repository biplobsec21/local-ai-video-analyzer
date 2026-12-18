"""A series: a folder of shorts with a list of them (index.csv). How the list is read, what the upload form gets from it,
and what Exported Items shows. Real files in a temporary folder; nothing reaches YouTube.

    uv run python -m unittest tests.test_series -v
"""

import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="series-tests-"))  # never the real library

from fastapi import HTTPException

from app import media, series
from app.exported import items, routes as exported_routes, scanner, store as exported_store
from app.platforms import routes, store

LIST = """\ufeffNo,Suggested date,Day,Time (Bangladesh),Theme,Title,Video file,Thumbnail file,Length (s),Description,Tags,Hashtags
2,2026-12-19,Sat,23:30,Rajab,We Are in a Sacred Month,002-rajab.mp4,002-rajab.jpg,37,"Rajab is sacred.

Speaker: Someone","rajab, sacred month, rajab",Rajab #Islam Shorts
1,2026-12-19,Sat,20:00,Repentance,"Keep Fighting, Keep Repenting",001-tawbah.mp4,001-tawbah.jpg,61,You sin and repent.,"tawbah, repentance",Tawbah
3,,,,,Not planned yet,003-later.mp4,,,,,
,,,,,,,,,,,
"""


class SeriesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.dir = self.root / "abu-bakr-zoud-100"
        self.dir.mkdir()
        for n in ("001-tawbah", "002-rajab", "003-later"):
            (self.dir / f"{n}.mp4").write_text(f"video {n}")
        for n in ("001-tawbah", "002-rajab"):
            (self.dir / f"{n}.jpg").write_text(f"picture {n}")
        (self.dir / "index.csv").write_text(LIST, encoding="utf-8")
        store.init()
        exported_store.init()
        with store.connect() as c:
            for t in ("file_details", "videos", "playlists", "syncs", "uploads", "accounts"):
                c.execute(f"DELETE FROM {t}")
        with exported_store.connect() as c:
            c.execute("DELETE FROM folders")
            c.execute("DELETE FROM files")
        for p in (mock.patch.object(media, "probe", lambda p: {"width": 1080, "height": 1920, "duration_sec": 5.0}),
                  mock.patch.object(routes.reel_store, "MIGRATION_ERROR", None),
                  mock.patch.object(routes.reel_store, "reel_for_file", lambda *a: None),
                  mock.patch.object(scanner, "export_folder", lambda: self.root / "nothing"),
                  mock.patch.object(scanner.reel_store, "MIGRATION_ERROR", None),
                  mock.patch.object(scanner.reel_store, "list_exports", lambda *a: ([], 0))):
            p.start()
            self.addCleanup(p.stop)

    # ---------- the list ----------

    def test_reads_the_list_in_order_at_its_own_time(self):
        p = series.plan(self.dir)
        self.assertEqual([r["number"] for r in p["rows"]], [1, 2, 3])
        one, two, later = p["rows"]
        self.assertEqual(p["zone"], "Bangladesh")
        self.assertEqual(one["at"], datetime(2026, 12, 19, 20, 0, tzinfo=ZoneInfo("Asia/Dhaka")).timestamp())
        self.assertEqual((one["title"], one["theme"], one["seconds"]), ("Keep Fighting, Keep Repenting", "Repentance", 61.0))
        self.assertEqual((one["video"], one["thumbnail"]), (str(self.dir / "001-tawbah.mp4"), str(self.dir / "001-tawbah.jpg")))
        self.assertEqual((two["tags"], two["hashtags"]), (["rajab", "sacred month"], "#Rajab #Islam #Shorts"))
        self.assertEqual((later["at"], later["theme"], later["thumbnail"]), (None, None, None))

    def test_other_time_zones_and_headings(self):
        text = "Title,File,Date,Time (London)\nA,a.mp4,2027-01-05,9:30 PM\nB,b.mp4,05/01/2027,21:30\n"
        rows = series.parse(text, self.dir)["rows"]
        want = datetime(2027, 1, 5, 21, 30, tzinfo=ZoneInfo("Europe/London")).timestamp()
        self.assertEqual([r["at"] for r in rows], [want, want])
        self.assertEqual([r["number"] for r in rows], [1, 2])  # no numbers: their order
        local = series.parse("Title,Video file,Date,Time\nA,a.mp4,2027-01-05,10:00\n", self.dir)["rows"][0]
        self.assertEqual(local["at"], datetime(2027, 1, 5, 10, 0).timestamp())  # the Mac's own time
        for not_one in ("Name,Size\nx,1\n", "Title,Theme\nA,B\n", "", "Title,Video file\n"):
            self.assertIsNone(series.parse(not_one, self.dir), not_one)

    def test_read_again_when_it_changes(self):
        self.assertEqual(series.row_for(self.dir / "001-tawbah.mp4")["title"], "Keep Fighting, Keep Repenting")
        (self.dir / "index.csv").write_text(LIST.replace("Keep Fighting, Keep Repenting", "Never Give Up"), encoding="utf-8")
        self.assertEqual(series.row_for(self.dir / "001-TAWBAH.mp4")["title"], "Never Give Up")
        self.assertIsNone(series.row_for(self.dir / "004-nope.mp4"))
        self.assertIsNone(series.row_for(self.root / "001-tawbah.mp4"))  # no list in that folder

    # ---------- the upload form ----------

    def test_the_form_gets_its_line(self):
        r = routes.reel_seo(str(self.dir / "002-rajab.mp4"))
        self.assertEqual(r["seo"]["title"], "We Are in a Sacred Month")
        self.assertEqual(r["seo"]["description"], "Rajab is sacred.\n\nSpeaker: Someone\n\n#Rajab #Islam #Shorts")
        self.assertEqual(r["seo"]["tags"], ["rajab", "sacred month"])
        self.assertEqual(r["written"]["name"], "index.csv")
        self.assertIn("2026-12-19 23:30 (Bangladesh time)", r["written"]["notes"][0]["text"])
        self.assertEqual(r["thumbnail"]["file"], "002-rajab.jpg")
        self.assertIsNone(routes.reel_seo(str(self.dir / "003-later.mp4"))["thumbnail"])

    def test_a_text_next_to_the_video_comes_first(self):
        (self.dir / "001-tawbah-upload.txt").write_text("TITLE\nWritten by hand\n\nDESCRIPTION\nMine.\n")
        r = routes.reel_seo(str(self.dir / "001-tawbah.mp4"))
        self.assertEqual((r["seo"]["title"], r["written"]["name"]), ("Written by hand", "001-tawbah-upload.txt"))

    # ---------- Exported Items ----------

    def test_shown_as_a_series(self):
        with mock.patch.object(exported_routes.runner, "start"):
            exported_routes.add_folder(exported_routes.FolderBody(path=str(self.dir)))
        exported_routes.runner.run()
        got = items.listing()
        sums = {i["name"]: i["checksum"] for i in got["items"]}
        (s,) = got["series"]
        self.assertEqual((s["folder"], s["file"], s["zone"]), (str(self.dir), "index.csv", "Bangladesh"))
        self.assertEqual([(r["number"], r["checksum"]) for r in s["rows"]],
                         [(1, sums["001-tawbah"]), (2, sums["002-rajab"]), (3, sums["003-later"])])
        (self.dir / "003-later.mp4").unlink()
        exported_routes.runner.run()
        self.assertIsNone(items.listing()["series"][0]["rows"][2]["checksum"])  # the file is gone: still planned

    def test_only_the_pictures_of_a_list_are_given(self):
        def grab(src, at, out, side):
            out.write_bytes(b"small")
            return True
        with mock.patch.object(media, "grab", side_effect=grab) as made:
            got = exported_routes.series_picture(str(self.dir / "001-tawbah.jpg"))
            self.assertTrue(Path(got.path).read_bytes() == b"small")
            exported_routes.series_picture(str(self.dir / "001-tawbah.jpg"))
            self.assertEqual(made.call_count, 1)  # made once
        for other in (self.dir / "index.csv", self.dir / "001-tawbah.mp4", self.root / "001-tawbah.jpg", Path("/etc/hosts")):
            with self.assertRaises(HTTPException) as e:
                exported_routes.series_picture(str(other))
            self.assertEqual(e.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
