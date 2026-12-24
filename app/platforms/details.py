"""Titles, descriptions, tags and thumbnails written by hand, next to the video they are for.

A finished video that wasn't made in the Reel Generator has no SEO in reels.db, but often has two files beside it:

    01-no-hardship-lasts.mp4
    01-no-hardship-lasts-upload.txt        TITLE / DESCRIPTION / TAGS / FACEBOOK CAPTION / ... each on a line of its own,
                                           its text below
    01-no-hardship-lasts-thumbnail.jpg
    01-no-hardship-lasts-facebook-cover.jpg     and -instagram-cover.jpg: what those two get instead of the thumbnail

or, in a folder with one video (and other versions of it), upload.txt and thumbnail-vertical.jpg / thumbnail-wide.jpg.
A folder of shorts with a list of them (index.csv, series.py) gives each its line of that list instead.
They are kept in `file_details` (platforms.db) with the video's checksum, so a video that was moved or copied without
them still has its details. The files stay the ones to edit: they are read again when they changed.
"""

import json
import logging
import re
import time
import unicodedata
from pathlib import Path

from .. import config, media, series
from . import store

log = logging.getLogger("platforms.details")

MAX_TEXT = 200_000                       # bytes; an upload text is a few thousand
PICTURES = (".jpg", ".jpeg", ".png")     # what YouTube takes as a thumbnail
TALL, WIDE = {"vertical", "tall", "portrait"}, {"wide", "horizontal", "landscape"}

# heading -> where its text goes. "body" is a part of the description that has its own heading there (as YouTube shows
# it); "check" is to be read before uploading; "notes" is for later.
HEADINGS = [
    (r"OTHER TITLES(?: TO \w+)?|TITLE OPTIONS", "titles"),
    (r"TITLE", "title"),
    (r"DESCRIPTION", "description"),
    (r"CHAPTERS|CREDITS", "body"),
    (r"HASHTAGS", "hashtags"),
    (r"TAGS|KEYWORDS", "tags"),
    (r"FACEBOOK (?:CAPTION|POST|TEXT)", "facebook"),
    (r"BEFORE (?:UPLOADING|POSTING)|CHECK BEFORE (?:UPLOADING|POSTING)", "check"),
    (r"PINNED COMMENT|AFTER (?:UPLOADING|POSTING)|UPLOAD SETTINGS|FACEBOOK SETTINGS|INSTAGRAM (?:CAPTION|SETTINGS)|SOURCES|REEL NAME|SCHEDULED", "notes"),
]
_HEADINGS = [(re.compile(rf"({names})\s*(\([^)]*\))?\s*(?::\s*(.*))?"), to) for names, to in HEADINGS]
_UPLOADED = re.compile(r"UPLOADED\b.*")  # "UPLOADED 16-12-2026 (private)": anything may follow
_PLAIN = re.compile(r"(title|description|hashtags|tags|keywords)\s*:\s*(.*)", re.I)  # "Title: ..." does as well
_PLACEHOLDER = re.compile(r"\[[A-Z][A-Z'’ ]{4,}\]")  # [ADD THE RECITER'S NAME]


def _heading(line: str) -> tuple[str, str, str] | None:
    """(where it goes, the heading as written, text on the same line) when the line is a heading."""
    if _UPLOADED.fullmatch(line):
        return "check", line, ""
    for pattern, to in _HEADINGS:
        if m := pattern.fullmatch(line):
            return to, m[1], m[3] or ""
    if m := _PLAIN.fullmatch(line):
        to = m[1].lower()
        return "tags" if to == "keywords" else to, m[1], m[2]
    return None


def parse(text: str) -> dict | None:
    """What an upload text says -> {title, titles, description, tags, facebook_caption, check, notes}; None when it isn't one."""
    parts: list[tuple[str, str, list[str]]] = []
    for raw in text.lstrip("﻿").splitlines():
        line = raw.strip()
        if h := _heading(line):
            parts.append((h[0], h[1], [h[2]] if h[2] else []))
        elif parts:
            parts[-1][2].append(raw.rstrip())

    def texts(to: str) -> list[str]:
        return [t for p in parts if p[0] == to and (t := "\n".join(p[2]).strip())]

    title = next((t.splitlines()[0].strip() for t in texts("title")), "")
    # the description goes as it stands in the file: its chapters and credits in their place, with their headings
    described = [(name if to == "body" else "", "\n".join(lines).strip()) for to, name, lines in parts
                 if to in ("description", "body")]
    hashtags = " ".join(f"#{h.lstrip('#')}" for t in texts("hashtags") for h in re.split(r"[\s,]+", t) if h.strip("#"))
    description = "\n\n".join([f"{name}\n{t}" if name else t for name, t in described if t] + ([hashtags] if hashtags else []))
    caption = "\n\n".join(texts("facebook"))
    if not title and not description and not caption:
        return None
    tags = [t for x in texts("tags") for t in (t.strip().lstrip("#").strip() for t in re.split(r"[,\n]", x)) if t]
    titles = [t for x in texts("titles") for t in (re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", t).strip() for t in x.splitlines()) if t]

    def said(to: str) -> list[dict]:
        return [{"name": name[:1] + name[1:].lower() if name.isupper() else name.replace("UPLOADED", "Uploaded"), "text": "\n".join(lines).strip()} for t, name, lines in parts
                if t == to and (to == "check" or "\n".join(lines).strip())]

    check = [{"name": "Still to fill in", "text": p} for p in dict.fromkeys(_PLACEHOLDER.findall(f"{title}\n{description}\n{caption}"))]
    return {"title": title, "titles": list(dict.fromkeys(t for t in titles if t != title)), "description": description,
            "tags": list(dict.fromkeys(tags)), "facebook_caption": caption, "check": check + said("check"), "notes": said("notes")}


# ---------- which files belong to a video ----------

def _name(s: str) -> str:
    return unicodedata.normalize("NFC", s).casefold()  # é can be written in two ways in a file's name


def _words(stem: str) -> list[str]:
    return [w for w in re.split(r"[-_ ]+", stem) if w]


def _own(stem: str, word: str, names: dict[str, Path], exts: tuple[str, ...]) -> Path | None:
    """name-upload.txt, name_upload.txt, name upload.txt, name.txt"""
    return next((names[n] for tail in (f"-{word}", f"_{word}", f" {word}", "") for e in exts
                 if (n := f"{stem}{tail}{e}") in names), None)


def _ending(stem: str, word: str, names: dict[str, Path], exts: tuple[str, ...]) -> list[tuple[int, set[str], Path]]:
    """upload-full.txt goes with al-baqarah-full.mp4: [(words in common, words for the shape, file)], best first.
    A bare upload.txt has none in common."""
    mine, out = _words(stem), []
    for n, p in names.items():
        if not n.lstrip("-_ ").startswith(word):
            continue  # most files; a folder of 100 videos asks this 20,000 times
        words = _words(Path(n).stem)
        if Path(n).suffix not in exts or words[:1] != [word]:
            continue
        shape = {w for w in words[1:] if w in TALL | WIDE}
        rest = [w for w in words[1:] if w not in shape]
        if not rest or mine[-len(rest):] == rest:
            out.append((len(rest), shape, p))
    return sorted(out, key=lambda x: (-x[0], x[2].name))


def files_for(video: Path) -> tuple[Path | None, Path | None]:
    """(upload text, thumbnail) that belong to a video, by their names."""
    try:
        names = {_name(p.name): p for p in video.parent.iterdir() if not p.name.startswith(".") and p.is_file()}
    except OSError:
        return None, None
    stem = _name(video.stem)
    stems = [Path(n).stem for n in names if Path(n).suffix in config.VIDEO_EXTENSIONS]
    # a bare upload.txt is for the videos without their own, when those are versions of one video
    left = sorted((s for s in stems if not _own(s, "upload", names, (".txt",))
                   and not any(e[0] for e in _ending(s, "upload", names, (".txt",)))), key=len)
    bare = stem in left and all(s.startswith(left[0]) for s in left) or len(stems) == 1

    text = _own(stem, "upload", names, (".txt",)) or next(
        (p for n, _, p in _ending(stem, "upload", names, (".txt",)) if n or bare), None)
    picture = _own(stem, "thumbnail", names, PICTURES)
    if not picture:
        found = [f for f in _ending(stem, "thumbnail", names, PICTURES) if f[0] or bare]
        found = [f for f in found if f[0] == found[0][0]]
        picture = found[0][2] if found else None
        if len(found) > 1:  # one for each shape: the video's own
            w, h = _size(video)
            want = WIDE if w > h else TALL
            picture = next((p for _, shape, p in found if shape & want), picture)
    return text, picture


def _size(path: Path) -> tuple[int, int]:
    try:
        info = media.probe(path)
        return info["width"] or 0, info["height"] or 0
    except media.MediaError:
        return 0, 0


# ---------- keeping them ----------

def _mtime(p: Path | None) -> float | None:
    try:
        return p.stat().st_mtime if p else None
    except OSError:
        return None


def read(video: Path, checksum: str | None) -> dict | None:
    """Read the files beside a video into the database, when they are new or changed. -> what is kept for this path.
    What was read before stays when the files are gone."""
    was = store.get_details(str(video))
    text, picture = files_for(video)
    row = None if text else series.row_for(video)  # its line in the folder's list of a series (series.py)
    if row:
        text = Path(row["file"])
        thumb = Path(row["thumbnail"]) if row["thumbnail"] else None
        picture = picture or (thumb if thumb and thumb.suffix.lower() in PICTURES and thumb.is_file() else None)
    if not text and not picture:
        return was
    now = {"text_path": str(text) if text else None, "text_mtime": _mtime(text),
           "thumb_path": str(picture) if picture else None, "thumb_mtime": _mtime(picture),
           "checksum": checksum or (was or {}).get("checksum")}
    if was and was["facebook_caption"] is not None and all(was[k] == v for k, v in now.items()):
        return was
    said = series.upload_text(row) if row else None
    if text and not row:
        try:
            if text.stat().st_size <= MAX_TEXT:
                said = parse(text.read_bytes().decode("utf-8-sig", errors="replace"))
        except OSError as e:
            log.warning("could not read %s: %s", text.name, e)
            return was
    if not said and not picture:
        return was  # some other text: a transcript, say
    if not said and was:  # only the picture is left of what was there: the words stay
        said, now["text_path"], now["text_mtime"] = was, was["text_path"], now["text_mtime"]
    said = said or {}
    w, h = _size(picture) if picture else (None, None)
    store.save_details({"path": str(video), **now, "title": said.get("title") or None,
                        "description": said.get("description") or "",
                        "facebook_caption": said.get("facebook_caption") or "", "titles_json": json.dumps(said.get("titles") or []),
                        "tags_json": json.dumps(said.get("tags") or []), "check_json": json.dumps(said.get("check") or []),
                        "notes_json": json.dumps(said.get("notes") or []), "thumb_width": w, "thumb_height": h,
                        "read_at": time.time()})
    return store.get_details(str(video))


def find(video: Path, checksum: str | None) -> dict | None:
    """What was written for a video: beside it, or beside another copy of it."""
    mine = read(video, checksum)
    return mine or (store.details_of(checksum) if checksum else None)


def thumbnail(d: dict | None) -> Path | None:
    p = Path(d["thumb_path"]) if d and d.get("thumb_path") else None
    return p if p and p.is_file() else None


def cover(video: Path, platform: str) -> Path | None:
    """name-facebook-cover.jpg / name-instagram-cover.jpg next to a video: its cover there, with the words where that
    feed doesn't crop them. None: the thumbnail is the cover."""
    try:
        names = {_name(p.name): p for p in video.parent.iterdir() if not p.name.startswith(".") and p.is_file()}
    except OSError:
        return None
    stem = _name(video.stem)  # not _own: a plain name.jpg is a thumbnail, and name-thumbnail.jpg goes before it
    return next((names[n] for sep in "-_ " for e in PICTURES if (n := f"{stem}{sep}{platform}-cover{e}") in names), None)
