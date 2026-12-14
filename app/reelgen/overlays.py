"""Text and rectangles laid over the reel (settings["overlays"], checked by effects.clean_overlays), burned in
by libass as ASS events below the subtitles. (Blur areas, the third kind, are not drawn here: render.blur_graph
blurs the footage under them, before any text.) The editor draws the same boxes over its preview (overlays.js):

rect  a vector drawing (\\p1) with rounded corners made of cubic curves; its border (\\bord) lies outside the
      box, like the preview's box-shadow ring, and libass keeps the fill and the border from overlapping
text  \\pos at the anchor point, \\an4/5/6 for left/centre/right, \\q2 so only the user's line breaks wrap

Sizes in px are for the output frame: a share of the frame for boxes, a share of the short side for text, and
px at 1080 (scaled) for borders and outlines.
"""

from . import effects, subtitles

KAPPA = 0.5523            # cubic Bézier control distance for a quarter circle
FADE_MS = 250             # "fade in and out"
LAYER_SUBTITLES = 100     # subtitles.to_ass puts the subtitles from this layer up: overlays stay below
LAYER_WATERMARK = LAYER_SUBTITLES - 1  # over the text and shapes, under the subtitles
WATERMARK_EDGE = 0.03     # share of the frame width between the watermark and the right edge
WATERMARK_FONT = "Helvetica Neue"
STYLE = ("Style: Ovl,Helvetica Neue,40,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,"
         "0,0,0,-1")
ANCHOR = {"left": 4, "center": 5, "right": 6}


def _bgr(css: str) -> str:
    rgb = css.lstrip("#")
    return f"&H{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}&".upper()


def _alpha(opacity: float) -> str:
    return f"&H{round(255 * (1 - opacity / 100)):02X}&"


def _n(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def rounded_rect(w: float, h: float, r: float) -> str:
    """ASS drawing commands for a w x h box with corners of radius r, from its top-left corner."""
    r = max(0.0, min(r, w / 2, h / 2))
    if r < 0.5:
        return f"m 0 0 l {_n(w)} 0 {_n(w)} {_n(h)} 0 {_n(h)}"
    k = r * KAPPA
    pts = [
        ("m", r, 0), ("l", w - r, 0), ("b", w - r + k, 0, w, r - k, w, r),
        ("l", w, h - r), ("b", w, h - r + k, w - r + k, h, w - r, h),
        ("l", r, h), ("b", r - k, h, 0, h - r + k, 0, h - r),
        ("l", 0, r), ("b", 0, r - k, r - k, 0, r, 0),
    ]
    return " ".join(f"{cmd} {' '.join(_n(v) for v in vals)}" for cmd, *vals in pts)


def font_of(o: dict, language: str | None) -> str:
    if o["font"] != "auto":
        return o["font"]
    return effects.FONT_BY_LANGUAGE.get(language or "", effects.DEFAULT_FONT)


def events(overlays: list[dict], width: int, height: int, language: str | None = None) -> list[str]:
    """ASS Dialogue lines for the overlays, first one at the bottom. Empty texts and empty boxes are left out."""
    short = min(width, height)
    out = []
    for layer, o in enumerate(overlays[:LAYER_SUBTITLES]):
        if o["kind"] in ("blur", "image"):
            continue  # not text: render.blur_graph blurs the footage, render.layers_graph lays images in
        start, end = subtitles._ass_time(o["start"]), subtitles._ass_time(o["end"])
        fade = f"\\fad({FADE_MS},{FADE_MS})" if o["fade"] else ""
        alpha = _alpha(o["opacity"])
        if o["kind"] == "rect":
            w, h = o["w"] * width, o["h"] * height
            r = o["radius"] / 100 * min(w, h) / 2
            stroke = o["stroke"] * short / 1080
            tags = (f"\\an7\\pos({_n(o['x'] * width)},{_n(o['y'] * height)})\\bord{_n(stroke)}\\shad0\\blur0"
                    f"\\1c{_bgr(o['fill'])}\\3c{_bgr(o['stroke_color'])}\\1a{alpha}\\3a{alpha}{fade}\\p1")
            out.append(f"Dialogue: {layer},{start},{end},Ovl,,0,0,0,,{{{tags}}}{rounded_rect(w, h, r)}{{\\p0}}")
        else:
            lines = [subtitles._clean(x) for x in o["text"].split("\n")]
            if not any(x.strip() for x in lines):
                continue
            size = round(short * o["size"] / 100)
            outline = o["outline"] * short / 1080
            tags = (f"\\an{ANCHOR[o['align']]}\\pos({_n(o['x'] * width)},{_n(o['y'] * height)})"
                    f"\\fn{font_of(o, language)}\\fs{size}\\b{1 if o['bold'] else 0}\\q2"
                    f"\\1c{_bgr(o['color'])}\\3c{_bgr(o['outline_color'])}\\bord{_n(outline)}\\shad0"
                    f"\\alpha{alpha}{fade}")
            text = "\\N".join(lines)
            out.append(f"Dialogue: {layer},{start},{end},Ovl,,0,0,0,,{{{tags}}}{text}")
    return out


def watermark_event(wm: dict | None, width: int, height: int, duration: float) -> list[str]:
    """The watermark: one faint line of text, right-aligned at the right middle of the frame, for the whole reel."""
    text = subtitles._clean(" ".join(((wm or {}).get("text") or "").split()))
    if not text or duration <= 0:
        return []
    short = min(width, height)
    size = round(short * wm["size"] / 100)
    tags = (f"\\an6\\pos({_n(width * (1 - WATERMARK_EDGE))},{_n(height / 2)})\\fn{WATERMARK_FONT}\\fs{size}\\b1\\q2"
            f"\\1c&HFFFFFF&\\3c&H000000&\\bord{_n(max(1.0, short / 1080))}\\shad0\\alpha{_alpha(wm['opacity'])}")
    return [f"Dialogue: {LAYER_WATERMARK},{subtitles._ass_time(0)},{subtitles._ass_time(duration + 1)},Ovl,,0,0,0,,{{{tags}}}{text}"]
