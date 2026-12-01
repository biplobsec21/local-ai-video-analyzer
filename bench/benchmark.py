"""Compare vision models and frame settings on the same videos.

Run from ai_preparation/:
    uv run python -m bench.benchmark
    uv run python -m bench.benchmark --configs 4b:6:512,2b:4:384

A config is MODEL:FRAMES:MAX_SIDE. MODEL is 2b / 4b / 8b or a full Ollama model name.
Results go to bench/results/: results.jsonl (one line per video x config, resumable) and report.md.
"""

import argparse
import json
import statistics
import time
from collections import defaultdict
from pathlib import Path

import httpx

from app import analyzer, config, media

BENCH_DIR = Path(__file__).resolve().parent
MODELS = {"2b": "qwen3-vl:2b-instruct", "4b": "qwen3-vl:4b-instruct", "8b": "qwen3-vl:8b-instruct"}
DEFAULT_CONFIGS = "4b:6:512,4b:4:384,4b:3:512,2b:6:512,2b:4:384"


def parse_config(spec: str) -> dict:
    """MODEL:FRAMES:MAX_SIDE, optionally :sheet to tile the frames into one contact-sheet image.

    Anything after '@' is a free label (e.g. '@v2' for a prompt version) so results stay separate.
    """
    parts = spec.strip().split("@")[0].split(":")
    name, frames, side = parts[:3]
    sheet = len(parts) > 3 and parts[3] == "sheet"
    return {
        "label": spec.strip(), "model": MODELS.get(name, name),
        "frames": int(frames), "side": int(side), "sheet": sheet,
    }


def warm_up(model: str) -> None:
    """Load the model into memory so load time is not counted against the first video."""
    httpx.post(f"{config.OLLAMA_URL}/api/generate", json={"model": model, "keep_alive": "30m"}, timeout=300)


def load_done(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {f"{r['video']}|{r['config']}" for r in map(json.loads, path.read_text().splitlines()) if r}


def run(videos: list[Path], configs: list[dict], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    results_path = out / "results.jsonl"
    done = load_done(results_path)
    for model in dict.fromkeys(c["model"] for c in configs):
        print(f"loading {model}…", flush=True)
        warm_up(model)

    total = len(videos) * len(configs)
    step = 0
    for vi, video in enumerate(videos):
        info = media.probe(video)
        for cfg in configs:
            step += 1
            key = f"{vi}|{cfg['label']}"
            if key in done:
                continue
            frame_dir = out / "frames" / f"{vi:02d}_{cfg['frames']}x{cfg['side']}"
            started = time.perf_counter()
            frames = sorted(frame_dir.glob("frame_*.jpg"))
            if len(frames) != cfg["frames"]:
                frames = media.extract_frames(video, frame_dir, info["duration_sec"], cfg["frames"], cfg["side"])
            sheet_of = None
            if cfg["sheet"]:
                columns = 2 if len(frames) <= 4 else 3
                frames = [media.contact_sheet(frames, frame_dir / "sheet.jpg", columns=columns)]
                sheet_of = cfg["frames"]
            frames_s = time.perf_counter() - started
            record = {"video": vi, "file": str(video), "config": cfg["label"], "frames_s": round(frames_s, 2)}
            try:
                result, metrics = analyzer.run_model(
                    frames, info["duration_sec"], info["width"], info["height"],
                    model=cfg["model"], sheet_of=sheet_of,
                )
                record.update(metrics=metrics, result=result)
                summary = f"{result['category']}/{result['subcategory']} in {metrics['model_s']}s"
            except analyzer.AnalysisError as e:
                record["error"] = str(e)
                summary = f"ERROR {e}"
            with results_path.open("a") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            print(f"[{step}/{total}] video {vi} {cfg['label']}: {summary}", flush=True)

    write_report(results_path, out / "report.md", configs)


def write_report(results_path: Path, report_path: Path, configs: list[dict]) -> None:
    rows = [json.loads(l) for l in results_path.read_text().splitlines() if l.strip()]
    by_config = defaultdict(list)
    by_video = defaultdict(dict)
    for r in rows:
        by_config[r["config"]].append(r)
        by_video[r["video"]][r["config"]] = r

    lines = ["# Benchmark report", "", f"{len(by_video)} videos, {len(by_config)} settings.", ""]
    lines += [
        "## Speed",
        "",
        "| Setting | Model s/video | Image+prompt tokens | Reading s | Writing s | Errors | 100K videos |",
        "|---|---|---|---|---|---|---|",
    ]
    for cfg in configs:
        rs = [r for r in by_config.get(cfg["label"], []) if "metrics" in r]
        errors = len(by_config.get(cfg["label"], [])) - len(rs)
        if not rs:
            continue
        mean = lambda k: statistics.mean(r["metrics"][k] for r in rs)  # noqa: E731
        per_video = mean("model_s") + statistics.mean(r["frames_s"] for r in rs)
        days = per_video * 100_000 / 86_400
        lines.append(
            f"| {cfg['label']} | {mean('model_s'):.1f} | {mean('read_tokens'):.0f} | {mean('read_s'):.1f} "
            f"| {mean('write_s'):.1f} | {errors} | {days:.1f} days |"
        )

    lines += ["", "## Answers per video", ""]
    for vi in sorted(by_video):
        first = next(iter(by_video[vi].values()))
        lines += [f"### Video {vi}: `{Path(first['file']).parent.name}/{Path(first['file']).name}`", ""]
        lines += [
            "| Setting | Footage | Category / sub | Env | Time | Camera | Top tags |",
            "|---|---|---|---|---|---|---|",
        ]
        for cfg in configs:
            r = by_video[vi].get(cfg["label"])
            if not r:
                continue
            if "result" not in r:
                lines.append(f"| {cfg['label']} | error: {r.get('error', '')[:60]} | | | | | |")
                continue
            a = r["result"]
            lines.append(
                f"| {cfg['label']} | {a['footage_type']} | {a['category']} / {a['subcategory']} | {a['environment']} "
                f"| {a['time_of_day']} | {a['camera_movement']} | {', '.join(a['suggested_tags'][:6])} |"
            )
        desc = {c: by_video[vi][c]["result"]["description"] for c in by_video[vi] if "result" in by_video[vi][c]}
        lines += [""] + [f"- **{c}**: {d}" for c, d in desc.items()] + [""]

    report_path.write_text("\n".join(lines))
    print(f"report: {report_path}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--videos", type=Path, default=BENCH_DIR / "videos.txt", help="text file, one video path per line")
    ap.add_argument("--configs", default=DEFAULT_CONFIGS)
    ap.add_argument("--out", type=Path, default=BENCH_DIR / "results")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()

    configs = [parse_config(c) for c in args.configs.split(",") if c.strip()]
    if args.report_only:
        write_report(args.out / "results.jsonl", args.out / "report.md", configs)
        return
    videos = [Path(l.strip()) for l in args.videos.read_text().splitlines() if l.strip()]
    run(videos, configs, args.out)


if __name__ == "__main__":
    main()
