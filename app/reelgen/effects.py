"""The look of a reel: one table of presets, each with the CSS the editor previews and the ffmpeg filter the
export uses, so the two stay paired. Also the project settings and their defaults."""

import copy
import os
import re
import shutil
import subprocess
import threading
import time

from .. import analyzer

ASPECTS = {
    "9:16": {"label": "Vertical 9:16", "width": 1080, "height": 1920},
    "1:1": {"label": "Square 1:1", "width": 1080, "height": 1080},
    "16:9": {"label": "Landscape 16:9", "width": 1920, "height": 1080},
}

FITS = {
    "fill": {"label": "Fill the frame (crop)"},
    "blur": {"label": "Whole clip on a blurred background"},
}

LOOKS = {
    "none": {"label": "None", "css": "none", "ff": ""},
    "warm": {"label": "Warm", "css": "sepia(.2) saturate(1.15) hue-rotate(-6deg)",
             "ff": "colorbalance=rs=.08:gs=.02:bs=-.08:rm=.06:bm=-.06,eq=saturation=1.1"},
    "cool": {"label": "Cool", "css": "saturate(1.05) hue-rotate(10deg) brightness(1.02)",
             "ff": "colorbalance=rs=-.06:bs=.08:rm=-.04:bm=.06,eq=brightness=.01"},
    "vivid": {"label": "Vivid", "css": "saturate(1.35) contrast(1.08)", "ff": "eq=saturation=1.35:contrast=1.08"},
    "bw": {"label": "Black and white", "css": "grayscale(1) contrast(1.1)", "ff": "hue=s=0,eq=contrast=1.1"},
}

MOTIONS = {
    "none": {"label": "None"},
    "zoom": {"label": "Gentle zoom (Ken Burns)", "amount": 0.08},
}

TRANSITIONS = {
    "cut": {"label": "Cut"},
    "crossfade": {"label": "Crossfade"},
}

# Subtitle colours by name, as CSS #RRGGBB (ASS wants &HBBGGRR&, see subtitles.py).
COLORS = {
    "white": "#FFFFFF", "yellow": "#FFFF00", "green": "#00FF00", "cyan": "#00FFFF",
    "orange": "#FFA500", "pink": "#FF69B4", "red": "#FF0000", "black": "#000000",
}

# Fonts shown first in the picker. Every font installed on this Mac can be used too (system_fonts()): libass
# (export) and the editor's preview find the same faces by family name. "auto" picks by language.
FONTS = ["auto", "Helvetica Neue", "Avenir Next", "Futura", "Arial Rounded MT Bold", "Kohinoor Bangla", "Geeza Pro"]
FONT_BY_LANGUAGE = {"bn": "Kohinoor Bangla", "ar": "Geeza Pro", "ur": "Geeza Pro", "fa": "Geeza Pro"}
DEFAULT_FONT = "Helvetica Neue"
FONT_CACHE_SECONDS = 600  # fonts installed while the app runs show up within ten minutes

_fonts: dict = {"at": 0.0, "list": []}
_fonts_lock = threading.Lock()


def system_fonts() -> list[str]:
    """Font families installed on this Mac (system, /Library and your own), as fontconfig sees them, which is
    what libass uses for the export. Empty if fontconfig's fc-list isn't there."""
    with _fonts_lock:
        if _fonts["list"] and time.time() - _fonts["at"] < FONT_CACHE_SECONDS:
            return _fonts["list"]
        exe = shutil.which("fc-list") or next((p for p in ("/opt/homebrew/bin/fc-list", "/usr/local/bin/fc-list")
                                               if os.path.exists(p)), None)
        names: set[str] = set()
        if exe:
            try:
                out = subprocess.run([exe, ":", "family"], capture_output=True, text=True, timeout=20, check=False).stdout
            except (OSError, subprocess.SubprocessError):
                out = ""
            for line in out.splitlines():
                family = line.split(",")[0].strip().replace("\\-", "-")
                if family and not family.startswith("."):  # dot-names are macOS's private UI fonts
                    names.add(family)
        _fonts.update(at=time.time(), list=sorted(names, key=str.casefold))
        return _fonts["list"]


def font_allowed(name) -> bool:
    return isinstance(name, str) and (name in FONTS or name in system_fonts())


# Text and rectangles laid over the video (overlays.py burns them in, overlays.js draws and edits them).
# Positions and sizes are shares of the frame: x, y is a rectangle's top-left corner, or the point a text is
# anchored at (its left, centre or right edge by `align`, its vertical middle). Later overlays are on top.
OVERLAY_LIMIT = 40
OVERLAY_KINDS = ("rect", "text", "blur", "image")  # blur: an area of the footage blurred; image: a picture you add
IMAGE_NAME = re.compile(r"^[a-z0-9]{8,32}\.(png|jpg|webp)$")  # an image layer's file in the reel's folder (overlays/)
BLUR_SIGMA = 30  # the strongest blur (strength 100), px at 1080; render.blur_graph and overlays.js use it
ALIGNS = ("left", "center", "right")
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
_OVERLAY_ID = re.compile(r"^[a-z0-9]{1,16}$")


def _hex(value, default: str) -> str:
    return value.upper() if isinstance(value, str) and _HEX.match(value) else default


def clean_overlays(raw) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for o in (raw if isinstance(raw, list) else [])[:OVERLAY_LIMIT]:
        if not isinstance(o, dict) or o.get("kind") not in OVERLAY_KINDS:
            continue
        oid = o.get("id")
        if not (isinstance(oid, str) and _OVERLAY_ID.match(oid)) or oid in seen:
            oid = next(f"o{n}" for n in range(1, OVERLAY_LIMIT * 2 + 2) if f"o{n}" not in seen)
        seen.add(oid)
        start = round(_num(o.get("start"), 0, 36000, 0), 2)
        end = round(_num(o.get("end"), 0, 36000, start + 3), 2)
        c = {
            "id": oid, "kind": o["kind"], "start": start, "end": max(end, round(start + 0.1, 2)),
            "x": round(_num(o.get("x"), -1, 2, 0.5), 4), "y": round(_num(o.get("y"), -1, 2, 0.5), 4),
            "opacity": round(_num(o.get("opacity"), 0, 100, 100)), "fade": bool(o.get("fade", False)),
        }
        if o["kind"] == "image":
            src = o.get("src") if isinstance(o.get("src"), str) and IMAGE_NAME.match(o["src"]) else None
            if not src:
                continue  # no picture: nothing to show
            c.update({
                "src": src, "name": str(o.get("name") or "")[:80],  # the file it came from, for its label
                "w": round(_num(o.get("w"), 0.01, 3, 0.4), 4), "h": round(_num(o.get("h"), 0.01, 3, 0.4), 4),
                "ar": round(_num(o.get("ar"), 0.02, 50, 1), 4),  # its own width / height, to keep its shape
            })
        elif o["kind"] == "blur":
            c.update({
                "w": round(_num(o.get("w"), 0.01, 3, 0.3), 4), "h": round(_num(o.get("h"), 0.01, 3, 0.08), 4),
                "strength": round(_num(o.get("strength"), 1, 100, 60)),  # % of BLUR_SIGMA
                "opacity": 100, "fade": False,  # a blur is there or not
            })
        elif o["kind"] == "rect":
            c.update({
                "w": round(_num(o.get("w"), 0.01, 3, 0.5), 4), "h": round(_num(o.get("h"), 0.01, 3, 0.15), 4),
                "fill": _hex(o.get("fill"), "#000000"),
                "radius": round(_num(o.get("radius"), 0, 100, 0)),        # % of half the shorter side (100: pill)
                "stroke": round(_num(o.get("stroke"), 0, 40, 0), 1),       # border, px at 1080
                "stroke_color": _hex(o.get("stroke_color"), "#FFFFFF"),
            })
        else:
            text = o.get("text") if isinstance(o.get("text"), str) else ""
            font = o.get("font")
            c.update({
                "text": text.replace("\r", "")[:500],
                "font": font if font_allowed(font) else "auto",
                "size": round(_num(o.get("size"), 2, 30, 7), 1),           # % of the frame's short side
                "color": _hex(o.get("color"), "#FFFFFF"),
                "bold": bool(o.get("bold", True)),
                "align": _pick(o.get("align"), ALIGNS, "center"),
                "outline": round(_num(o.get("outline"), 0, 12, 0), 1),    # px at 1080
                "outline_color": _hex(o.get("outline_color"), "#000000"),
            })
        out.append(c)
    return out


# Background audio: files laid under the narration on the timeline's Audio lane (audio.py mixes them in on export,
# preview.js plays them). Each plays from `in_point` of its file during start..end of the reel; with `loop` the file
# starts over from its beginning when it runs out. Like overlays they belong to one reel.
AUDIO_LIMIT = 8
AUDIO_NAME = re.compile(r"^[a-f0-9]{16}\.m4a$")  # a file in the reel's folder (audio/), converted when it was added
AUDIO_MIN = 0.2  # seconds


def clean_audio(raw) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for a in raw if isinstance(raw, list) else []:
        if len(out) >= AUDIO_LIMIT:
            break
        if not isinstance(a, dict) or not isinstance(a.get("src"), str) or not AUDIO_NAME.match(a["src"]):
            continue
        length = round(_num(a.get("length"), 0, 36000, 0), 3)  # of the file, seconds
        if length < AUDIO_MIN:
            continue
        aid = a.get("id")
        if not (isinstance(aid, str) and _OVERLAY_ID.match(aid)) or aid in seen:
            aid = next(f"a{n}" for n in range(1, AUDIO_LIMIT * 2 + 2) if f"a{n}" not in seen)
        seen.add(aid)
        loop = bool(a.get("loop", True))
        in_point = round(_num(a.get("in_point"), 0, length - AUDIO_MIN, 0), 2)
        start = round(_num(a.get("start"), 0, 36000, 0), 2)
        end = max(round(_num(a.get("end"), 0, 36000, start + length), 2), round(start + AUDIO_MIN, 2))
        if not loop:  # it stops where its file does
            end = min(end, round(start + length - in_point, 2))
        out.append({
            "id": aid, "src": a["src"], "name": str(a.get("name") or "")[:80], "length": length,
            "start": start, "end": end, "in_point": in_point, "loop": loop,
            "volume": round(_num(a.get("volume"), 0, 100, 20)),  # % of the file's own loudness
            "fade_in": round(_num(a.get("fade_in"), 0, 10, 0), 1), "fade_out": round(_num(a.get("fade_out"), 0, 10, 1.5), 1),
        })
    return out


POSITIONS = ("bottom", "middle", "top")
DIM_MAX = 90  # a fully black frame would hide the footage

# Making the text stand out, all 0-100 (0 = off):
#   dim             a black layer over all of the footage (under the text), dim % opaque
#   vignette        the frame's edges darken
#   backdrop        a soft dark band behind the subtitles
#   backdrop_blur   the footage behind the subtitles is blurred, in the same soft band
#   box_opacity     a box of box colour behind each line of text

DEFAULT_SETTINGS = {
    "aspect": "9:16",
    "fit": "fill",
    "look": "none",
    "motion": "none",
    "transition": "cut",
    "transition_seconds": 0.4,
    "vignette": 0,
    "dim": 0,
    "subtitles": {
        "show": True,
        "font": "auto",
        "size": 8,        # % of the frame's short side (86 px on 1080)
        "color": "white",
        "highlight": "yellow",
        "outline": 5,     # px at 1080
        "position": "bottom",
        "margin": 22,     # % of the frame height, from the bottom or top edge
        "words": 3,       # words on screen at once
        "gap": 0.6,       # a pause this long (s) starts a new group of words
        "pop": True,      # the spoken word briefly grows
        "backdrop": 0,
        "backdrop_blur": 0,
        "box": "black",
        "box_opacity": 0,
    },
    "overlays": [],
    "audio": [],
    # Footage focus: suggestions favour these library categories ("favourites" and "custom:<id>" too) and topic
    # words ("flower", "mosque"), or with
    # "only" use nothing else. Like overlays it belongs to one reel (set in the bulk panel or the editor).
    "footage": {"categories": [], "topics": [], "only": False, "original": False},
    # The channel name (or any short text) as a faint watermark at the right middle of every frame. Like the
    # subtitles it comes from "your default", so it is set once for every new reel.
    "watermark": {"text": "", "opacity": 15, "size": 3},
    # The vintage finish (finish.py), on for every new reel; a reel made before it existed has none (FINISH_OFF).
    "finish": {
        "vintage": 60,          # 0-100: faded warm film colour, a soft glow around bright parts, darker edges
        "grain": 35,            # 0-100: film grain
        "flicker": 30,          # 0-100: the picture's brightness wavers a little, like old film
        "flare": 35,            # 0-100: a small lens flare and a soft light leak
        "border": True,         # a line along the frame's edge that grows as the reel plays (a timeline)
        "border_color": "auto",  # "auto": a different colour for each reel (BORDER_COLORS), or #RRGGBB
        "subscribe": "auto",    # SUBSCRIBE_STYLES, "auto": a different one for each reel, or "off"
    },
}
FINISH_OFF = {"vintage": 0, "grain": 0, "flicker": 0, "flare": 0, "border": False, "border_color": "auto",
              "subscribe": "off"}
# The timeline border's colours when it is "auto"; each reel gets one by its id
BORDER_COLORS = ["#FFC42E", "#FF6B5A", "#3DD6C6", "#B98CFF", "#7EE081", "#FF9F43", "#5AC8FA", "#FF7EB6",
                 "#E8D8B0", "#F5E663"]
# The animated subscribe button (assets/subscribe-<style>.mov), shown twice in a long reel and once at the end
SUBSCRIBE_STYLES = {
    "classic": {"label": "Red button"},
    "row": {"label": "Like, subscribe, bell"},
    "outline": {"label": "Outline button"},
}


def clean_finish(raw, base: dict | None) -> dict:
    """The vintage finish with every key present. Nothing given: the base's finish, or none at all (FINISH_OFF)
    when there is no base (a reel saved before the finish existed keeps its look)."""
    base = {**FINISH_OFF, **(base or {})}
    if not isinstance(raw, dict):
        return dict(base)
    color = raw.get("border_color", base["border_color"])
    sub = raw.get("subscribe", base["subscribe"])
    return {
        **{k: round(_num(raw.get(k), 0, 100, base[k])) for k in ("vintage", "grain", "flicker", "flare")},
        "border": bool(raw.get("border", base["border"])),
        "border_color": color.upper() if isinstance(color, str) and _HEX.match(color) else "auto",
        "subscribe": sub if sub in SUBSCRIBE_STYLES or sub in ("auto", "off") else "auto",
    }
WATERMARK_MAX = 40  # characters
TOPICS_MAX = 12
# The favourites, or a category made by hand in Footage Analyzer (db.FAVOURITES, db.CUSTOM_PREFIX)
CUSTOM_CATEGORY = re.compile(r"favourites|custom:[0-9]{1,15}")


def clean_footage(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    cats = [c for c in dict.fromkeys(raw.get("categories") or [])
            if c in analyzer.CATEGORY_GUIDE or CUSTOM_CATEGORY.fullmatch(str(c))]
    topics = []
    for t in raw.get("topics") or []:
        t = " ".join(str(t).lower().replace("_", " ").split())[:30]
        if len(t) >= 2 and t not in topics:
            topics.append(t)
    topics = topics[:TOPICS_MAX]
    return {"categories": cats, "topics": topics, "only": bool(raw.get("only")) and bool(cats or topics),
            # keep the reel's own video instead of matching library footage (a reel made from a video)
            "original": bool(raw.get("original"))}


def _pick(value, allowed, default):
    return value if value in allowed else default


def _num(value, low, high, default):
    try:
        return min(max(float(value), low), high)
    except (TypeError, ValueError):
        return default


def clean_settings(raw: dict | None, base: dict | None = None) -> dict:
    """Settings with every key present and every value allowed (unknown keys dropped). The vintage finish is the
    one exception to "missing comes from the base": with no base given, a reel without one gets none."""
    finish_base = (base or {}).get("finish")
    base = copy.deepcopy(base or DEFAULT_SETTINGS)
    raw = raw or {}
    out = {
        "aspect": _pick(raw.get("aspect"), ASPECTS, base["aspect"]),
        "fit": _pick(raw.get("fit"), FITS, base["fit"]),
        "look": _pick(raw.get("look"), LOOKS, base["look"]),
        "motion": _pick(raw.get("motion"), MOTIONS, base["motion"]),
        "transition": _pick(raw.get("transition"), TRANSITIONS, base["transition"]),
        "transition_seconds": round(_num(raw.get("transition_seconds"), 0.1, 1.5, base["transition_seconds"]), 2),
        "vignette": round(_num(raw.get("vignette"), 0, 100, base.get("vignette", 0))),
        "dim": round(_num(raw.get("dim"), 0, DIM_MAX, base.get("dim", 0))),
    }
    sub_raw, sub_base = raw.get("subtitles") or {}, base["subtitles"]
    font = sub_raw.get("font")
    color = sub_raw.get("color")
    highlight = sub_raw.get("highlight")
    out["subtitles"] = {
        "show": bool(sub_raw.get("show", sub_base["show"])),
        "font": font if font_allowed(font) else (sub_base["font"] if font_allowed(sub_base["font"]) else "auto"),
        "size": round(_num(sub_raw.get("size"), 3, 16, sub_base["size"]), 1),
        "color": color if color in COLORS else sub_base["color"],
        "highlight": highlight if highlight in COLORS else sub_base["highlight"],
        "outline": round(_num(sub_raw.get("outline"), 0, 12, sub_base["outline"]), 1),
        "position": _pick(sub_raw.get("position"), POSITIONS, sub_base["position"]),
        "margin": round(_num(sub_raw.get("margin"), 2, 45, sub_base["margin"]), 1),
        "words": int(_num(sub_raw.get("words"), 1, 6, sub_base["words"])),
        "gap": round(_num(sub_raw.get("gap"), 0.2, 2.0, sub_base["gap"]), 2),
        "pop": bool(sub_raw.get("pop", sub_base["pop"])),
        "backdrop": round(_num(sub_raw.get("backdrop"), 0, 100, sub_base.get("backdrop", 0))),
        "backdrop_blur": round(_num(sub_raw.get("backdrop_blur"), 0, 100, sub_base.get("backdrop_blur", 0))),
        "box": sub_raw.get("box") if sub_raw.get("box") in COLORS else sub_base.get("box", "black"),
        "box_opacity": round(_num(sub_raw.get("box_opacity"), 0, 100, sub_base.get("box_opacity", 0))),
    }
    wm_raw, wm_base = raw.get("watermark") or {}, base.get("watermark") or DEFAULT_SETTINGS["watermark"]
    text = wm_raw.get("text", wm_base.get("text", ""))
    out["watermark"] = {
        "text": " ".join(str(text or "").split())[:WATERMARK_MAX],
        "opacity": round(_num(wm_raw.get("opacity"), 5, 60, wm_base.get("opacity", 15))),     # %
        "size": round(_num(wm_raw.get("size"), 1.5, 6, wm_base.get("size", 3)), 1),           # % of the short side
    }
    out["finish"] = clean_finish(raw.get("finish"), finish_base)
    out["overlays"] = clean_overlays(raw.get("overlays"))  # belong to one reel: never taken from the defaults
    out["audio"] = clean_audio(raw.get("audio"))  # the same
    out["footage"] = clean_footage(raw.get("footage"))  # the same
    return out


def size_of(settings: dict) -> tuple[int, int]:
    a = ASPECTS[settings["aspect"]]
    return a["width"], a["height"]


def catalog() -> dict:
    """Everything the editor needs to draw the settings panel and preview the presets."""
    return {
        "aspects": ASPECTS, "fits": FITS, "looks": {k: {"label": v["label"], "css": v["css"]} for k, v in LOOKS.items()},
        "motions": MOTIONS, "transitions": TRANSITIONS, "colors": COLORS, "fonts": FONTS,
        "system_fonts": system_fonts(),
        "font_by_language": FONT_BY_LANGUAGE, "default_font": DEFAULT_FONT, "positions": list(POSITIONS),
        "defaults": DEFAULT_SETTINGS, "subscribe_styles": SUBSCRIBE_STYLES, "border_colors": BORDER_COLORS,
    }
