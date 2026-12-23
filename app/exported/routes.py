"""HTTP API for Exported Items, under /api/exported-items. It never changes a video, here or on YouTube."""

import hashlib
import subprocess
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import media, series
from ..platforms import details
from ..platforms.routes import syncer
from . import items, store
from .scanner import MAX_FILES, Scanner, too_wide

router = APIRouter(prefix="/api/exported-items", tags=["exported items"])
runner = Scanner()
_grabbing = threading.Semaphore(3)


@router.get("")
def listing():
    d = items.listing()
    return {**d, "scan": runner.progress, "limit": MAX_FILES if runner.full else None,
            "syncing": any(syncer.progress(c["id"]) for c in d["channels"])}


@router.post("/scan")
def scan():
    """Look through the folders again, in the background."""
    runner.start()
    return {"scan": runner.progress}


class FolderBody(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


@router.post("/folders")
def add_folder(body: FolderBody):
    folder = Path(body.path.strip()).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise HTTPException(404, "That folder isn't there.")
    folder = folder.resolve()
    if too_wide(folder):
        raise HTTPException(400, "That folder holds everything on this Mac. Pick the folder your finished videos are in.")
    store.set_folder(str(folder), hidden=False)
    runner.start()
    return {"path": str(folder)}


@router.post("/folders/remove")
def remove_folder(body: FolderBody):
    """Take a folder off the list. Its files stay where they are."""
    store.set_folder(body.path, hidden=True)
    runner.start()
    return {"ok": True}


def _file(checksum: str) -> Path:
    for f in store.files_of(checksum):
        if Path(f["path"]).is_file():
            return Path(f["path"])
    raise HTTPException(404, "That file isn't there any more.")


@router.get("/{checksum}/video")
def video(checksum: str):
    return FileResponse(_file(checksum))


@router.get("/{checksum}/picture.jpg")
def picture(checksum: str):
    """The video's own thumbnail when one sits next to it (name-thumbnail.jpg), else a frame of the video, made the
    first time it is asked for."""
    known = store.files_of(checksum)
    if not known:
        raise HTTPException(404, "That video isn't listed.")
    own = next((t for f in known if Path(f["path"]).is_file() and (t := details.files_for(Path(f["path"]))[1])), None)
    if own:
        st = own.stat()
        small = store.THUMBS_DIR / f"own-{hashlib.sha1(f'{own} {st.st_mtime_ns} {st.st_size}'.encode()).hexdigest()}.jpg"
        if not small.is_file():
            store.THUMBS_DIR.mkdir(parents=True, exist_ok=True)
            with _grabbing:
                if not small.is_file() and not media.grab(own, 0, small, 480):
                    small = own
        return FileResponse(small, media_type="image/jpeg", headers={"Cache-Control": "max-age=300"})
    out = store.THUMBS_DIR / f"{known[0]['checksum']}.jpg"
    if not out.is_file():
        path = _file(checksum)
        store.THUMBS_DIR.mkdir(parents=True, exist_ok=True)
        with _grabbing:
            if not out.is_file() and not media.grab(path, (known[0]["duration"] or 0) * 0.3, out, 480):
                raise HTTPException(404, "No picture of this video.")
    return FileResponse(out, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@router.get("/series-picture")
def series_picture(path: str):
    """A smaller copy of a thumbnail named in a series list (series.py): only those are shown."""
    p = Path(path)
    # the list may sit a folder or two above: a series with one folder for each short
    listed = any(plan and any(r["thumbnail"] == path for r in plan["rows"])
                 for plan in (series.plan(d) for d in list(p.parents)[:3]))
    if not listed or not p.is_file():
        raise HTTPException(404, "That picture isn't in a series list.")
    st = p.stat()
    out = store.THUMBS_DIR / f"series-{hashlib.sha1(f'{path} {st.st_mtime_ns} {st.st_size}'.encode()).hexdigest()}.jpg"
    if not out.is_file():
        store.THUMBS_DIR.mkdir(parents=True, exist_ok=True)
        with _grabbing:
            if not out.is_file() and not media.grab(p, 0, out, 480):
                return FileResponse(p)
    return FileResponse(out, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


class RevealBody(BaseModel):
    path: str = Field(max_length=4096)


@router.post("/reveal")
def reveal(body: RevealBody):
    """Show a listed video in Finder."""
    if body.path not in {f["path"] for f in store.files()} or not Path(body.path).exists():
        raise HTTPException(404, "That file isn't there any more.")
    subprocess.run(["open", "-R", body.path], check=False)
    return {"ok": True}
