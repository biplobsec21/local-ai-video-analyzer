"""Background audio in reels (app/reelgen/audio.py): what is kept, and what the export mixes. A temporary data folder,
never the real one.

    uv run python -m unittest discover -s tests -v
"""

import array
import math
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="reels-tests-"))  # never the real library

from app import config
from app.reelgen import audio, effects, render, store, timeline

FFMPEG = shutil.which("ffmpeg")
SRC = "0123456789abcdef.m4a"
RATE = 48000


def item(**kw) -> dict:
    return {"id": "a1", "src": SRC, "name": "rain", "length": 10, "start": 0, "end": 8, **kw}


def tone(path: Path, frequency: int, seconds: float, *extra: str) -> Path:
    subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency={frequency}:duration={seconds}:sample_rate={RATE}", *extra, str(path)],
                   check=True, capture_output=True)
    return path


def level(samples, frequency: int, start: float, end: float) -> float:
    """How loud one frequency is between two times (Goertzel: the amplitude of that sine)."""
    part = samples[int(start * RATE):int(end * RATE)]
    w = 2 * math.pi * frequency / RATE
    re = sum(x * math.cos(w * i) for i, x in enumerate(part))
    im = sum(x * math.sin(w * i) for i, x in enumerate(part))
    return 2 * math.hypot(re, im) / len(part)


def decode(path: Path, work: Path | None = None) -> array.array:
    raw = subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", str(RATE),
                          "-f", "f32le", "-"], check=True, capture_output=True, cwd=work).stdout
    out = array.array("f")
    out.frombytes(raw)
    return out


class Rules(unittest.TestCase):
    def test_settings_keep_only_good_items(self):
        self.assertEqual(effects.clean_settings(None)["audio"], [])
        for bad in ("../reels.db", "x.m4a", "0123456789abcdef.mp3", None):
            self.assertEqual(effects.clean_audio([item(src=bad)]), [])
        a, b = effects.clean_audio([item(volume=500, fade_in=-3), item()])
        self.assertEqual((a["volume"], a["fade_in"], a["loop"]), (100, 0, True))
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(len(effects.clean_audio([item()] * 20)), effects.AUDIO_LIMIT)

    def test_without_loop_it_ends_with_its_file(self):
        a = effects.clean_audio([item(start=2, end=60, in_point=4, loop=False)])[0]
        self.assertEqual(a["end"], 8)
        self.assertEqual(effects.clean_audio([item(start=2, end=60, in_point=4)])[0]["end"], 60)

    def test_only_what_is_heard_is_mixed(self):
        items = effects.clean_audio([item(volume=0), item(start=20, end=30), item(end=30)])
        self.assertEqual([a["end"] for a in audio.playing(items, 12.0)], [12.0])


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class Mix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store.init()

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="audio-"))
        self.pid = store.create_project("audio", "n.wav", 6, effects.clean_settings(None))
        audio.folder(self.pid).mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, self.work, True)

    def sound(self, frequency: int, seconds: float, name: str = "s.ogg") -> dict:
        src, length = audio.convert(tone(self.work / name, frequency, seconds), audio.folder(self.pid))
        return {"src": src, "length": length, "name": "bg"}

    def test_a_file_without_sound_is_refused(self):
        bad = self.work / "bad.mp3"
        bad.write_bytes(b"not audio")
        with self.assertRaises(audio.AudioError):
            audio.convert(bad, audio.folder(self.pid))
        self.assertEqual(list(audio.folder(self.pid).iterdir()), [])

    def test_place_volume_loop_and_fade(self):
        # a mono narration shorter than the reel; a 1.5 s sound from 1 s to 5 s that starts over, half as loud
        voice = tone(self.work / "v.wav", 400, 5.5, "-ac", "1")
        items = effects.clean_audio([{**self.sound(1000, 1.5, "s.wav"), "start": 1, "end": 5, "volume": 50, "fade_in": 0, "fade_out": 1}])
        args = [FFMPEG, "-nostdin", "-v", "error", "-y", "-i", str(voice)]
        for a in items:
            args += audio.input_args(self.pid, a)
        out = self.work / "o.wav"
        subprocess.run([*args, "-filter_complex", audio.mix_graph(0, items, 1, 6) + "[a]", "-map", "[a]", "-t", "6", str(out)],
                       check=True, capture_output=True)
        before, after = decode(voice), decode(out)
        self.assertAlmostEqual(len(after) / RATE, 6, delta=0.05)
        full = level(before, 400, 1, 2)
        self.assertAlmostEqual(level(after, 400, 2, 3) / full, 1, delta=0.03)  # the voice keeps its loudness
        self.assertLess(level(after, 1000, 0.2, 0.9), full * 0.02)              # not before its start
        self.assertAlmostEqual(level(after, 1000, 1.2, 2.2) / full, 0.5, delta=0.05)
        self.assertAlmostEqual(level(after, 1000, 2.8, 3.8) / full, 0.5, delta=0.05)  # the file started over
        self.assertLess(level(after, 1000, 4.8, 4.95), full * 0.15)             # fading out
        self.assertLess(level(after, 1000, 5.1, 5.9), full * 0.02)              # and gone

    @unittest.skipUnless(config.ffmpeg_libass(), "needs the ffmpeg with subtitles (libass)")
    def test_an_export_has_both_and_names_a_missing_file(self):
        own = self.work / "own.mp4"
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=green:s=180x320:d=3", "-f", "lavfi",
                        "-i", "sine=frequency=400:duration=3", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        str(own)], check=True, capture_output=True)
        sound = {**self.sound(1000, 8), "start": 0, "end": 3, "volume": 40, "fade_out": 0}
        project = {"id": self.pid, "name": "audio", "audio_path": str(own), "duration": 3.0, "transcript": None,
                   "timeline": timeline.original(3.0), "settings": {"audio": [sound]}}
        out = render.export(project, self.work / "out.mp4", lambda f, s: None, threading.Event())
        samples = decode(out)
        self.assertAlmostEqual(level(samples, 1000, 1, 2) / level(samples, 400, 1, 2), 0.4, delta=0.05)
        (audio.folder(self.pid) / sound["src"]).unlink()
        with self.assertRaisesRegex(render.RenderError, "background audio is missing: bg"):
            render.preflight(project)


if __name__ == "__main__":
    unittest.main()
