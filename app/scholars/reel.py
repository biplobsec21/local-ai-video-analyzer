"""A reel that opens with the talk's hook: the hook is cut out and played first, then the talk (or a part of it).

The video is put together here, as a new file; the talk's own file is only read. The Reel Generator then takes it as a
draft that keeps its own video, so subtitles, text, SEO and the export work as for any other reel."""

import os
import sqlite3
import tempfile
import threading
from pathlib import Path

from .. import config, media
from ..reelgen import effects, routes
from ..reelgen import store as reels
from ..reelgen.render import FPS

MAX_SECONDS = 600  # the whole reel
FADE = 0.03  # seconds; takes the click out of a cut in the sound
_one = threading.Lock()  # one cut at a time


def plan(hook: tuple[float, float], body: tuple[float, float], repeat: bool) -> list[tuple[float, float]]:
    """The stretches of the talk to play, in order. repeat: the hook is heard again where it belongs."""
    out = [hook]
    if repeat or hook[1] <= body[0] or hook[0] >= body[1]:
        out.append(body)
    else:
        out += [(body[0], hook[0]), (hook[1], body[1])]
    out = [(round(a, 3), round(b, 3)) for a, b in out if b - a >= 0.3]
    if len(out) > 1 and abs(out[0][1] - out[1][0]) < 0.05:  # already right after each other
        out[:2] = [(out[0][0], out[1][1])]
    return out


def cut(source: Path, parts: list[tuple[float, float]], out: Path) -> None:
    """Join stretches of one video, frame-exact and with the sound in step."""
    args, graph = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y"], []
    for n, (start, end) in enumerate(parts):
        length = max(1, round((end - start) * FPS)) / FPS  # whole frames, so the sound can't drift from the picture
        args += ["-ss", f"{start:.3f}", "-t", f"{length + 0.5:.3f}", "-i", str(source)]
        graph.append(f"[{n}:v:0]setpts=PTS-STARTPTS,fps={FPS},scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1,format=yuv420p,"
                     f"tpad=stop_mode=clone:stop_duration=1,trim=duration={length:.4f},setpts=PTS-STARTPTS[v{n}]")
        graph.append(f"[{n}:a:0]asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,apad,"
                     f"atrim=duration={length:.4f},afade=t=in:d={FADE},afade=t=out:st={max(0, length - FADE):.4f}:d={FADE}[a{n}]")
    graph.append("".join(f"[v{n}][a{n}]" for n in range(len(parts))) + f"concat=n={len(parts)}:v=1:a=1[v][a]")
    media._run([*args, "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "16", "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(out)], timeout=1800)


def make(talk: dict, parts: list[tuple[float, float]], subtitles: bool) -> int:
    """Cut the video and put it in the Reel Generator as a draft. Returns the reel's id."""
    source = Path(talk["file_path"])
    base = routes.default_settings()
    settings = effects.clean_settings({
        **base, "dim": 0, "footage": {"original": True}, "subtitles": {**base["subtitles"], "show": subtitles}}, base=base)
    with _one, tempfile.TemporaryDirectory(prefix="hook-reel-", dir=config.REELS_DIR) as tmp:
        made = Path(tmp) / "narration.mp4"
        cut(source, parts, made)
        info = media.probe(made)
        pid = reels.create_project((talk["title"] or source.stem)[:120], source.name, 0, settings,
                                   source_path=str(source), source_fingerprint=talk["fingerprint"])
        try:
            folder = reels.project_dir(pid)
            folder.mkdir(parents=True, exist_ok=True)
            audio = folder / made.name
            os.replace(made, audio)
            reels.set_audio(pid, audio, round(info["duration_sec"], 3))
            reels.set_source_size(pid, info["width"], info["height"])
            reels.add_job(pid, "transcribe", {"language": talk["language"]} if talk["language"] else None)
        except Exception:
            reels.delete_project(pid)
            raise
    routes.worker.wake()
    return pid


def made_from(talk: dict) -> list[dict]:
    """The reels made of this talk's video, the newest first: {"id", "name", "stage", "created_at"}."""
    try:
        with reels.connect() as c:
            return [dict(r) for r in c.execute(
                "SELECT id, name, stage, created_at FROM projects WHERE source_path=? ORDER BY id DESC", (talk["file_path"],))]
    except sqlite3.Error:  # the Reel Generator is off (its page says why)
        return []
