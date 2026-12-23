"""Titles, descriptions, tags and thumbnails written by hand next to a video: how the text file is read, which files
go with which video, what is kept in the database, and what the upload form gets. Nothing reaches YouTube.

    uv run python -m unittest tests.test_file_details -v
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="details-tests-"))  # never the real library

import httpx

from app import media
from app.platforms import details, routes, store, youtube
from app.platforms.worker import UploadWorker

TEXT = """TITLE
Your Hardship Will Not Last | Trust Allah

OTHER TITLES TO TRY
1. No Hardship Lasts
Trust Allah Today

DESCRIPTION
No hardship lasts forever.

A LINE IN CAPITALS
stays in the description.

CHAPTERS
0:00 Start
1:26 The rest

CREDITS
Recitation: someone

#islam #shorts

TAGS
trust allah, islamic reminder,
#dua

PINNED COMMENT
Which one?

AFTER UPLOADING
- AI use: Yes
SCHEDULED: 22 December 2026, 9:00 PM

CHECK BEFORE POSTING
Confirm the source.

UPLOADED 16-12-2026 (private)
https://youtube.com/shorts/x
"""


class ParseTest(unittest.TestCase):
    def test_every_section(self):
        d = details.parse("﻿" + TEXT.replace("\n", "\r\n"))
        self.assertEqual(d["title"], "Your Hardship Will Not Last | Trust Allah")
        self.assertEqual(d["titles"], ["No Hardship Lasts", "Trust Allah Today"])
        self.assertEqual(d["description"], "No hardship lasts forever.\n\nA LINE IN CAPITALS\nstays in the description.\n\n"
                         "CHAPTERS\n0:00 Start\n1:26 The rest\n\nCREDITS\nRecitation: someone\n\n#islam #shorts")
        self.assertEqual(d["tags"], ["trust allah", "islamic reminder", "dua"])
        self.assertEqual([c["name"] for c in d["check"]], ["Check before posting", "Uploaded 16-12-2026 (private)"])
        self.assertEqual([(n["name"], n["text"]) for n in d["notes"]], [
            ("Pinned comment", "Which one?"), ("After uploading", "- AI use: Yes"),
            ("Scheduled", "22 December 2026, 9:00 PM")])

    def test_headings_with_the_text_on_the_same_line(self):
        d = details.parse("Title: Hello\nDescription: A short one\nHashtags: islam, #dua\nTags: a, b")
        self.assertEqual((d["title"], d["description"], d["tags"]), ("Hello", "A short one\n\n#islam #dua", ["a", "b"]))

    def test_something_left_to_fill_in_is_pointed_out(self):
        d = details.parse("TITLE\nX\n\nDESCRIPTION\nRecitation: [ADD THE RECITER'S NAME]\nAudio: [1233860].m4a")
        self.assertEqual(d["check"], [{"name": "Still to fill in", "text": "[ADD THE RECITER'S NAME]"}])

    def test_a_caption_for_facebook(self):
        d = details.parse(TEXT + "\nFACEBOOK CAPTION (also fits Instagram)\nStop here.\n\nSecond line.\n\n#Quran\n\nFACEBOOK SETTINGS\n- AI label: on")
        self.assertEqual(d["facebook_caption"], "Stop here.\n\nSecond line.\n\n#Quran")
        self.assertEqual(d["notes"][-1], {"name": "Facebook settings", "text": "- AI label: on"})
        self.assertEqual({k: v for k, v in details.parse(TEXT).items() if k not in ("facebook_caption", "notes")},
                         {k: v for k, v in d.items() if k not in ("facebook_caption", "notes")})
        self.assertEqual(details.parse(TEXT)["facebook_caption"], "")

    def test_another_kind_of_text(self):
        self.assertIsNone(details.parse("Just a transcript of the talk.\nNothing more."))


class FilesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        store.init()
        with store.connect() as c:
            for t in ("file_details", "uploads", "accounts"):
                c.execute(f"DELETE FROM {t}")
        self.size = {"width": 9, "height": 16, "duration_sec": 5.0}
        for p in (mock.patch.object(media, "probe", lambda p: self.size),
                  mock.patch.object(routes.reel_store, "MIGRATION_ERROR", None),
                  mock.patch.object(routes.reel_store, "reel_for_file", lambda *a: None)):
            p.start()
            self.addCleanup(p.stop)

    def files(self, *names, content="x"):
        for n in names:
            p = self.root / n
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content + (n if n.endswith(".mp4") else ""))
        return self.root / names[0]

    def found(self, video):
        return tuple(p and p.name for p in details.files_for(self.root / video))

    def test_named_like_the_video(self):
        self.files("01-a.mp4", "01-a-upload.txt", "01-a-thumbnail.jpg", "01b-a.mp4", "01b-a-upload.txt", "01b-a-thumbnail.PNG")
        self.assertEqual(self.found("01-a.mp4"), ("01-a-upload.txt", "01-a-thumbnail.jpg"))
        self.assertEqual(self.found("01b-a.mp4"), ("01b-a-upload.txt", "01b-a-thumbnail.PNG"))

    def test_one_text_for_the_versions_of_a_video(self):
        self.files("salah.mp4", "salah-flux.mp4", "upload.txt", "thumbnail-vertical.jpg", "thumbnail-wide.jpg",
                   "thumbnail-vertical-flux.jpg", "thumbnail-wide-flux.jpg", "cover.jpg")
        self.assertEqual(self.found("salah.mp4"), ("upload.txt", "thumbnail-vertical.jpg"))
        self.assertEqual(self.found("salah-flux.mp4"), ("upload.txt", "thumbnail-vertical-flux.jpg"))
        self.size = {"width": 16, "height": 9, "duration_sec": 5.0}
        self.assertEqual(self.found("salah.mp4"), ("upload.txt", "thumbnail-wide.jpg"))

    def test_a_folder_with_a_bare_text_and_others(self):
        self.files("surah-full.mp4", "surah-sample.mp4", "last-two.mp4", "upload.txt", "upload-full.txt", "last-two-upload.txt",
                   "thumbnail.jpg", "thumbnail-full.jpg", "last-two-thumbnail.jpg")
        self.assertEqual(self.found("surah-full.mp4"), ("upload-full.txt", "thumbnail-full.jpg"))
        self.assertEqual(self.found("surah-sample.mp4"), ("upload.txt", "thumbnail.jpg"))
        self.assertEqual(self.found("last-two.mp4"), ("last-two-upload.txt", "last-two-thumbnail.jpg"))

    def test_a_bare_text_is_not_guessed_for_different_videos(self):
        self.files("patience.mp4", "prayer.mp4", "upload.txt", "thumbnail.jpg")
        self.assertEqual(self.found("patience.mp4"), (None, None))

    def test_the_form_gets_what_was_written(self):
        v = self.files("a.mp4", "a-thumbnail.jpg")
        (self.root / "a-upload.txt").write_text(TEXT)
        r = routes.reel_seo(str(v))
        self.assertEqual(r["seo"]["title"], "Your Hardship Will Not Last | Trust Allah")
        self.assertEqual(r["seo"]["tags"], ["trust allah", "islamic reminder", "dua"])
        self.assertEqual(r["written"]["name"], "a-upload.txt")
        self.assertEqual(r["thumbnail"]["file"], "a-thumbnail.jpg")
        self.assertEqual(Path(routes.file_thumbnail(str(v)).path), self.root / "a-thumbnail.jpg")

    def test_a_reels_own_seo_comes_first(self):
        v = self.files("a.mp4", "a-thumbnail.jpg")
        (self.root / "a-upload.txt").write_text(TEXT)
        with mock.patch.object(routes.reel_store, "reel_for_file", lambda *a: {"project_id": 1, "name": "R", "how": "path"}), \
                mock.patch.object(routes, "_upload_seo", lambda pid: {"title": "From the reel"}), \
                mock.patch.object(routes, "_thumb", lambda pid: None):
            r = routes.reel_seo(str(v))
        self.assertEqual(r["seo"], {"title": "From the reel"})
        self.assertIsNone(r["written"])
        self.assertEqual(r["thumbnail"]["file"], "a-thumbnail.jpg")  # the reel has none

    def test_the_facebook_caption_reaches_the_form(self):
        v = self.files("a.mp4")
        text = self.root / "a-upload.txt"
        text.write_text(TEXT)
        self.assertIsNone(routes.reel_seo(str(v))["facebook"])
        text.write_text(TEXT + "\nFACEBOOK CAPTION\nStop here.")
        os.utime(text, (1, 1))
        want = {"caption": "Stop here.", "name": "a-upload.txt"}
        self.assertEqual(routes.reel_seo(str(v))["facebook"], want)
        with mock.patch.object(routes.reel_store, "reel_for_file", lambda *a: {"project_id": 1, "name": "R", "how": "path"}), \
                mock.patch.object(routes, "_upload_seo", lambda pid: {"title": "From the reel"}), \
                mock.patch.object(routes, "_thumb", lambda pid: None):
            self.assertEqual(routes.reel_seo(str(v))["facebook"], want)

    def test_a_text_read_before_captions_were_kept_is_read_again(self):
        v = self.files("a.mp4")
        (self.root / "a-upload.txt").write_text(TEXT + "\nFACEBOOK CAPTION\nStop here.")
        details.find(v, None)
        with store.connect() as c:
            c.execute("ALTER TABLE file_details DROP COLUMN facebook_caption")  # as an older app left it
        store.init()
        self.assertIsNone(store.get_details(str(v))["facebook_caption"])
        self.assertEqual(details.find(v, None)["facebook_caption"], "Stop here.")

    def test_kept_changed_copied_and_gone(self):
        v = self.files("a.mp4", "a-thumbnail.jpg")
        text = self.root / "a-upload.txt"
        text.write_text("TITLE\nFirst\n\nDESCRIPTION\nOne")
        fp = media.fingerprint(v)
        self.assertEqual(details.find(v, fp)["title"], "First")
        text.write_text("TITLE\nSecond\n\nDESCRIPTION\nTwo")
        os.utime(text, (1, 1))
        self.assertEqual(details.find(v, fp)["title"], "Second")
        copy = self.root / "elsewhere" / "renamed.mp4"
        copy.parent.mkdir()
        copy.write_bytes(v.read_bytes())
        self.assertEqual(details.find(copy, fp)["title"], "Second")
        text.unlink()
        (self.root / "a-thumbnail.jpg").write_text("a new picture")
        os.utime(self.root / "a-thumbnail.jpg", (2, 2))
        self.assertEqual(details.find(v, fp)["title"], "Second")

    def test_the_thumbnail_goes_with_the_upload(self):
        v = self.files("a.mp4", "a-thumbnail.jpg")
        pk = store.save_account("youtube", {"account_id": "UC1", "title": "T", "handle": "@t"})
        up = store.add_upload(pk, {"file_path": str(v), "file_name": v.name, "file_size": 1,
                                   "fingerprint": media.fingerprint(v), "title": "T", "privacy": "private"})
        self.assertTrue(routes._queue_thumbnail(up, None))
        self.assertEqual(Path(store.get_upload(up)["thumbnail_path"]).read_text(), "x")

    def test_a_dropped_connection_does_not_stop_the_uploads(self):
        v = self.files("a.mp4", "a-thumbnail.jpg")
        pk = store.save_account("youtube", {"account_id": "UC1", "title": "T", "handle": "@t"})
        up = store.add_upload(pk, {"file_path": str(v), "file_name": v.name, "file_size": 1, "fingerprint": None,
                                   "title": "T", "privacy": "private"})
        routes._queue_thumbnail(up, None, now=True)
        with mock.patch.object(youtube, "processing_status", lambda *a: "succeeded"), \
                mock.patch.object(youtube, "set_thumbnail", side_effect=httpx.ConnectError("offline")), \
                self.assertLogs("platforms", "WARNING"):
            UploadWorker()._thumbnail(store.get_upload(up))
        self.assertEqual(store.get_upload(up)["thumbnail_status"], "failed")


if __name__ == "__main__":
    unittest.main()
