"""The fonts on this Mac, for the thumbnail editor's font picker.

fontconfig (fc-list) lists every installed face with its family names, weight, file and the languages it covers.
They are grouped into families and sorted into kinds, so the picker can show the styled ones first:

yours     installed by you (no copy of it in /System): always offered first
modern    bold, clean display faces that come with macOS (Impact, Avenir Next, Futura, DIN Condensed…)
elegant   serifs with character (Didot, Bodoni 72, Baskerville…)
hand      handwritten, script and playful faces (Marker Felt, SignPainter, Snell Roundhand…)
plain     everything else that has letters (Arial, Times New Roman, the fonts of other scripts)

Symbol and dingbat fonts, and macOS's private "."-named UI fonts, are left out.
"""

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

CACHE_SECONDS = 600  # a font installed while the app runs shows up within ten minutes
MODERN = {"Impact", "Avenir Next", "Avenir Next Condensed", "Avenir", "Futura", "DIN Condensed", "DIN Alternate",
          "Helvetica Neue", "Arial Black", "Arial Rounded MT Bold", "Gill Sans", "Phosphate", "Galvji", "Skia", "Optima",
          "Rockwell", "PT Sans Narrow", "Charter", "American Typewriter", "Copperplate", "Silom"}
ELEGANT = {"Didot", "Bodoni 72", "Bodoni 72 Oldstyle", "Bodoni 72 Smallcaps", "Baskerville", "Big Caslon", "Hoefler Text",
           "Cochin", "Palatino", "Georgia", "Academy Engraved LET"}
HAND = {"Marker Felt", "Noteworthy", "Bradley Hand", "Chalkboard", "Chalkboard SE", "Chalkduster", "SignPainter",
        "Snell Roundhand", "Brush Script MT", "Savoye LET", "Zapfino", "Apple Chancery", "Party LET", "Trattatello",
        "Luminari", "Papyrus", "Herculanum", "Comic Sans MS"}
NOT_TEXT = {"Webdings", "Wingdings", "Wingdings 2", "Wingdings 3", "Zapf Dingbats", "Symbol", "Apple Symbols",
            "Apple Braille", "Bodoni Ornaments", "Apple Color Emoji", "LastResort"}
# macOS's own fonts that fontconfig finds outside /System (font assets): not yours
SYSTEM_TOO = {"PingFang HK", "PingFang SC", "PingFang TC", "Kefa"}
# general-purpose fonts that happen to cover Arabic, Bangla or Hindi too: not a typeface made for those scripts
GENERIC = {"Arial", "Arial Unicode MS", "Times New Roman", "Courier New", "Tahoma", "Microsoft Sans Serif"}
SCRIPTS = {"latin": "en", "arabic": "ar", "urdu": "ur", "bangla": "bn", "hindi": "hi"}  # script -> a language it needs

_cache: dict = {"at": 0.0, "list": []}
_lock = threading.Lock()


def _fc_list() -> str:
    exe = shutil.which("fc-list") or next((p for p in ("/opt/homebrew/bin/fc-list", "/usr/local/bin/fc-list")
                                           if os.path.exists(p)), None)
    if not exe:
        return ""
    try:
        return subprocess.run([exe, "--format", "%{family}\t%{style}\t%{weight}\t%{file}\t%{lang}\n"],
                              capture_output=True, text=True, timeout=30, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def css_weight(fc_weight: float) -> int:
    """The CSS weight that picks the family's heaviest face (fontconfig: 80 regular, 180 semibold, 200 bold,
    205 extra bold, 210 black). A family with only a regular face stays 400, so it isn't thickened artificially."""
    return 900 if fc_weight >= 205 else 700 if fc_weight >= 200 else 600 if fc_weight >= 180 else 400


def parse(listing: str) -> list[dict]:
    """fc-list's faces as families: [{name, native, weight, italic, own, kind, scripts}], styled kinds first."""
    families: dict[str, dict] = {}
    for line in listing.splitlines():
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        names = [n.strip().replace("\\-", "-") for n in parts[0].split(",") if n.strip()]
        if not names or any(n.startswith(".") for n in names):
            continue  # macOS's private UI fonts
        # the name to ask for: the English one when there is one ("Diwan Thuluth", not "ديوان ثلث")
        name = next((n for n in names if n.isascii()), names[0])
        if name in NOT_TEXT or name.startswith("STIX"):
            continue
        try:
            weight = float(parts[2].split(",")[0] or 80)
        except ValueError:
            weight = 80.0
        f = families.setdefault(name, {"name": name, "native": "", "fc": 0.0, "italic": False, "system": False,
                                       "langs": set(), "file": ""})
        f["native"] = f["native"] or next((n for n in names if not n.isascii() and n != name), "")
        f["fc"] = max(f["fc"], weight)
        f["italic"] = f["italic"] or any(w in parts[1].lower() for w in ("italic", "oblique"))
        f["system"] = f["system"] or parts[3].startswith("/System/")
        f["langs"] |= set(parts[4].strip().split("|"))
        f["file"] = f["file"] or parts[3]
    out = []
    for f in families.values():
        scripts = [s for s, lang in SCRIPTS.items() if lang in f["langs"]]
        if not scripts:
            continue  # a font for another script: nothing the editor's texts are written in
        f["system"] = f["system"] or f["name"] in SYSTEM_TOO
        kind = ("yours" if not f["system"] else "modern" if f["name"] in MODERN else "elegant" if f["name"] in ELEGANT
                else "hand" if f["name"] in HAND else "plain")
        latin = "" if f["name"].isascii() else Path(f["file"]).stem.split("_")[0].split("-")[0]  # "Rupali" for রূপালী
        out.append({"name": f["name"], "native": f["native"], "latin": latin, "weight": css_weight(f["fc"]),
                    "italic": f["italic"], "own": not f["system"], "kind": kind, "scripts": scripts,
                    "generic": f["name"] in GENERIC})
    order = {"yours": 0, "modern": 1, "elegant": 2, "hand": 3, "plain": 4}
    return sorted(out, key=lambda x: (order[x["kind"]], x["name"].casefold()))


def catalog() -> list[dict]:
    """Every font family on this Mac that can write Latin, Arabic, Urdu, Bangla or Hindi text. [] without fc-list."""
    with _lock:
        if _cache["list"] and time.time() - _cache["at"] < CACHE_SECONDS:
            return _cache["list"]
        _cache.update(at=time.time(), list=parse(_fc_list()))
        return _cache["list"]
