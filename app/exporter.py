"""Export analyzed videos as renamed copies with their metadata written in.

Originals are never changed: each video is copied first, and exiftool only ever touches the copy.
Runs in the background, can be stopped, and skips videos already exported to the same folder,
so a stopped export can simply be started again.
"""

import csv
import json
import logging
import plistlib
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import db

log = logging.getLogger("analyzer.exporter")


class ExportBusy(RuntimeError):
    pass


class ExportError(RuntimeError):
    pass


def _human(v) -> str:
    s = str(v or "").replace("_", " ").strip()
    return s[:1].upper() + s[1:] if s else s


def _flat(v) -> str:
    """One line of text: exiftool reads its arguments one per line."""
    return " ".join(str(v or "").split())


def _slug(v) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(v or "").lower()).strip("-")


class ExifTool:
    """One long-running exiftool process (-stay_open), much faster than starting it per file."""

    def __init__(self) -> None:
        try:
            # No -q here: in -stay_open mode it also hides the "{ready}" marker we wait for.
            self.proc = subprocess.Popen(
                ["exiftool", "-stay_open", "True", "-@", "-", "-common_args", "-overwrite_original"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8",
            )
        except FileNotFoundError as e:
            raise ExportError("exiftool is not installed. Run: brew install exiftool") from e

    def run(self, args: list[str]) -> str:
        self.proc.stdin.write("\n".join(args) + "\n-execute\n")
        self.proc.stdin.flush()
        out = []
        for line in self.proc.stdout:
            if line.strip() == "{ready}":
                break
            out.append(line)
        return "".join(out).strip()

    def close(self) -> None:
        try:
            self.proc.stdin.write("-stay_open\nFalse\n")
            self.proc.stdin.flush()
            self.proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()


def metadata_args(analysis: dict, captions: dict | None) -> list[str]:
    caps = captions or {}
    title = _flat(caps.get("title") or _human(analysis.get("scene") or analysis.get("subcategory")))
    description = _flat((caps.get("instagram") or {}).get("caption") or analysis.get("description"))
    comment = _flat(analysis.get("description"))
    genre = f"{_human(analysis.get('category'))} / {_human(analysis.get('subcategory'))}"
    keywords: list[str] = []
    for k in [*(analysis.get("suggested_tags") or []), *((caps.get("instagram") or {}).get("hashtags") or [])]:
        k = _flat(k).replace("_", " ")
        if k and k not in keywords:
            keywords.append(k)
    keywords = keywords[:30]
    args = [
        f"-ItemList:Title={title}", f"-ItemList:Description={description}",
        f"-ItemList:Comment={comment}", f"-ItemList:Genre={genre}",
        f"-Keys:Keywords={', '.join(keywords)}",
        f"-XMP-dc:Title={title}", f"-XMP-dc:Description={description}",
    ]
    # Repeating a list tag in one command builds the list (replacing anything already there).
    args += [f"-XMP-dc:Subject={k}" for k in keywords]
    return args


def set_finder_tags(path: Path, tags: list[str]) -> None:
    """Finder tags are a binary plist in an extended attribute (needs an APFS/HFS+ destination)."""
    data = plistlib.dumps([t for t in tags if t], fmt=plistlib.FMT_BINARY)
    subprocess.run(
        ["xattr", "-wx", "com.apple.metadata:_kMDItemUserTags", data.hex(), str(path)],
        check=True, capture_output=True, timeout=10,
    )


def caption_text(row: dict, analysis: dict, captions: dict | None) -> str:
    """A ready-to-paste text file that sits next to each exported video."""
    lines = [f"File: {row['_new_name']}", f"Original: {row['file_path']}",
             f"Category: {_human(analysis.get('category'))} / {_human(analysis.get('subcategory'))}", ""]
    if captions:
        tag = lambda xs: " ".join(f"#{x}" for x in xs or [])  # noqa: E731
        yt, ig, tt, fb = (captions.get(k) or {} for k in ("youtube", "instagram", "tiktok", "facebook"))
        lines += [
            f"TITLE\n{captions.get('title', '')}", "",
            f"YOUTUBE SHORTS\n{yt.get('title', '')}\n{yt.get('description', '')}\n{tag(yt.get('hashtags'))}", "",
            f"INSTAGRAM\n{ig.get('caption', '')}\n\n{tag(ig.get('hashtags'))}", "",
            f"TIKTOK\n{tt.get('caption', '')} {tag(tt.get('hashtags'))}", "",
            f"FACEBOOK\n{fb.get('caption', '')}\n{tag(fb.get('hashtags'))}", "",
        ]
    else:
        lines += [f"DESCRIPTION\n{analysis.get('description', '')}", "",
                  "TAGS\n" + " ".join(f"#{t}" for t in analysis.get("suggested_tags") or []), ""]
    return "\n".join(lines)


def new_name(row: dict, analysis: dict, captions: dict | None) -> str:
    base = _slug((captions or {}).get("file_name")) or _slug(analysis.get("scene") or analysis.get("subcategory")) or "video"
    digits = re.sub(r"\D", "", Path(row["file_name"]).stem)[-6:] or str(row["id"])
    return f"{base}-{digits}{Path(row['file_name']).suffix.lower() or '.mp4'}"


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for n in range(2, 10_000):
        candidate = path.with_name(f"{path.stem}-{n}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise ExportError(f"Too many files named like {path.name}")


class Exporter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self.job: dict | None = None

    def status(self) -> dict | None:
        return dict(self.job) if self.job else None

    def cancel(self) -> None:
        self._cancel.set()

    def start(self, rows: list[dict], dest: Path, options: dict) -> dict:
        with self._lock:
            if self.job and self.job["state"] == "running":
                raise ExportBusy("An export is already running.")
            if not rows:
                raise ExportError("No analyzed videos to export in this view.")
            dest.mkdir(parents=True, exist_ok=True)
            needed = sum(r["size_bytes"] or 0 for r in rows)
            free = shutil.disk_usage(dest).free
            if needed > free - 1_000_000_000:  # keep 1 GB spare
                raise ExportError(
                    f"Not enough free space in {dest}: needs {needed / 1e9:.1f} GB, {free / 1e9:.1f} GB free."
                )
            self._cancel.clear()
            self.job = {
                "state": "running", "dest": str(dest), "total": len(rows), "done": 0, "skipped": 0,
                "failed": 0, "warnings": 0, "bytes_total": needed, "bytes_done": 0, "current": None,
                "errors": [], "manifest": None, "started_at": time.time(), "finished_at": None,
            }
            threading.Thread(target=self._run, args=(rows, dest, options), name="exporter", daemon=True).start()
            return dict(self.job)

    def _note(self, message: str) -> None:
        if len(self.job["errors"]) < 50:
            self.job["errors"].append(message)

    def _run(self, rows: list[dict], dest: Path, options: dict) -> None:
        job = self.job
        exif = None
        manifest_rows = []
        try:
            exif = ExifTool() if options.get("metadata", True) else None
            for row in rows:
                if self._cancel.is_set():
                    job["state"] = "cancelled"
                    break
                src = Path(row["file_path"])
                job["current"] = row["file_name"]
                prev = Path(row["exported_path"]) if row["exported_path"] else None
                if prev and prev.exists() and prev.is_relative_to(dest):
                    job["skipped"] += 1
                    job["bytes_done"] += row["size_bytes"] or 0
                    continue
                if not src.exists():
                    job["failed"] += 1
                    self._note(f"{row['file_name']}: original file not found (is the drive connected?)")
                    continue
                analysis = json.loads(row["analysis_json"] or "{}")
                captions = json.loads(row["seo_json"]) if row["seo_status"] == "done" and row["seo_json"] else None
                try:
                    folder = dest
                    if options.get("by_category", True):
                        folder = dest / (_human(analysis.get("category")) or "Other")
                    folder.mkdir(parents=True, exist_ok=True)
                    name = new_name(row, analysis, captions) if options.get("rename", True) else row["file_name"]
                    target = unique_path(folder / name)
                    row["_new_name"] = target.name
                    shutil.copy2(src, target)
                except OSError as e:
                    job["failed"] += 1
                    self._note(f"{row['file_name']}: could not copy ({e})")
                    continue

                if exif:
                    out = exif.run([*metadata_args(analysis, captions), str(target)])
                    if "Error" in out:
                        job["warnings"] += 1
                        self._note(f"{target.name}: metadata not written ({out.splitlines()[-1][:160]})")
                if options.get("finder_tags", True):
                    try:
                        set_finder_tags(target, [_human(analysis.get("category")), _human(analysis.get("subcategory"))])
                    except (subprocess.CalledProcessError, OSError):
                        job["warnings"] += 1
                        self._note(f"{target.name}: Finder tags not supported on this drive")
                if options.get("caption_files", True):
                    try:
                        target.with_suffix(".txt").write_text(caption_text(row, analysis, captions), encoding="utf-8")
                    except OSError as e:
                        job["warnings"] += 1
                        self._note(f"{target.name}: caption file not written ({e})")

                db.set_exported(row["id"], str(target))
                job["done"] += 1
                job["bytes_done"] += row["size_bytes"] or 0
                caps = captions or {}
                manifest_rows.append({
                    "exported_file": str(target.relative_to(dest)), "original_file": row["file_path"],
                    "title": caps.get("title") or _human(analysis.get("scene")),
                    "category": analysis.get("category"), "subcategory": analysis.get("subcategory"),
                    "description": analysis.get("description"),
                    "tags": " ".join(f"#{t}" for t in analysis.get("suggested_tags") or []),
                    "instagram_caption": (caps.get("instagram") or {}).get("caption"),
                    "instagram_hashtags": " ".join(f"#{t}" for t in (caps.get("instagram") or {}).get("hashtags") or []),
                })
            if job["state"] == "running":
                job["state"] = "done"
        except ExportError as e:
            job["state"] = "error"
            self._note(str(e))
        except Exception as e:  # report in the UI instead of dying silently
            log.exception("export failed")
            job["state"] = "error"
            self._note(f"Unexpected error: {e}")
        finally:
            if exif:
                exif.close()
            if manifest_rows:
                manifest = dest / f"export-{time.strftime('%Y%m%d-%H%M%S')}.csv"
                try:
                    with manifest.open("w", newline="", encoding="utf-8-sig") as f:
                        writer = csv.DictWriter(f, fieldnames=list(manifest_rows[0]))
                        writer.writeheader()
                        writer.writerows(manifest_rows)
                    job["manifest"] = str(manifest)
                except OSError as e:
                    self._note(f"Could not write the export list: {e}")
            job["current"] = None
            job["finished_at"] = time.time()
            log.info("export to %s: %s, %d done, %d skipped, %d failed, %d warnings",
                     dest, job["state"], job["done"], job["skipped"], job["failed"], job["warnings"])
