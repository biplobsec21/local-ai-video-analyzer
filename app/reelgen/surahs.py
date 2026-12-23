"""The 114 surah names, to put right a surah named wrongly in the SEO: the transcript or the text on screen mishears
or misreads a name ("Surah Al-Ma'arish" for Al-Ma'arij), and the model copies it. A name that is one of the surahs in
any usual spelling (Yaseen, Ya-Sin, Fatiha, Al-Fatihah) is left as it is; one that is not, but is close to exactly one
surah, is that surah."""

import re
from difflib import SequenceMatcher

NAMES = """Al-Fatihah Al-Baqarah Aal-Imran An-Nisa Al-Ma'idah Al-An'am Al-A'raf Al-Anfal At-Tawbah Yunus Hud Yusuf Ar-Ra'd
Ibrahim Al-Hijr An-Nahl Al-Isra Al-Kahf Maryam Ta-Ha Al-Anbiya Al-Hajj Al-Mu'minun An-Nur Al-Furqan Ash-Shu'ara An-Naml
Al-Qasas Al-Ankabut Ar-Rum Luqman As-Sajdah Al-Ahzab Saba Fatir Ya-Sin As-Saffat Sad Az-Zumar Ghafir Fussilat Ash-Shura
Az-Zukhruf Ad-Dukhan Al-Jathiyah Al-Ahqaf Muhammad Al-Fath Al-Hujurat Qaf Adh-Dhariyat At-Tur An-Najm Al-Qamar
Ar-Rahman Al-Waqi'ah Al-Hadid Al-Mujadilah Al-Hashr Al-Mumtahanah As-Saff Al-Jumu'ah Al-Munafiqun At-Taghabun At-Talaq
At-Tahrim Al-Mulk Al-Qalam Al-Haqqah Al-Ma'arij Nuh Al-Jinn Al-Muzzammil Al-Muddaththir Al-Qiyamah Al-Insan
Al-Mursalat An-Naba An-Nazi'at Abasa At-Takwir Al-Infitar Al-Mutaffifin Al-Inshiqaq Al-Buruj At-Tariq Al-A'la
Al-Ghashiyah Al-Fajr Al-Balad Ash-Shams Al-Layl Ad-Duha Ash-Sharh At-Tin Al-Alaq Al-Qadr Al-Bayyinah Az-Zalzalah
Al-Adiyat Al-Qari'ah At-Takathur Al-Asr Al-Humazah Al-Fil Quraysh Al-Ma'un Al-Kawthar Al-Kafirun An-Nasr Al-Masad
Al-Ikhlas Al-Falaq An-Nas""".split()  # noqa: SIM905 -- read as the list in the mushaf, not 114 quoted strings
assert len(NAMES) == 114

CLOSE = 0.75     # this alike to a surah's name (after usual spellings are made one): a misheard form of it
APART = 0.08     # and this much more alike to it than to any other surah
ARTICLE = re.compile(r"^(?:a[lnrstdz]h?|aal|ad[hd]?|ash|az)[-\s]+", re.IGNORECASE)
SURAH = re.compile(r"\b(sura[ht]?)\s+((?:a[lnrstdz]h?|aal|adh|ash)[-\s])?([A-Za-z][\w'’]*(?:-[A-Za-z][\w'’]*)?)", re.IGNORECASE)


def key(name: str) -> str:
    """One form for the usual spellings: Al-Fatihah / fatiha / Al Faatiha, Yaseen / Ya-Sin, Al-Mu'minun / muminoon."""
    k = ARTICLE.sub("", name.strip().lower())
    k = re.sub(r"[^a-z]", "", k).replace("ee", "i").replace("oo", "u").replace("aa", "a")
    k = re.sub(r"(.)\1+", r"\1", k)  # doubled letters: muddaththir / mudathir
    return k.rstrip("h") or k


KEYS = {key(n): n for n in NAMES}
KEYS.update({key(alt): n for alt, n in (("Imran", "Aal-Imran"), ("Yasin", "Ya-Sin"), ("Taha", "Ta-Ha"),
                                        ("Tawba", "At-Tawbah"), ("Taubah", "At-Tawbah"), ("Insha", "Ash-Sharh"),
                                        ("Inshirah", "Ash-Sharh"), ("Dahr", "Al-Insan"), ("Lahab", "Al-Masad"),
                                        ("Tabarak", "Al-Mulk"), ("Mumin", "Ghafir"), ("Hamim Sajdah", "Fussilat"),
                                        ("Bani Israil", "Al-Isra"), ("Kahaf", "Al-Kahf"), ("Rehman", "Ar-Rahman"))})


def known(name: str) -> str | None:
    """The surah this name is, in any usual spelling; None when it isn't one."""
    return KEYS.get(key(name))


def misheard(name: str) -> str | None:
    """The surah a wrong name stands for ("Ma'arish" -> "Al-Ma'arij"), or None: a right name, or not close to just one."""
    k = key(name)
    if not k or k in KEYS or len(k) < 3:
        return None
    ranked = sorted(((SequenceMatcher(None, k, x).ratio(), n) for x, n in KEYS.items()), reverse=True)
    (best, name_), rest = ranked[0], [r for r, n in ranked[1:] if n != ranked[0][1]]
    return name_ if best >= CLOSE and best - (rest[0] if rest else 0) >= APART else None


def wrong_names(text: str) -> list[tuple[str, str]]:
    """(name as written after "Surah", the right name) for each surah named wrongly in the text."""
    out = []
    for m in SURAH.finditer(text):
        written = ((m.group(2) or "") + m.group(3)).strip()
        if (right := misheard(written)) and (written, right) not in out:
            out.append((written, right))
    return out


def put_right(text: str, pairs: list[tuple[str, str]]) -> str:
    """Each wrong name after "Surah" replaced by the right one; in a hashtag-like word (surahalmaarish) too."""
    for wrong, right in pairs:
        text = re.sub(rf"(?<=\s){re.escape(wrong)}(?![\w'’])", right, " " + text, flags=re.IGNORECASE)[1:]
        squashed, good = re.sub(r"[^a-z]", "", wrong.lower()), re.sub(r"[^a-z]", "", right.lower())
        text = re.sub(rf"(?<=sura[ht]){re.escape(squashed)}", good, text, flags=re.IGNORECASE)
    return text
