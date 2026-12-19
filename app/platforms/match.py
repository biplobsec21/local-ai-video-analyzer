"""Which video file on this Mac each video on a Page is, for the reels posted some other way (by hand in Meta
Business Suite, say). Uploads from this app are known already; the rest are found like this:

- a file is a candidate when its length is within LENGTH_GAP seconds of the video's (Facebook gives the length to the
  hundredth of a second; Exported Items keeps every finished video on this Mac with its length);
- each candidate is scored by the words it shares with the video's title and caption: words from its file name, the
  titles it was uploaded with to YouTube from here, and its reel's name, SEO title and narration;
- the best one is taken when it shares at least MIN_WORDS words and no other file (that isn't another export of the
  same reel, like name-facebook.mp4) comes within one word of it. Of several exports of one reel, the one with
  "facebook" in its name wins: that is the one made for Facebook; then, for a reel, a vertical one.

A reel posted twice gets the same file both times. A video is taken to be a repost of another on the Page when the two
are equally long (within REPOST_GAP: Facebook gives the same length for the same file) and their titles don't carry
different numbers (Part 3 and Part 7 of a series are not reposts); then
- if it fits a file that its twin already has (at least MIN_WORDS words) and no other reel fits it better, it gets
  that file too: a caption rewritten for the repost is fine;
- if two twins fit one file equally, both get it;
- if it has no caption at all, it gets the file of its twin, when exactly one file is held by its twins.
Otherwise a file is matched to one video at most: when two videos that aren't twins fit one file, the one that fits
best gets it, and when they fit as well as each other neither does.
A video with no sure match is left for the user to pick from the candidates (or to say "none of these"); what they
pick, and what was uploaded from here, is never changed by a later match.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..reelgen import store as reel_store
from . import store

log = logging.getLogger("platforms.match")

LENGTH_GAP = 1.0
REPOST_GAP = 0.02
MIN_WORDS = 3
_STOP = set("""the and you your for this that with are was were has have had not but from they them their what when
who why how all any can will just about into out our ours his her him she he its it's i'm don't one more most very
allah islam islamic muslim muslims reel reels video short shorts facebook export final copy new""".split())


def words(text: str | None) -> set[str]:
    out = set()
    for w in re.findall(r"[^\W_]+(?:'[^\W_]+)?", (text or "").lower()):
        if len(w) < 3 or w in _STOP or w.isdigit():
            continue
        out.add(w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w)
    return out


def _family(name: str) -> tuple[str, ...]:
    """The first words of a file name, without numbers: 10-run-to-salah and 10b-run-to-salah-facebook are one family."""
    return tuple(w for w in re.findall(r"[a-z]{2,}", Path(name).stem.lower()))[:3]


@dataclass
class File:
    checksum: str
    path: str
    name: str
    duration: float
    project_id: int | None = None
    reel: str | None = None
    words: set[str] = field(default_factory=set)
    vertical: bool = False


def files() -> list[File]:
    """Every finished video on this Mac (one per checksum), with the words that say what it is."""
    from ..exported import store as exported_store  # here: Exported Items imports Platforms
    try:
        rows = exported_store.files()
    except Exception:  # Exported Items' database may not exist yet
        log.exception("could not read the exported files")
        return []
    reels: dict[str, dict] = {}
    if not reel_store.MIGRATION_ERROR:
        try:
            for e in reversed(reel_store.list_exports(None, 100_000, 0)[0]):  # the newest wins
                if e.get("fingerprint"):
                    reels[e["fingerprint"]] = e
                reels[e["file_path"]] = e
        except Exception:  # the Reel Generator's database may not exist yet
            log.exception("could not read Reel Generator exports")
    titles: dict[str, list[str]] = {}
    for u in store.all_uploads():
        if u.get("fingerprint"):
            titles.setdefault(u["fingerprint"], []).append(u["title"])
    seo: dict[int, str] = {}
    out: dict[str, File] = {}
    for r in rows:
        if not r.get("duration") or r["checksum"] in out:
            continue
        e = reels.get(r["checksum"]) or reels.get(r["path"])
        pid = e and e.get("project_id")
        if pid and pid not in seo:
            try:
                seo[pid] = (reel_store.seo_get(pid) or {}).get("title") or ""
            except Exception:
                seo[pid] = ""
        text = " ".join([Path(r["path"]).stem.replace("-", " ").replace("_", " "), *titles.get(r["checksum"], []),
                         (e or {}).get("project_name") or "", seo.get(pid, "") if pid else "",
                         ((e or {}).get("text") or "")[:400]])
        out[r["checksum"]] = File(r["checksum"], r["path"], Path(r["path"]).name, float(r["duration"]), pid,
                                  (e or {}).get("project_name"), words(text),
                                  bool(r.get("height") and r.get("width") and r["height"] > r["width"]))
    return list(out.values())


def candidates(video: dict, pool: list[File], gap: float = LENGTH_GAP) -> list[tuple[int, float, File]]:
    """Files about as long as the video: (shared words, length difference, file), the likeliest first."""
    length = video.get("duration")
    if not length:
        return []
    said = words(f"{video.get('title') or ''} {(video.get('description') or '')[:600]}")
    out = [(len(said & f.words), abs(f.duration - float(length)), f) for f in pool if abs(f.duration - float(length)) <= gap]
    return sorted(out, key=lambda c: (-c[0], c[1], len(c[2].name), c[2].name))  # "name (2).mp4" is a copy


def _kin(a: File, b: File) -> bool:
    """Two exports of one reel: the same first words in their names, or the same reel."""
    return _family(a.name) == _family(b.name) or (a.project_id is not None and a.project_id == b.project_id)


def pick(cands: list[tuple[int, float, File]], reel: bool = False) -> tuple[int, File] | None:
    sure = [c for c in cands if c[0] >= MIN_WORDS]
    if not sure:
        return None
    best = sure[0]
    if any(c[0] >= best[0] - 1 and not _kin(c[2], best[2]) for c in sure[1:]):
        return None  # two different files fit about as well: let the user pick
    kin = [c for c in sure if _kin(c[2], best[2]) and c[0] >= best[0] - 2]
    # the export made for Facebook first, then (for a reel) a vertical one; kin keeps the likeliest first
    chosen = min(kin, key=lambda c: ("facebook" not in c[2].name.lower(), not (reel and c[2].vertical)))
    return chosen[0], chosen[2]


def _numbers(video: dict) -> set[str]:
    return set(re.findall(r"\d+", video.get("title") or ""))


def twins(a: dict, b: dict) -> bool:
    """Whether two videos of a Page look like one reel posted twice."""
    if not a.get("duration") or not b.get("duration"):
        return False
    if abs(float(a["duration"]) - float(b["duration"])) > REPOST_GAP:
        return False
    na, nb = _numbers(a), _numbers(b)
    return not (na and nb and na != nb)


def link_account(account_pk: int, pool: list[File] | None = None) -> dict:
    """Link the videos of a channel or Page to their files: its uploads from here, then sure matches. Returns
    {linked, unsure}: how many were linked now, and how many still have no file."""
    links = store.video_files(account_pk)
    linked = 0
    for u in store.all_uploads():
        if u["account_id"] != account_pk or u["status"] != "done" or not u.get("video_id") or u.get("post_as") == "story":
            continue
        have = links.get((account_pk, u["video_id"]))
        if not have or have["how"] == "match":
            store.link_video(account_pk, u["video_id"], u.get("fingerprint"), u.get("project_id"), "upload")
            links[(account_pk, u["video_id"])] = {"how": "upload", "checksum": u.get("fingerprint"),
                                                  "project_id": u.get("project_id")}
            linked += not have
    every = {v["id"]: v for v in store.videos(account_pk) if not v.get("removed_at")}
    vids = [v for vid, v in every.items() if (account_pk, vid) not in links]
    unsure = len(vids)
    if vids:
        pool = files() if pool is None else pool
        held: dict[str, list[dict]] = {}  # file checksum -> the videos that have it
        reel_of: dict[str, int | None] = {}  # file checksum -> its reel
        for (_pk, vid), have in links.items():
            if have.get("how") != "none" and have.get("checksum") and vid in every:
                held.setdefault(have["checksum"], []).append(every[vid])
                reel_of.setdefault(have["checksum"], have.get("project_id"))
        done: set[str] = set()

        def link(v: dict, f_sum: str, project_id: int | None, score: int) -> None:
            nonlocal linked, unsure
            store.link_video(account_pk, v["id"], f_sum, project_id, "match", score)
            held.setdefault(f_sum, []).append(v)
            reel_of.setdefault(f_sum, project_id)
            done.add(v["id"])
            linked += 1
            unsure -= 1

        by_file: dict[str, list[tuple[int, float, dict, File]]] = {}
        cands = {v["id"]: candidates(v, pool) for v in vids}
        for v in vids:
            got = pick(cands[v["id"]], reel=v.get("kind") == "reel")
            if not got or got[1].checksum in held:
                continue  # no sure match, or another video (not its twin) has that file
            score, f = got
            by_file.setdefault(f.checksum, []).append((score, abs(f.duration - float(v["duration"])), v, f))
        for fits in by_file.values():
            fits.sort(key=lambda x: (-x[0], x[1]))
            best = fits[0]
            ties = [x for x in fits if (x[0], x[1]) == (best[0], best[1])]
            if len(ties) > 1 and not all(twins(best[2], x[2]) for x in ties[1:]):
                continue  # two different videos fit this file as well as each other: let the user say which
            for score, _gap, v, f in fits:  # the best, and its reposts (even with a caption rewritten)
                if v is best[2] or twins(best[2], v):
                    link(v, f.checksum, f.project_id, score)
        # a repost of a video that has its file now: that file, unless another reel fits it better
        for v in vids:
            if v["id"] in done:
                continue
            mine = cands[v["id"]]
            mates = [c for c in mine if c[0] >= MIN_WORDS and any(twins(v, h) for h in held.get(c[2].checksum, ()))]
            if mates and not any(c[0] > mates[0][0] and not _kin(c[2], mates[0][2]) for c in mine):
                link(v, mates[0][2].checksum, mates[0][2].project_id, mates[0][0])
        # a repost with no caption: the file of its twin, when its twins agree on one
        for v in vids:
            if v["id"] in done or words(f"{v.get('title') or ''} {v.get('description') or ''}"):
                continue
            sums = {s for s, vs in held.items() if any(twins(v, h) for h in vs)}
            if len(sums) == 1:
                s = sums.pop()
                link(v, s, reel_of.get(s), 0)
    if linked:
        log.info("account %s: %d videos linked to their files", account_pk, linked)
    return {"linked": linked, "unsure": unsure}
