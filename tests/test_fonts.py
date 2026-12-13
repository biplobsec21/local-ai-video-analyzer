"""The font list of the thumbnail editor (app/reelgen/fonts.py): fc-list's faces grouped into families.

    uv run python -m unittest discover -s tests -v
"""

import os
import tempfile
import unittest

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="font-tests-"))  # never the real library

from app.reelgen import fonts

LISTING = "\n".join("\t".join(x) for x in [
    ("Chakra Petch", "Regular", "80", "/Users/me/Library/Fonts/ChakraPetch-Regular.ttf", "en|fr"),
    ("Chakra Petch,Chakra Petch SemiBold", "SemiBold,Regular", "180", "/Users/me/Library/Fonts/ChakraPetch-SemiBold.ttf", "en|fr"),
    ("Chakra Petch", "Bold Italic", "200", "/Users/me/Library/Fonts/ChakraPetch-BoldItalic.ttf", "en|fr"),
    ("Impact", "Regular", "80", "/System/Library/Fonts/Supplemental/Impact.ttf", "en"),
    ("Avenir Next,Avenir Next Heavy", "Heavy,Regular", "210", "/System/Library/Fonts/Avenir Next.ttc", "en"),
    ("Avenir Next", "Regular", "80", "/Users/me/Library/Fonts/Avenir Next.ttc", "en"),  # a copy of a system font
    ("ديوان ثلث,Diwan Thuluth", "عادي,Regular", "80", "/System/Library/Fonts/Supplemental/Diwan Thuluth.ttf", "ar"),
    ("রূপালী", "Bold", "200", "/Users/me/Library/Fonts/Rupali_0.72_bld.ttf", "as|bn"),
    ("Arial", "Bold", "200", "/System/Library/Fonts/Supplemental/Arial Bold.ttf", "en|ar"),
    ("Didot", "Bold", "200", "/System/Library/Fonts/Supplemental/Didot.ttc", "en"),
    ("Marker Felt", "Wide", "200", "/System/Library/Fonts/MarkerFelt.ttc", "en"),
    (".SF NS", "Regular", "80", "/System/Library/Fonts/SFNS.ttf", "en"),               # a private UI font
    ("Webdings", "Regular", "80", "/System/Library/Fonts/Supplemental/Webdings.ttf", "en"),  # symbols
    ("Khmer MN", "Regular", "80", "/System/Library/Fonts/Supplemental/Khmer MN.ttc", "km"),  # another script
    ("PingFang SC", "Semibold", "180", "/Users/me/Library/Fonts/PingFang.ttc", "en|zh-cn"),  # macOS's, outside /System
])


class Fonts(unittest.TestCase):
    def setUp(self):
        self.fonts = {f["name"]: f for f in fonts.parse(LISTING)}

    def test_faces_become_families_with_their_heaviest_weight(self):
        self.assertEqual(self.fonts["Chakra Petch"]["weight"], 700)
        self.assertTrue(self.fonts["Chakra Petch"]["italic"])
        self.assertEqual(self.fonts["Avenir Next"]["weight"], 900)
        self.assertEqual(self.fonts["Impact"]["weight"], 400)  # one regular face: not thickened

    def test_your_own_fonts_come_first_and_copies_of_system_fonts_are_not_yours(self):
        names = [f["name"] for f in fonts.parse(LISTING)]
        self.assertEqual(self.fonts["Chakra Petch"]["kind"], "yours")
        self.assertEqual(self.fonts["রূপালী"]["kind"], "yours")
        self.assertEqual(self.fonts["Avenir Next"]["kind"], "modern")  # also in /System
        self.assertEqual(self.fonts["PingFang SC"]["kind"], "plain")
        self.assertLess(names.index("Chakra Petch"), names.index("Avenir Next"))
        self.assertLess(names.index("Avenir Next"), names.index("Arial"))

    def test_kinds(self):
        self.assertEqual([self.fonts[n]["kind"] for n in ("Impact", "Didot", "Marker Felt", "Arial")],
                         ["modern", "elegant", "hand", "plain"])

    def test_names_and_scripts(self):
        thuluth = self.fonts["Diwan Thuluth"]  # asked for by its English name, shown with its own
        self.assertEqual((thuluth["native"], thuluth["scripts"]), ("ديوان ثلث", ["arabic"]))
        self.assertEqual((self.fonts["রূপালী"]["latin"], self.fonts["রূপালী"]["scripts"]), ("Rupali", ["bangla"]))
        self.assertEqual(self.fonts["Arial"]["scripts"], ["latin", "arabic"])
        self.assertTrue(self.fonts["Arial"]["generic"])
        self.assertFalse(self.fonts["Diwan Thuluth"]["generic"])

    def test_what_is_left_out(self):
        for name in (".SF NS", "Webdings", "Khmer MN"):
            self.assertNotIn(name, self.fonts)

    def test_no_fontconfig_is_an_empty_list(self):
        self.assertEqual(fonts.parse(""), [])


if __name__ == "__main__":
    unittest.main()
