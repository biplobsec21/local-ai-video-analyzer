//! Footage Analyzer desktop shell.
//!
//! The analysis engine (the Python web app, frozen with PyInstaller) ships inside the app as a sidecar.
//! This shell:
//! - checks / installs the tools and AI models it needs (first run),
//! - starts the engine on a free local port with the user's settings and shows its UI,
//! - stops it when the app quits, and restarts it when settings change,
//! - saves the UI's downloads (CSV / JSON export) to ~/Downloads.

use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::json;
use tauri::menu::{AboutMetadata, Menu, MenuItem, PredefinedMenuItem, Submenu};
use tauri::webview::DownloadEvent;
use tauri::{AppHandle, Emitter, Manager, RunEvent, Url, WebviewUrl, WebviewWindowBuilder};

/// Where Homebrew and the system keep command-line tools. Apps opened from Finder don't get the
/// shell's PATH, so without this the engine would not find ffmpeg, whisper-cli, exiftool…
const TOOL_DIRS: [&str; 7] = [
    "/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin",
];
const DEFAULT_VISION: &str = "qwen3-vl:4b-instruct";
const HF: &str = "https://huggingface.co";
const TURBO: &str = "ggml-large-v3-turbo.bin";
const LARGE: &str = "ggml-large-v3.bin";
const VAD: &str = "ggml-silero-v5.1.2.bin";
const SETUP_PAGE: &str = "tauri://localhost/index.html";
const REPO_URL: &str = "https://github.com/biplobsec21/local-ai-video-analyzer";

// ---------------------------------------------------------------- settings

#[derive(Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct Settings {
    pub vision_model: String,
    pub frame_count: u32,
    /// Where the library (database, frames, thumbnails) lives. Empty = app data folder.
    pub library_dir: String,
    /// Where the Whisper models are. Empty = app data folder.
    pub whisper_model_dir: String,
    pub ollama_url: String,
    pub transcribe: bool,
    pub keep_awake: bool,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            vision_model: DEFAULT_VISION.into(),
            frame_count: 6,
            library_dir: String::new(),
            whisper_model_dir: String::new(),
            ollama_url: "http://127.0.0.1:11434".into(),
            transcribe: true,
            keep_awake: true,
        }
    }
}

fn data_root(app: &AppHandle) -> PathBuf {
    app.path().app_data_dir().unwrap_or_else(|_| PathBuf::from("/tmp/footage-analyzer"))
}

fn settings_path(app: &AppHandle) -> PathBuf {
    app.path().app_config_dir().unwrap_or_else(|_| data_root(app)).join("settings.json")
}

fn log_path(app: &AppHandle) -> PathBuf {
    app.path().app_log_dir().unwrap_or_else(|_| data_root(app)).join("engine.log")
}

/// Settings with empty folders filled in with their defaults.
fn load_settings(app: &AppHandle) -> Settings {
    let mut s: Settings = fs::read_to_string(settings_path(app))
        .ok()
        .and_then(|t| serde_json::from_str(&t).ok())
        .unwrap_or_default();
    if s.library_dir.trim().is_empty() {
        s.library_dir = data_root(app).join("Library").to_string_lossy().into();
    }
    if s.whisper_model_dir.trim().is_empty() {
        s.whisper_model_dir = data_root(app).join("Models").to_string_lossy().into();
    }
    if s.vision_model.trim().is_empty() {
        s.vision_model = DEFAULT_VISION.into();
    }
    s.frame_count = s.frame_count.clamp(2, 12);
    s
}

fn write_settings(app: &AppHandle, s: &Settings) -> Result<(), String> {
    let path = settings_path(app);
    if let Some(dir) = path.parent() {
        fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    fs::write(&path, serde_json::to_string_pretty(s).unwrap()).map_err(|e| e.to_string())
}

// ---------------------------------------------------------------- helpers

fn tool_path() -> String {
    let mut dirs: Vec<String> = TOOL_DIRS.iter().map(|d| d.to_string()).collect();
    if let Ok(p) = std::env::var("PATH") {
        for d in p.split(':') {
            if !d.is_empty() && !dirs.iter().any(|x| x == d) {
                dirs.push(d.to_string());
            }
        }
    }
    dirs.join(":")
}

fn which(cmd: &str) -> Option<PathBuf> {
    tool_path().split(':').map(|d| Path::new(d).join(cmd)).find(|p| p.is_file())
}

fn http() -> reqwest::blocking::Client {
    reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(3))
        .build()
        .expect("http client")
}

fn ollama_models(url: &str) -> Option<Vec<String>> {
    let res = http().get(format!("{}/api/tags", url.trim_end_matches('/'))).send().ok()?;
    let body: serde_json::Value = res.json().ok()?;
    Some(
        body["models"]
            .as_array()
            .map(|a| a.iter().filter_map(|m| m["name"].as_str().map(String::from)).collect())
            .unwrap_or_default(),
    )
}

fn tail(path: &Path, lines: usize) -> String {
    let text = fs::read_to_string(path).unwrap_or_default();
    let all: Vec<&str> = text.lines().collect();
    all[all.len().saturating_sub(lines)..].join("\n")
}

fn log(app: &AppHandle, line: impl Into<String>) {
    let _ = app.emit("setup-log", line.into());
}

fn progress(app: &AppHandle, id: &str, label: &str, done: u64, total: u64) {
    let _ = app.emit("setup-progress", json!({ "id": id, "label": label, "done": done, "total": total }));
}

/// "name.csv" -> "name (1).csv" if it already exists.
fn unique(path: PathBuf) -> PathBuf {
    if !path.exists() {
        return path;
    }
    let stem = path.file_stem().map(|s| s.to_string_lossy().to_string()).unwrap_or_default();
    let ext = path.extension().map(|e| format!(".{}", e.to_string_lossy())).unwrap_or_default();
    for n in 1..1000 {
        let candidate = path.with_file_name(format!("{stem} ({n}){ext}"));
        if !candidate.exists() {
            return candidate;
        }
    }
    path
}

// ---------------------------------------------------------------- engine

#[derive(Default)]
struct Engine {
    child: Mutex<Option<Child>>,
    url: Mutex<Option<String>>,
}

fn engine_exe() -> Result<PathBuf, String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    let path = exe.parent().map(|d| d.join("footage-engine")).ok_or("app folder not found")?;
    if path.is_file() {
        Ok(path)
    } else {
        Err(format!("The analysis engine is missing ({}). Rebuild with ./engine/build.sh", path.display()))
    }
}

fn stop_engine(app: &AppHandle) {
    let state = app.state::<Engine>();
    let child = state.child.lock().unwrap().take();
    if let Some(mut child) = child {
        // SIGTERM first: the PyInstaller launcher passes it on to the Python server, which then shuts
        // down cleanly. A plain kill would stop only the launcher and leave the server running.
        let _ = Command::new("/bin/kill").arg("-TERM").arg(child.id().to_string()).status();
        let deadline = Instant::now() + Duration::from_secs(5);
        while Instant::now() < deadline {
            if let Ok(Some(_)) = child.try_wait() {
                break;
            }
            thread::sleep(Duration::from_millis(100));
        }
        let _ = child.kill();
        let _ = child.wait();
    }
    *state.url.lock().unwrap() = None;
}

/// Start (or restart) the engine with the current settings and wait until it answers.
fn spawn_engine(app: &AppHandle) -> Result<String, String> {
    stop_engine(app);
    let s = load_settings(app);
    if !settings_path(app).exists() {
        write_settings(app, &s)?; // remember the defaults; also ends the first-run screen
    }
    let exe = engine_exe()?;
    for dir in [&s.library_dir, &s.whisper_model_dir] {
        fs::create_dir_all(dir).map_err(|e| format!("Could not create {dir}: {e}"))?;
    }
    let log_file = log_path(app);
    if let Some(dir) = log_file.parent() {
        let _ = fs::create_dir_all(dir);
    }
    let mut out = OpenOptions::new().create(true).append(true).open(&log_file).map_err(|e| e.to_string())?;
    let _ = writeln!(out, "\n===== starting engine =====");
    let port = TcpListener::bind(("127.0.0.1", 0))
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .map_err(|e| e.to_string())?;

    let mut cmd = Command::new(&exe);
    cmd.env("PORT", port.to_string())
        .env("ANALYZER_DATA_DIR", &s.library_dir)
        .env("WHISPER_MODEL_DIR", &s.whisper_model_dir)
        .env("WHISPER_VAD_MODEL", Path::new(&s.whisper_model_dir).join(VAD))
        .env("VISION_MODEL", &s.vision_model)
        .env("TEXT_MODEL", &s.vision_model)
        .env("FRAME_COUNT", s.frame_count.to_string())
        .env("OLLAMA_URL", &s.ollama_url)
        .env("TRANSCRIBE", if s.transcribe { "1" } else { "0" })
        .env("KEEP_AWAKE", if s.keep_awake { "1" } else { "0" })
        .env("PATH", tool_path())
        .env("FOOTAGE_PARENT_PID", std::process::id().to_string())
        .current_dir(&s.library_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::from(out.try_clone().map_err(|e| e.to_string())?))
        .stderr(Stdio::from(out));
    if let Some(w) = which("whisper-cli") {
        cmd.env("WHISPER_CLI", w);
    }
    let mut child = cmd.spawn().map_err(|e| format!("Could not start the engine: {e}"))?;

    let url = format!("http://127.0.0.1:{port}/");
    let deadline = Instant::now() + Duration::from_secs(90);
    loop {
        if let Ok(Some(status)) = child.try_wait() {
            return Err(format!("The engine stopped ({status}).\n\n{}", tail(&log_file, 12)));
        }
        if http().get(format!("{url}api/status")).send().map(|r| r.status().is_success()).unwrap_or(false) {
            break;
        }
        if Instant::now() > deadline {
            let _ = Command::new("/bin/kill").arg("-TERM").arg(child.id().to_string()).status();
            return Err(format!("The engine did not start within 90 seconds.\n\n{}", tail(&log_file, 12)));
        }
        thread::sleep(Duration::from_millis(250));
    }
    let state = app.state::<Engine>();
    *state.child.lock().unwrap() = Some(child);
    *state.url.lock().unwrap() = Some(url.clone());
    Ok(url)
}

// ---------------------------------------------------------------- setup checks

#[derive(Serialize)]
struct Check {
    id: &'static str,
    label: &'static str,
    ok: bool,
    required: bool,
    detail: String,
}

#[derive(Serialize)]
struct Setup {
    brew: bool,
    ready: bool,
    /// No settings saved yet: the app has never started the engine on this Mac.
    first_run: bool,
    checks: Vec<Check>,
    settings: Settings,
}

fn setup_status(app: &AppHandle) -> Setup {
    let s = load_settings(app);
    let models = ollama_models(&s.ollama_url);
    let have = |cmd: &str| which(cmd).is_some();
    let file = |name: &str| Path::new(&s.whisper_model_dir).join(name).is_file();
    let vision_ok = models
        .as_ref()
        .map(|m| m.iter().any(|n| n == &s.vision_model || *n == format!("{}:latest", s.vision_model)))
        .unwrap_or(false);
    let checks = vec![
        Check { id: "ffmpeg", label: "ffmpeg", ok: have("ffmpeg") && have("ffprobe"), required: true,
                detail: "Reads videos and extracts frames".into() },
        Check { id: "ollama", label: "Ollama", ok: have("ollama"), required: true,
                detail: "Runs the vision model on this Mac".into() },
        Check { id: "ollama-running", label: "Ollama running", ok: models.is_some(), required: true,
                detail: format!("Reachable at {}", s.ollama_url) },
        Check { id: "vision", label: "Vision model", ok: vision_ok, required: true,
                detail: format!("{} (about 3.3 GB for 4b, 1.9 GB for 2b)", s.vision_model) },
        Check { id: "whisper", label: "whisper.cpp", ok: have("whisper-cli"), required: false,
                detail: "Speech to text (optional)".into() },
        Check { id: "turbo", label: "Whisper model", ok: file(TURBO), required: false,
                detail: "large-v3-turbo, 1.6 GB (optional, for speech)".into() },
        Check { id: "vad", label: "Voice detection", ok: file(VAD), required: false,
                detail: "Silero VAD, 0.9 MB (optional, for speech)".into() },
        Check { id: "large", label: "Bangla speech model", ok: file(LARGE), required: false,
                detail: "large-v3, 3.1 GB (optional, accurate Bangla)".into() },
        Check { id: "exiftool", label: "ExifTool", ok: have("exiftool"), required: false,
                detail: "Writes title & keywords into exported videos (optional)".into() },
    ];
    let ready = checks.iter().all(|c| c.ok || !c.required);
    Setup { brew: have("brew"), ready, first_run: !settings_path(app).exists(), checks, settings: s }
}

/// Run a command and stream its output lines to the setup screen.
fn run_logged(app: &AppHandle, program: &Path, args: &[&str]) -> Result<(), String> {
    log(app, format!("$ {} {}", program.file_name().unwrap_or_default().to_string_lossy(), args.join(" ")));
    let mut child = Command::new(program)
        .args(args)
        .env("PATH", tool_path())
        .env("HOMEBREW_NO_AUTO_UPDATE", "1")
        .env("HOMEBREW_NO_ENV_HINTS", "1")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| e.to_string())?;
    let stderr = child.stderr.take();
    let app2 = app.clone();
    let err_thread = thread::spawn(move || {
        if let Some(e) = stderr {
            for line in BufReader::new(e).lines().map_while(Result::ok) {
                log(&app2, line);
            }
        }
    });
    if let Some(o) = child.stdout.take() {
        for line in BufReader::new(o).lines().map_while(Result::ok) {
            log(app, line);
        }
    }
    let _ = err_thread.join();
    let status = child.wait().map_err(|e| e.to_string())?;
    if status.success() { Ok(()) } else { Err(format!("Command failed ({status})")) }
}

fn install_missing_tools(app: &AppHandle) -> Result<(), String> {
    let brew = which("brew").ok_or("Homebrew is not installed. Install it from https://brew.sh, then try again.")?;
    let wanted = [("ffmpeg", "ffmpeg"), ("ollama", "ollama"), ("whisper-cpp", "whisper-cli"), ("exiftool", "exiftool")];
    let missing: Vec<&str> = wanted.iter().filter(|(_, cmd)| which(cmd).is_none()).map(|(pkg, _)| *pkg).collect();
    if missing.is_empty() {
        log(app, "All tools are already installed.");
        return Ok(());
    }
    let mut args = vec!["install"];
    args.extend(missing.iter());
    run_logged(app, &brew, &args)
}

fn ensure_ollama_running(app: &AppHandle) -> Result<(), String> {
    let s = load_settings(app);
    if ollama_models(&s.ollama_url).is_some() {
        return Ok(());
    }
    log(app, "Starting Ollama…");
    if let Some(brew) = which("brew") {
        let _ = run_logged(app, &brew, &["services", "start", "ollama"]);
    } else if let Some(ollama) = which("ollama") {
        Command::new(ollama).arg("serve").stdout(Stdio::null()).stderr(Stdio::null()).spawn().map_err(|e| e.to_string())?;
    } else {
        return Err("Ollama is not installed.".into());
    }
    for _ in 0..40 {
        if ollama_models(&s.ollama_url).is_some() {
            return Ok(());
        }
        thread::sleep(Duration::from_millis(500));
    }
    Err("Ollama did not start. Open the Ollama app or run: brew services restart ollama".into())
}

/// Pull the vision model through Ollama's API, reporting download progress.
fn pull_vision_model(app: &AppHandle) -> Result<(), String> {
    let s = load_settings(app);
    let client = reqwest::blocking::Client::builder().timeout(None).build().map_err(|e| e.to_string())?;
    let res = client
        .post(format!("{}/api/pull", s.ollama_url.trim_end_matches('/')))
        .json(&json!({ "model": s.vision_model, "stream": true }))
        .send()
        .map_err(|e| format!("Could not reach Ollama: {e}"))?;
    let mut last = Instant::now() - Duration::from_secs(1);
    for line in BufReader::new(res).lines().map_while(Result::ok) {
        let v: serde_json::Value = serde_json::from_str(&line).unwrap_or_default();
        if let Some(err) = v["error"].as_str() {
            return Err(format!("Ollama: {err}"));
        }
        let (done, total) = (v["completed"].as_u64().unwrap_or(0), v["total"].as_u64().unwrap_or(0));
        if total > 0 && last.elapsed() > Duration::from_millis(250) {
            progress(app, "vision", &s.vision_model, done, total);
            last = Instant::now();
        } else if total == 0 {
            if let Some(status) = v["status"].as_str() {
                log(app, status.to_string());
            }
        }
    }
    Ok(())
}

/// Download one file with progress (resumes nothing: a .part file is replaced on retry).
fn download(app: &AppHandle, id: &str, url: &str, dest: &Path) -> Result<(), String> {
    if dest.is_file() {
        return Ok(());
    }
    let client = reqwest::blocking::Client::builder().timeout(None).build().map_err(|e| e.to_string())?;
    let mut res = client.get(url).send().and_then(|r| r.error_for_status()).map_err(|e| format!("{url}: {e}"))?;
    let total = res.content_length().unwrap_or(0);
    let part = dest.with_extension("part");
    let mut file = fs::File::create(&part).map_err(|e| e.to_string())?;
    let (mut buf, mut done, mut last) = (vec![0u8; 1 << 20], 0u64, Instant::now());
    let name = dest.file_name().unwrap_or_default().to_string_lossy().to_string();
    loop {
        let n = res.read(&mut buf).map_err(|e| e.to_string())?;
        if n == 0 {
            break;
        }
        file.write_all(&buf[..n]).map_err(|e| e.to_string())?;
        done += n as u64;
        if last.elapsed() > Duration::from_millis(250) {
            progress(app, id, &name, done, total);
            last = Instant::now();
        }
    }
    progress(app, id, &name, done, total.max(done));
    fs::rename(&part, dest).map_err(|e| e.to_string())
}

fn download_speech_models(app: &AppHandle, include_large: bool) -> Result<(), String> {
    let dir = PathBuf::from(load_settings(app).whisper_model_dir);
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    download(app, "vad", &format!("{HF}/ggml-org/whisper-vad/resolve/main/{VAD}"), &dir.join(VAD))?;
    download(app, "turbo", &format!("{HF}/ggerganov/whisper.cpp/resolve/main/{TURBO}"), &dir.join(TURBO))?;
    if include_large {
        download(app, "large", &format!("{HF}/ggerganov/whisper.cpp/resolve/main/{LARGE}"), &dir.join(LARGE))?;
    }
    Ok(())
}

// ---------------------------------------------------------------- commands

async fn blocking<T: Send + 'static>(f: impl FnOnce() -> Result<T, String> + Send + 'static) -> Result<T, String> {
    tauri::async_runtime::spawn_blocking(f).await.map_err(|e| e.to_string())?
}

#[tauri::command]
async fn check_setup(app: AppHandle) -> Result<Setup, String> {
    blocking(move || Ok(setup_status(&app))).await
}

#[tauri::command]
async fn install_tools(app: AppHandle) -> Result<(), String> {
    blocking(move || install_missing_tools(&app)).await
}

#[tauri::command]
async fn start_ollama(app: AppHandle) -> Result<(), String> {
    blocking(move || ensure_ollama_running(&app)).await
}

#[tauri::command]
async fn pull_model(app: AppHandle) -> Result<(), String> {
    blocking(move || pull_vision_model(&app)).await
}

#[tauri::command]
async fn download_models(app: AppHandle, include_large: bool) -> Result<(), String> {
    blocking(move || download_speech_models(&app, include_large)).await
}

#[tauri::command]
async fn start_engine(app: AppHandle) -> Result<String, String> {
    blocking(move || spawn_engine(&app)).await
}

#[tauri::command]
fn get_settings(app: AppHandle) -> Settings {
    load_settings(&app)
}

#[tauri::command]
fn default_settings(app: AppHandle) -> Settings {
    let mut s = Settings::default();
    s.library_dir = data_root(&app).join("Library").to_string_lossy().into();
    s.whisper_model_dir = data_root(&app).join("Models").to_string_lossy().into();
    s
}

/// Save settings, stop the engine and send the main window back to the setup page, which checks
/// the new settings (e.g. offers to download a newly chosen model) and starts the engine again.
#[tauri::command]
async fn save_settings(app: AppHandle, settings: Settings) -> Result<(), String> {
    write_settings(&app, &settings)?;
    let app2 = app.clone();
    blocking(move || {
        stop_engine(&app2);
        Ok(())
    })
    .await?;
    show_setup_page(&app).map_err(|e| e.to_string())
}

#[tauri::command]
fn open_location(app: AppHandle, what: String) -> Result<(), String> {
    let s = load_settings(&app);
    let target = match what.as_str() {
        "library" => PathBuf::from(&s.library_dir),
        "models" => PathBuf::from(&s.whisper_model_dir),
        "log" => log_path(&app),
        _ => return Err("unknown location".into()),
    };
    let mut cmd = Command::new("open");
    if what == "log" {
        cmd.arg("-R"); // reveal the file in Finder
    }
    cmd.arg(&target).spawn().map(|_| ()).map_err(|e| e.to_string())
}

// ---------------------------------------------------------------- windows & menu

#[tauri::command]
fn show_settings(app: AppHandle) {
    open_settings(&app);
}

fn open_settings(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("settings") {
        let _ = w.set_focus();
        return;
    }
    let _ = WebviewWindowBuilder::new(app, "settings", WebviewUrl::App("settings.html".into()))
        .title("Settings")
        .inner_size(600.0, 720.0)
        .min_inner_size(520.0, 560.0)
        .build();
}

fn build_menu(app: &AppHandle) -> tauri::Result<Menu<tauri::Wry>> {
    let about = PredefinedMenuItem::about(
        app,
        Some("About Footage Analyzer"),
        Some(AboutMetadata {
            name: Some("Footage Analyzer".into()),
            version: Some(env!("CARGO_PKG_VERSION").into()),
            comments: Some("Local AI video analyzer. Your videos never leave this Mac.".into()),
            website: Some(REPO_URL.into()),
            ..Default::default()
        }),
    )?;
    let settings = MenuItem::with_id(app, "settings", "Settings…", true, Some("CmdOrCtrl+,"))?;
    let app_menu = Submenu::with_items(
        app,
        "Footage Analyzer",
        true,
        &[
            &about,
            &PredefinedMenuItem::separator(app)?,
            &settings,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::hide(app, None)?,
            &PredefinedMenuItem::hide_others(app, None)?,
            &PredefinedMenuItem::show_all(app, None)?,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::quit(app, None)?,
        ],
    )?;
    // Without an Edit menu, Cmd+C / Cmd+V don't work inside the app on macOS.
    let edit = Submenu::with_items(
        app,
        "Edit",
        true,
        &[
            &PredefinedMenuItem::undo(app, None)?,
            &PredefinedMenuItem::redo(app, None)?,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::cut(app, None)?,
            &PredefinedMenuItem::copy(app, None)?,
            &PredefinedMenuItem::paste(app, None)?,
            &PredefinedMenuItem::select_all(app, None)?,
        ],
    )?;
    let view = Submenu::with_items(
        app,
        "View",
        true,
        &[
            &MenuItem::with_id(app, "reload", "Reload", true, Some("CmdOrCtrl+R"))?,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::fullscreen(app, None)?,
        ],
    )?;
    let window = Submenu::with_items(
        app,
        "Window",
        true,
        &[&PredefinedMenuItem::minimize(app, None)?, &PredefinedMenuItem::maximize(app, None)?, &PredefinedMenuItem::close_window(app, None)?],
    )?;
    let help = Submenu::with_items(
        app,
        "Help",
        true,
        &[
            &MenuItem::with_id(app, "open-library", "Open Library Folder", true, None::<&str>)?,
            &MenuItem::with_id(app, "open-log", "Show Engine Log", true, None::<&str>)?,
            &PredefinedMenuItem::separator(app)?,
            &MenuItem::with_id(app, "github", "Footage Analyzer on GitHub", true, None::<&str>)?,
        ],
    )?;
    Menu::with_items(app, &[&app_menu, &edit, &view, &window, &help])
}

fn on_menu(app: &AppHandle, id: &str) {
    match id {
        "settings" => open_settings(app),
        "reload" => {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.eval("location.reload()");
            }
        }
        "open-library" => {
            let _ = open_location(app.clone(), "library".into());
        }
        "open-log" => {
            let _ = open_location(app.clone(), "log".into());
        }
        "github" => {
            let _ = Command::new("open").arg(REPO_URL).spawn();
        }
        _ => {}
    }
}

/// Show the setup / start page in the main window (creating the window if it was closed).
fn show_setup_page(app: &AppHandle) -> tauri::Result<()> {
    match app.get_webview_window("main") {
        Some(w) => {
            w.navigate(Url::parse(SETUP_PAGE).expect("setup url"))?;
            let _ = w.show();
            w.set_focus()
        }
        None => create_main_window(app),
    }
}

/// The engine's export links (CSV / JSON) open the file's address. Instead of navigating, fetch the
/// file and save it to ~/Downloads (the web view's own download support differs between macOS versions).
fn is_export_url(url: &Url) -> bool {
    url.host_str() == Some("127.0.0.1") && url.path().starts_with("/api/export") && url.path() != "/api/export/reveal"
}

fn save_export(url: Url, downloads: PathBuf) -> Result<PathBuf, String> {
    let client = reqwest::blocking::Client::builder().timeout(Duration::from_secs(600)).build().map_err(|e| e.to_string())?;
    let res = client.get(url.clone()).send().and_then(|r| r.error_for_status()).map_err(|e| e.to_string())?;
    let name = res
        .headers()
        .get(reqwest::header::CONTENT_DISPOSITION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.split("filename=").nth(1))
        .map(|n| n.trim_matches(|c| c == '"' || c == ';' || c == ' ').replace(['/', '\\'], "_"))
        .filter(|n| !n.is_empty())
        .unwrap_or_else(|| "footage-analysis".into());
    let bytes = res.bytes().map_err(|e| e.to_string())?;
    let dest = unique(downloads.join(name));
    fs::write(&dest, &bytes).map_err(|e| e.to_string())?;
    Ok(dest)
}

fn create_main_window(app: &AppHandle) -> tauri::Result<()> {
    let downloads = app.path().download_dir().ok();
    let export_dir = downloads.clone().unwrap_or_else(std::env::temp_dir);
    let app_for_nav = app.clone();
    WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
        .on_navigation(move |url| {
            if !is_export_url(url) {
                return true;
            }
            let (url, dir, app) = (url.clone(), export_dir.clone(), app_for_nav.clone());
            thread::spawn(move || match save_export(url, dir) {
                Ok(path) => {
                    let _ = Command::new("open").arg("-R").arg(path).spawn();
                }
                Err(e) => {
                    use tauri_plugin_dialog::{DialogExt, MessageDialogKind};
                    app.dialog().message(format!("The download failed: {e}")).kind(MessageDialogKind::Error).title("Download failed").show(|_| {});
                }
            });
            false
        })
        .title("Footage Analyzer")
        .inner_size(1320.0, 860.0)
        .min_inner_size(900.0, 600.0)
        // Let the web page receive dropped files (drag videos onto the window).
        .disable_drag_drop_handler()
        // CSV / JSON export links: save to ~/Downloads and show the file in Finder.
        .on_download(move |_webview, event| {
            match event {
                DownloadEvent::Requested { url, destination } => {
                    if let Some(dir) = &downloads {
                        let name = destination
                            .file_name()
                            .map(|n| n.to_string_lossy().to_string())
                            .filter(|n| !n.is_empty())
                            .or_else(|| url.path_segments().and_then(|mut s| s.next_back()).map(String::from))
                            .unwrap_or_else(|| "footage-analysis".into());
                        *destination = unique(dir.join(name));
                    }
                }
                DownloadEvent::Finished { path, success, .. } => {
                    if success {
                        if let Some(p) = path {
                            let _ = Command::new("open").arg("-R").arg(p).spawn();
                        }
                    }
                }
                _ => {}
            }
            true
        })
        .build()?;
    Ok(())
}

pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(Engine::default())
        .invoke_handler(tauri::generate_handler![
            check_setup,
            install_tools,
            start_ollama,
            pull_model,
            download_models,
            start_engine,
            get_settings,
            default_settings,
            save_settings,
            open_location,
            show_settings
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            let menu = build_menu(&handle)?;
            app.set_menu(menu)?;
            app.on_menu_event(|app, event| on_menu(app, event.id().as_ref()));
            create_main_window(&handle)?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Footage Analyzer")
        .run(|app, event| match event {
            RunEvent::Exit => stop_engine(app),
            // Dock icon clicked after the window was closed: open it again.
            RunEvent::Reopen { has_visible_windows: false, .. } => {
                if app.get_webview_window("main").is_none() {
                    let _ = create_main_window(app);
                }
            }
            _ => {}
        });
}
