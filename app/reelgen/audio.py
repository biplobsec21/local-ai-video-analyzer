"""Background audio (settings["audio"], checked by effects.clean_audio): files under the narration, on the timeline's
Audio lane. The editor plays them with the same sums (preview.js: soundPosition and soundGain)."""

import os
import subprocess
from pathlib import Path

from . import effects, store

RATE = 48000


class AudioError(RuntimeError):
    pass


def folder(project_id: int) -> Path:
    return store.project_dir(project_id) / "audio"


def path_of(project_id: int, src: str) -> Path | None:
    """A background audio file of this reel, or None for a name that isn't one."""
    return folder(project_id) / src if effects.AUDIO_NAME.match(src or "") else None


def convert(source: Path, into: Path) -> tuple[str, float]:
    """Keep a file's sound as AAC in an .m4a: every format then plays in the editor (some browsers can't play Ogg or
    FLAC), seeks exactly and has no cover picture. Returns (file name, seconds)."""
    src = os.urandom(8).hex() + ".m4a"
    out = into / src
    try:
        res = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(source), "-map", "0:a:0", "-vn",
                              "-map_metadata", "-1", "-ar", str(RATE), "-ac", "2", "-c:a", "aac", "-b:a", "192k",
                              "-movflags", "+faststart", str(out)], capture_output=True, text=True, timeout=600, check=False)
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out)],
                               capture_output=True, text=True, timeout=60, check=False)
        length = round(float(probe.stdout.strip() or 0), 3) if res.returncode == 0 else 0.0
    except (OSError, subprocess.TimeoutExpired, ValueError):
        length = 0.0
    if length < effects.AUDIO_MIN:
        out.unlink(missing_ok=True)
        raise AudioError("No sound could be read from that file.")
    return src, length


def playing(items: list[dict], duration: float) -> list[dict]:
    """The items that are heard, ended with the reel."""
    out = []
    for a in items:
        end = min(a["end"], duration)
        if a["volume"] > 0 and end - a["start"] >= 0.05:
            out.append({**a, "end": end})
    return out


def missing(project: dict) -> list[str]:
    """Names of the heard items whose file is gone."""
    items = effects.clean_audio((project.get("settings") or {}).get("audio"))
    return [a["name"] or a["src"] for a in playing(items, project["duration"])
            if not path_of(project["id"], a["src"]).is_file()]


def input_args(project_id: int, a: dict) -> list[str]:
    path = str(path_of(project_id, a["src"]).resolve())
    return [*(["-stream_loop", "-1"] if a["loop"] else []), "-i", path]


def mix_graph(narration: int, items: list[dict], first_input: int, duration: float) -> str:
    """Filter steps that mix the items (inputs from `first_input` on) under the narration's input, which keeps its
    loudness. Ends without an output label."""
    form = f"aformat=sample_fmts=fltp:sample_rates={RATE}:channel_layouts=stereo"
    # the narration may be shorter than the reel by a moment: silence fills it, so the background audio plays on
    steps = [f"[{narration}:a:0]aresample={RATE}:async=1:first_pts=0,{form},apad=whole_dur={duration:.3f}[nar]"]
    labels = "[nar]"
    for k, a in enumerate(items):
        span = a["end"] - a["start"]
        chain = [form, f"atrim=start={a['in_point']:.3f}:duration={span:.3f}", "asetpts=PTS-STARTPTS"]
        fade_in, fade_out = min(a["fade_in"], span), min(a["fade_out"], span)
        if fade_in > 0:
            chain.append(f"afade=t=in:st=0:d={fade_in:.3f}")
        if fade_out > 0:
            chain.append(f"afade=t=out:st={span - fade_out:.3f}:d={fade_out:.3f}")
        chain.append(f"volume={a['volume'] / 100:.3f}")
        if a["start"] > 0:
            chain.append(f"adelay={round(a['start'] * 1000)}:all=1")
        steps.append(f"[{first_input + k}:a:0]{','.join(chain)}[bg{k}]")
        labels += f"[bg{k}]"
    # normalize=0: the voice is not turned down to make room; the limiter only catches peaks that would clip
    steps.append(f"{labels}amix=inputs={len(items) + 1}:duration=first:normalize=0,alimiter=limit=0.97:level=0")
    return ";".join(steps)
