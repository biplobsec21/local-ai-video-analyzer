"""Which video file on this Mac each video on a Page is, for the reels posted some other way (by hand in Meta
Business Suite, say). Uploads from this app are known already; the rest are found like this:

- a file is a candidate when its length is within LENGTH_GAP seconds of the video's (Facebook gives the length to the
  hundredth of a second; Exported Items keeps every finished video on this Mac with its length);
- each candidate is scored by the words it shares with the video's title and caption: words from its file name, the
  titles it was uploaded with to YouTube from here, and its reel's name, SEO title and narration;
- the best one is taken when it shares at least MIN_WORDS words and no other file (that isn't another export of the
  same reel, like name-facebook.mp4) comes within one word of it. Of several exports of one reel, the one with
  "facebook" in its name wins: that is the one made for Facebook.

A file is matched to one video of a Page at most: when two videos fit the same file (a reel posted twice, or a series
whose parts are equally long), the one that fits best gets it, and when they fit as well as each other neither does.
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
                                  (e or {}).get("project_name"), words(text))
    return list(out.values())


def candidates(video: dict, pool: list[File], gap: float = LENGTH_GAP) -> list[tuple[int, float, File]]:
    """Files about as long as the video: (shared words, length difference, file), the likeliest first."""
    length = video.get("duration")
    if not length:
        return []
    said = words(f"{video.get('title') or ''} {(video.get('description') or '')[:600]}")
    out = [(len(said & f.words), abs(f.duration - float(length)), f) for f in pool if abs(f.duration - float(length)) <= gap]
    return sorted(out, key=lambda c: (-c[0], c[1], len(c[2].name), c[2].name))  # "name (2).mp4" is a copy


def pick(cands: list[tuple[int, float, File]]) -> tuple[int, File] | None:
    sure = [c for c in cands if c[0] >= MIN_WORDS]
    if not sure:
        return None
    best = sure[0]
    fam = _family(best[2].name)

    def same(f: File) -> bool:
        return _family(f.name) == fam or (best[2].project_id is not None and f.project_id == best[2].project_id)

    if any(c[0] >= best[0] - 1 and not same(c[2]) for c in sure[1:]):
        return None  # two different files fit about as well: let the user pick
    kin = [c for c in sure if same(c[2]) and c[0] >= best[0] - 2]
    made_for = [c for c in kin if "facebook" in c[2].name.lower()]
    chosen = (made_for or [best])[0]
    return chosen[0], chosen[2]


def link_account(account_pk: int, pool: list[File] | None = None) -> dict:
    """Link the videos of a channel or Page to their files: its uploads from here, then sure matches. Returns
    {linked, unsure}: how many were linked now, and how many still have no file."""
    links = store.video_files(account_pk)
    linked = 0
    for u in store.all_uploads():
        if u["account_id"] != account_pk or u["status"] != "done" or not u.get("video_id"):
            continue
        have = links.get((account_pk, u["video_id"]))
        if not have or have["how"] == "match":
            store.link_video(account_pk, u["video_id"], u.get("fingerprint"), u.get("project_id"), "upload")
            links[(account_pk, u["video_id"])] = {"how": "upload"}
            linked += not have
    vids = [v for v in store.videos(account_pk) if (account_pk, v["id"]) not in links and not v.get("removed_at")]
    unsure = len(vids)
    if vids:
        pool = files() if pool is None else pool
        taken = {link.get("checksum") for link in links.values()}
        by_file: dict[str, list[tuple[int, float, dict, File]]] = {}
        for v in vids:
            got = pick(candidates(v, pool))
            if got and got[1].checksum not in taken:
                gap = abs(got[1].duration - float(v["duration"]))
                by_file.setdefault(got[1].checksum, []).append((got[0], gap, v, got[1]))
        for fits in by_file.values():
            fits.sort(key=lambda x: (-x[0], x[1]))
            if len(fits) > 1 and (fits[0][0], fits[0][1]) == (fits[1][0], fits[1][1]):
                continue  # two videos fit this file as well as each other: let the user say which
            score, _gap, v, f = fits[0]
            store.link_video(account_pk, v["id"], f.checksum, f.project_id, "match", score)
            linked += 1
            unsure -= 1
    if linked:
        log.info("account %s: %d videos linked to their files", account_pk, linked)
    return {"linked": linked, "unsure": unsure}
