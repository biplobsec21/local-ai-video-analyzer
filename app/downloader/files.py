"""Files saved next to a video: its sound and its thumbnail, and what a saved file is (size, length, codecs and
the fingerprint Footage Analyzer uses to recognise the same video)."""

import json
import shutil
import subprocess
from pathlib import Path

from ..media import fingerprint
from .common import FetchError

AUDIO_DIR = "audio"  # <folder>/audio/[id].m4a
THUMB_DIR = "thumbnails"  # <folder>/thumbnails/[id].jpg
COPY_INTO_M4A = {"aac", "alac", "mp3"}  # sound kept as it is; anything else is turned into AAC


def _run(cmd: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise FetchError(f"{cmd[0]} is needed for this (brew install ffmpeg)") from e
    except subprocess.TimeoutExpired as e:
        raise FetchError(f"{cmd[0]} took too long") from e


def probe(path: Path) -> dict:
    """What the file is: size, fingerprint, and for video and sound its frame size, length, codecs and rates."""
    out = {"size_bytes": path.stat().st_size, "fingerprint": fingerprint(path), "ext": path.suffix.lower().lstrip(".")}
    res = _run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], timeout=60)
    if res.returncode != 0:
        return out
    data = json.loads(res.stdout or "{}")
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    image = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    pic = video or image
    if pic:
        w, h = pic.get("width"), pic.get("height")
        rot = next((sd.get("rotation") for sd in pic.get("side_data_list") or [] if "rotation" in sd), None)
        rot = rot if rot is not None else (pic.get("tags") or {}).get("rotate")
        try:
            if rot is not None and abs(int(float(rot))) % 180 == 90:
                w, h = h, w
        except ValueError:
            pass
        out.update(width=w, height=h)
    if video:
        out["video_codec"] = video.get("codec_name")
        num, _, den = str(video.get("avg_frame_rate") or "0/1").partition("/")
        try:
            out["fps"] = round(float(num) / float(den or 1), 3) if float(num) else None
        except (ValueError, ZeroDivisionError):
            pass
    if audio:
        out.update(audio_codec=audio.get("codec_name"), sample_rate=_int(audio.get("sample_rate")),
                   channels=_int(audio.get("channels")))
    if pic and not audio and any(x in str(fmt.get("format_name")) for x in ("image2", "_pipe")):
        out.pop("fps", None)  # a picture: no length, frame rate or bitrate
        return out
    try:
        dur = float(fmt.get("duration"))
        out["duration_ms"] = int(dur * 1000) if dur > 0 else None
    except (TypeError, ValueError):
        pass
    out["bitrate"] = _int(fmt.get("bit_rate"))
    return out


def _int(v: object) -> int | None:
    try:
        return int(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def has_sound(video: Path) -> bool:
    res = _run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name", "-of", "json",
                str(video)], timeout=60)
    return bool(json.loads(res.stdout or "{}").get("streams")) if res.returncode == 0 else False


def extract_audio(video: Path, dest: Path) -> Path:
    """Take the sound out of a video into dest (.m4a), without re-encoding when it's already AAC."""
    if not has_sound(video):
        raise FetchError("This video has no sound")
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.stem + ".part" + dest.suffix)
    codec = _run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name",
                  "-of", "default=nw=1:nk=1", str(video)], timeout=60).stdout.strip()
    how = ["-c:a", "copy"] if codec in COPY_INTO_M4A else ["-c:a", "aac", "-b:a", "192k"]
    try:
        res = _run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(video), "-vn", "-map", "0:a:0", *how,
                    "-movflags", "+faststart", str(part)])
        if res.returncode != 0 and how[1] == "copy":  # odd stream: encode it instead
            res = _run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(video), "-vn", "-map", "0:a:0",
                        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(part)])
        if res.returncode != 0 or not part.is_file():
            raise FetchError(f"Couldn't take the sound out: {(res.stderr or '').strip()[-200:] or 'ffmpeg failed'}")
        part.replace(dest)
        return dest
    finally:
        part.unlink(missing_ok=True)


def to_jpg(src: Path, dest: Path) -> Path:
    """dest (.jpg) from a downloaded picture in any format (webp, png, heic …)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.suffix.lower() in (".jpg", ".jpeg") and _is_jpeg(src):
        shutil.move(str(src), dest)
        return dest
    res = _run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src), "-frames:v", "1", "-q:v", "2", str(dest)],
               timeout=120)
    src.unlink(missing_ok=True)
    if res.returncode != 0 or not dest.is_file():
        raise FetchError("Couldn't turn the thumbnail into a JPG")
    return dest


def _is_jpeg(path: Path) -> bool:
    with path.open("rb") as f:
        return f.read(3) == b"\xff\xd8\xff"


def frame_jpg(video: Path, dest: Path, duration_ms: int | None = None) -> Path:
    """A thumbnail taken from the video itself (when the site gives none)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    at = min(1.0, (duration_ms or 2000) / 2000)
    res = _run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", str(video), "-frames:v", "1",
                "-q:v", "2", str(dest)], timeout=120)
    if res.returncode != 0 or not dest.is_file():
        raise FetchError("Couldn't take a thumbnail from the video")
    return dest
