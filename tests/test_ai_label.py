"""The AI label an upload carries to YouTube, Facebook and Instagram, and the frame Instagram shows of a video that starts
black. Google and Meta are faked.

    uv run python -m unittest tests.test_ai_label -v
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="ai-label-tests-"))  # never the real library
os.environ["PLATFORMS_SECRET_STORE"] = "file"  # never the Keychain
os.environ["PLATFORMS_OPEN_BROWSER"] = "0"

from app.platforms import instagram, routes, store
from tests import test_instagram, test_reschedule, test_upload_schedule


class Base(test_instagram.Instagram):
    """Only its helpers: its own tests run in test_instagram."""


for _name in [n for n in dir(test_instagram.Instagram) if n.startswith("test_")]:
    setattr(Base, _name, None)


class AiLabel(Base):
    def test_facebook_and_instagram_say_so_only_when_asked(self):
        self.connect()
        for n, on in enumerate((True, False), 1):
            r = self.queue(self.page()["id"], file_path=self.video(), description="Hi", when="now", instagram=True,
                           facebook_story=True, **({"ai_label": True} if on else {}))
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual((r.json()["ai_label"], r.json()["instagram_upload"]["ai_label"]), (int(on), int(on)))
            before = set(self.fb.posted)
            self.run_queue()  # the story's finish form is checked by FakeMeta: no label there
            reel, = set(self.fb.posted) - before
            want = "true" if on else None
            self.assertEqual(self.fb.posted[reel].get("is_ai_generated"), want)
            self.assertEqual(self.fb.containers[f"c{n}"].get("is_ai_generated"), want)

    def test_youtube(self):
        self.assertNotIn("containsSyntheticMedia", test_upload_schedule.start(test_upload_schedule.BASE))
        self.assertIs(test_upload_schedule.start({**test_upload_schedule.BASE, "ai_label": 1})["containsSyntheticMedia"], True)
        pk = store.save_account("youtube", {"account_id": "UCai", "title": "C", "handle": "@ai"})
        for on in (True, False):
            r = self.api.post(f"/api/platforms/youtube/accounts/{pk}/uploads", json={
                "file_path": self.video(), "title": "T", "made_for_kids": False, "ai_label": on})
            self.assertEqual((r.status_code, r.json()["ai_label"]), (200, int(on)), r.text)

    def test_every_upload_of_a_bulk_one(self):
        self.connect()
        pk = store.save_account("youtube", {"account_id": "UCai", "title": "C", "handle": "@ai"})
        with mock.patch.object(routes.media, "probe", return_value={"duration_sec": 30.0}):
            r = self.api.post("/api/platforms/bulk/uploads", json={
                "videos": [{"file_path": self.video(), "title": "T", "description": "d", "tags": [],
                            "to": [{"account_id": pk}, {"account_id": self.page()["id"], "instagram": True}]}],
                "when": "now", "made_for_kids": False, "ai_label": True}).json()
        ups = [store.get_upload(i) for x in r["results"] for i in x["upload_ids"]]
        self.assertEqual([u["ai_label"] for u in ups], [1, 1, 1], r)


class KeepsTheLabel(test_reschedule.RescheduleTest):
    def test_a_new_time_keeps_youtubes_label(self):
        self.yt.status["containsSyntheticMedia"] = True
        store.set_can_edit(self.pk, True)
        self.assertEqual(self.move(test_reschedule.ahead(5)).status_code, 200)
        self.assertIs(self.yt.updates[0][1]["status"]["containsSyntheticMedia"], True)


for _name in [n for n in dir(test_reschedule.RescheduleTest) if n.startswith("test_")]:
    setattr(KeepsTheLabel, _name, None)


class FirstPicture(Base):
    def test_a_black_start_is_skipped(self):
        folder = Path(tempfile.mkdtemp())

        def made(name, *lavfi):
            dest = folder / name
            subprocess.run(["ffmpeg", "-v", "error", "-y", *(a for s in lavfi for a in ("-f", "lavfi", "-i", s)), "-filter_complex",
                            "".join(f"[{i}:v]" for i in range(len(lavfi))) + f"concat=n={len(lavfi)}[v]", "-map", "[v]",
                            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(dest)], check=True)
            return dest
        black, shows = "color=black:s=160x120:r=30:d=0.5", "testsrc2=s=160x120:r=30:d=3"
        self.assertAlmostEqual(instagram._first_picture(made("a.mp4", black, shows)), 1500, delta=60)
        self.assertIsNone(instagram._first_picture(made("b.mp4", shows, black)))  # black later on is no trouble
        self.assertIsNone(instagram._first_picture(made("c.mp4", black)))
        self.connect()
        self.queue(self.page()["id"], file_path=str(folder / "a.mp4"), description="Hi", when="now", instagram=True)
        self.run_queue()
        self.assertAlmostEqual(int(self.fb.containers["c1"]["thumb_offset"]), 1500, delta=60)


class Panels(unittest.TestCase):
    """Each upload panel has its own AI choice (an id used once), reads it and sends it."""

    def test_asked_and_sent(self):
        tools = Path(routes.__file__).resolve().parents[1] / "static" / "tools"
        for page, box, read in (("platforms/platforms.js", "f-ai-label", "$('#f-ai-label')?.checked"),
                                ("platforms/fbpost.js", "fp-ai", "e.target.id === 'fp-ai'"),
                                ("exported-items/bulk.js", "b-ai", "t.id === 'b-ai'")):
            js = (tools / page).read_text()
            self.assertEqual(js.count(f'id="{box}"'), 1, page)
            self.assertIn(read, js)
            self.assertRegex(js, r"ai_label: (f\.ai_label|post\.ai|form\.ai)\b")


if __name__ == "__main__":
    unittest.main()
