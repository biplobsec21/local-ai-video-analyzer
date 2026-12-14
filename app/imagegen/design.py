"""Reading a picture's design and style with the vision model on this Mac (Ollama, the same model Footage Analyzer
uses), so it can be carried over to a new picture: its look in words for the image model, together with the
picture itself as a reference.
"""

import base64
import json
import subprocess
import tempfile
from pathlib import Path

import httpx

from .. import config, gpu

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "subject": {"type": "string"},
        "style": {"type": "string"},
        "palette": {"type": "array", "items": {"type": "string"}},
        "lighting": {"type": "string"},
        "mood": {"type": "string"},
        "composition": {"type": "string"},
        "background": {"type": "string"},
        "text": {"type": "string"},
        "text_space": {"type": "string", "enum": ["left", "right", "top", "bottom", "none"]},
    },
    "required": ["summary", "subject", "style", "palette", "lighting", "mood", "composition", "background", "text",
                 "text_space"],
}

PROMPT = """You are an art director. Describe the DESIGN of this picture so another artist can make a new picture
that looks the same way. Be concrete and short; English.
- summary: one sentence: what the picture is and how it looks.
- subject: the main subject.
- style: the kind of image and its finish (for example "cinematic photo, shallow depth of field", "3D render, glossy",
  "flat vector illustration", "oil painting").
- palette: 3-6 main colours, as plain names ("deep teal", "warm gold").
- lighting: the light (direction, time of day, softness, glow).
- mood: the feeling, 2-5 words.
- composition: where things are in the frame and how it is framed (close-up, centred subject, rule of thirds, angle).
- background: what is behind the subject.
- text: any words on the picture, what they say and how they look (font style, colour, outline, where), or "none".
- text_space: where the picture has calm empty space a title could go: left, right, top, bottom or none."""


class DesignError(RuntimeError):
    pass


def _small(path: Path) -> bytes:
    """The picture at 1024 px at most, as JPEG: what the vision model reads (it sees about 1,000 tokens per image)."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "look.jpg"
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(path), "-frames:v", "1", "-vf",
                            "scale='min(1024,iw)':'min(1024,ih)':force_original_aspect_ratio=decrease", "-q:v", "3",
                            str(out)], capture_output=True, text=True, timeout=60, check=False)
        if r.returncode != 0 or not out.exists():
            raise DesignError(f"Couldn't read the picture: {r.stderr.strip()[-200:]}")
        return out.read_bytes()


def read(path: Path) -> dict:
    """The design of the picture at `path`. Raises DesignError when the vision model isn't there or answers badly."""
    payload = {
        "model": config.VISION_MODEL,
        "messages": [{"role": "user", "content": PROMPT, "images": [base64.b64encode(_small(path)).decode()]}],
        "format": SCHEMA, "stream": False, "keep_alive": "5m",
        "options": {"temperature": 0.2, "num_ctx": 4096, "num_predict": 700},
    }
    with gpu.model_lock:
        try:
            r = httpx.post(f"{config.OLLAMA_URL}/api/chat", json=payload, timeout=config.OLLAMA_TIMEOUT)
        except httpx.ConnectError as e:
            raise DesignError("Ollama isn't running: start it (brew services start ollama) to read designs.") from e
        except httpx.HTTPError as e:
            raise DesignError(f"The vision model didn't answer: {e}") from e
    if r.status_code != 200:
        raise DesignError(f"The vision model answered {r.status_code}: {r.text[:200]}")
    try:
        raw = json.loads((r.json().get("message") or {}).get("content") or "")
    except ValueError as e:
        raise DesignError("The vision model's answer couldn't be read: try again.") from e
    out = {k: " ".join(str(raw.get(k) or "").split())[:400] for k in SCHEMA["properties"] if k != "palette"}
    out["palette"] = [" ".join(str(c).split())[:30] for c in (raw.get("palette") or []) if str(c).strip()][:6]
    if out["text_space"] not in ("left", "right", "top", "bottom", "none"):
        out["text_space"] = "none"
    return out


def free_vision_model() -> None:
    """Let Ollama unload the vision model before ComfyUI loads its ~16 GB of models (this Mac has 24 GB)."""
    try:
        httpx.post(f"{config.OLLAMA_URL}/api/generate", json={"model": config.VISION_MODEL, "keep_alive": 0}, timeout=10)
    except httpx.HTTPError:
        pass
