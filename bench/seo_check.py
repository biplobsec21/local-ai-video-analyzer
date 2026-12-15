"""Check the reel SEO with the real model on sample narrations.

The tests in tests/ pin the code. This checks what they can't: what the model actually writes. Run it after
changing a prompt in app/reelgen/seo.py, and before switching to another text model.

    uv run python -m bench.seo_check                      the model the app uses
    uv run python -m bench.seo_check --model qwen3:8b     another model that is installed in Ollama
    uv run python -m bench.seo_check --runs 3             each narration three times (the model varies run to run)
    uv run python -m bench.seo_check --no-research        offline: no search suggestions

It writes SEO for each sample narration below (plan, real searches, title, description, tags, hashtags, chapters),
then looks for the faults the audit found (docs/seo-audit.md): a subject that is never said, a misspelled or
re-voweled quote, hashtags that are whole sentences, a title without the main phrase, a list of keywords in the
description. Nothing is saved to the library. With research on, only the sample narrations' search phrases are
looked up. The report goes to bench/results/seo-check.md; the exit code is 1 when a fault was found.
"""

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("ANALYZER_DATA_DIR", tempfile.mkdtemp(prefix="seo-check-"))  # never the real library

from app import config
from app.analyzer import AnalysisError, EngineUnavailable
from app.reelgen import seo

BENCH_DIR = Path(__file__).resolve().parent

# Sample narrations, written for this check (the Arabic ones are well-known duas). `never`: words that are not said
# in it and must not turn up anywhere in the result: what stock footage would show, and other months and prayers.
SAMPLES = [
    {"id": "en-dua-after-fajr", "language": "en", "never": ["mosque", "storm", "sunrise", "isha", "maghrib", "ramadan"],
     "segments": [(0, 10, "Say this dua after the Fajr prayer."),
                  (10, 20, "O Allah, I ask You for beneficial knowledge, pure provision and accepted deeds."),
                  (20, 30, "The Prophet taught us to say it once the Fajr prayer is finished. Start your day with it.")]},
    {"id": "en-hard-days", "language": "en", "never": ["mosque", "storm", "sunrise", "fajr", "ramadan", "friday", "lyrics", "song"],
     "segments": [(0, 8, "Good days always come after the hard days."),
                  (8, 16, "When you thought you were broken and there was no way out, Allah opened a door."),
                  (16, 24, "If today is one of those days, do not worry. A day will come when you will not even remember it.")]},
    {"id": "ar-dua-knowledge", "language": "ar", "never": ["رمضان", "محرم", "ramadan", "mosque"],
     "segments": [(0, 10, "اللهم إني أسألك علما نافعا ورزقا طيبا وعملا متقبلا"),
                  (10, 20, "رب اشرح لي صدري ويسر لي أمري"),
                  (20, 30, "واحلل عقدة من لساني يفقهوا قولي")]},
    {"id": "ar-first-friday-muharram", "language": "ar", "never": ["رمضان", "شعبان", "ramadan", "الخميس"],
     "segments": [(0, 10, "اللهم في أول جمعة من شهر محرم نسألك أن تشفي مرضانا وترحم موتانا"),
                  (10, 20, "وأن تشرح صدورنا وتيسر أمورنا وتفرج همومنا"),
                  (20, 30, "واجعل لنا من كل ضيق مخرجا اللهم آمين")]},
    {"id": "ur-forgiveness", "language": "ur", "never": ["رمضان", "ramadan", "mosque", "fajr"],
     "segments": [(0, 8, "اے اللہ ہمارے گناہ معاف فرما"),
                  (8, 16, "ہمارے دلوں کو سکون عطا فرما"),
                  (16, 24, "ہماری مشکلات آسان فرما آمین")]},
    {"id": "en-note-names-the-surah", "language": "en", "never": ["urdu", "ramadan", "mosque"],  # only the note says it
     "about": "The meaning of Arabic words from Surah Al-Fatihah we say in every salah",
     "segments": [(0, 11, "You say these words every single day. Do you know what they mean? Praise and thanks."),
                  (11, 20, "Lord, the one who made you and takes care of you. The most merciful."),
                  (20, 31, "It means we worship. You say we, even when you pray alone.")]},
]
NOTES = {"kw_real", "chapters"}  # checklist items that may fail without a fault: a niche phrase, chapters left out


def project(sample: dict) -> dict:
    segs = [{"start": a, "end": b, "text": t} for a, b, t in sample["segments"]]
    return {"name": "", "about": sample.get("about"), "duration": segs[-1]["end"], "language": sample["language"],
            "transcript": {"language": sample["language"], "segments": segs}}


def write_seo(sample: dict, research: bool) -> dict:
    """What seo.run() does, without the library: nothing is read from it or saved to it."""
    b = seo.brief(project(sample))
    code, lang_name = seo.out_language(b, "auto")
    plan, found = seo.plan_and_research(b, code, lang_name, research)
    out = seo.write(b, plan, found, lang_name, ["title", "description", "tags"], {}, "", [])
    out["title"] = out["titles"][0]
    out = seo.repair(b, plan, found, lang_name, out, [], [])
    checks = seo.checks({**out, "strategy": plan, "research": found}, b["duration"], [], b=b)
    return {"b": b, "lang_name": lang_name, "plan": plan, "found": found, "out": out, "checks": checks}


def faults(sample: dict, r: dict) -> list[str]:
    """Every way the result breaks a rule of the audit. An empty list is a clean result."""
    b, out, plan, lang_name = r["b"], r["out"], r["plan"], r["lang_name"]
    bad: list[str] = []
    parts = {"title": out.get("title") or "", "description": out.get("description") or "",
             "tags": " , ".join(out.get("tags") or []), "hashtags": " ".join(out.get("hashtags") or []),
             "plan": " , ".join([plan["primary_keyword"], *plan["secondary_keywords"], *plan["entities"]])}
    for word in sample["never"]:  # a subject that is never said
        for name, text in parts.items():
            hit = (any(seo._squash(word) in seo._squash(h) for h in text.split()) if name == "hashtags"
                   else seo._words(word) <= seo._words(text))  # whole words: "isha" is not in "finish and"
            if hit:
                bad.append(f"“{word}” is never said but is in the {name}")
    for name in ("title", "tags", "hashtags", "plan"):
        if seo.own_letters(parts[name], lang_name) != parts[name]:
            bad.append(f"a word in another script in the {name}")
    if not seo.MARKS.search(b["text"]) and seo.MARKS.search(" ".join(parts.values())):
        bad.append("vowel marks the narration doesn't have")
    lines = [ln for ln in parts["description"].split("\n") if ln.strip()]
    stamps = [ln for ln in lines if seo.TIMESTAMP_LINE.match(ln)]
    if seo.own_script(b, lang_name):
        if b["text"] not in parts["description"]:
            bad.append("the narration is not quoted exactly in the description")
        rest = [ln for ln in lines if ln.strip() != b["text"] and not seo.TIMESTAMP_LINE.match(ln)]
        if any(seo.retells(ln, b["text"]) for ln in rest):
            bad.append("the narration is typed out a second time")
        for ln in stamps:
            name = seo.TIMESTAMP_LINE.match(ln).group(2)
            if seo.wrong_script(name, lang_name) or not seo.typed_right(name, b, lang_name, plan["primary_keyword"]):
                bad.append(f"chapter name not in the narration's words: “{name}”")
    if any(seo.keyword_list(ln) for ln in lines if not seo.TIMESTAMP_LINE.match(ln)):
        bad.append("a line of the description is a list of keywords")
    long = {seo._squash(x) for x in [plan["primary_keyword"], *(out.get("tags") or [])] if len(x.split()) > seo.HASHTAG_WORDS}
    for h in out.get("hashtags") or []:
        if seo._squash(h) in long:
            bad.append(f"hashtag is a whole phrase joined together: #{h}")
    if seo.slop_found(parts["title"] + "\n" + parts["description"]):
        bad.append(f"filler words: {', '.join(seo.slop_found(parts['title'] + ' ' + parts['description']))}")
    for c in r["checks"]:
        if not c["ok"] and c["id"] not in NOTES:
            bad.append(f"checklist: {c['label']} ({c['tip']})")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser(description="Check the reel SEO with the real model on sample narrations.")
    ap.add_argument("--model", help="Ollama model to write with (default: the app's text model)")
    ap.add_argument("--runs", type=int, default=1, help="times each narration is written (default 1)")
    ap.add_argument("--no-research", action="store_true", help="don't look up search suggestions")
    ap.add_argument("--only", help="run only the sample whose id contains this")
    args = ap.parse_args()
    if args.model:
        config.TEXT_MODEL = args.model
    samples = [s for s in SAMPLES if not args.only or args.only in s["id"]]
    when = (f"{time.strftime('%Y-%m-%d %H:%M')} · {len(samples)} narrations × {args.runs} run(s) · "
            f"research {'off' if args.no_research else 'on'}")
    report = [f"# SEO check: {config.TEXT_MODEL}", "", when, ""]
    total = clean = 0
    for sample in samples:
        for n in range(1, args.runs + 1):
            started = time.time()
            try:
                r = write_seo(sample, not args.no_research)
            except EngineUnavailable as e:
                print(f"Can't reach the model: {e}", file=sys.stderr)
                return 2
            except AnalysisError as e:
                total += 1
                print(f"✗ {sample['id']} run {n}: the model failed: {e}")
                report += [f"## ✗ {sample['id']} (run {n})", "", f"The model failed: {e}", ""]
                continue
            took = time.time() - started
            bad = faults(sample, r)
            notes = [c["label"] for c in r["checks"] if not c["ok"] and c["id"] in NOTES]
            total += 1
            clean += not bad
            plan, out = r["plan"], r["out"]
            print(f"{'✓' if not bad else '✗'} {sample['id']} run {n} ({took:.0f} s) · {out['title']} · main phrase: "
                  f"{plan['primary_keyword']} ({plan['keyword_source']})")
            for x in bad:
                print(f"    fault: {x}")
            report += [f"## {'✓' if not bad else '✗'} {sample['id']} (run {n}, {took:.0f} s)", "",
                       *(f"- **Fault:** {x}" for x in bad), *(f"- Note: {x}" for x in notes),
                       f"- Main phrase: {plan['primary_keyword']} ({plan['keyword_source']}"
                       + (f"; a real search that fits: {plan['keyword_alt']}" if plan.get("keyword_alt") else "") + ")",
                       f"- Title: {out['title']}", f"- Other titles: {' | '.join(out['titles'][1:])}",
                       f"- Tags: {', '.join(out.get('tags') or [])}",
                       f"- Hashtags: {' '.join('#' + h for h in out.get('hashtags') or [])}", "",
                       "```text", out.get("description") or "", "```", ""]
    summary = f"{clean} of {total} results clean"
    report[3:3] = [f"**{summary}.**", ""]
    out_dir = BENCH_DIR / "results"
    out_dir.mkdir(exist_ok=True)
    (out_dir / "seo-check.md").write_text("\n".join(report), encoding="utf-8")
    print(f"\n{summary}. Report: bench/results/seo-check.md")
    return 0 if clean == total else 1


if __name__ == "__main__":
    sys.exit(main())
