# Benchmark: compare models and frame settings on your own videos

`benchmark.py` runs the same videos through several settings and writes a report with speed and the
answers side by side, so you can pick the best model / frame setup for your library.

1. Put 10–50 video paths in `bench/videos.txt`, one per line (see `videos.example.txt`).
   Pick a mix: nature, people, text cards, speech, animation… This file is git-ignored.
2. Optional: write the correct answers in `bench/ground_truth.md` (also git-ignored) so you can score the report.
3. Run it from the project folder:

```bash
uv run python -m bench.benchmark --configs 4b:6:512:sheet,2b:6:512:sheet
```

A config is `MODEL:FRAMES:MAX_SIDE`, optionally `:sheet` (frames tiled into one image) and `@label`.
`MODEL` is `2b`, `4b`, `8b` or any Ollama model name. Results go to `bench/results/report.md`.
The run is resumable: start it again and finished videos are skipped.

Tip: Ollama caches images, so re-running the same frames looks faster than it really is. Use fresh
videos (or new settings) when you measure speed.
