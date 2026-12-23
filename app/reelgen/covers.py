"""Facebook and Instagram covers, made from a reel's YouTube thumbnail and saved beside it.

Both take a 9:16 cover (1080 x 1920) but show it cropped: Instagram's profile grid shows the middle 3:4 (1440 px of the
1920), both feeds the middle 4:5 (1350 px), and the Reels players lay the caption and buttons over the bottom fifth.
So the words and the face have to sit in the middle band, SAFE, of the height: a YouTube Shorts thumbnail usually has
its words near the top, where those crops cut them off.

The thumbnail editor (static/shared/thumb-editor.js) draws both covers again with the words moved into that band and
sends them with the thumbnail. A thumbnail without its words in the editor (a picture with the words already on it, or
one sent by a script) gets covers made here instead: the whole thumbnail, smaller, in the band, over a blurred copy.

A wide (16:9) thumbnail: Facebook shows a wide video as it is, so its cover is the thumbnail; Instagram shows videos
upright, so its cover is 4:5 (1080 x 1350), the thumbnail across the middle.
"""

import shutil
import subprocess
from pathlib import Path

PLATFORMS = ("facebook", "instagram")
SAFE = (0.15, 0.80)   # the band of a 9:16 cover that the 4:5 and 3:4 crops and the player keep; thumb-editor.js has it too
TALL = (1080, 1920)
FOUR_FIVE = (1080, 1350)
NAMES = {"facebook": "Facebook", "instagram": "Instagram"}


def file_name(platform: str) -> str:
    return f"thumbnail-{platform}.jpg"


def size_for(platform: str, wide: bool) -> tuple[int, int] | None:
    """The cover's size for a 9:16 or a wide thumbnail; None: the thumbnail itself is the cover."""
    if not wide:
        return TALL
    return FOUR_FIVE if platform == "instagram" else None


def build(thumb: Path, dest: Path, platform: str, width: int, height: int) -> tuple[int, int]:
    """Make one cover from the thumbnail (a JPEG of width x height). -> the cover's (width, height)."""
    wide = width > height
    size = size_for(platform, wide)
    tmp = dest.with_suffix(".tmp.jpg")
    if size is None:
        shutil.copyfile(thumb, tmp)
        tmp.replace(dest)
        return width, height
    W, H = size
    if wide:  # across the middle of a 4:5 frame
        fw, fh = W, round(W * height / width / 2) * 2
        x, y = 0, (H - fh) // 2
    else:     # the whole picture in the safe band, centred
        band = round((SAFE[1] - SAFE[0]) * H)
        fh = band - band % 2
        fw = round(fh * width / height / 2) * 2
        x, y = (W - fw) // 2, round(SAFE[0] * H)
    graph = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=70,"
             f"eq=brightness=-0.3:saturation=0.8[bg];"
             f"[0:v]scale={fw}:{fh}:flags=lanczos[fg];[bg][fg]overlay={x}:{y},format=yuvj420p")
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(thumb), "-filter_complex", graph, "-frames:v", "1",
           "-q:v", "3", str(tmp)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if r.returncode or not tmp.is_file():
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg could not make the {NAMES[platform]} cover: {r.stderr.strip()[-300:]}")
    tmp.replace(dest)
    return W, H
