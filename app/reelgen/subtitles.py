"""Animated subtitles, worked out once and drawn twice: the editor overlays layout() in the browser, and the
export burns to_ass(layout()) with libass. Grouping and animation follow AI Caption Studio's
srt_to_animated_ass.py: 2-3 words on screen, the spoken word highlighted and popping, each group fading in.
"""

from . import effects

SENTENCE_END = (".", "?", "!", "।", "؟", "…", ",", "،")
ALIGN = {"bottom": 2, "middle": 5, "top": 8}
POP = 118            # % size of the spoken word at its peak
POP_MS = (90, 180)   # grow for 90 ms, settle by 180 ms
FADE_MS = 150        # a new group fades in
HOLD = 0.35          # a group stays this long after its last word (never over the next group)

# Making the text stand out (see fx() below). The editor's preview (preview.js) draws the same curves.
VIGNETTE_ALPHA = 0.85   # darkest corner at vignette 100
VIGNETTE_INNER = 0.35   # no darkening inside this share of the way to the corners
BACKDROP_ALPHA = 0.8    # darkest point of the band behind the text at backdrop 100
BACKDROP_CORE = 0.2     # the band is fully dark/blurred for this share of its half-height, then fades out
BLUR_SHARE = 0.025      # blur at 100: this share of the frame's short side (Gaussian sigma)
BOX_PAD = 0.22          # text box padding, as a share of the font size
LINE = 1.18             # line height, as a share of the font size


def font_for(style: dict, language: str | None) -> str:
    if style["font"] != "auto":
        return style["font"]
    return effects.FONT_BY_LANGUAGE.get(language or "", effects.DEFAULT_FONT)


def group_words(words: list[dict], max_words: int, gap: float, max_chars: int) -> list[list[dict]]:
    groups, cur = [], []
    for w in words:
        if cur:
            chars = sum(len(x["text"]) + 1 for x in cur) + len(w["text"])
            if (len(cur) >= max_words or w["start"] - cur[-1]["end"] > gap
                    or cur[-1]["text"].endswith(SENTENCE_END) or chars > max_chars):
                groups.append(cur)
                cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


def layout(transcript: dict | None, settings: dict) -> dict:
    """Where and when every word shows. Times in seconds, sizes in output pixels."""
    width, height = effects.size_of(settings)
    style = settings["subtitles"]
    short = min(width, height)
    size = round(short * style["size"] / 100)
    resolved = {
        "show": style["show"],
        "font": font_for(style, (transcript or {}).get("language")),
        "size": size,
        "color": effects.COLORS[style["color"]],
        "highlight": effects.COLORS[style["highlight"]],
        "outline": round(style["outline"] * short / 1080, 1),
        "position": style["position"],
        "margin": round(height * style["margin"] / 100),
        "side_margin": round(width * 0.06),
        "pop": POP if style["pop"] else 100,
        "pop_ms": list(POP_MS),
        "fade_ms": FADE_MS,
        "box": {"color": effects.COLORS[style["box"]], "opacity": round(style["box_opacity"] / 100, 3),
                "pad": round(size * BOX_PAD)} if style["box_opacity"] else None,
    }
    words = [w for s in (transcript or {}).get("segments") or [] for w in s.get("words") or []]
    max_chars = int((width * 0.88) / (size * 0.5)) * 2  # about two lines
    groups = []
    raw = group_words(words, style["words"], style["gap"], max_chars) if style["show"] else []
    for gi, g in enumerate(raw):
        next_start = raw[gi + 1][0]["start"] if gi + 1 < len(raw) else None
        end = g[-1]["end"] + HOLD
        if next_start is not None:
            end = min(end, next_start)
        end = max(end, g[-1]["end"])
        out = []
        for i, w in enumerate(g):
            off = g[i + 1]["start"] if i + 1 < len(g) else end
            out.append({"text": w["text"], "on": round(w["start"], 3), "off": round(off, 3)})
        groups.append({"start": round(g[0]["start"], 3), "end": round(end, 3), "words": out})
    return {"width": width, "height": height, "style": resolved, "groups": groups, "fx": fx(settings, resolved)}


def fx(settings: dict, resolved: dict) -> dict:
    """The frame effects that make the text stand out, in output pixels:
    dim       alpha of a black layer over the whole frame
    vignette  darkest alpha at the corners. Alpha at elliptical distance d from the centre (0 centre, 1 corner):
              vignette * clip((d - VIGNETTE_INNER) / (1 - VIGNETTE_INNER), 0, 1) ** 1.5
    backdrop  a horizontal band around the text: weight m = 1 - smoothstep(BACKDROP_CORE, 1, |y - center| / half);
              shade (alpha m * shade) darkens it, blur (Gaussian sigma in px) blurs the footage under it."""
    width, height = effects.size_of(settings)
    style = settings["subtitles"]
    out = {"vignette": round(settings.get("vignette", 0) / 100 * VIGNETTE_ALPHA, 3), "inner": VIGNETTE_INNER,
           "dim": round(settings.get("dim", 0) / 100, 3), "backdrop": None}
    if style["show"] and (style["backdrop"] or style["backdrop_blur"]):
        line = resolved["size"] * LINE
        if style["position"] == "bottom":
            center = height - resolved["margin"] - line * 0.75
        elif style["position"] == "top":
            center = resolved["margin"] + line * 0.75
        else:
            center = height / 2
        out["backdrop"] = {
            "center": round(min(max(center, 0), height)),
            "half": round(max(line * 3, height * 0.15)),
            "shade": round(style["backdrop"] / 100 * BACKDROP_ALPHA, 3),
            "blur": round(style["backdrop_blur"] / 100 * BLUR_SHARE * min(width, height), 1),
            "core": BACKDROP_CORE,
        }
    return out


# ---------- ASS for libass ----------

def _ass_colour(css: str, alpha: str = "00") -> str:
    rgb = css.lstrip("#")
    return f"&H{alpha}{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}".upper()


def _ass_time(t: float) -> str:
    cs = round(max(t, 0) * 100)
    return f"{cs // 360000:d}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _clean(text: str) -> str:
    return text.replace("\\", "/").replace("{", "(").replace("}", ")")


def _box_style(st: dict) -> str:
    """BorderStyle 3: a box per line in OutlineColour (its alpha makes it see-through), padded by Outline. The
    text of this style is fully transparent: the words come from the Default style, drawn on top."""
    box = st["box"]
    alpha = f"{round(255 * (1 - box['opacity'])):02X}"
    return (f"Style: Box,{st['font']},{st['size']},&HFF000000,&HFF000000,{_ass_colour(box['color'], alpha)},"
            f"&HFF000000,-1,0,0,0,100,100,0,0,3,{box['pad']},0,{ALIGN[st['position']]},"
            f"{st['side_margin']},{st['side_margin']},{st['margin']},-1")


def to_ass(lay: dict, overlays: tuple[str, list[str]] | None = None) -> str:
    """The subtitles as ASS, with the overlays' style and events (overlays.STYLE, overlays.events()) under them:
    the subtitles use layers 100 (text background) and 101 (words)."""
    st = lay["style"]
    ov_style, ov_events = overlays or ("", [])
    pop, (grow, settle) = st["pop"], st["pop_ms"]
    mid = (100 + pop) // 2
    hl = _ass_colour(st["highlight"])
    shadow = max(1, round(st["outline"] / 2)) if st["outline"] else 0
    out = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {lay['width']}",
        f"PlayResY: {lay['height']}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        ("Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
         "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
         "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding"),
        # Encoding -1: text direction per line, so Arabic words keep their order around the highlight
        (f"Style: Default,{st['font']},{st['size']},{_ass_colour(st['color'])},{_ass_colour(st['color'])},"
         f"&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,{st['outline']},{shadow},{ALIGN[st['position']]},"
         f"{st['side_margin']},{st['side_margin']},{st['margin']},-1"),
        *([_box_style(st)] if st.get("box") else []),
        *([ov_style] if ov_events else []),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        *ov_events,
    ]
    for g in lay["groups"]:
        if st.get("box"):
            words = " ".join(_clean(w["text"]) for w in g["words"])
            out.append(f"Dialogue: 100,{_ass_time(g['start'])},{_ass_time(g['end'])},Box,,0,0,0,,"
                       f"{{\\fad({st['fade_ms']},0)}}{words}")
        for i, w in enumerate(g["words"]):
            if w["off"] - w["on"] < 0.02:
                continue
            parts = []
            for j, other in enumerate(g["words"]):
                if j == i:
                    anim = (f"\\t(0,{grow},\\fscx{pop}\\fscy{pop})\\t({grow},{settle},\\fscx{mid}\\fscy{mid})"
                            if pop != 100 else "")
                    parts.append(f"{{\\c{hl}{anim}}}{_clean(other['text'])}{{\\r}}")
                else:
                    parts.append(_clean(other["text"]))
            fade = f"{{\\fad({st['fade_ms']},0)}}" if i == 0 else ""
            out.append(f"Dialogue: 101,{_ass_time(w['on'])},{_ass_time(w['off'])},Default,,0,0,0,,{fade}{' '.join(parts)}")
    return "\n".join(out) + "\n"
