"""Where a footage clip sits in the reel's frame: its crop, zoom and position. The editor's player sets them by
dragging the clip, and preview.js `frameRect()` does the same sums as `rect()` here for the preview.

A clip carries
    crop_x, crop_y, crop_w, crop_h   the part of the source picture it uses, as shares of the source (0..1)
    scale                            zoom on top of the fit (1: the cropped picture fills the frame, or with the
                                     "blur" fit sits whole inside it)
    pos_x, pos_y                     how far its centre is from the frame's centre, as shares of the frame

The export works in output pixels: `geometry()` finds the part of the source that is on the frame and where it
lands, and `steps()` turns that into ffmpeg filters (crop, scale, and pad or overlay), so the export shows what the
preview shows.
"""

import math

DEFAULT = {"scale": 1.0, "pos_x": 0.0, "pos_y": 0.0, "crop_x": 0.0, "crop_y": 0.0, "crop_w": 1.0, "crop_h": 1.0}
KEYS = tuple(DEFAULT)
MIN_SCALE, MAX_SCALE = 0.1, 8.0
MAX_POS = 2.0
MIN_CROP = 0.05


def _num(value, low: float, high: float, default: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return float(default)
    if math.isnan(v):
        return float(default)
    return float(min(max(v, low), high))


def clean(clip: dict) -> dict:
    """The frame keys of a clip, every one present and allowed."""
    cw = _num(clip.get("crop_w"), MIN_CROP, 1, 1)
    ch = _num(clip.get("crop_h"), MIN_CROP, 1, 1)
    return {
        "scale": round(_num(clip.get("scale"), MIN_SCALE, MAX_SCALE, 1), 4),
        "pos_x": round(_num(clip.get("pos_x"), -MAX_POS, MAX_POS, 0), 4),
        "pos_y": round(_num(clip.get("pos_y"), -MAX_POS, MAX_POS, 0), 4),
        "crop_x": round(_num(clip.get("crop_x"), 0, 1 - cw, 0), 4),
        "crop_y": round(_num(clip.get("crop_y"), 0, 1 - ch, 0), 4),
        "crop_w": round(cw, 4), "crop_h": round(ch, 4),
    }


def is_default(frame: dict) -> bool:
    return all(abs(frame.get(k, v) - v) < 1e-6 for k, v in DEFAULT.items())


def rect(frame: dict, src_w: float, src_h: float, out_w: float, out_h: float, fit: str) -> dict:
    """Where the cropped picture lands, in output pixels (it may reach past the frame): {left, top, width, height,
    s} where s is source pixels -> output pixels."""
    cw, ch = frame["crop_w"] * src_w, frame["crop_h"] * src_h
    base = max(out_w / cw, out_h / ch) if fit == "fill" else min(out_w / cw, out_h / ch)
    s = base * frame["scale"]
    w, h = cw * s, ch * s
    return {"left": out_w / 2 + frame["pos_x"] * out_w - w / 2, "top": out_h / 2 + frame["pos_y"] * out_h - h / 2,
            "width": w, "height": h, "s": s}


def _even(v: float) -> int:
    return round(v / 2) * 2


def geometry(frame: dict, src_w: int, src_h: int, out_w: int, out_h: int, fit: str) -> dict | None:
    """The export's sums: the source pixels that end up on the frame and where. None when none of it is on the frame.

    {"src": (x, y, w, h)  whole source pixels to cut out (a little more than is seen, so nothing is lost to
                          rounding)
     "scaled": (w, h)     what that is scaled to
     "inner": (x, y)      the offset in the scaled picture of what is seen
     "size": (w, h)       what is seen, in output pixels (even numbers, the picture is 4:2:0)
     "at": (x, y)         where it goes on the frame (even)
     "full": bool}        it covers the whole frame (nothing to pad)"""
    r = rect(frame, src_w, src_h, out_w, out_h, fit)
    x0, y0 = max(0.0, r["left"]), max(0.0, r["top"])
    x1, y1 = min(float(out_w), r["left"] + r["width"]), min(float(out_h), r["top"] + r["height"])
    X0, Y0, X1, Y1 = _even(x0), _even(y0), _even(x1), _even(y1)
    if X1 - X0 < 2 or Y1 - Y0 < 2:
        return None
    s = r["s"]
    cx, cy = frame["crop_x"] * src_w, frame["crop_y"] * src_h
    # the source point under output pixel (X0, Y0), and the source span of what is seen
    sx, sy = cx + (X0 - r["left"]) / s, cy + (Y0 - r["top"]) / s
    sw, sh = (X1 - X0) / s, (Y1 - Y0) / s
    ix0, iy0 = max(0, math.floor(sx)), max(0, math.floor(sy))
    ix1, iy1 = min(src_w, max(ix0 + 1, math.ceil(sx + sw - 1e-6))), min(src_h, max(iy0 + 1, math.ceil(sy + sh - 1e-6)))
    size = (X1 - X0, Y1 - Y0)
    scaled = (max(size[0], round((ix1 - ix0) * s)), max(size[1], round((iy1 - iy0) * s)))
    inner = (min(max(0, round((sx - ix0) * s)), scaled[0] - size[0]),
             min(max(0, round((sy - iy0) * s)), scaled[1] - size[1]))
    return {"src": (ix0, iy0, ix1 - ix0, iy1 - iy0), "scaled": scaled, "inner": inner, "size": size, "at": (X0, Y0),
            "full": (X0, Y0, X1, Y1) == (0, 0, out_w, out_h)}


def _picture(g: dict) -> str:
    """Filter steps from the source picture to what is seen (no input or output label)."""
    x, y, w, h = g["src"]
    steps = [f"crop={w}:{h}:{x}:{y}:exact=1", f"scale={g['scaled'][0]}:{g['scaled'][1]}"]
    if g["inner"] != (0, 0) or g["scaled"] != g["size"]:
        steps.append(f"crop={g['size'][0]}:{g['size'][1]}:{g['inner'][0]}:{g['inner'][1]}")
    return ",".join(steps)


def steps(frame: dict, src_w: int, src_h: int, out_w: int, out_h: int, fit: str) -> str:
    """ffmpeg steps (one video in, one out, W x H at the end) that lay the clip on the frame: on black ("fill") or on
    a blurred copy of its cropped picture filling the frame ("blur")."""
    g = geometry(frame, src_w, src_h, out_w, out_h, fit)
    cx, cy = round(frame["crop_x"] * src_w), round(frame["crop_y"] * src_h)
    cw = max(2, min(src_w - cx, round(frame["crop_w"] * src_w)))
    ch = max(2, min(src_h - cy, round(frame["crop_h"] * src_h)))
    if fit == "blur":
        bg = (f"crop={cw}:{ch}:{cx}:{cy}:exact=1,scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
              f"crop={out_w}:{out_h},boxblur=24:4")
        if g is None:
            return bg
        return f"split[fa][fb];[fa]{bg}[fbg];[fb]{_picture(g)}[ffg];[fbg][ffg]overlay={g['at'][0]}:{g['at'][1]}"
    if g is None:  # moved off the frame: black
        return f"scale={out_w}:{out_h},drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill"
    pic = _picture(g)
    if g["full"]:
        return pic
    return f"{pic},pad={out_w}:{out_h}:{g['at'][0]}:{g['at'][1]}:black"
