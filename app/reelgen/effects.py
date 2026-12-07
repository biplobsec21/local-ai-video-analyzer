"""The look of a reel: one table of presets, each with the CSS the editor previews and the ffmpeg filter the
export uses, so the two stay paired. Also the project settings and their defaults."""

import copy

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

# macOS system fonts: libass (export) and the editor find the same faces. "auto" picks by language.
FONTS = ["auto", "Helvetica Neue", "Avenir Next", "Futura", "Arial Rounded MT Bold", "Kohinoor Bangla", "Geeza Pro"]
FONT_BY_LANGUAGE = {"bn": "Kohinoor Bangla", "ar": "Geeza Pro", "ur": "Geeza Pro", "fa": "Geeza Pro"}
DEFAULT_FONT = "Helvetica Neue"

POSITIONS = ("bottom", "middle", "top")

DEFAULT_SETTINGS = {
    "aspect": "9:16",
    "fit": "fill",
    "look": "none",
    "motion": "none",
    "transition": "cut",
    "transition_seconds": 0.4,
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
    },
}


def _pick(value, allowed, default):
    return value if value in allowed else default


def _num(value, low, high, default):
    try:
        return min(max(float(value), low), high)
    except (TypeError, ValueError):
        return default


def clean_settings(raw: dict | None, base: dict | None = None) -> dict:
    """Settings with every key present and every value allowed (unknown keys dropped)."""
    base = copy.deepcopy(base or DEFAULT_SETTINGS)
    raw = raw or {}
    out = {
        "aspect": _pick(raw.get("aspect"), ASPECTS, base["aspect"]),
        "fit": _pick(raw.get("fit"), FITS, base["fit"]),
        "look": _pick(raw.get("look"), LOOKS, base["look"]),
        "motion": _pick(raw.get("motion"), MOTIONS, base["motion"]),
        "transition": _pick(raw.get("transition"), TRANSITIONS, base["transition"]),
        "transition_seconds": round(_num(raw.get("transition_seconds"), 0.1, 1.5, base["transition_seconds"]), 2),
    }
    sub_raw, sub_base = raw.get("subtitles") or {}, base["subtitles"]
    color = sub_raw.get("color")
    highlight = sub_raw.get("highlight")
    out["subtitles"] = {
        "show": bool(sub_raw.get("show", sub_base["show"])),
        "font": _pick(sub_raw.get("font"), FONTS, sub_base["font"]),
        "size": round(_num(sub_raw.get("size"), 3, 16, sub_base["size"]), 1),
        "color": color if color in COLORS else sub_base["color"],
        "highlight": highlight if highlight in COLORS else sub_base["highlight"],
        "outline": round(_num(sub_raw.get("outline"), 0, 12, sub_base["outline"]), 1),
        "position": _pick(sub_raw.get("position"), POSITIONS, sub_base["position"]),
        "margin": round(_num(sub_raw.get("margin"), 2, 45, sub_base["margin"]), 1),
        "words": int(_num(sub_raw.get("words"), 1, 6, sub_base["words"])),
        "gap": round(_num(sub_raw.get("gap"), 0.2, 2.0, sub_base["gap"]), 2),
        "pop": bool(sub_raw.get("pop", sub_base["pop"])),
    }
    return out


def size_of(settings: dict) -> tuple[int, int]:
    a = ASPECTS[settings["aspect"]]
    return a["width"], a["height"]


def catalog() -> dict:
    """Everything the editor needs to draw the settings panel and preview the presets."""
    return {
        "aspects": ASPECTS, "fits": FITS, "looks": {k: {"label": v["label"], "css": v["css"]} for k, v in LOOKS.items()},
        "motions": MOTIONS, "transitions": TRANSITIONS, "colors": COLORS, "fonts": FONTS,
        "font_by_language": FONT_BY_LANGUAGE, "default_font": DEFAULT_FONT, "positions": list(POSITIONS),
        "defaults": DEFAULT_SETTINGS,
    }
