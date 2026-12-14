"""The Image Generation library's API: /api/image-generation/..."""

import os
import sqlite3
import subprocess
import time
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import media
from . import comfy, design, prompts, store, workflows
from .worker import ImageWorker, ensure_design, new_seed

router = APIRouter(prefix="/api/image-generation", tags=["image-generation"])
worker = ImageWorker()
API = "/api/image-generation"
ADD_MAX = 30 * 1024 * 1024
COUNT_MAX = 4


def _kind(data: bytes) -> str | None:
    """The file ending of a PNG, JPEG or WebP picture, from its first bytes (not its name)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _out(im: dict) -> dict:
    """A picture as the page shows it."""
    v = int(im.get("finished_at") or im["created_at"])
    has_file = bool(im.get("file"))
    return {**{k: im.get(k) for k in ("id", "kind", "mode", "status", "step", "error", "title", "prompt", "request",
                                      "refs", "design", "shape", "width", "height", "seed", "model", "batch",
                                      "favourite", "seconds", "created_at", "finished_at", "size_bytes")},
            "url": f"{API}/images/{im['id']}/file?v={v}" if has_file else None,
            "small": f"{API}/images/{im['id']}/small.jpg?v={v}" if has_file else None}


def _image_or_404(image_id: int) -> dict:
    im = store.get(image_id)
    if not im:
        raise HTTPException(404, "That picture isn't in the library any more.")
    return im


@router.get("/status")
def status():
    return {"comfy": comfy.status(), "queue": store.counts(), "shapes": workflows.SHAPES,
            "tones": prompts.TONES, "sides": list(prompts.SIDES), "busy": worker.current}


class Settings(BaseModel):
    comfy_url: str = Field("", max_length=200)


@router.put("/settings")
def settings(body: Settings):
    url = body.comfy_url.strip().rstrip("/")
    if url and not comfy._local(url):
        raise HTTPException(400, "Use the address of ComfyUI on this Mac, like http://127.0.0.1:8188")
    store.set_setting("comfy_url", url or None)
    worker.wake()
    return comfy.status()


@router.get("/images")
def images(show: str = "all"):
    return {"images": [_out(im) for im in store.listing(show)], "queue": store.counts()}


@router.get("/images/{image_id}")
def image(image_id: int):
    return _out(_image_or_404(image_id))


@router.get("/images/{image_id}/file")
def image_file(image_id: int):
    path = store.path_of(_image_or_404(image_id))
    if not path:
        raise HTTPException(404, "This picture has no file (yet).")
    return FileResponse(path, headers={"Cache-Control": "max-age=86400"})


@router.get("/images/{image_id}/small.jpg")
def image_small(image_id: int):
    """A small copy for the library grid, made once."""
    im = _image_or_404(image_id)
    src = store.path_of(im)
    if not src:
        raise HTTPException(404, "This picture has no file (yet).")
    small = store.FILES / f"{image_id}-small.jpg"
    if not small.is_file() or small.stat().st_mtime < src.stat().st_mtime:
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src), "-frames:v", "1", "-vf",
                        "scale='min(480,iw)':-2", "-q:v", "4", str(small)], capture_output=True, timeout=60, check=False)
    if not small.is_file():
        return FileResponse(src)
    return FileResponse(small, headers={"Cache-Control": "max-age=86400"})


@router.post("/images")
async def add_images(files: list[UploadFile] = File(...)):  # noqa: B008
    """Add pictures to the library: references, styles to copy, thumbnails to start from."""
    store.init()
    added, skipped = [], []
    for f in files[:30]:
        data = await f.read(ADD_MAX + 1)
        ext = _kind(data)
        if len(data) > ADD_MAX or not ext:
            skipped.append({"file": f.filename, "reason": "not a PNG, JPEG or WebP under 30 MB"})
            continue
        iid = store.add("added", status="done", title=Path(f.filename or "picture").stem[:120], created_at=time.time(),
                        finished_at=time.time())
        name = f"{iid}{ext}"
        path = store.FILES / name
        path.write_bytes(data)
        try:
            info = media.probe(path)
            w, h = int(info["width"]), int(info["height"])
        except (media.MediaError, KeyError, TypeError, ValueError):
            path.unlink(missing_ok=True)
            store.delete(iid)
            skipped.append({"file": f.filename, "reason": "the picture couldn't be read"})
            continue
        store.update(iid, file=name, size_bytes=len(data), width=w, height=h)
        added.append(_out(store.get(iid)))
    return {"added": added, "skipped": skipped}


@router.post("/images/{image_id}/design")
def read_design(image_id: int, again: bool = False):
    """The picture's design as the vision model reads it (kept: read once unless `again`)."""
    im = _image_or_404(image_id)
    if again:
        store.update(image_id, design=None)
    try:
        return {"design": ensure_design(image_id), "image": _out(store.get(image_id) or im)}
    except design.DesignError as e:
        raise HTTPException(503, str(e)) from e


class Generate(BaseModel):
    mode: str = Field(..., pattern="^(create|reference|style|thumbnail)$")
    prompt: str = Field("", max_length=1500)
    refs: list[int] = Field(default_factory=list, max_length=workflows.MAX_REFERENCES)
    style_ref: int | None = None   # style: the picture whose look is copied
    base: int | None = None        # thumbnail: the thumbnail a new one is made from
    tone: str = Field("", max_length=20)
    vibe: str = Field("", max_length=300)
    text_space: str = Field("", max_length=10)
    shape: str = Field("square", max_length=10)
    count: int = Field(1, ge=1, le=COUNT_MAX)
    seed: int | None = Field(None, ge=0, le=2**31 - 1)
    project_id: int | None = None  # thumbnail made for this reel


def _check_ready(ids: list[int]) -> None:
    for i in ids:
        im = store.get(i)
        if not im or im["status"] != "done" or not store.path_of(im):
            raise HTTPException(400, "A reference picture isn't ready (or was deleted): pick it again.")


@router.post("/generate")
def generate(body: Generate):
    """Queue `count` pictures for this request. Each gets its own seed (the given one, then one more each)."""
    req = body.model_dump()
    if body.mode == "thumbnail":
        req["shape"] = "wide"  # YouTube's 16:9
        if body.tone and body.tone not in prompts.TONES:
            raise HTTPException(400, "Pick one of the tones.")
        _check_ready([body.base] if body.base else [])
        req["refs"] = []
    elif body.mode == "style":
        if not body.style_ref:
            raise HTTPException(400, "Choose the picture whose style is copied.")
        req["refs"] = [r for r in body.refs if r != body.style_ref][:1]
        _check_ready([body.style_ref, *req["refs"]])
        if not body.prompt.strip() and not req["refs"]:
            raise HTTPException(400, "Say what to make, or choose a picture to redraw in this style.")
    elif body.mode == "reference":
        if not body.refs:
            raise HTTPException(400, "Add at least one reference picture.")
        if not body.prompt.strip():
            raise HTTPException(400, "Say what to do with the reference pictures.")
        _check_ready(body.refs)
    elif not body.prompt.strip():
        raise HTTPException(400, "Describe the picture to make.")
    if req["shape"] not in workflows.SHAPES:
        raise HTTPException(400, "Pick a shape.")
    batch = os.urandom(5).hex()
    title = prompts.clean(body.prompt, 60) or {"thumbnail": "Thumbnail", "style": "Style copy"}.get(body.mode, "Picture")
    ids = []
    for k in range(body.count):
        seed = (body.seed + k) if body.seed is not None else new_seed()
        ids.append(store.add("made", mode=body.mode, status="queued", title=title, request=req, shape=req["shape"],
                             width=workflows.SHAPES[req["shape"]][0], height=workflows.SHAPES[req["shape"]][1],
                             seed=seed, model=workflows.MODEL["name"], batch=batch))
    worker.wake()
    return {"ids": ids, "batch": batch, "queue": store.counts()}


@router.post("/images/{image_id}/again")
def again(image_id: int):
    """Make the same picture again with another seed."""
    im = _image_or_404(image_id)
    if im["kind"] != "made":
        raise HTTPException(400, "Only a picture made here can be made again.")
    iid = store.add("made", mode=im["mode"], status="queued", title=im["title"], request=im["request"], shape=im["shape"],
                    width=im["width"], height=im["height"], seed=new_seed(), model=workflows.MODEL["name"],
                    batch=os.urandom(5).hex())
    worker.wake()
    return {"ids": [iid]}


@router.post("/images/{image_id}/cancel")
def cancel(image_id: int):
    im = _image_or_404(image_id)
    if im["status"] in ("queued", "running"):
        store.update(image_id, status="canceled", step=None)
    return {"ok": True}


@router.post("/cancel")
def cancel_all():
    n = store.cancel_queued()
    if worker.current:
        store.update(worker.current, status="canceled", step=None)
        n += 1
    return {"canceled": n}


class ImageEdit(BaseModel):
    favourite: bool | None = None
    title: str | None = Field(None, max_length=120)


@router.put("/images/{image_id}")
def edit(image_id: int, body: ImageEdit):
    _image_or_404(image_id)
    fields = {}
    if body.favourite is not None:
        fields["favourite"] = int(body.favourite)
    if body.title is not None and body.title.strip():
        fields["title"] = " ".join(body.title.split())
    store.update(image_id, **fields)
    return _out(store.get(image_id))


@router.delete("/images/{image_id}")
def delete(image_id: int):
    im = _image_or_404(image_id)
    if im["status"] == "running":
        store.update(image_id, status="canceled")
    store.delete(image_id)
    return {"ok": True}


@router.post("/images/{image_id}/reveal")
def reveal(image_id: int):
    path = store.path_of(_image_or_404(image_id))
    if not path:
        raise HTTPException(404, "This picture has no file (yet).")
    subprocess.run(["open", "-R", str(path)], check=False)
    return {"ok": True}


@router.get("/reels")
def reels():
    """Reels to make a thumbnail for: their name, SEO title, what is said first and their tone."""
    from ..reelgen import store as reel_store
    out = []
    try:
        projects = reel_store.list_projects()
    except sqlite3.Error:  # the Reel Generator's database isn't there
        return {"reels": []}
    for p in projects[:200]:
        full = reel_store.get_project(p["id"]) or {}
        segs = (full.get("transcript") or {}).get("segments") or []
        tone = next((k.get("tone") for k in full.get("keywords") or [] if k and k.get("tone")), None)
        seo = reel_store.seo_get(p["id"]) or {}
        out.append({"id": p["id"], "name": p["name"], "title": seo.get("title") or "",
                    "said": " ".join(s.get("text") or "" for s in segs)[:300], "tone": tone})
    return {"reels": out}
