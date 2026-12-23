"""ffprobe / ffmpeg helpers: video info, frame extraction, thumbnails."""

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Iterator


class MediaError(RuntimeError):
    pass


def _run(cmd: list[str], timeout: int = 120) -> str:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise MediaError(f"{cmd[0]} timed out") from e
    except FileNotFoundError as e:
        raise MediaError(f"{cmd[0]} is not installed") from e
    if res.returncode != 0:
        msg = (res.stderr or res.stdout).strip()
        raise MediaError(msg[-400:] or f"{cmd[0]} failed")
    return res.stdout


def probe(path: Path) -> dict:
    """Return width, height (as displayed, rotation applied) and duration in seconds."""
    out = _run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height:stream_tags=rotate:stream_side_data=rotation:format=duration",
            "-of", "json", str(path),
        ],
        timeout=60,
    )
    data = json.loads(out or "{}")
    streams = data.get("streams") or []
    if not streams or not streams[0].get("width"):
        raise MediaError("No video stream found")
    stream = streams[0]
    width, height = stream.get("width"), stream.get("height")

    rotation = 0
    candidates = [sd.get("rotation") for sd in stream.get("side_data_list") or []]
    candidates.append((stream.get("tags") or {}).get("rotate"))
    for value in candidates:
        try:
            rotation = int(float(value))
            break
        except (TypeError, ValueError):
            continue
    if abs(rotation) % 180 == 90:
        width, height = height, width

    try:
        duration = float((data.get("format") or {}).get("duration"))
    except (TypeError, ValueError):
        duration = None
    return {"width": width, "height": height, "duration_sec": duration}


def _fit(max_side: int) -> str:
    return f"scale=w={max_side}:h={max_side}:force_original_aspect_ratio=decrease"


def frame_times(duration: float | None, count: int) -> list[float]:
    """Evenly spaced timestamps, centred in equal slices of the video."""
    if not duration or duration <= 0 or count < 1:
        return [0.0]
    return [duration * (i + 0.5) / count for i in range(count)]


def grab(path: Path, at: float, out: Path, max_side: int) -> bool:
    """One frame as a JPEG, its longer side at most `max_side`."""
    try:
        _run([
            "ffmpeg", "-v", "error", "-y", *(["-ss", f"{at:.3f}"] if at > 0 else []), "-i", str(path),  # a still has no 0
            "-frames:v", "1", "-vf", _fit(max_side), "-q:v", "3", str(out),
        ])
    except MediaError:
        return False
    return out.exists() and out.stat().st_size > 0


def extract_frames(path: Path, out_dir: Path, duration: float | None, count: int, max_side: int) -> list[Path]:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    frames = []
    for at in frame_times(duration, count):
        out = out_dir / f"frame_{len(frames)}.jpg"
        if grab(path, at, out, max_side):
            frames.append(out)
    if not frames:
        raise MediaError("Could not extract any frames from this video")
    return frames


def contact_sheet(frames: list[Path], out: Path, columns: int = 3) -> Path:
    """Tile frames (left to right, top to bottom) into one image, so the model reads them as a single image."""
    if not frames:
        raise MediaError("No frames to tile")
    columns = max(1, min(columns, len(frames)))
    rows = -(-len(frames) // columns)
    inputs: list[str] = []
    for f in frames:
        inputs += ["-i", str(f)]
    # xstack needs every input; pad missing cells by repeating the last frame on a black background.
    layout = "|".join(
        f"{'+'.join(['w0'] * (i % columns)) or '0'}_{'+'.join(['h0'] * (i // columns)) or '0'}"
        for i in range(len(frames))
    )
    graph = (
        f"{''.join(f'[{i}:v]' for i in range(len(frames)))}"
        f"xstack=inputs={len(frames)}:layout={layout}:fill=black"
    )
    if len(frames) == 1:
        graph = "null"
    _run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", graph, "-frames:v", "1", "-q:v", "3", str(out)])
    if not out.exists():
        raise MediaError("Could not build the contact sheet")
    return out


def fingerprint(path: Path, chunk: int = 64 * 1024) -> str:
    """Identify copies of the same video cheaply: file size + hash of the start, middle and end.

    Reads ~200 KB instead of the whole file, which matters on a slow USB drive with 100K videos.
    """
    size = path.stat().st_size
    digest = hashlib.sha1(str(size).encode())
    with path.open("rb") as f:
        for offset in (0, max(0, size // 2 - chunk // 2), max(0, size - chunk)):
            f.seek(offset)
            digest.update(f.read(chunk))
    return digest.hexdigest()


def volume_root(path: Path) -> Path | None:
    """For a file on an external drive (/Volumes/NAME/...), the drive's mount point."""
    parts = path.parts
    if len(parts) > 2 and parts[1] == "Volumes":
        return Path("/", "Volumes", parts[2])
    return None


def thumbnail(path: Path, out: Path, duration: float | None) -> bool:
    at = min(1.0, duration * 0.3) if duration else 0.0
    out.parent.mkdir(parents=True, exist_ok=True)
    return grab(path, at, out, 360)


def iter_videos(folder: Path, recursive: bool, extensions: set[str]) -> Iterator[Path]:
    """Yield video files in a stable (sorted) order without listing the whole tree first.

    Skips hidden files, including the '._name.mp4' files macOS leaves on external drives.
    """
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
    except OSError:
        return
    subdirs = []
    for entry in entries:
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_dir(follow_symlinks=False):
                subdirs.append(entry.path)
            elif entry.is_file() and Path(entry.name).suffix.lower() in extensions:
                yield Path(entry.path)
        except OSError:
            continue
    if recursive:
        for sub in subdirs:
            yield from iter_videos(Path(sub), True, extensions)
