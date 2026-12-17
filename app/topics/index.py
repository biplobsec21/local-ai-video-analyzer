"""Everything there is to find, read from the tools' own databases and kept in memory.

It only reads. A database is read again when something in it changed, and only what is new or different is prepared
again, so a search always sees the newest talks, clips, downloads and reels."""

import json
import logging
import re
import sqlite3
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime

from .. import config
from .text import flat

log = logging.getLogger("analyzer.topics")

FILES = {"talks": "scholars.db", "moments": "scholars.db", "footage": "library.db", "posts": "downloads.db", "mine": "reels.db"}
KINDS = tuple(FILES)
HASHTAG = re.compile(r"#\S+")


@dataclass(slots=True)
class Doc:
    kind: str
    id: int | str
    version: tuple
    title: str       # these four as text.flat() gives them
    tags: str
    summary: str
    body: str
    size: int        # words in the body
    extra: dict = field(default_factory=dict)  # for the page: what was read, not prepared

    @property
    def all(self) -> str:
        return self.title + self.tags + self.summary + self.body


def key_of(d: Doc, whole: bool = False) -> str:
    """What a thing is called in topics.db. whole: for a quote, the talk it is from."""
    if d.kind == "mine":
        return f"mine:{d.id}"
    if d.kind == "moments" and not whole:
        return f"{d.extra['path']}#{d.extra['start']:.1f}"
    return d.extra["path"]


def _open(name: str) -> sqlite3.Connection | None:
    path = config.DATA_DIR / name
    if not path.is_file():
        return None
    c = sqlite3.connect(path, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA query_only = ON")
    return c


def _json(text: str | None):
    try:
        return json.loads(text or "null")
    except ValueError:
        return None


def _when(*given) -> float | None:
    """The first of these that is a date, in seconds: the databases write them as numbers or as text."""
    for g in given:
        if isinstance(g, (int, float)) and g:
            return float(g)
        if g and isinstance(g, str):
            try:
                return datetime.fromisoformat(g.replace("Z", "+00:00")).timestamp()
            except ValueError:
                continue
    return None


def _views() -> dict[str, int]:
    """{file: how often its post was watched}, as last seen when it was collected."""
    c = _open("downloads.db")
    if not c:
        return {}
    with closing(c):
        try:
            return dict(c.execute("SELECT f.path, MAX(s.view_count) FROM files f JOIN media_stats s ON s.media_ref=f.media_ref "
                                  "WHERE f.kind='video' AND s.view_count IS NOT NULL GROUP BY f.path").fetchall())
        except sqlite3.Error:  # an older downloads.db
            return {}


# ---------- one reader per kind: (id, version, title, tags, summary, body, extra) ----------

def _talks(c: sqlite3.Connection, _old: dict) -> Iterator[tuple]:
    views = _views()
    for r in c.execute(
            "SELECT t.id, t.updated_at, t.status, t.title, t.summary, t.points_json, t.parts_json, t.topic, t.transcript, "
            "t.origin_json, t.file_name, t.duration_sec, t.language, t.created_at, t.file_path, t.fingerprint, s.id AS scholar_id, s.name AS scholar "
            "FROM talks t JOIN scholars s ON s.id=t.scholar_id WHERE t.status <> 'copy'"):
        origin = _json(r["origin_json"]) or {}
        post = HASHTAG.sub(" ", origin.get("title") or "")
        parts = " ".join(f"{p.get('title') or ''} {p.get('summary') or ''}" for p in _json(r["parts_json"]) or [])
        yield (r["id"], (r["updated_at"], r["scholar"]), r["title"] or post, post if r["title"] else "",
               " ".join([r["summary"] or "", *(_json(r["points_json"]) or []), parts]), r["transcript"],
               {"title": r["title"] or post or r["file_name"], "text": r["summary"], "scholar": r["scholar"],
                "scholar_id": r["scholar_id"], "topic": r["topic"], "seconds": r["duration_sec"], "file": r["file_name"],
                "language": r["language"], "read": r["status"] == "done", "path": r["file_path"], "print": r["fingerprint"],
                "views": origin.get("views") or views.get(r["file_path"]),
                "date": _when(origin.get("published_at"), r["created_at"])})


def _moments(c: sqlite3.Connection, _old: dict) -> Iterator[tuple]:
    views = _views()
    for r in c.execute(
            "SELECT x.id, x.talk_id, x.start_sec, x.end_sec, x.text, x.point, x.hook, t.title, t.topic, t.duration_sec, t.language, t.origin_json, t.created_at, "
            "t.file_name, t.file_path, t.fingerprint, s.id AS scholar_id, s.name AS scholar FROM quotes x JOIN talks t ON t.id=x.talk_id "
            "JOIN scholars s ON s.id=t.scholar_id WHERE t.status <> 'copy'"):
        origin = _json(r["origin_json"]) or {}
        yield (r["id"], (r["start_sec"], r["text"], r["point"], r["title"], r["scholar"]), r["point"], "", r["text"], r["title"],
               {"title": r["text"], "text": r["point"], "scholar": r["scholar"], "scholar_id": r["scholar_id"],
                "topic": r["topic"], "talk": r["talk_id"], "talk_title": r["title"], "start": r["start_sec"],
                "end": r["end_sec"], "hook": r["hook"], "file": r["file_name"], "path": r["file_path"],
                "print": r["fingerprint"], "language": r["language"], "long": r["duration_sec"], "views": origin.get("views") or views.get(r["file_path"]),
                "date": _when(origin.get("published_at"), r["created_at"])})


def _footage(c: sqlite3.Connection, _old: dict) -> Iterator[tuple]:
    tags: dict[int, list] = {}
    for vid, tag in c.execute("SELECT video_id, tag FROM video_tags ORDER BY pos"):
        tags.setdefault(vid, []).append(tag)
    for r in c.execute(
            "SELECT id, updated_at, file_path, file_name, category, subcategory, scene, description, transcript, duration_sec, width, "
            "height, favourite_at, audio_lang, created_at FROM videos WHERE status='done'"):
        mine = tags.get(r["id"], [])
        named = " ".join(x for x in (r["scene"], r["subcategory"]) if x).replace("_", " ")
        yield (r["id"], (r["updated_at"], len(mine)), named, " ".join(mine).replace("_", " "), r["description"], r["transcript"],
               {"title": (r["scene"] or r["subcategory"] or r["file_name"]).replace("_", " ").capitalize(),
                "text": r["description"], "seconds": r["duration_sec"], "file": r["file_name"], "category": r["category"],
                "favourite": bool(r["favourite_at"]), "path": r["file_path"],
                "language": r["audio_lang"], "date": _when(r["created_at"])})


def _posts(c: sqlite3.Connection, _old: dict) -> Iterator[tuple]:
    """Saved videos of Download Any Content. The ones in Scholars or the footage are left out: they are found there."""
    taken: set[str] = set()
    views = _views()
    for name, sql in (("scholars.db", "SELECT file_path FROM talks"),
                      ("library.db", "SELECT file_path FROM videos WHERE status='done'")):
        if other := _open(name):
            with closing(other):
                taken.update(r[0] for r in other.execute(sql))
    heard = {}
    if own := _open("topics.db"):
        with closing(own):
            if own.execute("SELECT 1 FROM sqlite_master WHERE name='heard'").fetchone():
                heard = {h["path"]: h for h in own.execute("SELECT path, language, text, at FROM heard WHERE text <> ''")}
    tags: dict[int, list] = {}
    for ref, tag in c.execute("SELECT media_ref, tag FROM media_tags WHERE kind <> 'mention'"):
        tags.setdefault(ref, []).append(tag)
    covers = dict(c.execute("SELECT media_ref, MIN(id) FROM files WHERE kind IN ('thumbnail', 'image') GROUP BY media_ref").fetchall())
    for r in c.execute(
            "SELECT f.id, f.path, f.fingerprint, f.file_name, f.duration_ms, f.media_ref, m.updated_at, m.title, m.description, m.page_url, "
            "m.view_count, m.duration_ms AS long, m.published_at, m.created_at AS saved_at, a.name AS account, a.username FROM files f JOIN media m ON m.id=f.media_ref "
            "LEFT JOIN authors a ON a.id=m.author_id WHERE f.kind='video' GROUP BY f.media_ref"):
        if r["path"] in taken:
            continue
        told = HASHTAG.sub(" ", r["description"] or "")
        title = r["title"] or told.strip().split("\n")[0][:140] or r["file_name"]
        ms = r["duration_ms"] or r["long"]
        said = heard.get(r["path"])
        yield (r["id"], (r["updated_at"], r["path"], said and said["at"]), HASHTAG.sub(" ", r["title"] or ""),
               " ".join(tags.get(r["media_ref"], [])), told, said["text"] if said else "",
               {"title": title, "text": " ".join((told.strip() or (said["text"] if said else "")).split())[:240] or None,
                "language": said and said["language"], "scholar": r["account"] or r["username"],
                "cover": covers.get(r["media_ref"]), "seconds": ms / 1000 if ms else None, "file": r["file_name"],
                "views": r["view_count"] or views.get(r["path"]), "url": r["page_url"], "path": r["path"], "print": r["fingerprint"],
                "date": _when(r["published_at"], r["saved_at"])})


def _mine(c: sqlite3.Connection, _old: dict) -> Iterator[tuple]:
    """Reels made here, and the videos on the connected channels. A reel that was uploaded is shown as that video."""
    on_channel: set[int] = set()
    if p := _open("platforms.db"):
        with closing(p):
            sent = {r["video_id"]: r for r in p.execute("SELECT * FROM uploads WHERE status='done' AND video_id <> ''")}
            names = dict(p.execute("SELECT id, title FROM accounts").fetchall())
            for r in p.execute("SELECT account_id, id, title, published_at, thumbnail, privacy, views, duration FROM videos WHERE removed_at IS NULL"):
                up = sent.get(r["id"])
                if up and up["project_id"]:
                    on_channel.add(up["project_id"])
                tags = " ".join(_json(up["tags_json"]) or []) if up else ""
                about = HASHTAG.sub(" ", up["description"] or "") if up else ""
                yield (r["id"], (r["title"], r["views"], r["privacy"], tags, about), HASHTAG.sub(" ", r["title"] or ""), tags, about, "",
                       {"title": r["title"], "text": " ".join(about.split())[:240] or None, "seconds": r["duration"],
                        "channel": names.get(r["account_id"]), "picture": r["thumbnail"], "privacy": r["privacy"],
                        "views": r["views"], "url": f"https://www.youtube.com/watch?v={r['id']}",
                        "date": _when(r["published_at"]),
                        "project": up["project_id"] if up else None})
    said: dict[int, list] = {}
    for pid, text in c.execute("SELECT project_id, text FROM segments ORDER BY project_id, idx"):
        said.setdefault(pid, []).append(text or "")
    for r in c.execute("SELECT p.id, p.name, p.about, p.duration, p.created_at, p.updated_at, s.title, s.description, s.tags_json "
                       "FROM projects p LEFT JOIN reel_seo s ON s.project_id=p.id"):
        if r["id"] in on_channel:
            continue
        body = " ".join(said.get(r["id"], []))
        yield (r["id"], (r["updated_at"], r["title"], len(body)), f"{r['title'] or ''} {r['name'] or ''}",
               " ".join(_json(r["tags_json"]) or []), f"{r['about'] or ''} {HASHTAG.sub(' ', r['description'] or '')}", body,
               {"title": r["title"] or r["name"], "text": body[:240] or None, "seconds": r["duration"], "project": r["id"], "date": _when(r["created_at"])})


READERS = {"talks": _talks, "moments": _moments, "footage": _footage, "posts": _posts, "mine": _mine}
# What else a kind depends on, besides its own file
ALSO = {"talks": ("downloads.db",), "moments": ("downloads.db",), "posts": ("scholars.db", "library.db", "topics.db"), "mine": ("platforms.db",)}


class Index:
    def __init__(self) -> None:
        self.docs: dict[str, dict] = {k: {} for k in KINDS}
        self.seen: dict[str, tuple] = {}
        self.version = 0
        self._words: Counter = Counter()
        self._words_at = -1
        self._keys: dict[tuple, Doc] = {}
        self._keys_at = -1
        self._lock = threading.Lock()

    @staticmethod
    def _stamp(kind: str) -> tuple:
        out = []
        for name in (FILES[kind], *ALSO.get(kind, ())):
            for path in (config.DATA_DIR / name, config.DATA_DIR / f"{name}-wal"):
                try:
                    st = path.stat()
                    out.append((st.st_mtime_ns, st.st_size))
                except OSError:
                    out.append(None)
        return tuple(out)

    def refresh(self, kinds: tuple[str, ...] = KINDS) -> None:
        """Read what changed. One database that can't be read keeps what was known of it, and the rest still works."""
        with self._lock:
            for kind in kinds:
                stamp = self._stamp(kind)
                if self.seen.get(kind) == stamp:
                    continue
                try:
                    changed = self._read(kind)
                except sqlite3.Error:
                    log.exception("topic search could not read %s", FILES[kind])
                    continue
                self.seen[kind] = stamp
                self.version += changed

    def _read(self, kind: str) -> bool:
        c = _open(FILES[kind])
        if not c:
            had, self.docs[kind] = self.docs[kind], {}
            return bool(had)
        old, new, changed = self.docs[kind], {}, False
        with closing(c):
            for key, version, title, tags, summary, body, extra in READERS[kind](c, old):
                doc = old.get(key)
                if doc and doc.version == version:
                    doc.extra = extra
                else:
                    changed = True
                    said = flat(body)
                    doc = Doc(kind, key, version, flat(title), flat(tags), flat(summary), said, said.count(" ") - 1)
                    doc.extra = extra
                new[key] = doc
        self.docs[kind] = new
        return changed or len(new) != len(old)

    def by_key(self, kind: str, key: str) -> Doc | None:
        if self._keys_at != self.version:
            self._keys = {(d.kind, key_of(d)): d for docs in list(self.docs.values()) for d in list(docs.values())}
            self._keys_at = self.version
        return self._keys.get((kind, key))

    def common(self, word: str) -> bool:
        """Is this an ordinary word in what people say and write here?"""
        if self._words_at != self.version and (self._words_at < 0 or self.version - self._words_at > 50):
            count: Counter = Counter()
            for kind in ("talks", "footage"):
                for d in list(self.docs[kind].values()):
                    count.update(set((d.body + d.summary).split()))
            self._words, self._words_at = count, self.version
        from .text import stem
        return self._words[stem(word)] >= 4


index = Index()
