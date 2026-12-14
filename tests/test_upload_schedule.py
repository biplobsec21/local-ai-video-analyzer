"""Scheduled uploads: the publish time is checked, kept, and sent to YouTube as status.publishAt. No network: YouTube's
upload address is faked.

    uv run python -m unittest tests.test_upload_schedule -v
"""

import json
import os
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta
from unittest import mock

os.environ["ANALYZER_DATA_DIR"] = tempfile.mkdtemp(prefix="sched-tests-")  # never the real library

from fastapi import HTTPException

from app.platforms import routes, store, youtube


class FakeResponse:
    status_code = 200
    headers = {"Location": "https://upload.example/session"}

    def json(self):
        return {}


class FakeClient:
    sent: list[dict] = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def post(self, url, params=None, headers=None, content=None):
        FakeClient.sent.append(json.loads(content))
        return FakeResponse()


def start(up: dict) -> dict:
    FakeClient.sent.clear()
    with mock.patch.object(youtube, "_http", FakeClient), mock.patch.object(youtube, "access_token", lambda *a, **k: "t"):
        youtube._start_session(up, 1000, {"account_id": "UC1"})
    return FakeClient.sent[0]["status"]


BASE = {"id": 1, "title": "T", "description": "", "tags": [], "category_id": "22", "privacy": "public",
        "made_for_kids": False, "file_name": "a.mp4"}


class PublishTimeTest(unittest.TestCase):
    def test_checks(self):
        soon = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
        later = (datetime.now(UTC) + timedelta(hours=3)).isoformat()
        far = (datetime.now(UTC) + timedelta(days=400)).isoformat()
        for bad in (soon, far, "2026-12-15T20:00:00", "tomorrow"):
            with self.assertRaises(HTTPException):
                routes._publish_time(bad)
        self.assertIsNone(routes._publish_time(None))
        self.assertAlmostEqual(routes._publish_time(later), time.time() + 3 * 3600, delta=5)
        self.assertAlmostEqual(routes._publish_time(later.replace("+00:00", "Z")), time.time() + 3 * 3600, delta=5)


class SessionTest(unittest.TestCase):
    def setUp(self):
        store.init()

    def test_scheduled_goes_as_private_with_publish_at(self):
        when = time.time() + 7200
        status = start({**BASE, "publish_at": when})
        self.assertEqual(status["privacyStatus"], "private")
        self.assertEqual(status["publishAt"], time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when)))

    def test_not_scheduled(self):
        status = start({**BASE, "publish_at": None})
        self.assertEqual(status["privacyStatus"], "public")
        self.assertNotIn("publishAt", status)

    def test_time_passed_stays_private_with_a_note(self):
        with mock.patch.object(store, "update_upload") as note:
            status = start({**BASE, "publish_at": time.time() - 60})
        self.assertNotIn("publishAt", status)
        self.assertIn("scheduled time passed", note.call_args.kwargs["error"])


if __name__ == "__main__":
    unittest.main()
