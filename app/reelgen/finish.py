"""The vintage finish of a reel (settings["finish"], effects.clean_finish), added on export by render.py:

picture    vintage colour (faded warm film curves, less saturation, a soft glow around bright parts, darker edges),
           a small lens flare with a light leak (assets/flare-loop.mp4, screened over the picture), film grain and a
           light flicker. They come right after the clips are joined, so text, subtitles and the watermark stay clean.
border     a line along the frame's edge that grows clockwise from the top centre and closes as the reel ends: a
           timeline. Drawn by libass in the subtitle pass, as rectangle clips that widen over time (\\t(\\clip)), with a
           bright dot at its head.
subscribe  an animated subscribe button (assets/subscribe-<style>.mov, 820x210 at 1080) laid over the picture once
           around a third of the way into a long reel and again just before the end, clear of the subtitles.

"auto" colours and styles are picked by the reel's id, so reels differ from each other but one reel never changes.
"""

import math
from pathlib import Path

from . import effects, overlays, subtitles

ASSETS = Path(__file__).resolve().parent / "assets"
FLARE = ASSETS / "flare-loop.mp4"
FLARE_SECONDS = 12                       # the flare loop's length; each reel starts it somewhere else
SUBSCRIBE_FRAMES = {"classic": 138, "row": 165, "outline": 138}  # at 30 fps
SUBSCRIBE_SIZE = (820, 210)              # px at a 1080 short side
SUBSCRIBE_LONG = 27                      # a reel this long (s) shows the button twice
SUBSCRIBE_LOWEST = 0.86                  # share of the frame height the button's bottom stays above
FLARE_IN = "[FLAREIN]"                   # stands for the flare input's label until render.py knows its number

# The vintage film curves at full strength (x/y pairs per channel); weaker settings move them towards straight
VINTAGE_CURVES = {
    "r": [(0, .035), (.25, .265), (.5, .545), (.75, .80), (1, .985)],
    "g": [(0, .03), (.25, .24), (.5, .505), (.75, .755), (1, .945)],
    "b": [(0, .05), (.25, .225), (.5, .45), (.75, .665), (1, .83)],
}
# The timeline border, px at a 1080 short side: from the frame edge to the line's middle, corner radius, line width
BORDER_INSET, BORDER_RADIUS, BORDER_WIDTH = 26, 44, 7
BORDER_DOT = 9                           # the head's radius
LAYER_BORDER = 98                        # over Text & shapes, under the watermark (99) and the subtitles (100+)


def active(fin: dict) -> bool:
    return bool(fin["vintage"] or fin["grain"] or fin["flicker"] or fin["flare"] or fin["border"]
                or fin["subscribe"] != "off")


def border_color(fin: dict, project_id: int) -> str:
    if fin["border_color"] != "auto":
        return fin["border_color"]
    return effects.BORDER_COLORS[(project_id or 0) % len(effects.BORDER_COLORS)]


def subscribe_style(fin: dict, project_id: int) -> str | None:
    if fin["subscribe"] == "off":
        return None
    if fin["subscribe"] in effects.SUBSCRIBE_STYLES:
        return fin["subscribe"]
    styles = list(effects.SUBSCRIBE_STYLES)
    return styles[(project_id or 0) % len(styles)]


def _n(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


# ---------- the picture ----------

def _curves(v: float) -> str:
    parts = []
    for ch, pts in VINTAGE_CURVES.items():
        parts.append(f"{ch}='" + " ".join(f"{x:g}/{x + v * (y - x):.4f}" for x, y in pts) + "'")
    return "curves=" + ":".join(parts)


def flicker_expr(fin: dict, seed: int) -> str:
    """The flicker: a few slow waves together, so it never looks regular; 30 gives a very light ±2.8%."""
    a = 0.028 * fin["flicker"] / 30
    p = (seed % 97) * 0.37
    return (f"(0.45*sin(2*PI*t*8.7+{p:.2f})+0.3*sin(2*PI*t*5.3+{p + 1.1:.2f})"
            f"+0.25*sin(2*PI*t*1.7+{p + 0.4:.2f}))*{a:.4f}")


def picture_steps(source: str, fin: dict, width: int, height: int, seed: int) -> tuple[str, str]:
    """Filter steps for the finish's picture effects, from `source`. The flare's input label is FLARE_IN until
    render.py replaces it. Returns (steps ending in ';' or '', output label)."""
    steps, cur = [], source
    short = min(width, height)
    v = fin["vintage"] / 100
    if v:
        qw, qh = max(2, width // 4 // 2 * 2), max(2, height // 4 // 2 * 2)
        steps.append(f"{cur}format=gbrp,{_curves(v)},eq=saturation={1 - 0.26 * v:.3f},format=gbrp,split[fnva][fnvb]")
        steps.append(f"[fnvb]scale={qw}:{qh},curves=all='0/0 0.6/0 0.85/0.45 1/0.9',"
                     f"gblur=sigma={10 * short / 1080:.1f},colorchannelmixer=rr=1:gg=0.6:bb=0.35,"
                     f"scale={width}:{height}:flags=bilinear,format=gbrp[fnhal]")
        steps.append(f"[fnva][fnhal]blend=all_mode=screen:all_opacity={0.34 * v:.3f}[fnv]")
        cur = "[fnv]"
    if fin["flare"]:
        if width > height:      # the loop is upright: turned on its side for a wide reel
            fit = f"transpose=2,scale={width}:{height}"
        elif width == height:
            fit = f"crop=iw:iw:0:0,scale={width}:{height}"
        else:
            fit = f"scale={width}:{height}"
        steps.append(f"{FLARE_IN}fps=30,{fit}:flags=bicubic,setsar=1,format=gbrp[fnfl];"
                     f"{cur}format=gbrp[fnfb];[fnfb][fnfl]blend=all_mode=screen:all_opacity="
                     f"{min(1.0, fin['flare'] / 100 * 1.6):.3f}:shortest=1[fnf]")
        cur = "[fnf]"
    tail = []
    if v:
        tail.append(f"vignette=angle={0.15 + 0.6 * v:.3f}")
    tail.append("format=yuv420p")
    if fin["grain"]:
        tail.append(f"noise=c0s={round(fin['grain'] * 0.4)}:c0f=t")
    if fin["flicker"]:
        fl = flicker_expr(fin, seed)
        tail.append(f"eq=eval=frame:contrast='1+{fl}':brightness='({fl})/2'")
    if cur == source and len(tail) == 1:
        return "", source  # nothing to do
    steps.append(f"{cur}{','.join(tail)}[fnp]")
    return "".join(f"{s};" for s in steps), "[fnp]"


def flare_input_args(fin: dict, seed: int) -> list[str]:
    """ffmpeg input arguments for the flare loop (none when the flare is off)."""
    if not fin["flare"]:
        return []
    return ["-stream_loop", "-1", "-ss", f"{seed % FLARE_SECONDS + (seed % 7) / 10:.1f}", "-i", str(FLARE)]


# ---------- the timeline border ----------

def _rounded(x0: float, y0: float, x1: float, y1: float, r: float, reverse: bool = False, arc: int = 10) -> str:
    """ASS drawing of a rounded rectangle's outline as one closed path (clockwise, or the other way round)."""
    pts = []
    corners = [((x1 - r, y0 + r), -90), ((x1 - r, y1 - r), 0), ((x0 + r, y1 - r), 90), ((x0 + r, y0 + r), 180)]
    for (cx, cy), start in corners:
        for k in range(arc + 1):
            a = math.radians(start + 90 * k / arc)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    if reverse:
        pts.reverse()
    return f"m {_n(pts[0][0])} {_n(pts[0][1])} l " + " ".join(f"{_n(x)} {_n(y)}" for x, y in pts[1:])


def _ring(width: int, height: int, inset: float, radius: float, line: float) -> str:
    """The band of a rounded rectangle `line` wide around the path `inset` in from the edges: an outer outline
    with the inner one going the other way, which cuts the hole."""
    h = line / 2
    outer = _rounded(inset - h, inset - h, width - inset + h, height - inset + h, radius + h)
    inner = _rounded(inset + h, inset + h, width - inset - h, height - inset - h, max(0.5, radius - h), reverse=True)
    return f"{outer} {inner}"


def _path(width: int, height: int, inset: float, r: float) -> list[tuple[float, float, float]]:
    """The border's middle line from the top centre, clockwise and back: (x, y, distance along it). Each quarter
    circle is two straight chords, close enough at this size for the moving head."""
    x0, y0, x1, y1 = inset, inset, width - inset, height - inset
    pts = [(width / 2, y0)]

    def corner(cx, cy, start):
        for k in (1, 2):
            a = math.radians(start + 45 * k)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))

    pts.append((x1 - r, y0)); corner(x1 - r, y0 + r, -90)
    pts.append((x1, y1 - r)); corner(x1 - r, y1 - r, 0)
    pts.append((x0 + r, y1)); corner(x0 + r, y1 - r, 90)
    pts.append((x0, y0 + r)); corner(x0 + r, y0 + r, 180)
    pts.append((width / 2, y0))
    out, d = [], 0.0
    for i, (x, y) in enumerate(pts):
        if i:
            d += math.hypot(x - pts[i - 1][0], y - pts[i - 1][1])
        out.append((x, y, d))
    return out


def border_events(fin: dict, width: int, height: int, duration: float, project_id: int) -> list[str]:
    """ASS events for the timeline border: a faint track, the line revealed piece by piece, and its head."""
    if not fin["border"] or duration <= 0.5:
        return []
    k = min(width, height) / 1080
    inset, r, line, dot = BORDER_INSET * k, BORDER_RADIUS * k, BORDER_WIDTH * k, BORDER_DOT * k
    colour = border_color(fin, project_id)
    c = overlays._bgr(colour)
    ring = _ring(width, height, inset, r, line)
    track = _ring(width, height, inset, r, max(1.0, line * 0.45))
    end = subtitles._ass_time(duration + 1)
    piece = f"\\an7\\pos(0,0)\\bord0\\shad0\\blur{_n(0.6 * k)}\\1c{c}"
    out = [f"Dialogue: {LAYER_BORDER - 1},{subtitles._ass_time(0)},{end},Ovl,,0,0,0,,"
           f"{{\\an7\\pos(0,0)\\bord0\\shad0\\blur0\\1c&HFFFFFF&\\alpha&HC8&\\p1}}{track}{{\\p0}}"]
    # the five pieces, clockwise from the top centre, each a rectangle of the frame that widens in one direction
    cx, top, bot = round(width / 2), round(inset + r), round(height - inset - r)
    w, h = width, height
    pieces = [  # (length along the path, clip at its start, clip when done)
        (w / 2 - inset - r + math.pi * r / 2, (cx, 0, cx, top), (cx, 0, w, top)),
        (h - 2 * (inset + r), (cx, top, w, top), (cx, top, w, bot)),
        (w - 2 * (inset + r) + math.pi * r, (w, bot, w, h), (0, bot, w, h)),
        (h - 2 * (inset + r), (0, bot, cx, bot), (0, top, cx, bot)),
        (w / 2 - inset - r + math.pi * r / 2, (0, 0, 0, top), (0, 0, cx, top)),
    ]
    total = sum(p[0] for p in pieces)
    t = 0.0
    for length, a, b in pieces:
        span = duration * length / total
        ms = max(1, round(span * 1000))
        clip0, clip1 = ",".join(str(round(v)) for v in a), ",".join(str(round(v)) for v in b)
        out.append(f"Dialogue: {LAYER_BORDER},{subtitles._ass_time(t)},{end},Ovl,,0,0,0,,"
                   f"{{{piece}\\clip({clip0})\\t(0,{ms},\\clip({clip1}))\\p1}}{ring}{{\\p0}}")
        t += span
    # the head: a bright dot gliding along the middle line, one straight stretch at a time
    path = _path(width, height, inset, r)
    full = path[-1][2]
    circle = (f"m 0 {_n(-dot)} b {_n(dot * 0.55)} {_n(-dot)} {_n(dot)} {_n(-dot * 0.55)} {_n(dot)} 0 "
              f"b {_n(dot)} {_n(dot * 0.55)} {_n(dot * 0.55)} {_n(dot)} 0 {_n(dot)} "
              f"b {_n(-dot * 0.55)} {_n(dot)} {_n(-dot)} {_n(dot * 0.55)} {_n(-dot)} 0 "
              f"b {_n(-dot)} {_n(-dot * 0.55)} {_n(-dot * 0.55)} {_n(-dot)} 0 {_n(-dot)}")
    for (xa, ya, da), (xb, yb, db) in zip(path, path[1:]):
        t0, t1 = duration * da / full, duration * db / full
        if t1 - t0 < 0.01:
            continue
        out.append(f"Dialogue: {LAYER_BORDER},{subtitles._ass_time(t0)},{subtitles._ass_time(t1)},Ovl,,0,0,0,,"
                   f"{{\\an5\\move({_n(xa)},{_n(ya)},{_n(xb)},{_n(yb)})\\bord{_n(4 * k)}\\shad0\\blur{_n(3 * k)}"
                   f"\\1c&HFFFFFF&\\3c{c}\\p1}}{circle}{{\\p0}}")
    return out


# ---------- the subscribe button ----------

def subscribe_plan(fin: dict, project_id: int, duration: float, width: int, height: int,
                   style_of_subs: dict) -> list[dict]:
    """Where and when the subscribe button shows: [{style, file, start, seconds, x, y, w, h}], at most two."""
    style = subscribe_style(fin, project_id)
    if not style:
        return []
    seconds = SUBSCRIBE_FRAMES[style] / 30
    if duration < seconds + 1:
        return []
    k = min(width, height) / 1080
    bw, bh = round(SUBSCRIBE_SIZE[0] * k / 2) * 2, round(SUBSCRIBE_SIZE[1] * k / 2) * 2
    x = (width - bw) // 2
    lowest = height * SUBSCRIBE_LOWEST - bh   # below this the phone's buttons and the title cover it
    if style_of_subs.get("show") and style_of_subs.get("position") == "bottom":
        below = height - style_of_subs["margin"] + 20 * k  # under the subtitles, in the lower part of the frame
        line = style_of_subs["size"] * subtitles.LINE
        y = below if below <= lowest else height - style_of_subs["margin"] - 2 * line - 24 * k - bh  # else above them
    else:
        y = height * 0.72
    y = round(min(max(y, height * 0.40), lowest))
    starts = [max(0.0, duration - seconds - 0.4)]
    if duration >= SUBSCRIBE_LONG:
        starts.insert(0, min(max(7.0, duration * 0.3), duration - 2 * seconds - 4))
    file = ASSETS / f"subscribe-{style}.mov"
    return [{"style": style, "file": str(file), "start": round(s, 3), "seconds": seconds, "x": x, "y": y,
             "w": bw, "h": bh} for s in starts]


def subscribe_steps(source: str, plan: list[dict], first_input: int, out: str) -> str:
    """Filter steps laying each planned button over `source`, its inputs numbered from first_input; ends in `out`."""
    if not plan:
        return f"{source}null{out}"
    steps, cur = [], source
    for i, p in enumerate(plan):
        n = first_input + i
        label = out if i == len(plan) - 1 else f"[sb{i}]"
        steps.append(f"[{n}:v]format=rgba,scale={p['w']}:{p['h']}:flags=lanczos,setpts=PTS+{p['start']:.3f}/TB[sbc{i}];"
                     f"{cur}[sbc{i}]overlay={p['x']}:{p['y']}:format=auto:eof_action=pass:"
                     f"enable='between(t,{p['start']:.3f},{p['start'] + p['seconds']:.3f})'{label}")
        cur = label
    return ";".join(steps)
