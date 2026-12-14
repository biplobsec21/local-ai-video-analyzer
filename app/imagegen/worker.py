"""Making the pictures, one at a time, in the background.

For each queued picture: read the design of a style picture or a base thumbnail when it is needed (vision model),
build the prompt, put the reference pictures in ComfyUI (at about one megapixel), run the workflow and keep the
picture. ComfyUI not running: the picture waits and is tried again. When nothing is left to make, ComfyUI is asked
to unload its models, so the rest of the app (transcription, footage analysis) has the memory back.
"""

import logging
import math
import random
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .. import gpu, media
from . import comfy, design, prompts, store, workflows

log = logging.getLogger("imagegen")
RETRY = 15  # seconds between looks for ComfyUI when it isn't running
REF_PIXELS = 1024 * 1024


def prepare_reference(src: Path, out: Path) -> None:
    """The reference picture at about one megapixel at most, sides in steps of 16, as PNG (what the model takes)."""
    try:
        info = media.probe(src)
        w, h = int(info["width"]), int(info["height"])
    except (media.MediaError, KeyError, TypeError, ValueError) as e:
        raise comfy.ComfyError(f"Couldn't read a reference picture: {e}") from e
    k = min(1.0, math.sqrt(REF_PIXELS / max(1, w * h)))
    nw, nh = max(16, round(w * k / 16) * 16), max(16, round(h * k / 16) * 16)
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src), "-frames:v", "1",
                        "-vf", f"scale={nw}:{nh}:flags=lanczos", str(out)], capture_output=True, text=True,
                       timeout=60, check=False)
    if r.returncode != 0 or not out.exists():
        raise comfy.ComfyError(f"Couldn't prepare a reference picture: {r.stderr.strip()[-200:]}")


def ensure_design(image_id: int) -> dict | None:
    """The design of a picture, read once by the vision model and kept."""
    im = store.get(image_id)
    if not im:
        return None
    if im.get("design"):
        return im["design"]
    path = store.path_of(im)
    if not path:
        return None
    d = design.read(path)
    store.update(image_id, design=d)
    return d


class ImageWorker:
    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.current: int | None = None
        self._made_since_free = False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="imagegen", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            im = store.claim_next()
            if im is None:
                if self._made_since_free:  # nothing left to make: give the memory back
                    comfy.free()
                    self._made_since_free = False
                self._wake.wait(3)
                self._wake.clear()
                continue
            self.current = im["id"]
            try:
                self._make(im)
            except comfy.Unreachable as e:  # tried again once ComfyUI is open (unless it was stopped meanwhile)
                store.update(im["id"], only_if="running", status="queued", step=f"Waiting for ComfyUI: {e}")
                self._wake.wait(RETRY)
                self._wake.clear()
            except (comfy.ComfyError, design.DesignError) as e:
                store.update(im["id"], only_if="running", status="failed", step=None, error=str(e))
            except Exception as e:  # keep the queue alive whatever happens
                log.exception("picture %s failed", im["id"])
                store.update(im["id"], only_if="running", status="failed", step=None, error=f"Unexpected error: {e}")
            finally:
                self.current = None

    def _canceled(self, image_id: int) -> bool:
        return self._stop.is_set() or (store.get(image_id) or {}).get("status") == "canceled"

    def _make(self, im: dict) -> None:
        iid, req = im["id"], im.get("request") or {}
        designs = {}
        for key in ("style_ref", "base"):  # the pictures whose look is put into words
            if req.get(key):
                store.update(iid, only_if="running", step="Reading the design of the reference picture")
                designs[int(req[key])] = ensure_design(int(req[key])) or {}
        prompt, ref_ids = prompts.build(im["mode"], req, designs)
        store.update(iid, prompt=prompt, refs=ref_ids)
        names = []
        with tempfile.TemporaryDirectory() as tmp:
            for k, rid in enumerate(ref_ids):
                ref = store.get(rid)
                path = store.path_of(ref) if ref else None
                if not path:
                    raise comfy.ComfyError("A reference picture isn't in the library any more.")
                small = Path(tmp) / f"ref{k}.png"
                prepare_reference(path, small)
                names.append(comfy.upload(small, f"ref-{iid}-{k}.png"))
        w, h = workflows.SHAPES[im["shape"]]
        graph = workflows.klein(prompt, w, h, im["seed"], names, f"imagegen/{iid}")
        started = time.time()
        with gpu.model_lock:  # the app's own models wait while ComfyUI has the memory
            design.free_vision_model()
            store.update(iid, only_if="running", step="Sending to ComfyUI")
            data = comfy.run(graph, on_progress=lambda s: store.update(iid, only_if="running", step=s),
                             should_stop=lambda: self._canceled(iid))
        self._made_since_free = True
        name = f"{iid}.png"
        path = store.FILES / name
        path.write_bytes(data)
        if not store.update(iid, only_if="running", status="done", step=None, error=None, file=name, size_bytes=len(data),
                            width=w, height=h, seconds=round(time.time() - started, 1), finished_at=time.time()):
            path.unlink(missing_ok=True)  # stopped or deleted while ComfyUI was making it
            return
        log.info("picture %s made in %.0fs", iid, time.time() - started)


def new_seed() -> int:
    return random.randrange(1, 2**31 - 1)
