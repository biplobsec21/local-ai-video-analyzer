# Footage Analyzer — desktop app (macOS)

A double-click Mac app around the Footage Analyzer engine (the Python app in this repository). The engine (Python:
FastAPI + the analysis pipeline) is frozen with PyInstaller and **bundled inside the app**, so users
need no Python, `uv` or Terminal. The free tools it uses (Ollama, ffmpeg, whisper.cpp, ExifTool) come
from Homebrew, and the app installs them on first run.

```
Footage Analyzer.app
└── Contents/MacOS/
    ├── footage-analyzer   Tauri shell: windows, menu, setup, starts/stops the engine
    └── footage-engine     the Python engine (PyInstaller, one file)
```

## What the app does

- **First run:** checks ffmpeg, Ollama (installed and running), the vision model, whisper.cpp, the
  Whisper models and ExifTool. **Set up everything** runs `brew install` for missing tools, starts
  Ollama, pulls the vision model and downloads the speech models (optional Bangla model too), with
  progress bars. Needs [Homebrew](https://brew.sh).
- **Every start:** runs the engine on a free `127.0.0.1` port with the saved settings and shows its UI
  in the window. Only optional items missing → straight to the library.
- **Settings (⌘,):** vision model, frames per video, Ollama address, speech on/off, Whisper models
  folder (point it at models you already have), library folder, keep awake. Saving restarts the engine.
- **CSV / JSON export** is saved to `~/Downloads` and shown in Finder.
- **Quit** stops the engine. The engine also exits on its own if the app crashes.
- Menus: Edit (copy/paste), View → Reload, Help → Open Library Folder / Show Engine Log.

Where things are kept:

| What | Where |
|---|---|
| Settings | `~/Library/Application Support/io.github.biplobsec21.footageanalyzer/settings.json` |
| Library (database, thumbnails, frames) | `…/footageanalyzer/Library` (changeable in Settings) |
| Whisper models | `…/footageanalyzer/Models` (changeable in Settings) |
| Engine log | `~/Library/Logs/io.github.biplobsec21.footageanalyzer/engine.log` |

Don't open the same library folder in the desktop app and the web version (`scripts/start.sh`) at the
same time. To keep using the web version's library, choose its `data` folder as the Library folder in Settings.

## Build

Needs: macOS 12+ on Apple silicon, Rust (`rustup`), Node.js, [`uv`](https://docs.astral.sh/uv/).

```bash
npm install
```

Then, in this `desktop/` folder, one of:

| Command | What you get |
|---|---|
| `npm run build` | `Footage Analyzer.app` **and** the `.dmg` to share (~2 min) |
| `npm run app` | Only `Footage Analyzer.app`, no `.dmg` |
| `npm run engine` once, then `npm run dev` | Opens the app straight from the source (a quick debug build, nothing bundled). Run `npm run engine` again after changing the Python engine. |

Both builds first freeze the engine (`engine/build.sh`, from the repository root, or set `ENGINE_SRC`).
Output in `src-tauri/target/release/bundle/`:

- `macos/Footage Analyzer.app` (~23 MB): open it from there or drag it to Applications
- `dmg/Footage Analyzer_0.2.0_aarch64.dmg` (~19 MB)

The app icon is drawn by `scripts/make_icon.py`. To change it, edit the script, then:

```bash
uv run --with pillow python scripts/make_icon.py && npx tauri icon src-tauri/icons/app-icon.png
```

## Signing

The app is **ad-hoc signed** (no Apple Developer account). On another Mac, Gatekeeper blocks the first
open: right-click the app → **Open** → **Open**, or run:

```bash
xattr -dr com.apple.quarantine "/Applications/Footage Analyzer.app"
```

To ship a notarized build, set `bundle.macOS.signingIdentity` in `src-tauri/tauri.conf.json` to a
"Developer ID Application" identity and provide `APPLE_ID`, `APPLE_PASSWORD` and `APPLE_TEAM_ID` when
building. The hardened runtime is already on. `src-tauri/Entitlements.plist` turns off library
validation, which the bundled engine needs: PyInstaller unpacks Python's library at launch.

## Files

| Path | What |
|---|---|
| `engine/run_engine.py` | Engine entry point (uvicorn on `PORT`, exits with the app) |
| `engine/build.sh` | PyInstaller build → `src-tauri/binaries/footage-engine-<target>` |
| `src-tauri/src/lib.rs` | Shell: settings, setup checks/installs, engine lifecycle, menu, downloads |
| `src-tauri/tauri.conf.json` | App name, bundle, sidecar, signing |
| `ui/index.html`, `ui/setup.js` | Start / first-run setup screen |
| `ui/settings.html`, `ui/settings.js` | Settings window |
| `ui/style.css` | Styles for both (light and dark) |
