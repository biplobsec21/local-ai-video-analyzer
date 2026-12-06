"""Folder picking, shared by the tools: the usual places on this Mac and the subfolders of a folder."""

import os
from pathlib import Path

SYSTEM_VOLUMES = {"Recovery", "Preboot", "VM", "Update", "Macintosh HD"}


def places() -> list[dict]:
    """Home, the usual folders in it, and connected drives."""
    home = Path.home()
    out = [{"name": "Home", "path": str(home), "kind": "home"}]
    for name in ("Desktop", "Movies", "Downloads", "Documents"):
        if (home / name).is_dir():
            out.append({"name": name, "path": str(home / name), "kind": "folder"})
    volumes = Path("/Volumes")
    if volumes.is_dir():
        for entry in sorted(volumes.iterdir(), key=lambda p: p.name.lower()):
            if entry.name.startswith(".") or entry.name in SYSTEM_VOLUMES:
                continue
            if entry.is_dir() and not entry.is_symlink():
                out.append({"name": entry.name, "path": str(entry), "kind": "drive"})
    return out


def subfolders(folder: Path, limit: int = 1000) -> list[dict]:
    """The visible subfolders of a folder, sorted by name. Raises PermissionError if macOS says no."""
    dirs = []
    for entry in sorted(os.scandir(folder), key=lambda e: e.name.lower()):
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_dir():
                dirs.append({"name": entry.name, "path": entry.path, "kind": "folder"})
        except OSError:
            continue
        if len(dirs) >= limit:
            break
    return dirs
