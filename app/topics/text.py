"""Words as Topic Search compares them: the same form for a search, a topic's names and what is in the databases."""

import re
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache

# Letters with their vowel signs: Bangla and Hindi signs aren't "word characters" to Python
WORD = re.compile(r"(?:[^\W_]|[ऀ-ःऺ-ॏঀ-ঃ়-্ৗ])+")
ACCENTS = re.compile(r"[̀-ًͯ-ٰٟـ]")  # Latin accents, Arabic short vowels
APOSTROPHES = re.compile(r"['’‘ʿʾʻ`´]")
ARABIC = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ی": "ي", "ک": "ك", "ہ": "ه"})


@lru_cache(maxsize=200_000)
def stem(w: str) -> str:
    """prayers, prayer -> prayer. Only plain English endings; the rest is left as it is."""
    if len(w) > 4 and w.isascii():
        if w.endswith("ies"):
            return w[:-3] + "y"
        if w.endswith("s") and not w.endswith(("ss", "us", "is")):
            return w[:-1]
    elif len(w) > 4 and w.endswith(("ের", "ার")):  # Bangla "of": কদরের, রোজার
        return w[:-2] if w.endswith("ের") else w[:-1]
    return w


def words(text: str | None) -> list[str]:
    if not text:
        return []
    text = unicodedata.normalize("NFKD" if text.isascii() else "NFC", text).lower()
    if not text.isascii():
        latin = unicodedata.normalize("NFD", text)
        text = unicodedata.normalize("NFC", ACCENTS.sub("", latin)).translate(ARABIC)
    return WORD.findall(APOSTROPHES.sub("", text))


def flat(text: str | None) -> str:
    """The words between single spaces, with one at each end, so that " night of decree " is found by plain `in`."""
    return " " + " ".join(stem(w) for w in words(text)) + " "


# ---------- how it sounds, for names spelled by ear ("sabe e kdr" for Shab-e-Qadr) ----------

JOINING = {"e", "i", "o", "u", "a", "al", "ul", "el", "ur", "er", "il", "ar", "as", "ad"}
SOUNDS = (("sh", "s"), ("ch", "s"), ("ph", "f"), ("kh", "k"), ("gh", "g"), ("dh", "d"), ("th", "t"), ("zh", "z"), ("bh", "b"), ("jh", "j"),
          ("ck", "k"), ("q", "k"), ("c", "k"), ("x", "ks"), ("z", "j"), ("v", "b"))


def _squeeze(w: str) -> str:
    for a, b in SOUNDS:
        w = w.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", w)


def sound(ws: list[str]) -> tuple[str, str]:
    """(the consonants, all the letters) of a few words as they sound. Empty when there is nothing to go by."""
    ws = [w for w in ws if w.isascii() and w.isalpha()]
    kept = [w for w in ws if w not in JOINING] or ws
    letters = [_squeeze(w) for w in kept]
    bones = "".join(("a" if w[0] in "aeiou" else w[0]) + re.sub(r"[aeiouyhw]", "", w[1:]) for w in letters if w)
    return re.sub(r"(.)\1+", r"\1", bones), "".join(letters)


def alike(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b, autojunk=False).ratio()
