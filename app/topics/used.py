"""What was already done with things. Used: the reels made of a video, and where those are on the channels.

A reel keeps which file it came from. An uploaded file still has the number of that file in its name, so it is recognised
even when its reel was deleted here. A video made in another program is known only when it is marked by hand."""

import re
import sqlite3
import threading
import time
from collections import defaultdict
from contextlib import closing

from .. import config
from . import store
from .index import Doc, _open, key_of

NUMBER = re.compile(r"\[([\w-]{6,})\]")


def _time(text) -> float | None:
    return float(text) if isinstance(text, (int, float)) else None


class Used:
    def __init__(self) -> None:
        self._stamp: tuple | None = None
        self.version = 0
        self._lock = threading.Lock()
        self._clear()

    def _clear(self) -> None:
        self.sources: dict = defaultdict(set)   # path, checksum, ("file", download id) or ("clip", footage id) -> reels
        self.reels: dict[int, dict] = {}
        self.sent: dict = defaultdict(list)     # ("reel", id), a file's number or a checksum -> videos on a channel
        self.marked: set[str] = set()
        self.kept: dict[str, list[int]] = {}    # what is in which collections

    @staticmethod
    def _now() -> tuple:
        out = []
        for name in ("reels.db", "platforms.db", "topics.db"):
            for path in (config.DATA_DIR / name, config.DATA_DIR / f"{name}-wal"):
                try:
                    st = path.stat()
                    out.append((st.st_mtime_ns, st.st_size))
                except OSError:
                    out.append(None)
        return tuple(out)

    def refresh(self) -> None:
        with self._lock:
            now = self._now()
            if now == self._stamp:
                return
            new = Used.__new__(Used)
            new._clear()
            for read in (new._reels, new._uploads):
                try:
                    read()
                except sqlite3.Error:  # a tool that isn't set up: nothing was made with it
                    pass
            new.marked, new.kept = store.marks(), store.kept()
            self.sources, self.reels, self.sent, self.marked, self.kept = new.sources, new.reels, new.sent, new.marked, new.kept
            self._stamp = now
            self.version += 1

    def _reels(self) -> None:
        c = _open("reels.db")
        if not c:
            return
        with closing(c):
            for r in c.execute("SELECT id, name, stage, source_path, source_fingerprint, source_download_id FROM projects"):
                self.reels[r["id"]] = {"id": r["id"], "name": r["name"], "exported": r["stage"] == "exported"}
                for k in (r["source_path"], r["source_fingerprint"], r["source_download_id"] and ("file", r["source_download_id"])):
                    if k:
                        self.sources[k].add(r["id"])
            for pid, vid in c.execute("SELECT DISTINCT project_id, video_id FROM clips WHERE video_id IS NOT NULL"):
                if pid in self.reels:
                    self.sources[("clip", vid)].add(pid)

    def _uploads(self) -> None:
        c = _open("platforms.db")
        if not c:
            return
        with closing(c):
            gone = {r[0] for r in c.execute("SELECT id FROM videos WHERE removed_at IS NOT NULL")}
            for r in c.execute("SELECT u.video_id, u.title, u.file_name, u.fingerprint, u.project_id, u.publish_at, a.title AS channel "
                               "FROM uploads u LEFT JOIN accounts a ON a.id=u.account_id WHERE u.status='done' AND u.video_id <> ''"):
                if r["video_id"] in gone:
                    continue
                video = {"id": r["video_id"], "title": r["title"], "channel": r["channel"],
                         "url": f"https://www.youtube.com/watch?v={r['video_id']}", "at": _time(r["publish_at"])}
                for k in (r["project_id"] and ("reel", r["project_id"]), r["fingerprint"], *NUMBER.findall(r["file_name"] or "")):
                    if k:
                        self.sent[k].append(video)

    def of(self, d: Doc) -> dict | None:
        """None when it was never used, or {"state": "uploaded" | "scheduled" | "reel" | "marked", "reels", "videos"}."""
        if d.kind == "mine":
            return None
        x = d.extra
        if d.kind == "footage":
            reels, videos = self.sources.get(("clip", d.id), set()), []  # a clip in a reel isn't the upload itself
        else:
            keys = [x.get("path"), x.get("print"), ("file", d.id) if d.kind == "posts" else None]
            reels = set().union(*(self.sources.get(k, ()) for k in keys if k))
            found = [v for k in (*(("reel", p) for p in reels), x.get("print"), *NUMBER.findall(x.get("file") or "")) if k
                     for v in self.sent.get(k, ())]
            videos = list({v["id"]: v for v in found}.values())
        by_hand = key_of(d, whole=True) in self.marked
        if not (reels or videos or by_hand):
            return None
        waits = bool(videos) and all((v["at"] or 0) > time.time() for v in videos)
        return {"state": "scheduled" if waits else "uploaded" if videos else "reel" if reels else "marked", "by_hand": by_hand,
                "reels": [self.reels[p] for p in sorted(reels, reverse=True) if p in self.reels], "videos": videos}


used = Used()
