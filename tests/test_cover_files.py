"""A hand-made video's own Facebook and Instagram covers: name-facebook-cover.jpg, name-instagram-cover.jpg.

    uv run python -m unittest tests.test_cover_files -v
"""

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="cover-files-tests-"))  # never the real library
os.environ["PLATFORMS_SECRET_STORE"] = "file"
os.environ["PLATFORMS_OPEN_BROWSER"] = "0"

from app.platforms import details


class CoverFiles(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="cover-files-"))
        self.video = self.dir / "011-killing.mp4"
        for n in ("011-killing.mp4", "011-killing-thumbnail.jpg", "011-killing-facebook-cover.jpg",
                  "011-killing-instagram-cover.jpg", "012-other.mp4", "012-other-thumbnail.jpg"):
            (self.dir / n).write_bytes(b"x")

    def test_each_platform_gets_its_own(self):
        self.assertEqual(details.cover(self.video, "facebook").name, "011-killing-facebook-cover.jpg")
        self.assertEqual(details.cover(self.video, "instagram").name, "011-killing-instagram-cover.jpg")

    def test_none_when_there_is_no_cover(self):
        self.assertIsNone(details.cover(self.dir / "012-other.mp4", "facebook"))
        self.assertIsNone(details.cover(Path("/nowhere/at/all.mp4"), "facebook"))

    def test_a_picture_with_only_the_name_is_no_cover(self):
        (self.dir / "012-other.jpg").write_bytes(b"x")
        for platform in ("facebook", "instagram"):
            self.assertIsNone(details.cover(self.dir / "012-other.mp4", platform))
        self.assertEqual(details.files_for(self.dir / "012-other.mp4")[1].name, "012-other-thumbnail.jpg")

    def test_the_other_ways_to_write_the_name(self):
        for n in ("012-other_facebook-cover.png", "012-other instagram-cover.jpeg"):
            (self.dir / n).write_bytes(b"x")
        self.assertEqual(details.cover(self.dir / "012-other.mp4", "facebook").name, "012-other_facebook-cover.png")
        self.assertEqual(details.cover(self.dir / "012-other.mp4", "instagram").name, "012-other instagram-cover.jpeg")

    def test_the_thumbnail_is_still_the_thumbnail(self):
        _, picture = details.files_for(self.video)
        self.assertEqual(picture.name, "011-killing-thumbnail.jpg")


if __name__ == "__main__":
    unittest.main()
