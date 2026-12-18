"""Looks through the folders for finished videos, in a background thread.

Where it looks: the Reel Generator's export folder, every folder a reel was exported to or a video was uploaded from,
and the folders the user added; with their subfolders. A wide place such as Downloads or the home folder is never
searched just because one video came from it: only that video is listed.
"""

import logging
import threading
from pathlib import Path

from .. import config, media
from ..platforms import details
from ..platforms import store as platform_store
from ..reelgen import store as reel_store
from . import store

log = logging.getLogger("exported.scanner")

MAX_FILES = 5000  # in all folders together
_HOME = Path.home()
WIDE = {_HOME, *(_HOME / n for n in ("Desktop", "Documents", "Downloads", "Movies", "Music", "Pictures", "Public"))}


def too_wide(folder: Path) -> bool:
    """Folders that hold everything: never searched, even when asked."""
    return folder == _HOME or folder in _HOME.parents or folder == Path("/Volumes") or folder == Path("/System")


def _within(path: Path, folders) -> bool:
    return any(path == f or f in path.parents for f in folders)


def taken_off(path: Path, mine: dict[str, bool]) -> bool:
    """Is this in a folder the user took off the list (mine: store.folders())? The nearest one decides, so a folder
    can be added back inside one that was taken off."""
    return next((mine[str(f)] for f in (path, *path.parents) if str(f) in mine), False)


def known_files() -> list[str]:
    """The files that were exported or uploaded from here."""
    out = [u["file_path"] for u in platform_store.all_uploads() if u["status"] != "canceled"]
    if not reel_store.MIGRATION_ERROR:
        try:
            out += [e["file_path"] for e in reel_store.list_exports(None, 100_000, 0)[0]]
        except Exception:  # the Reel Generator's database may not exist yet
            log.exception("could not read Reel Generator exports")
    return list(dict.fromkeys(out))


def export_folder() -> Path:
    try:
        saved = reel_store.get_setting("export_folder")
    except Exception:
        saved = None
    return Path(saved or config.REEL_EXPORT_DIR).expanduser()


def where_to_look() -> tuple[list[Path], list[Path]]:
    """(folders to search with their subfolders, single files from places too wide to search)."""
    mine = store.folders()
    added = [Path(p) for p, h in mine.items() if not h]
    known = [Path(p) for p in known_files()]
    found = [export_folder(), *dict.fromkeys(p.parent for p in known)]
    roots = added + [f for f in found if f not in WIDE and not too_wide(f) and f.parent != Path("/Volumes")
                     and not taken_off(f, mine)]
    roots = [f for f in dict.fromkeys(roots) if f in added or f.is_dir() or f.parts[:2] == ("/", "Volumes")]
    roots = [f for f in roots if not _within(f.parent, roots)]  # a folder inside another one is searched with it
    loose = [p for p in known if not _within(p, roots) and not taken_off(p, mine)]
    return roots, loose


class Scanner:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._again = False
        self.progress: dict | None = None  # {done, total} while it runs
        self.full = False  # more than MAX_FILES videos: the rest isn't listed

    def start(self) -> None:
        with self._lock:
            if self._thread:
                self._again = True  # something changed while it runs: look once more after this
                return
            self.progress = {"done": 0, "total": None}
            self._thread = threading.Thread(target=self._loop, name="exported-scan", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while True:
            try:
                self.run()
            except Exception:
                log.exception("looking through the export folders failed")
            with self._lock:
                if not self._again or self._stop.is_set():
                    self._thread = self.progress = None
                    return
                self._again = False

    def run(self) -> None:
        roots, loose = where_to_look()
        mine = store.folders()
        before = {f["path"]: f for f in store.files()}
        away = [f for f in roots if not f.is_dir()]  # a drive that isn't connected: keep what was found there
        found: dict[str, Path] = {str(p): p for p in loose if p.is_file()}
        self.full = False
        for root in roots:
            if root in away:
                continue
            for p in media.iter_videos(root, True, config.VIDEO_EXTENSIONS):
                if self._stop.is_set():
                    return
                if taken_off(p, mine):
                    continue
                if len(found) >= MAX_FILES:
                    self.full = True
                    break
                found[str(p)] = p
        store.forget_files([p for p in before if p not in found and not _within(Path(p), away)])
        new = []
        for path, p in found.items():
            try:
                st = p.stat()
            except OSError:
                continue
            was = before.get(path)
            if not was or was["size"] != st.st_size or was["mtime"] != st.st_mtime:
                new.append((p, st))
        for i, (p, st) in enumerate(new):
            if self._stop.is_set():
                return
            self.progress = {"done": i, "total": len(new)}
            try:
                checksum = media.fingerprint(p)
            except OSError as e:
                log.warning("could not read %s: %s", p.name, e)
                continue
            info = {"duration_sec": None, "width": None, "height": None}
            try:
                info = media.probe(p)
            except media.MediaError as e:
                log.info("no details of %s: %s", p.name, e)
            store.save_file({"path": str(p), "size": st.st_size, "mtime": st.st_mtime, "checksum": checksum,
                             "duration": info["duration_sec"], "width": info["width"], "height": info["height"]})
        sums = {f["path"]: f["checksum"] for f in store.files()}
        for path, p in found.items():  # the titles, descriptions and thumbnails written by hand next to them
            if self._stop.is_set():
                return
            try:
                details.read(p, sums.get(path))
            except Exception:
                log.exception("could not read the details next to %s", p.name)
