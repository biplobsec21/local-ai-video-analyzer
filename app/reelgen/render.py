"""Export a reel to MP4 with the ffmpeg that has libass (config.ffmpeg_libass()).

Stage 1: every clip becomes a short silent H.264 file at the output size and 30 fps, with its in-point,
         slow-down or loop, fit, zoom and colour look applied.
Stage 2: the clips are joined (cut: concat; crossfade: an xfade chain), the subtitles are burned in and the
         narration is the sound, with the reel's background audio mixed under it (audio.py). The footage is silent.

Doing clips one by one keeps each ffmpeg run small, gives real progress, and names the clip that failed.
"""

import math
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from .. import config, db, media
from . import audio, effects, finish, framing, overlays, store, subtitles, timeline

FPS = 30
CLIP_SHARE = 0.7  # of the progress bar: stage 1; the rest is stage 2


class RenderError(RuntimeError):
    pass


class Canceled(RuntimeError):
    pass


def sources(clips: list[dict], project: dict | None = None) -> dict[int, dict]:
    """Library rows for the clips' videos (read only). The reel's own video (timeline.ORIGINAL) is its narration
    file."""
    out = {}
    for vid in {c["video_id"] for c in clips}:
        if vid == timeline.ORIGINAL:
            if project and project.get("audio_path"):
                out[vid] = {"file_path": project["audio_path"], "file_name": "the reel's own video",
                            "duration_sec": project.get("duration")}
            continue
        v = db.get_video(vid)
        if v:
            out[vid] = v
    return out


def preflight(project: dict) -> tuple[str, list[dict], dict[int, dict]]:
    """Check everything an export needs before starting. Returns (ffmpeg, clips, library rows)."""
    ffmpeg = config.ffmpeg_libass()
    if not ffmpeg:
        raise RenderError(config.FFMPEG_HINT)
    if not Path(project["audio_path"]).exists():
        raise RenderError("The narration file of this project is missing. Upload it again as a new project.")
    if project.get("id") is not None:
        moved = store.relink_clips(project["id"])  # footage re-imported under a new library id
        if moved:
            project["timeline"] = [{**c, "video_id": moved.get(c["video_id"], c["video_id"])}
                                   for c in project.get("timeline") or []]
    clips = timeline.normalize(project.get("timeline"), project["duration"])
    if not clips:
        raise RenderError("There is no footage on the timeline yet. Pick clips for the segments first.")
    rows = sources(clips, project)
    missing = sorted({(rows.get(c["video_id"]) or {}).get("file_name") or f"video #{c['video_id']}"
                      for c in clips if c["video_id"] not in rows or not Path(rows[c["video_id"]]["file_path"]).exists()})
    if missing:
        shown = ", ".join(missing[:5]) + (f" and {len(missing) - 5} more" if len(missing) > 5 else "")
        raise RenderError(f"Some clips are missing (is the drive connected?): {shown}. "
                          "Reconnect the drive or swap those clips.")
    lost = audio.missing(project)
    if lost:
        raise RenderError(f"Some background audio is missing: {', '.join(lost)}. Remove it from the Audio lane or add it again.")
    return ffmpeg, clips, rows


def free_name(folder: Path, name: str) -> Path:
    """`name`.mp4 in folder, or `name (2)`.mp4 and so on: an existing file is never overwritten."""
    safe = "".join(ch if ch not in '/\\:\x00' else "_" for ch in name).strip().strip(".") or "Reel"
    path = folder / f"{safe}.mp4"
    n = 2
    while path.exists() or path.with_name(path.stem + ".part.mp4").exists():
        path = folder / f"{safe} ({n}).mp4"
        n += 1
    return path


def _clip_filter(settings: dict, speed: float, length: float, frame: dict | None = None,
                 source_size: tuple[int, int] | None = None) -> str:
    """Stage 1's filter for one clip: speed, frame rate, where it sits in the frame (framing.py: crop, zoom,
    position, on black or on its own blurred picture), the gentle zoom, the look, and holding the last frame."""
    w, h = effects.size_of(settings)
    steps = []
    if speed < 1:
        steps.append(f"setpts=PTS/{speed:.4f}")
    steps.append(f"fps={FPS}")
    frame = framing.clean(frame or {})
    if source_size and source_size[0] > 0 and source_size[1] > 0:
        steps.append(framing.steps(frame, source_size[0], source_size[1], w, h, settings["fit"]))
    elif settings["fit"] == "blur":  # the source's size is unknown: the plain fit
        steps.append(f"split[a][b];[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=24:4[bg];"
                     f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2")
    else:
        steps.append(f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}")
    if settings["motion"] == "zoom":
        frames = max(1, math.ceil(length * FPS))
        amount = effects.MOTIONS["zoom"]["amount"]
        # Work on a larger picture so the slow zoom doesn't shake on whole pixels.
        steps.append(f"scale={w * 3 // 2}:{h * 3 // 2},zoompan=z='1+{amount}*on/{frames}':"
                     f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps={FPS}")
    look = effects.LOOKS[settings["look"]]["ff"]
    if look:
        steps.append(look)
    # a clip whose picture ends a moment before its time is up (a video's picture is often a few frames shorter than
    # its sound) holds its last frame, so the reel's picture runs to the end of the narration; -t cuts the rest
    steps.append(f"tpad=stop_mode=clone:stop_duration={length:.3f}")
    steps.append("setsar=1,format=yuv420p")
    return "[0:v]" + ",".join(steps) + "[v]"


def _band(fx: dict) -> str:
    """geq expression for the backdrop band's weight at row Y (subtitles.fx())."""
    b = fx["backdrop"]
    core = subtitles.BACKDROP_CORE
    t = f"clip((abs(Y-{b['center']})/{b['half']}-{core})/{1 - core},0,1)"
    return f"(1-{t}*{t}*(3-2*{t}))"


def _vignette(fx: dict) -> str:
    inner = subtitles.VIGNETTE_INNER
    d = "(hypot((X-W/2)/(W/2),(Y-H/2)/(H/2))/sqrt(2))"
    return f"({fx['vignette']}*pow(clip(({d}-{inner})/{1 - inner},0,1),1.5))"


def fx_images(ffmpeg: str, fx: dict, w: int, h: int, work: Path) -> dict:
    """Still images for the effects that make the text stand out, made once per export:
    shade.png  black with the alpha of the dark overlay, the vignette and the backdrop band together (laid over
               the footage)
    band.png   grey: where the footage is blurred (the backdrop band), for alphamerge"""
    out: dict = {}
    parts = []
    if fx.get("dim"):
        parts.append(f"{fx['dim']}")
    if fx.get("vignette"):
        parts.append(_vignette(fx))
    if fx.get("backdrop") and fx["backdrop"]["shade"]:
        parts.append(f"({fx['backdrop']['shade']}*{_band(fx)})")
    jobs = []
    if parts:
        alpha = parts[0] if len(parts) == 1 else "(1-" + "*".join(f"(1-{p})" for p in parts) + ")"
        jobs.append(("shade", "rgba", f"geq=r=0:g=0:b=0:a='255*{alpha}'"))
    if fx.get("backdrop") and fx["backdrop"]["blur"]:
        jobs.append(("band", "gray", f"geq=lum='255*{_band(fx)}'"))
    for name, fmt, geq in jobs:
        path = work / f"{name}.png"
        proc = subprocess.run([ffmpeg, "-y", "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                               f"color=c=black:s={w}x{h}:d=1,format={fmt}", "-vf", geq, "-frames:v", "1", str(path)],
                              capture_output=True, text=True, timeout=120, check=False)
        if proc.returncode != 0 or not path.exists():
            raise RenderError(f"Could not prepare the text effects: {proc.stderr.strip()[-300:]}")
        out[name] = path
    return out


def blur_box(o: dict, width: int, height: int) -> tuple[int, int, int, int] | None:
    """A blur area in output pixels (x, y, w, h), kept on the frame and on even numbers (the picture is 4:2:0).
    None when too little of it is on the frame."""
    x0, y0 = max(0, int(o["x"] * width)), max(0, int(o["y"] * height))
    x1, y1 = min(width, int((o["x"] + o["w"]) * width + 0.5)), min(height, int((o["y"] + o["h"]) * height + 0.5))
    x0, y0 = x0 - x0 % 2, y0 - y0 % 2
    w, h = (x1 - x0) // 2 * 2, (y1 - y0) // 2 * 2
    return (x0, y0, w, h) if w >= 4 and h >= 4 else None


def blur_graph(source: str, overlays_: list[dict], width: int, height: int) -> tuple[str, str]:
    """Filter steps that blur the areas of the footage chosen in Text & shapes (kind "blur"), each only while it
    shows. They come before the text effects and the subtitles, which stay sharp. Returns (steps, output label)."""
    steps, cur = [], source
    short = min(width, height)
    for k, o in enumerate(x for x in overlays_ if x.get("kind") == "blur"):
        box = blur_box(o, width, height)
        if not box:
            continue
        x, y, w, h = box
        sigma = max(0.5, effects.BLUR_SIGMA * o["strength"] / 100 * short / 1080)
        steps.append(f"{cur}split[bl{k}a][bl{k}b];[bl{k}b]crop={w}:{h}:{x}:{y},gblur=sigma={sigma:.2f}[bl{k}c];"
                     f"[bl{k}a][bl{k}c]overlay={x}:{y}:enable='between(t,{o['start']:.3f},{o['end']:.3f})'[bl{k}]")
        cur = f"[bl{k}]"
    return ("".join(f"{s};" for s in steps), cur)


def layer_passes(overlays_: list[dict]) -> list[tuple[str, list[dict]]]:
    """The layers in the order they stack (first at the bottom), in runs: ("text", texts and rectangles side by side,
    drawn in one subtitle-file pass) and ("image", [one image]). Blurs work on the footage and are not layers here."""
    out: list[tuple[str, list[dict]]] = []
    for o in overlays_:
        if o.get("kind") == "blur":
            continue
        if o.get("kind") == "image":
            out.append(("image", [o]))
        elif out and out[-1][0] == "text":
            out[-1][1].append(o)
        else:
            out.append(("text", [o]))
    return out


def layers_graph(source: str, overlays_: list[dict], lay: dict, width: int, height: int, language: str | None,
                 project_id: int, work: Path, ffmpeg: str, first_input: int) -> tuple[str, str, list[str]]:
    """Filter steps for Text & shapes in their order: each run of texts and rectangles as its own subtitle file,
    each image (scaled once, its opacity and fades) laid over what is under it. Subtitles and the watermark come
    after, on top. Returns (steps, output label, extra input files, in order from `first_input`)."""
    steps, cur, inputs = [], source, []
    for k, (kind, run) in enumerate(layer_passes(overlays_)):
        if kind == "text":
            events = overlays.events(run, width, height, language)
            if not events:
                continue
            name = f"layers_{k}.ass"
            (work / name).write_text(subtitles.to_ass({**lay, "groups": []}, (overlays.STYLE, events)), encoding="utf-8")
            steps.append(f"{cur}ass={name}[ly{k}]")
            cur = f"[ly{k}]"
            continue
        o = run[0]
        src = store.project_dir(project_id) / "overlays" / o["src"]
        pw, ph = max(2, round(o["w"] * width)), max(2, round(o["h"] * height))
        if not src.is_file() or pw > 4 * width or ph > 4 * height:
            continue
        pic = work / f"layer_{k}.png"  # scaled once, not on every frame
        proc = subprocess.run([ffmpeg, "-y", "-v", "error", "-i", str(src), "-frames:v", "1", "-vf",
                               f"scale={pw}:{ph}:flags=lanczos,format=rgba", str(pic)], capture_output=True, text=True,
                              check=False, timeout=120)
        if proc.returncode != 0 or not pic.exists():
            raise RenderError(f"Could not read the picture of an image layer: {proc.stderr.strip()[-200:]}")
        n = first_input + len(inputs)
        inputs.append(pic.name)
        look = [f"colorchannelmixer=aa={o['opacity'] / 100:.3f}"] if o["opacity"] < 100 else []
        if o["fade"]:
            span = max(0.05, min(overlays.FADE_MS / 1000, (o["end"] - o["start"]) / 2))
            look += [f"fade=t=in:st={o['start']:.3f}:d={span:.3f}:alpha=1",
                     f"fade=t=out:st={o['end'] - span:.3f}:d={span:.3f}:alpha=1"]
        x, y = round(o["x"] * width), round(o["y"] * height)
        steps.append(f"[{n}:v]format=rgba{''.join(',' + s for s in look)}[im{k}];"
                     f"{cur}[im{k}]overlay={x}:{y}:format=auto:enable='between(t,{o['start']:.3f},{o['end']:.3f})'[ly{k}]")
        cur = f"[ly{k}]"
    return ("".join(f"{s};" for s in steps), cur, inputs)


def fx_graph(source: str, fx: dict, images: dict, index: dict[str, int]) -> tuple[str, str]:
    """Filter steps that blur and darken behind the text. Returns (steps ending in ';' or '', output label)."""
    steps, cur = [], source
    if "band" in images:
        steps.append(f"{cur}split[fxa][fxb];[fxb]gblur=sigma={fx['backdrop']['blur']}[fxbl];"
                     f"[fxbl][{index['band']}:v]alphamerge[fxbm];[fxa][fxbm]overlay=format=auto[fx1]")
        cur = "[fx1]"
    if "shade" in images:
        steps.append(f"{cur}[{index['shade']}:v]overlay=format=auto[fx2]")
        cur = "[fx2]"
    return ("".join(f"{x};" for x in steps), cur)


def step_name(subs: bool) -> str:
    return "Adding subtitles and narration" if subs else "Adding narration"


class Runner:
    """Runs ffmpeg with -progress, reporting how far it got and stopping when the export is canceled."""

    def __init__(self, cancel: threading.Event) -> None:
        self.cancel = cancel

    def run(self, args: list[str], seconds: float, on_fraction: Callable[[float], None], cwd: Path) -> None:
        with tempfile.TemporaryFile(mode="w+") as err:
            proc = subprocess.Popen([*args[:1], "-nostdin", "-hide_banner", "-v", "error", "-progress", "pipe:1",
                                     "-nostats", *args[1:]], stdout=subprocess.PIPE, stderr=err, text=True, cwd=cwd)
            try:
                for line in proc.stdout:
                    if self.cancel.is_set():
                        proc.kill()
                        proc.wait()
                        raise Canceled()
                    key, _, value = line.strip().partition("=")
                    if key == "out_time_us" and value.isdigit() and seconds > 0:
                        on_fraction(min(1.0, int(value) / 1e6 / seconds))
                code = proc.wait()
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
            if self.cancel.is_set():
                raise Canceled()
            if code != 0:
                err.seek(0)
                raise RenderError(f"ffmpeg failed: {err.read().strip()[-400:]}")


def export(project: dict, out_path: Path, report: Callable[[float, str], None], cancel: threading.Event) -> Path:
    """Render the project to out_path (written as .part.mp4 first, renamed when complete)."""
    ffmpeg, clips, rows = preflight(project)
    settings = effects.clean_settings(project.get("settings"))
    w, h = effects.size_of(settings)
    duration = project["duration"]
    crossfade = settings["transition"] == "crossfade" and len(clips) > 1
    fade = settings["transition_seconds"] if crossfade else 0.0
    runner = Runner(cancel)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = out_path.with_name(out_path.stem + ".part.mp4")
    work = Path(tempfile.mkdtemp(prefix="render-", dir=store.project_dir(project["id"])))
    try:
        # ---------- stage 1: clips ----------
        total = sum(c["end"] - c["start"] for c in clips) or 1
        done = 0.0
        files = []
        for i, clip in enumerate(clips):
            src = rows[clip["video_id"]]
            extra = fade if crossfade and i < len(clips) - 1 else 0.0
            length = clip["end"] - clip["start"] + extra
            source_len = src.get("duration_sec")
            try:  # the picture's size as ffmpeg decodes it (turned upright), for the crop, zoom and position
                info = media.probe(Path(src["file_path"]))
                size = (int(info.get("width") or 0), int(info.get("height") or 0))
                source_len = source_len or info.get("duration_sec")
            except (media.MediaError, OSError, ValueError):
                size = None
            plan = timeline.playback(clip, source_len, extra)
            in_point = clip["in_point"] if source_len is None or clip["in_point"] < source_len - 0.1 else 0.0
            out = work / f"clip_{i:04d}.mp4"
            args = [ffmpeg, "-y"]
            if plan["loop"]:
                args += ["-stream_loop", "-1"]
            if in_point > 0:
                args += ["-ss", f"{in_point:.3f}"]
            args += ["-i", src["file_path"], "-an", "-sn", "-dn",
                     "-filter_complex", _clip_filter(settings, plan["speed"], length, clip, size), "-map", "[v]",
                     "-t", f"{length:.3f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "17",
                     "-pix_fmt", "yuv420p", str(out)]
            step = f"Preparing clip {i + 1} of {len(clips)}"
            span = clip["end"] - clip["start"]
            report(CLIP_SHARE * done / total, step)
            try:
                runner.run(args, length, lambda f, d=done, s=span, st=step: report(CLIP_SHARE * (d + f * s) / total, st),
                           cwd=work)
            except RenderError as e:
                raise RenderError(f"Clip {i + 1} ({src['file_name']}): {e}") from e
            files.append(out)
            done += span

        # ---------- stage 2: join, subtitles, narration ----------
        lay = subtitles.layout(project.get("transcript"), settings)
        language = (project.get("transcript") or {}).get("language")
        # Text & shapes are drawn in their own passes, in their order (layers_graph); this last file has the
        # watermark and the subtitles, which always stay on top
        ov_events = overlays.watermark_event(settings.get("watermark"), w, h, duration)
        fin = settings["finish"]
        seed = project.get("id") or 0
        ov_events += finish.border_events(fin, w, h, duration, seed)  # the timeline border, under the subtitles
        subs = bool(lay["groups"]) or bool(ov_events)
        images = fx_images(ffmpeg, lay["fx"], w, h, work)
        if subs:
            (work / "subs.ass").write_text(subtitles.to_ass(lay, (overlays.STYLE, ov_events)), encoding="utf-8")
        args = [ffmpeg, "-y"]
        if crossfade:
            for f in files:
                args += ["-i", f.name]
            chain, prev, at = [], "[0:v]", 0.0
            for k in range(1, len(files)):
                at += clips[k - 1]["end"] - clips[k - 1]["start"]
                label = f"[x{k}]"
                chain.append(f"{prev}[{k}:v]xfade=transition=fade:duration={fade:.3f}:offset={at:.3f}{label}")
                prev = label
            graph, source = ";".join(chain) + ";", prev
            audio_index = len(files)
        else:
            (work / "clips.txt").write_text("".join(f"file '{f.name}'\n" for f in files), encoding="utf-8")
            args += ["-f", "concat", "-safe", "0", "-i", "clips.txt"]
            graph, source = "", "[0:v]"
            audio_index = 1
        args += ["-i", str(Path(project["audio_path"]).resolve())]
        index = {}
        for k, name in enumerate(images):  # the effect images come after the narration
            args += ["-loop", "1", "-t", f"{duration + 1:.3f}", "-i", images[name].name]
            index[name] = audio_index + 1 + k
        looks, source = finish.picture_steps(source, fin, w, h, seed)  # vintage, flare, grain, flicker
        blurs, source = blur_graph(source, settings["overlays"], w, h)
        steps, source = fx_graph(source, lay["fx"], images, index)
        first = audio_index + 1 + len(images)
        layers, source, pictures = layers_graph(source, settings["overlays"], lay, w, h, language, project["id"], work,
                                                ffmpeg, first)
        for name in pictures:  # the image layers' pictures come after the effect images
            args += ["-loop", "1", "-t", f"{duration + 1:.3f}", "-i", name]
        sounds = audio.playing(settings["audio"], duration)
        for a in sounds:  # and the background audio after those
            args += audio.input_args(project["id"], a)
        later = first + len(pictures) + len(sounds)  # the finish's flare and subscribe buttons come last
        flare = finish.flare_input_args(fin, seed)
        args += flare
        looks = looks.replace(finish.FLARE_IN, f"[{later}:v]")
        shown = {**lay["style"], "show": lay["style"]["show"] and bool(lay["groups"])}  # subtitles with words
        plan = finish.subscribe_plan(fin, seed, duration, w, h, shown)
        for p in plan:
            args += ["-i", p["file"]]
        graph += (looks + blurs + steps + layers + source + ("ass=subs.ass" if subs else "null") + "[sv];"
                  + finish.subscribe_steps("[sv]", plan, later + (1 if flare else 0), "[v]"))
        if sounds:
            graph += ";" + audio.mix_graph(audio_index, sounds, first + len(pictures), duration) + "[a]"
        args += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]" if sounds else f"{audio_index}:a:0",
                 "-t", f"{duration:.3f}", "-r", str(FPS), "-s", f"{w}x{h}",
                 "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(part.resolve())]
        step = ("Adding the vintage finish, subtitles and narration" if finish.active(fin)
                else "Adding text, shapes, subtitles and narration" if layers or ov_events
                else "Adding the text effects, subtitles and narration" if images else step_name(subs))
        report(CLIP_SHARE, step)
        runner.run(args, duration, lambda f: report(CLIP_SHARE + (1 - CLIP_SHARE) * f, step), cwd=work)
        part.replace(out_path)
        report(1.0, "Done")
        return out_path
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
