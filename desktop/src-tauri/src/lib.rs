//! CorpusMind desktop shell — Tauri 2 lifecycle.
//!
//! Responsibilities (§3.4):
//!   - spawn corpusmind-engine as a sidecar on app start
//!   - poll its /api/v1/health endpoint until ready (or timeout)
//!   - redirect sidecar stdout/stderr to a log file (NOT piped — piped
//!     stdout can hang on buffer-size limits)
//!   - on app exit, fully detach + clean up the child to avoid orphaned
//!     "zombie" processes
//!   - on macOS, strip the quarantine attribute from any bundled binary
//!     before launching it (unsigned bundled binaries are quarantined)
//!
//! Phase 0 ships the supervisor skeleton; the actual bundled binary is
//! produced by PyInstaller in CI (or `pyinstaller --onefile` locally).
//! For development we fall back to spawning `python -m app.main` if the
//! sidecar binary is missing, so a developer can run `cargo tauri dev`
//! without first building the PyInstaller bundle.

use std::collections::HashMap;
use std::process::{Child, Command, Stdio};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant, SystemTime};

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

// v1.2.14 (F0-1): recent-picks registry — path → picked_at. `pick_corpus_files`
// (and, since the post-2.0.3 hardening, the native `WebviewEvent::DragDrop`
// hook in run()) populate it; `upload_corpus_files` validates each path
// against it before reading. Entries expire after 10 minutes so a stale pick
// cannot be reused after the user has navigated away. Defeats the XSS
// exfiltration vector where a webview compromise feeds `~/.ssh/id_rsa` or
// `/etc/passwd` into the corpus DB.
//
// v2.0.3: HashMap instead of the old Vec + linear scan. Validation is
// O(1) per path now; the Vec scanned every entry per file, so a
// 20,000-file corpus paid O(n²) per upload (minutes in debug builds).
//
// v2.0.14: expiry GC keeps future-stamped entries instead of purging
// them. The GC used to treat `duration_since` errors (entry stamped
// AFTER `now`) as expired — but the only writer stamps `now`, so a
// future stamp can only mean the wall clock stepped backwards (NTP
// correction) between register and validate. One such step on a CI
// runner or desktop purged freshly registered picks at the next GC
// pass and uploads failed with "not recently picked" (observed as the
// flaky `registered_temp_file_validates` failure on 2026-12-29).
// Keeping them costs at most TTL + skew of extra lifetime; once the
// clock re-passes the stamp the normal TTL countdown resumes.
static PICKED_PATHS: OnceLock<Mutex<HashMap<PathBuf, SystemTime>>> = OnceLock::new();
const PICK_TTL: Duration = Duration::from_secs(600); // 10 minutes

fn picked_paths() -> &'static Mutex<HashMap<PathBuf, SystemTime>> {
    PICKED_PATHS.get_or_init(|| Mutex::new(HashMap::new()))
}

/// Canonical registry key for a path. Windows extended-length prefixes
/// (`\\?\...`, produced by `Path::canonicalize`) are stripped so a path
/// registers/validates in EITHER form — the dialog stores canonicalized
/// paths, the native drag-drop event delivers plain ones. Windows paths are
/// compared case-insensitively (NTFS is case-preserving, case-insensitive);
/// POSIX paths case-sensitively.
fn registry_key(path: &std::path::Path) -> PathBuf {
    let s = path.to_string_lossy().to_string();
    let stripped = s.strip_prefix(r"\\?\").unwrap_or(&s).to_string();
    if cfg!(windows) {
        PathBuf::from(stripped.to_lowercase())
    } else {
        PathBuf::from(stripped)
    }
}

fn register_picked(paths: &[String]) {
    let now = SystemTime::now();
    let mut lock = picked_paths().lock().expect("PICKED_PATHS mutex poisoned");
    // Garbage-collect expired entries on every write. A future-stamped
    // entry (duration_since errors) is KEPT — see the v2.0.14 note above.
    lock.retain(|_, picked_at| now.duration_since(*picked_at).map(|d| d < PICK_TTL).unwrap_or(true));
    for p in paths {
        lock.insert(registry_key(std::path::Path::new(p)), now);
    }
}

fn is_path_picked(path: &std::path::Path) -> bool {
    let now = SystemTime::now();
    let mut lock = picked_paths().lock().expect("PICKED_PATHS mutex poisoned");
    // Garbage-collect expired entries on every read. A future-stamped
    // entry (duration_since errors) is KEPT — see the v2.0.14 note above.
    lock.retain(|_, picked_at| now.duration_since(*picked_at).map(|d| d < PICK_TTL).unwrap_or(true));
    lock.contains_key(&registry_key(path))
}

/// v1.2.14 (F0-1): denylist of sensitive paths the registry must NEVER
/// accept even if a (compromised) dialog somehow produced them. Belt-and-
/// braces on top of the registry check.
fn is_sensitive_path(path: &std::path::Path) -> bool {
    // Reject any path containing a .ssh, .aws, .gnupg, .config/corpusmind
    // component, anything under /etc, /proc, /sys, /dev, or a Windows
    // equivalent. Resolve .. before checking.
    let normalized = path.to_path_buf();
    for comp in normalized.components() {
        let s = comp.as_os_str().to_string_lossy();
        if matches!(s.as_ref(), ".ssh" | ".aws" | ".gnupg" | "credentials" | "id_rsa" | "id_ecdsa" | "id_ed25519") {
            return true;
        }
    }
    let starts = |prefix: &str| -> bool {
        let p = normalized.to_string_lossy().to_lowercase();
        p.starts_with(prefix) || p == prefix
    };
    starts("/etc/") || starts("/proc/") || starts("/sys/") || starts("/dev/")
        || starts("/var/log/")
}

/// Resolve a path against the recent-picks registry and the sensitive-path
/// denylist. Returns Ok(path) if safe to read, Err(reason) if not.
fn validate_upload_path(path_str: &str) -> Result<std::path::PathBuf, String> {
    let path = std::path::Path::new(path_str);
    let canonical = match path.canonicalize() {
        Ok(c) => c,
        // If canonicalize fails (file gone, perms), still check the raw
        // path against the registry — the registry may have the original
        // pick even if we can't canonicalize now.
        Err(_) => path.to_path_buf(),
    };
    if is_sensitive_path(&canonical) {
        return Err(format!("Path '{}' is in a sensitive location and cannot be uploaded", path_str));
    }
    if !is_path_picked(&canonical) && !is_path_picked(path) {
        return Err(format!(
            "Path '{}' was not recently picked via the file dialog. Use the Pick Files button to select corpus files.",
            path_str
        ));
    }
    Ok(canonical)
}

/// Windows: spawn children WITHOUT allocating a console window (v1.2.10).
/// `ollama serve` and `where.exe` are console-subsystem programs; spawned
/// from a GUI process each of them opens a black terminal window that then
/// "crashes" (closes) when the child exits — the recurring black-window
/// field report. 0x08000000 = CREATE_NO_WINDOW.
#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

use log::{error, info, warn};
use tauri::{Manager, State};
use thiserror::Error;

const ENGINE_HOST: &str = "127.0.0.1";
const ENGINE_PORT: u16 = 8765;
// 60s: on the FIRST run after installing, Windows Defender scans the entire
// ~700-file PyInstaller sidecar tree before the engine can finish booting.
// A 30s budget made the shell report "engine offline" on slower machines
// even though the engine came up seconds later. 120s (v1.2.5, was 60s)
// covers cold starts on slow disks where real-time antivirus stretches the
// one-file extraction past a minute; the frontend keeps polling
// independently and ensure_engine self-heals anything that still misses.
const HEALTH_TIMEOUT: Duration = Duration::from_secs(120);
const HEALTH_POLL_INTERVAL: Duration = Duration::from_millis(500);

// ─── Ollama auto-start manager ──────────────────────────────────────
// Finds the ollama executable, spawns `ollama serve` if not running,
// and shuts it down when the app closes. The user never has to open
// Ollama manually.

struct OllamaManager {
    child: Mutex<Option<Child>>,
}

impl OllamaManager {
    fn new() -> Self {
        Self { child: Mutex::new(None) }
    }

    /// Find the ollama executable on the system.
    fn find_ollama() -> Option<String> {
        // 1. Check PATH
        if let Ok(path) = std::env::var("PATH") {
            for dir in path.split(if cfg!(windows) { ';' } else { ':' }) {
                let exe_name = if cfg!(windows) { "ollama.exe" } else { "ollama" };
                let candidate = std::path::Path::new(dir).join(exe_name);
                if candidate.exists() {
                    return Some(candidate.to_string_lossy().into_owned());
                }
            }
        }

        // 2. Check common Windows install locations (expanded for Ollama 0.4+)
        #[cfg(windows)]
        {
            let mut locations: Vec<String> = Vec::new();
            if let Ok(la) = std::env::var("LOCALAPPDATA") {
                locations.push(format!("{}\\Programs\\Ollama\\ollama.exe", la));
                // Newer Ollama installers sometimes place it directly here
                locations.push(format!("{}\\Ollama\\ollama.exe", la));
            }
            // Ollama's default installer puts it in AppData\Local\Ollama
            if let Ok(la) = std::env::var("LOCALAPPDATA") {
                locations.push(format!("{}\\Ollama\\ollama.exe", la));
            }
            if let Ok(pf) = std::env::var("PROGRAMFILES") {
                locations.push(format!("{}\\Ollama\\ollama.exe", pf));
            }
            if let Ok(pf86) = std::env::var("PROGRAMFILES(X86)") {
                locations.push(format!("{}\\Ollama\\ollama.exe", pf86));
            }
            // WindowsApps (if installed via winget)
            if let Ok(la) = std::env::var("LOCALAPPDATA") {
                locations.push(format!("{}\\Microsoft\\WindowsApps\\ollama.exe", la));
            }
            // Some installs go to the user profile
            if let Ok(home) = std::env::var("USERPROFILE") {
                locations.push(format!("{}\\AppData\\Local\\Programs\\Ollama\\ollama.exe", home));
                locations.push(format!("{}\\AppData\\Local\\Ollama\\ollama.exe", home));
            }
            for loc in &locations {
                if std::path::Path::new(loc).exists() {
                    return Some(loc.clone());
                }
            }

            // 3. Windows fallback: use `where ollama` (like `which` on Unix)
            //    This catches cases where Ollama is on PATH but the PATH env
            //    var seen by the Tauri process differs from the user's shell.
            let mut where_cmd = std::process::Command::new("where");
            where_cmd.arg("ollama");
            // v1.2.10: windowless — where.exe is console-subsystem.
            #[cfg(target_os = "windows")]
            where_cmd.creation_flags(CREATE_NO_WINDOW);
            if let Ok(output) = where_cmd.output() {
                if output.status.success() {
                    let stdout = String::from_utf8_lossy(&output.stdout);
                    if let Some(first_line) = stdout.lines().next() {
                        let path = first_line.trim();
                        if !path.is_empty() && std::path::Path::new(path).exists() {
                            return Some(path.to_string());
                        }
                    }
                }
            }
        }

        // 4. Check macOS install location
        #[cfg(target_os = "macos")]
        {
            let loc = "/usr/local/bin/ollama";
            if std::path::Path::new(loc).exists() {
                return Some(loc.to_string());
            }
            let loc = "/opt/homebrew/bin/ollama";
            if std::path::Path::new(loc).exists() {
                return Some(loc.to_string());
            }
            // /Applications/Ollama.app (GUI install)
            let loc = "/Applications/Ollama.app/Contents/Resources/ollama";
            if std::path::Path::new(loc).exists() {
                return Some(loc.to_string());
            }
        }

        // 5. Unix fallback: use `which ollama`
        #[cfg(unix)]
        {
            if let Ok(output) = std::process::Command::new("which").arg("ollama").output() {
                if output.status.success() {
                    let stdout = String::from_utf8_lossy(&output.stdout);
                    if let Some(first_line) = stdout.lines().next() {
                        let path = first_line.trim();
                        if !path.is_empty() && std::path::Path::new(path).exists() {
                            return Some(path.to_string());
                        }
                    }
                }
            }
        }

        None
    }

    /// Start `ollama serve` as a background process if not already running.
    fn start(&self) -> Result<bool, String> {
        let mut child_opt = self.child.lock().unwrap();
        if child_opt.is_some() {
            return Ok(true); // Already started by us
        }

        // Check if Ollama is already running (maybe user started it)
        // We can't call async here, so we use a blocking check
        let already_running = {
            let client = reqwest::blocking::Client::builder()
                .no_proxy()
                .timeout(Duration::from_secs(3))
                .build()
                .map_err(|e| format!("HTTP client: {e}"))?;
            client.get("http://127.0.0.1:11434/api/tags").send()
                .map(|r| r.status().is_success())
                .unwrap_or(false)
        };

        if already_running {
            info!(target: "ollama", "ollama already running - not starting a new instance");
            return Ok(true);
        }

        // Find the ollama executable
        let ollama_exe = Self::find_ollama()
            .ok_or_else(|| "Ollama not found. Install from https://ollama.com".to_string())?;

        info!(target: "ollama", "starting ollama serve from: {}", ollama_exe);

        // Spawn `ollama serve` — it runs as a daemon and listens on 11434
        // Redirect output to a log file so Smart Troubleshooting can read it.
        let log_dir = dirs::data_dir()
            .or_else(|| std::env::var("HOME").ok().map(std::path::PathBuf::from))
            .unwrap_or_else(|| std::path::PathBuf::from("."));
        let log_dir = log_dir.join("corpusmind").join("logs");
        std::fs::create_dir_all(&log_dir).ok();
        let ollama_log = log_dir.join("ollama.log");

        let mut cmd = Command::new(&ollama_exe);
        cmd.arg("serve");

        // v1.2.10: windowless spawn — `ollama serve` is a console-subsystem
        // program; without CREATE_NO_WINDOW a black terminal window appears
        // next to the app on Windows and stays for the whole session (and
        // its closing, when the child exits, reads as a "crash").
        #[cfg(target_os = "windows")]
        cmd.creation_flags(CREATE_NO_WINDOW);
        // v1.2.10: the CorpusMind-managed instance always binds loopback.
        // A system-wide OLLAMA_HOST=0.0.0.0 would otherwise make CorpusMind
        // itself recreate — at every app start — the exact LAN exposure the
        // Ollama LAN warning tells the teacher to avoid, no matter what the
        // teacher configured inside Ollama's own settings app. A teacher who
        // deliberately wants a LAN-facing Ollama runs their own instance;
        // the engine keeps honoring OLLAMA_HOST for API calls.
        cmd.env("OLLAMA_HOST", "127.0.0.1:11434");

        // Try to open log file; fall back to null if it fails
        match std::fs::File::create(&ollama_log) {
            Ok(f) => {
                let stderr = std::fs::OpenOptions::new()
                    .create(true).append(true).open(&ollama_log)
                    .unwrap_or_else(|_| std::fs::File::create(&ollama_log).unwrap_or_else(|_| {
                        // Last resort: null
                        return std::fs::File::create(
                            if cfg!(windows) { "NUL" } else { "/dev/null" }
                        ).unwrap();
                    }));
                cmd.stdout(Stdio::from(f)).stderr(Stdio::from(stderr));
            }
            Err(_) => {
                cmd.stdout(Stdio::null()).stderr(Stdio::null());
            }
        }

        let child = cmd.spawn()
            .map_err(|e| format!("Failed to start ollama: {e}"))?;

        *child_opt = Some(child);
        info!(target: "ollama", "ollama serve started (PID: {})", child_opt.as_ref().unwrap().id());
        Ok(true)
    }

    /// Wait for Ollama to be ready (poll /api/tags).
    fn wait_for_ready(&self) -> bool {
        let start = Instant::now();
        let timeout = Duration::from_secs(15);

        let client = match reqwest::blocking::Client::builder()
            .no_proxy()
            .timeout(Duration::from_secs(3))
            .build()
        {
            Ok(c) => c,
            Err(_) => return false,
        };

        while start.elapsed() < timeout {
            if let Ok(r) = client.get("http://127.0.0.1:11434/api/tags").send() {
                if r.status().is_success() {
                    info!(target: "ollama", "ollama ready after {:?}", start.elapsed());
                    return true;
                }
            }
            std::thread::sleep(Duration::from_millis(500));
        }
        warn!(target: "ollama", "ollama did not become ready within {:?}", timeout);
        false
    }

    fn shutdown(&self) {
        let mut child_opt = self.child.lock().unwrap();
        if let Some(mut child) = child_opt.take() {
            let _ = child.kill();
            let _ = child.wait();
            info!(target: "ollama", "ollama serve shut down");
        }
    }
}

impl Drop for OllamaManager {
    fn drop(&mut self) {
        self.shutdown();
    }
}

#[derive(Debug, Error)]
pub enum SidecarError {
    #[error("failed to spawn engine sidecar: {0}")]
    Spawn(String),
    #[error("engine did not become healthy within {0:?}")]
    Timeout(Duration),
    #[error("engine health check request failed: {0}")]
    Health(String),
}

struct EngineSidecar {
    child: Mutex<Option<Child>>,
    // FIX 10: Path to the current run's stderr log file, set by spawn() and
    // read by wait_for_health() if the process dies (or we suspect a hang)
    // after the initial 2-second liveness check — so a later crash gets the
    // same rich diagnostic treatment as an immediate one, instead of a
    // generic timeout.
    stderr_log_path: Mutex<Option<std::path::PathBuf>>,
    // v1.2.12 (rc6 field report: classroom toggle still reset the engine):
    // serializes full restarts so two racing self-heal calls (e.g. several
    // webview queries failing during the same boot window) can never kill
    // each other's freshly spawned engine. Held across shutdown → spawn →
    // health-wait; queued callers re-probe health once they hold it.
    restart_lock: Mutex<()>,
    // v1.2.12 (rc6): true once the engine has answered /health in this app
    // session (spawn-time cross-process hit, or any successful health probe).
    // Lets ensure_engine distinguish "still BOOTING" (child process alive,
    // never healthy yet: WAIT for it — killing a booting engine resets its
    // whole startup and was the startup engine-reset report) from "died or
    // wedged mid-session" (healthy once before: brief grace, then a real
    // restart is the correct self-heal).
    was_healthy: AtomicBool,
}

impl EngineSidecar {
    fn new() -> Self {
        Self {
            child: Mutex::new(None),
            stderr_log_path: Mutex::new(None),
            restart_lock: Mutex::new(()),
            was_healthy: AtomicBool::new(false),
        }
    }

    /// v1.2.12 (rc6): true when the shell owns a child engine process that
    /// has not exited yet. `try_wait()` returns Ok(None) while running,
    /// Ok(Some(status)) once exited; a None child slot (never spawned, or
    /// reaped) counts as not alive.
    fn child_alive(&self) -> bool {
        let mut child_opt = self.child.lock().unwrap();
        match child_opt.as_mut() {
            Some(child) => matches!(child.try_wait(), Ok(None)),
            None => false,
        }
    }

    fn spawn(&self, app: &tauri::AppHandle) -> Result<(), SidecarError> {
        let mut child_opt = self.child.lock().unwrap();
        if child_opt.is_some() {
            warn!("engine sidecar already running - skipping spawn");
            return Ok(());
        }

        // Cross-process check: before spawning a new engine, check if one is
        // already running on ENGINE_PORT (e.g., CorpusMind Lens launched its
        // engine, or the user is running a dev server). If so, connect to it
        // instead of spawning a duplicate — this prevents "address already in
        // use" crashes when both apps are installed and run simultaneously.
        let health_url = format!("http://{ENGINE_HOST}:{ENGINE_PORT}/api/v1/health");
        if let Ok(resp) = reqwest::blocking::Client::builder()
            .timeout(std::time::Duration::from_secs(2))
            .build()
            .and_then(|c| c.get(&health_url).send())
        {
            if resp.status().is_success() {
                info!(
                    "engine already running on port {} (likely from another CorpusMind app) - connecting instead of spawning",
                    ENGINE_PORT
                );
                // v1.2.12 (rc6): an engine we can talk to IS healthy — record
                // it so ensure_engine's boot-wait logic knows this session has
                // seen a healthy engine even though we own no child process.
                self.was_healthy.store(true, Ordering::Relaxed);
                return Ok(());
            }
        }

        let log_path = app
            .path()
            .app_log_dir()
            .map_err(|e| SidecarError::Spawn(format!("log dir: {e}")))?;
        std::fs::create_dir_all(&log_path).ok();
        let stdout_path = log_path.join("engine.stdout.log");
        let stderr_path = log_path.join("engine.stderr.log");

        // FIX 10 Step 2: Record the stderr log path so wait_for_health() can
        // read it later if the process dies after the initial 2-second check.
        *self.stderr_log_path.lock().unwrap() = Some(stderr_path.clone());

        let stdout = std::fs::File::create(&stdout_path)
            .map_err(|e| SidecarError::Spawn(format!("create {}: {e}", stdout_path.display())))?;
        let stderr = std::fs::File::create(&stderr_path)
            .map_err(|e| SidecarError::Spawn(format!("create {}: {e}", stderr_path.display())))?;

        // Try the bundled sidecar binary first; fall back to `python -m app.main`
        // for dev when the binary isn't present. Returns (program, args, working_dir).
        let (program, args, working_dir) = self.resolve_command(app);

        // CRITICAL: Strip the \\?\ prefix (Windows extended-length path) from the
        // program path. Tauri's resource_dir() returns paths with this prefix on
        // Windows, but the PyInstaller bootloader doesn't handle it correctly —
        // it can't find its _internal/ directory and crashes silently with no
        // output. Stripping the prefix fixes the most common cause of "engine
        // fails to load with empty logs" on Windows.
        let program_clean = if program.starts_with(r"\\?\") {
            program[4..].to_string()
        } else {
            program.clone()
        };

        info!(target: "sidecar", "spawning engine: {} {}", program_clean, args.join(" "));
        if let Some(ref wd) = working_dir {
            info!(target: "sidecar", "working dir: {}", wd.display());
        }
        info!(target: "sidecar", "stdout → {}", stdout_path.display());
        info!(target: "sidecar", "stderr → {}", stderr_path.display());

        let mut cmd = Command::new(&program_clean);
        cmd.args(&args)
            .env("CORPUSMIND_HOST", ENGINE_HOST)
            .env("CORPUSMIND_PORT", ENGINE_PORT.to_string())
            .env("PYTHONUNBUFFERED", "1")  // FIX 2: guarantee unbuffered stdio
            .stdout(Stdio::from(stdout))
            .stderr(Stdio::from(stderr));

        // Set the working directory if we have one.
        // FIX 5: working_dir now comes from resolve_command() as a single source
        // of truth — for the bundled onedir exe, it's the exe's parent directory
        // (so PyInstaller can find _internal/); for dev mode, it's the engine dir
        // (so Python can find the `app` package).
        if let Some(ref wd) = working_dir {
            let wd_clean = if wd.starts_with(r"\\?\") {
                wd.strip_prefix(r"\\?\").unwrap_or(wd).to_path_buf()
            } else {
                wd.clone()
            };
            info!(target: "sidecar", "setting CWD to: {}", wd_clean.display());
            cmd.current_dir(&wd_clean);
            // Also set PYTHONPATH to the engine dir so Python can find
            // the `app` package even if the CWD resolution doesn't work.
            // This is critical on Windows where path resolution can differ.
            // (Harmless for the bundled-exe case — PyInstaller doesn't use PYTHONPATH.)
            cmd.env("PYTHONPATH", &wd_clean);
        }

        // FIX 1: If cmd.spawn() fails at the OS level (ERROR_FILE_NOT_FOUND,
        // ERROR_ACCESS_DENIED, etc.), write a diagnostic message into the
        // engine.stderr.log file so "Run Diagnostics" in Settings shows it
        // instead of leaving the user with two empty files and no clue.
        let sidecar_dir = std::path::Path::new(&program_clean)
            .parent()
            .map(|p| p.display().to_string())
            .unwrap_or_default();
        let child_result = cmd.spawn();
        let mut child = match child_result {
            Ok(c) => c,
            Err(e) => {
                let msg = format!(
                    "CorpusMind engine sidecar FAILED TO LAUNCH.\n\n\
                     Attempted to run:\n  program: {program_clean}\n  args: {args:?}\n\n\
                     OS error: {e}\n\n\
                     This is a native process-launch failure (the operating system \
                     could not start the executable) - the engine's own Python \
                     logging never got a chance to run, which is why this log was \
                     otherwise empty. On Windows, the most common causes are:\n\n\
                     1. Missing Microsoft Visual C++ Redistributable (x64), required \
                        by numpy/scipy/spaCy. Download and install:\n\
                        https://aka.ms/vs/17/release/vc_redist.x64.exe\n\n\
                     2. Windows Defender or another antivirus quarantined or blocked \
                        a file inside the installed corpusmind-engine folder. Check \
                        Windows Security > Protection history, restore/allow the \
                        item if found, then add a folder exclusion for:\n\
                        {sidecar_dir}\n\n\
                     3. The installed files are corrupted or incomplete - try \
                        reinstalling CorpusMind.\n\n\
                     You can also double-click the executable below directly to see \
                     a live console window with the exact error:\n  {program_clean}\n"
                );
                let _ = std::fs::write(&stderr_path, &msg);
                error!(target: "sidecar", "spawn() OS-level failure: {e}");
                return Err(SidecarError::Spawn(format!("{program}: {e}")));
            }
        };

        // Post-spawn liveness check: wait 2 seconds, then verify the process
        // is still alive. If it exited immediately (common causes: missing
        // dependencies, port conflict, broken venv, "No module named app"),
        // we log the exit code and read the stderr log so the user can see
        // WHY it failed in the diagnostics panel. Without this check, a
        // crash leaves empty logs and a confusing "amber" state where the
        // native check fails too (engine truly offline, not just unreachable).
        let child_id = child.id();
        std::thread::sleep(Duration::from_secs(2));
        // try_wait returns Ok(None) if the process is still running
        match child.try_wait() {
            Ok(None) => {
                // Still running — good
                info!(target: "sidecar", "engine process alive (PID: {})", child_id);
            }
            Ok(Some(status)) => {
                // Process exited — read the stderr log to find out why
                let stderr_content = std::fs::read_to_string(&stderr_path).unwrap_or_default();
                error!(target: "sidecar", "engine process exited immediately: {} (exit code: {:?})", status, status.code());
                if !stderr_content.is_empty() {
                    error!(target: "sidecar", "engine stderr:\n{}", stderr_content);
                } else {
                    // FIX 1b: Write the diagnostic guidance INTO the stderr log file
                    // (not just the internal log crate) so "Run Diagnostics" shows it.
                    let msg = format!(
                        "CorpusMind engine process exited immediately after launch \
                         (exit status: {status}) with NO output on stdout or stderr.\n\n\
                         Since Python's stderr is always unbuffered (Python 3.9+), zero \
                         output means the crash happened BEFORE the Python interpreter \
                         started - a native/OS-level failure, not an application bug. \
                         Most likely causes on Windows:\n\n\
                         1. Missing Microsoft Visual C++ Redistributable (x64):\n\
                            https://aka.ms/vs/17/release/vc_redist.x64.exe\n\n\
                         2. Antivirus/Windows Defender blocked or quarantined a file. \
                            Check Windows Security > Protection history.\n\n\
                         3. Try double-clicking the executable directly to see a live \
                            error window:\n  {program_clean}\n"
                    );
                    let _ = std::fs::write(&stderr_path, &msg);
                    error!(target: "sidecar", "engine stderr is EMPTY - process may have crashed before writing any output (broken venv, missing python.exe, or antivirus interference)");
                }
                // Don't store the dead child — let the caller know spawn failed
                return Err(SidecarError::Spawn(format!(
                    "Engine process exited immediately: {}. stderr: {}",
                    status,
                    if stderr_content.is_empty() { "(empty - likely broken venv or missing deps)" } else { stderr_content.trim() }
                )));
            }
            Err(e) => {
                warn!(target: "sidecar", "could not check engine process status: {e}");
            }
        }

        *child_opt = Some(child);
        Ok(())
    }

    /// Pick the right binary/args combo:
    ///   1. If a Tauri sidecar binary is registered for the current target, use it.
    ///   2. Otherwise, fall back to `python -m app.main` from the engine/ directory
    ///      (dev mode — assumes the developer has the venv active).
    ///   3. Otherwise, fall back to `corpusmind-engine` on PATH.
    ///
    /// Returns (program, args, working_dir). The working_dir is Some when running
    /// via `python -m app.main` (needed so Python can find the `app` package).
    fn resolve_command(&self, app: &tauri::AppHandle) -> (String, Vec<String>, Option<std::path::PathBuf>) {
        // Tauri's externalBin lookup expects the binary to be suffixed with the
        // Rust target triple of the build host.
        let target_triple = target_triple();

        // 1a. Onedir mode: the sidecar is a directory inside resources/
        //     (corpusmind-engine/corpusmind-engine.exe)
        //     This is the preferred layout — much faster to build than onefile.
        //     The resources config maps "binaries/corpusmind-engine/" → "corpusmind-engine/"
        //     so the sidecar lands at resources/corpusmind-engine/corpusmind-engine.exe
        if let Ok(resource) = app.path().resource_dir() {
            let exe_name = if cfg!(windows) { "corpusmind-engine.exe" } else { "corpusmind-engine" };
            // Primary path: resources/corpusmind-engine/corpusmind-engine.exe
            // (matches the map-form resources config)
            let candidate = resource.join("corpusmind-engine").join(exe_name);
            if candidate.exists() {
                // Strip \\?\ prefix — PyInstaller bootloader doesn't handle it
                let clean = strip_verbatim_prefix(&candidate);
                // FIX 5: Return the exe's parent dir as working_dir so spawn()
                // can set cmd.current_dir() — PyInstaller onedir needs this to
                // find _internal/. Single source of truth (was previously computed
                // in a separate branch in spawn()).
                let wd = clean.parent().map(|p| p.to_path_buf());
                info!(target: "sidecar", "found bundled sidecar (onedir): {}", clean.display());
                return (clean.to_string_lossy().into_owned(), vec![], wd);
            }
            // Fallback path: resources/binaries/corpusmind-engine/corpusmind-engine.exe
            // (matches the glob-form resources config, for backward compat)
            let candidate_glob = resource.join("binaries").join("corpusmind-engine").join(exe_name);
            if candidate_glob.exists() {
                let clean = strip_verbatim_prefix(&candidate_glob);
                let wd = clean.parent().map(|p| p.to_path_buf());
                info!(target: "sidecar", "found bundled sidecar (glob layout): {}", clean.display());
                return (clean.to_string_lossy().into_owned(), vec![], wd);
            }
        }

        // 1b. Onefile mode (legacy): the sidecar is a single binary with the
        //     target triple suffix (corpusmind-engine-x86_64-pc-windows-msvc.exe)
        if let Ok(resource) = app.path().resource_dir() {
            let candidate = resource.join(format!("corpusmind-engine-{target_triple}"));
            if candidate.exists() {
                info!(target: "sidecar", "found bundled sidecar (onefile): {}", candidate.display());
                return (candidate.to_string_lossy().into_owned(), vec![], None);
            }
        }

        // 2-6. Find the engine directory (env var, relative paths, common install locations)
        let engine_dir = std::env::var("CORPUSMIND_ENGINE_DIR").ok().map(std::path::PathBuf::from)
            .or_else(|| {
                std::env::current_exe()
                    .ok()
                    .and_then(|exe| exe.parent().map(|p| p.to_path_buf()))
                    .and_then(|p| p.parent().map(|gp| gp.join("engine")))
                    .filter(|d| d.exists())
            })
            .or_else(|| {
                std::env::current_dir()
                    .ok()
                    .and_then(|cwd| cwd.parent().map(|p| p.join("engine")))
                    .filter(|d| d.exists())
            })
            .or_else(|| {
                // Windows: check Documents\CorpusMind\engine
                // Also check OneDrive\Documents (common on Windows 10/11)
                #[cfg(windows)]
                {
                    // Try standard Documents
                    if let Ok(home) = std::env::var("USERPROFILE") {
                        let p = std::path::PathBuf::from(&home).join("Documents").join("CorpusMind").join("engine");
                        if p.exists() {
                            return Some(p);
                        }
                        // Try OneDrive Documents
                        let p2 = std::path::PathBuf::from(&home).join("OneDrive").join("Documents").join("CorpusMind").join("engine");
                        if p2.exists() {
                            return Some(p2);
                        }
                        // Try OneDrive - Personal
                        let p3 = std::path::PathBuf::from(&home).join("OneDrive - Personal").join("Documents").join("CorpusMind").join("engine");
                        if p3.exists() {
                            return Some(p3);
                        }
                    }
                    None
                }
                #[cfg(not(windows))]
                { None }
            })
            .or_else(|| {
                // macOS: check ~/Documents/CorpusMind/engine
                #[cfg(target_os = "macos")]
                {
                    std::env::var("HOME").ok()
                        .map(|home| std::path::PathBuf::from(home).join("Documents").join("CorpusMind").join("engine"))
                        .filter(|d| d.exists())
                }
                #[cfg(not(target_os = "macos"))]
                { None }
            });

        if let Some(dir) = engine_dir {
            info!(target: "sidecar", "found engine dir: {}", dir.display());
            // Try the venv first, then system python.
            let venv_python = if cfg!(windows) {
                dir.join(".venv").join("Scripts").join("python.exe")
            } else {
                dir.join(".venv").join("bin").join("python")
            };
            if venv_python.exists() {
                info!(target: "sidecar", "using venv python: {}", venv_python.display());
                return (
                    venv_python.to_string_lossy().into_owned(),
                    vec!["-m".into(), "app.main".into()],
                    Some(dir),
                );
            }

            // Windows: also try the corpusmind-engine console script
            // (installed by pip install -e . in the venv)
            #[cfg(windows)]
            {
                let console_script = dir.join(".venv").join("Scripts").join("corpusmind-engine.exe");
                if console_script.exists() {
                    info!(target: "sidecar", "using console script: {}", console_script.display());
                    return (
                        console_script.to_string_lossy().into_owned(),
                        vec![],
                        None,  // console script doesn't need a working dir
                    );
                }
            }

            // Last-resort: try `python` on PATH with the engine dir as CWD.
            // But first check if `python` actually exists.
            let python_cmd = if cfg!(windows) { "python" } else { "python3" };
            warn!(target: "sidecar", "venv python not found in {}, trying system python: {}", dir.display(), python_cmd);
            return (
                python_cmd.to_string(),
                vec!["-m".into(), "app.main".into()],
                Some(dir),
            );
        }

        // Final fallback: hope the wheel's console script is on PATH.
        warn!(target: "sidecar", "no engine dir found - trying corpusmind-engine on PATH");
        ("corpusmind-engine".into(), vec![], None)
    }

    fn wait_for_health(&self) -> Result<(), SidecarError> {
        let url = format!("http://{ENGINE_HOST}:{ENGINE_PORT}/api/v1/health");
        let start = Instant::now();

        // Use a simple blocking client — we're already on a background thread.
        // Bypass proxies for loopback traffic (corporate VPN fix from RDAT project).
        let client = reqwest::blocking::Client::builder()
            .timeout(HEALTH_POLL_INTERVAL)
            .no_proxy()
            .build()
            .map_err(|e| SidecarError::Health(e.to_string()))?;

        loop {
            // FIX 10 Step 3: Check the child is still alive on EVERY iteration,
            // not just once at t=2s in spawn(). A crash any time during the
            // health wait would otherwise go undetected for the full
            // HEALTH_TIMEOUT, silently wasting up to 30s before reporting a
            // generic, uninformative timeout with no indication anything died.
            {
                let mut child_opt = self.child.lock().unwrap();
                if let Some(child) = child_opt.as_mut() {
                    if let Ok(Some(status)) = child.try_wait() {
                        // Process died while we were waiting for it to become
                        // healthy. Read whatever it wrote to stderr (if
                        // anything) and give the same actionable treatment as
                        // an immediate crash, instead of a bare timeout.
                        // Clear the dead child first, then drop the lock before
                        // taking the stderr_log_path lock (avoid lock-ordering).
                        *child_opt = None;
                        drop(child_opt);
                        let stderr_content = self
                            .stderr_log_path
                            .lock()
                            .unwrap()
                            .as_ref()
                            .and_then(|p| std::fs::read_to_string(p).ok())
                            .unwrap_or_default();
                        let detail = if stderr_content.trim().is_empty() {
                            "stderr was empty - the process produced no output before dying. \
                             This is consistent with a native/OS-level crash (missing VC++ \
                             Redistributable, or antivirus interference) that happened after \
                             the initial launch succeeded - for example during a delayed DLL load."
                                .to_string()
                        } else {
                            format!("stderr:\n{}", stderr_content.trim())
                        };
                        error!(
                            target: "sidecar",
                            "engine process died at {:?} while waiting for health: {status}",
                            start.elapsed()
                        );
                        return Err(SidecarError::Health(format!(
                            "engine process exited unexpectedly (status: {status}) after {:?} - {detail}",
                            start.elapsed()
                        )));
                    }
                }
            }

            if start.elapsed() > HEALTH_TIMEOUT {
                // The process is still alive (per the check above) but never
                // became healthy within the timeout — a genuine hang, not a
                // crash. Distinguish this clearly so the user isn't told to
                // look for a crash that didn't happen.
                return Err(SidecarError::Timeout(HEALTH_TIMEOUT));
            }
            match client.get(&url).send() {
                Ok(r) if r.status().is_success() => {
                    info!(target: "sidecar", "engine healthy after {:?}", start.elapsed());
                    // v1.2.12 (rc6): flip the session health flag so
                    // ensure_engine treats later probe failures as a
                    // died/wedged engine (grace + restart), not a booting one.
                    self.was_healthy.store(true, Ordering::Relaxed);
                    return Ok(());
                }
                Ok(r) => warn!(target: "sidecar", "health check returned {}", r.status()),
                Err(e) => warn!(target: "sidecar", "health check failed: {e}"),
            }
            std::thread::sleep(HEALTH_POLL_INTERVAL);
        }
    }

    /// Kill the child process if it's still running. Called on app exit.
    /// We use `kill` rather than graceful shutdown because the engine is a
    /// child process — when the parent (Tauri) exits, the OS will reap it,
    /// but we want to be explicit to avoid orphaned processes (§3.4).
    fn shutdown(&self) {
        let mut child_opt = self.child.lock().unwrap();
        if let Some(mut child) = child_opt.take() {
            // Force-kill the child. std::process::Child::kill() is
            // cross-platform — SIGKILL on Unix, TerminateProcess on
            // Windows — so no cfg gates are needed.
            let _ = child.kill();
            let _ = child.wait();
            info!(target: "sidecar", "engine sidecar shut down");
        }
    }
}

impl Drop for EngineSidecar {
    fn drop(&mut self) {
        self.shutdown();
    }
}

#[tauri::command]
async fn engine_health() -> Result<String, String> {
    // Async health check the webview can call to verify the sidecar is up.
    // Uses async reqwest to avoid blocking the Tauri async runtime.
    let url = format!("http://{ENGINE_HOST}:{ENGINE_PORT}/api/v1/health");
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(5))
        .no_proxy()
        .build()
        .map_err(|e| e.to_string())?;
    let r = client.get(&url).send().await.map_err(|e| e.to_string())?;
    let body = r.text().await.map_err(|e| e.to_string())?;
    Ok(body)
}

#[tauri::command]
fn sidecar_status(app: tauri::AppHandle) -> String {
    // Diagnostic command — returns what the sidecar resolver would pick.
    let sidecar: State<EngineSidecar> = app.state();
    let (program, args, working_dir) = sidecar.resolve_command(&app);
    let wd_str = working_dir
        .map(|d| d.display().to_string())
        .unwrap_or_else(|| "(none)".to_string());
    format!(
        "program: {}\nargs: {}\nworking_dir: {}",
        program,
        args.join(" "),
        wd_str
    )
}

/// Check if Ollama is running by trying to reach its /api/tags endpoint
/// directly from Rust (bypassing any proxy/VPN that might intercept
/// loopback traffic). This is the #1 fix for "Ollama not detected" on
/// Windows machines with corporate VPN/security software.
///
/// Tries 3 URLs in order (matching the RDAT project's pattern):
///   1. http://127.0.0.1:11434/api/tags (IPv4 explicit — most reliable)
///   2. http://localhost:11434/api/tags (fallback)
///   3. OLLAMA_HOST env var (if set)
#[tauri::command]
async fn ollama_health() -> String {
    let mut urls = vec![
        "http://127.0.0.1:11434/api/tags".to_string(),
        "http://localhost:11434/api/tags".to_string(),
    ];

    // Also check OLLAMA_HOST env var
    if let Ok(host) = std::env::var("OLLAMA_HOST") {
        let normalized = if host.starts_with("http://") || host.starts_with("https://") {
            host
        } else if host.contains(':') {
            format!("http://{}", host)
        } else {
            format!("http://{}:11434", host)
        };
        let url = format!("{}/api/tags", normalized);
        if !urls.contains(&url) {
            urls.insert(0, url);
        }
    }

    let client = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(5))
        .build();

    match client {
        Ok(c) => {
            for url in &urls {
                match c.get(url).send().await {
                    Ok(r) if r.status().is_success() => {
                        info!(target: "ollama", "ollama healthy via: {}", url);
                        return serde_json::json!({
                            "healthy": true,
                            "url": url,
                            "message": "Ollama is running"
                        }).to_string();
                    }
                    Ok(r) => {
                        warn!(target: "ollama", "ollama {} returned: {}", url, r.status());
                    }
                    Err(e) => {
                        warn!(target: "ollama", "ollama {} failed: {}", url, e);
                    }
                }
            }
            serde_json::json!({
                "healthy": false,
                "url": null,
                "message": "Ollama is not running. Start it with `ollama serve`."
            }).to_string()
        }
        Err(e) => {
            serde_json::json!({
                "healthy": false,
                "url": null,
                "message": format!("Failed to create HTTP client: {}", e)
            }).to_string()
        }
    }
}

// v1.2.12 (rc6 field reports: "engine keeps resetting at startup" + the
// classroom toggle still resetting the engine on slow machines): the old
// ensure_engine answered a SINGLE failed 3s probe with a full engine restart.
// On a machine where the sidecar boots for 10-60 s (PyInstaller one-file
// extraction + real-time antivirus) every early webview request failed, so
// the shell killed and respawned the BOOTING engine — resetting its startup
// progress, killing any classroom session the restart had just spawned, and
// repeating as long as requests kept failing. The constants below give the
// state machine honest budgets instead:
//   - a child that exists but has never answered health is BOOTING: wait for
//     it (the shell's own boot budget, HEALTH_TIMEOUT, is 120 s — 60 s here
//     keeps the self-heal strictly inside that envelope),
//   - an engine that WAS healthy this session gets one short grace re-probe
//     before any restart (a busy event loop can outrun a single probe),
//   - only a genuinely exited/gone child restarts immediately.
const ENSURE_BOOT_WAIT: Duration = Duration::from_secs(60);
const ENSURE_BOOT_POLL: Duration = Duration::from_millis(500);
const ENSURE_WEDGE_GRACE: Duration = Duration::from_secs(2);

/// Probe the engine and self-heal ONLY genuinely dead engines (v1.2.5).
/// Callable from the webview whenever a request fails at the connection
/// level ("error sending request"): boot races (the webview is interactive
/// while the sidecar is still extracting/booting) and mid-session deaths
/// both heal here, on every platform, without user intervention.
///
/// v1.2.12 (rc6) state machine — never kill a live engine on a failed probe:
///   1. health OK → remember the session saw a healthy engine, return.
///   2. child process gone/none → full restart (restart_engine serializes
///      and re-checks health first, so exactly one restart runs).
///   3. child alive + was healthy this session → transient stall most
///      likely: one grace re-probe, restart only if STILL unreachable.
///   4. child alive + never healthy → the engine is BOOTING: poll up to
///      ENSURE_BOOT_WAIT and let the request retry land on the warm engine.
/// Reuses the full restart path (shutdown → spawn → wait_for_health →
/// diagnostics) so the result carries the same fields as restart_engine.
#[tauri::command]
async fn ensure_engine(app: tauri::AppHandle) -> String {
    let health_url = format!("http://{ENGINE_HOST}:{ENGINE_PORT}/api/v1/health");
    let probe = reqwest::Client::builder()
        .timeout(Duration::from_secs(3))
        .no_proxy()
        .build();
    let client = match probe {
        Ok(c) => c,
        // No HTTP client at all (TLS init failure): fall back to the full
        // restart path, whose own diagnostics speak for this state.
        Err(_) => return restart_engine(app).await,
    };

    let sidecar: State<EngineSidecar> = app.state();
    let started = Instant::now();
    let mut gave_grace = false;
    loop {
        if let Ok(r) = client.get(&health_url).send().await {
            if r.status().is_success() {
                sidecar.was_healthy.store(true, Ordering::Relaxed);
                return serde_json::json!({
                    "restarted": false,
                    "engine_running": true,
                    "message": "Engine is healthy"
                })
                .to_string();
            }
        }

        // The probe failed. Decide WAIT vs RESTART from process liveness,
        // never from the probe alone. (restart_engine takes a CLONE: the
        // `sidecar` state below borrows `app` for the whole loop.)
        if !sidecar.child_alive() {
            info!(target: "sidecar", "ensure_engine: engine process is gone - restarting");
            return restart_engine(app.clone()).await;
        }

        if sidecar.was_healthy.load(Ordering::Relaxed) {
            // Healthy earlier this session: a single failed probe is usually
            // a transient stall (busy loop, slow disk burst). One grace
            // re-probe, then treat it as genuinely wedged/dead.
            if !gave_grace {
                gave_grace = true;
                tokio::time::sleep(ENSURE_WEDGE_GRACE).await;
                continue;
            }
            info!(target: "sidecar", "ensure_engine: engine unreachable past grace window - restarting");
            return restart_engine(app.clone()).await;
        }

        // Child alive, never healthy: BOOTING. Wait for it instead of
        // resetting its startup (the rc6 field report: every early request
        // used to respawn the engine, which read as "engine keeps resetting").
        if started.elapsed() > ENSURE_BOOT_WAIT {
            warn!(
                target: "sidecar",
                "ensure_engine: engine still booting after {:?} - giving up without restarting",
                started.elapsed()
            );
            return serde_json::json!({
                "restarted": false,
                "engine_running": false,
                "message": "The engine process is running but has not finished starting yet. Give it a few more seconds; if it never comes up, check Settings → System for the engine logs."
            })
            .to_string();
        }
        tokio::time::sleep(ENSURE_BOOT_POLL).await;
    }
}

/// Restart the engine sidecar — callable from the UI "Recheck" button (and
/// by ensure_engine when the engine is genuinely gone or wedged).
///
/// v1.2.12 (rc6): the WHOLE restart — health double-check, shutdown, spawn,
/// health wait — runs inside ONE blocking task serialized by restart_lock.
/// Racing callers (several failed webview requests during the same boot
/// window used to each kill the previous caller's fresh engine — the
/// "engine keeps resetting" storm) queue on the lock, re-probe health once
/// they hold it, and find the engine the first caller just started:
/// exactly one restart, ever.
enum RestartOutcome {
    /// Double-check found a healthy engine (another caller fixed it first).
    AlreadyHealthy,
    /// shutdown + spawn + health-wait all succeeded.
    Restarted,
    /// spawn() could not launch a new engine.
    SpawnFailed(SidecarError),
    /// The new engine died mid-wait or never became healthy.
    Unhealthy(SidecarError),
}

#[tauri::command]
async fn restart_engine(app: tauri::AppHandle) -> String {
    let handle = app.clone();
    let outcome = tauri::async_runtime::spawn_blocking(move || {
        let sidecar = handle.state::<EngineSidecar>();
        let _guard = sidecar.restart_lock.lock().unwrap();

        // Double-check under the lock: a queued caller usually arrives here
        // AFTER the first caller's engine is already up. Never kill a
        // healthy engine (a restart also flushes the warm bge-m3 embedding
        // model — the same reason the macOS Reopen handler avoids
        // needless restarts).
        if let Ok(c) = reqwest::blocking::Client::builder()
            .timeout(Duration::from_secs(2))
            .no_proxy()
            .build()
        {
            if let Ok(r) = c
                .get(format!("http://{ENGINE_HOST}:{ENGINE_PORT}/api/v1/health"))
                .send()
            {
                if r.status().is_success() {
                    sidecar.was_healthy.store(true, Ordering::Relaxed);
                    return RestartOutcome::AlreadyHealthy;
                }
            }
        }

        // Shut down existing engine
        sidecar.shutdown();

        // Small delay to let the port free up
        std::thread::sleep(Duration::from_millis(500));

        // Spawn the new engine and wait for health — both blocking, both
        // under the lock, so a restart is atomic from the webview's view.
        match sidecar.spawn(&handle) {
            Ok(()) => match sidecar.wait_for_health() {
                Ok(()) => RestartOutcome::Restarted,
                Err(e) => RestartOutcome::Unhealthy(e),
            },
            Err(e) => RestartOutcome::SpawnFailed(e),
        }
    })
    .await;

    match outcome {
        Ok(RestartOutcome::AlreadyHealthy) => serde_json::json!({
            "ok": true,
            "engine_running": true,
            "message": "Engine is already running"
        })
        .to_string(),
        Ok(RestartOutcome::Restarted) => serde_json::json!({
            "ok": true,
            "engine_running": true,
            "message": "Engine restarted successfully"
        })
        .to_string(),
        // FIX 10 Step 4: Surface the died-mid-wait detail in the
        // Recheck button's returned message, and write to stderr log.
        Ok(RestartOutcome::Unhealthy(SidecarError::Health(msg))) => {
            if let Ok(log_dir) = app.path().app_log_dir() {
                let _ = std::fs::write(
                    log_dir.join("engine.stderr.log"),
                    format!("CorpusMind engine died while starting up.\n\n{msg}\n"),
                );
            }
            serde_json::json!({
                "ok": false,
                "engine_running": false,
                "message": format!("Engine started but died during health check: {msg}")
            })
            .to_string()
        }
        Ok(RestartOutcome::Unhealthy(e)) => serde_json::json!({
            "ok": false,
            "engine_running": false,
            "message": format!("Engine started but health check failed: {}", e)
        })
        .to_string(),
        Ok(RestartOutcome::SpawnFailed(e)) => {
            // Return diagnostic info about what was tried
            let sidecar: State<EngineSidecar> = app.state();
            // FIX 9: Tailor the hint to which resolution branch was used.
            // The dev-venv hint is only useful when running `python -m app.main`
            // from Documents\CorpusMind\engine\. For the bundled sidecar exe
            // (the common case for installed users), the hint should point at
            // VC++ Redistributable + antivirus — matching Fix 1's guidance.
            let (program, args, wd) = sidecar.resolve_command(&app);
            let is_bundled = program.ends_with("corpusmind-engine.exe")
                || program.ends_with("corpusmind-engine");
            let hint = if is_bundled {
                "The bundled engine executable failed to launch. Most common causes on Windows:\n\
                 1. Missing Microsoft Visual C++ Redistributable (x64): https://aka.ms/vs/17/release/vc_redist.x64.exe\n\
                 2. Windows Defender quarantined a file - check Protection history.\n\
                 3. Try double-clicking the executable directly to see the live error."
            } else {
                "Make sure the engine venv exists at Documents\\CorpusMind\\engine\\.venv"
            };
            serde_json::json!({
                "ok": false,
                "engine_running": false,
                "message": format!("Failed to spawn engine: {}", e),
                "diagnostics": {
                    "program": program,
                    "args": args.join(" "),
                    "working_dir": wd.map(|d| d.display().to_string()).unwrap_or_else(|| "(none)".to_string()),
                    "hint": hint
                }
            })
            .to_string()
        }
        Err(e) => serde_json::json!({
            "ok": false,
            "engine_running": false,
            "message": format!("Health check task panicked: {}", e)
        })
        .to_string(),
    }
}

/// Restart Ollama — callable from the UI "Recheck" button.
#[tauri::command]
async fn restart_ollama(app: tauri::AppHandle) -> String {
    let ollama: State<OllamaManager> = app.state();

    // Shut down any existing Ollama we started
    ollama.shutdown();
    std::thread::sleep(Duration::from_millis(500));

    // Try to start Ollama
    match ollama.start() {
        Ok(_) => {
            // Wait for ready in a blocking thread
            let handle = app.clone();
            let _ = tauri::async_runtime::spawn_blocking(move || {
                let ollama_ref = handle.state::<OllamaManager>();
                ollama_ref.wait_for_ready();
            }).await;

            // Check if it's actually running now
            let client = reqwest::Client::builder()
                .no_proxy()
                .timeout(Duration::from_secs(3))
                .build();
            let running = match client {
                Ok(c) => c.get("http://127.0.0.1:11434/api/tags").send().await
                    .map(|r| r.status().is_success())
                    .unwrap_or(false),
                Err(_) => false,
            };

            let path = OllamaManager::find_ollama().unwrap_or_else(|| "not found".to_string());
            serde_json::json!({
                "ok": running,
                "ollama_running": running,
                "ollama_path": path,
                "message": if running { "Ollama started successfully" } else { "Ollama found but failed to start. Check if ollama.exe is accessible." }
            }).to_string()
        }
        Err(e) => {
            let path = OllamaManager::find_ollama().unwrap_or_else(|| "not found".to_string());
            serde_json::json!({
                "ok": false,
                "ollama_running": false,
                "ollama_path": path,
                "message": format!("Failed to start Ollama: {}", e),
                "hint": "Install Ollama from https://ollama.com and make sure it's on your PATH."
            }).to_string()
        }
    }
}

/// Check LM Studio health — callable from the UI "Recheck" button.
/// LM Studio is a GUI app with no CLI, so unlike Ollama we can't auto-start
/// it. This command just does a fresh health probe and returns the result.
/// The UI uses this to refresh the status badge after the user manually
/// starts LM Studio.
#[tauri::command]
async fn check_lmstudio() -> String {
    let client = match reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(5))
        .build()
    {
        Ok(c) => c,
        Err(e) => {
            return serde_json::json!({
                "ok": false,
                "lmstudio_running": false,
                "message": format!("Failed to create HTTP client: {}", e)
            }).to_string();
        }
    };

    let urls = vec![
        "http://127.0.0.1:1234/v1/models",
        "http://localhost:1234/v1/models",
    ];

    for url in &urls {
        match client.get(*url).send().await {
            Ok(r) if r.status().is_success() => {
                info!(target: "lmstudio", "LM Studio healthy via: {}", url);
                return serde_json::json!({
                    "ok": true,
                    "lmstudio_running": true,
                    "url": url,
                    "message": "LM Studio is running"
                }).to_string();
            }
            Ok(r) => {
                warn!(target: "lmstudio", "{} returned: {}", url, r.status());
            }
            Err(e) => {
                let msg = if e.is_connect() { "Connection refused" } else { "Timeout/Network error" };
                warn!(target: "lmstudio", "{} failed: {}", url, msg);
            }
        }
    }

    serde_json::json!({
        "ok": false,
        "lmstudio_running": false,
        "message": "LM Studio is not running. Start the LM Studio desktop app and enable the local server (Developer → Start Local Server)."
    }).to_string()
}

/// Open a native file picker dialog to select a local model file (.gguf).
/// Returns the selected file path, or null if the user cancelled.
///
/// This is used by the Settings → Model Providers → Ollama → Import from file
/// flow so the user doesn't have to type the full path manually. The selected
/// path is passed to the engine's /api/v1/ollama/import endpoint, which calls
/// `ollama create <name> -f <path>` to register the model.
#[tauri::command]
async fn pick_model_file(app: tauri::AppHandle) -> String {
    use tauri_plugin_dialog::DialogExt;

    let result = app.dialog()
        .file()
        .add_filter("GGUF model files", &["gguf"])
        .add_filter("All files", &["*"])
        .blocking_pick_file();

    match result {
        Some(file_path) => {
            let path_str = file_path.to_string();
            info!(target: "dialog", "picked model file: {}", path_str);
            serde_json::json!({
                "ok": true,
                "path": path_str,
                "message": "File selected"
            }).to_string()
        }
        None => {
            serde_json::json!({
                "ok": false,
                "path": null,
                "message": "No file selected (user cancelled)"
            }).to_string()
        }
    }
}

/// Open a native file picker dialog to select multiple corpus text files.
/// Returns the selected file paths, or an empty list if the user cancelled.
///
/// Supports all common text file formats: .txt, .md, .csv, .tsv, .html, .htm,
/// .xml, .docx, .pdf, .json, .rtf, .log, .srt, .sub.
#[tauri::command]
async fn pick_corpus_files(app: tauri::AppHandle) -> String {
    use tauri_plugin_dialog::DialogExt;

    let result = app.dialog()
        .file()
        // v2.0.3: filter list aligned with what the engine can actually
        // parse (ingestion/parsing.py SUPPORTED_FORMATS + the new .rtf
        // support). .tsv/.json/.log/.srt/.sub were advertised here but
        // never parseable by the engine — selecting them only produced a
        // confusing 400 at upload time.
        // v2.0.3 rebuild: "All files" FIRST — the first filter is the
        // dialog's default selection, so the old order opened the picker
        // with "Text files" active and greyed out .rtf/.docx/.pdf until the
        // user switched the dropdown manually.
        .add_filter("All files", &["*"])
        .add_filter("Text files", &["txt", "md", "csv"])
        .add_filter("Documents", &["docx", "pdf", "rtf"])
        .add_filter("Web & markup", &["html", "htm", "xml"])
        .blocking_pick_files();

    match result {
        Some(paths) => {
            let path_strs: Vec<String> = paths.iter().map(|p| p.to_string()).collect();
            info!(target: "dialog", "picked {} corpus files", path_strs.len());
            // v1.2.14 (F0-1): register the picks so upload_corpus_files
            // can validate them against this set. Entries expire after
            // 10 minutes (see PICK_TTL above).
            register_picked(&path_strs);
            serde_json::json!({
                "ok": true,
                "paths": path_strs,
                "count": path_strs.len(),
                "message": format!("{} file(s) selected", path_strs.len())
            }).to_string()
        }
        None => {
            serde_json::json!({
                "ok": false,
                "paths": [],
                "count": 0,
                "message": "No files selected (user cancelled)"
            }).to_string()
        }
    }
}

// v2.0.3 rebuild: drag-and-dropped paths are registered in Rust itself.
// The first rebuild populated the registry from the webview via a
// JS-callable command; the post-2.0.3 hardening removed that surface — any
// script in the webview could have called it to add arbitrary paths (e.g.
// `~/.ssh/id_rsa`) to the allowlist, defeating F0-1. The dialog runs in
// Rust with a user gesture; a webview event does NOT carry the same trust.
// Registration now happens in the native `WebviewEvent::DragDrop` hook in
// run(), which sees the OS drop before any upload command can run.

// ─── Corpus file upload (per-file, memory-bounded) ─────────────────
// v2.0.3 fix for the 1.6 GB "Invalid array length" upload failure:
//
// The webview-side path (drag-drop / HTML file input → @tauri-apps/plugin-
// http) crashed on large bodies because plugin-http <= 2.8 built a per-byte
// JS array (`Array.from(new Uint8Array(buffer))`), which throws
// `RangeError: Invalid array length` once the body reaches ~400 MB. That
// plugin is now bumped to 2.10 (raw-bytes IPC, no per-byte array), which
// alone removes the crash.
//
// This Rust command (the native-picker path) had its own scaling problems:
// it read ALL selected files into ONE multipart request — a 1.6 GB corpus
// meant 1.6 GB of webview-process RAM, ONE 5-minute deadline for the whole
// batch (the engine tags+parses synchronously, so the batch could never
// finish in time), and one bad file aborting everything with an opaque
// error. It is now ONE POST PER FILE:
//   - peak memory = the largest single file
//   - the per-request deadline scales with the file size
//   - a bad file fails alone; every other file still lands
//   - progress is emitted as `corpus-upload-progress` events so the UI
//     can show "file 12/200: report.rtf" during long ingests

/// The engine rejects any single file above 50 MB (api/corpora.py
/// MAX_UPLOAD_SIZE). Enforce it client-side so the user gets a per-file,
/// actionable message instead of an HTTP 413 mid-batch.
const ENGINE_MAX_FILE_BYTES: u64 = 50 * 1024 * 1024;

/// Progress payload for the `corpus-upload-progress` event.
#[derive(Clone, serde::Serialize)]
struct UploadProgress {
    done: usize,
    total: usize,
    uploaded: usize,
    failed: usize,
    current_file: String,
}

/// Pick a per-file HTTP deadline from the file size. The engine ingests
/// synchronously (clean → tokenize → tag → parse). Measured single-core
/// throughput on a 1-CPU / 4 GB sandbox (spaCy 3.8, en_core_web_sm, ner
/// disabled): ~21 KB/s of text (~3.6-3.7k tokens/s) for BOTH a 1 MB and a
/// 5 MB document — the older "5-15k tokens/s" note and its 8 s/MB budget
/// (~125 KB/s) were optimistic by roughly an order of magnitude, so a
/// multi-MB document hit the client deadline while the engine was still
/// working (now that chunking makes multi-MB ingests possible at all).
/// Budget: 120 s base (engine head-room + small files) + 150 s per MB —
/// a deliberate 3x margin below the measured ~50 s/MB for slower disks,
/// real-time antivirus scans, and older CPUs — capped at 3600 s so a stuck
/// request still fails within an hour. Numbers are environment-specific:
/// re-measure before treating them as constants.
fn per_file_timeout(size_bytes: u64) -> Duration {
    let mb = size_bytes / (1024 * 1024);
    let secs = 120u64.saturating_add(150u64.saturating_mul(mb)).min(3600);
    Duration::from_secs(secs)
}

// ─── Folder ingestion (post-2.0.4) ─────────────────────────────────────────────
// Field request: "enable uploading all files from folders and subfolders at
// once". Three surfaces feed the same upload command — the folder picker
// (below), a folder dropped onto the dropzone (the WebviewEvent::DragDrop
// hook in run()), and any directory path that reaches upload_corpus_files.
// All three expand through walk_supported_files so the per-file upload loop
// (progress events, 50 MB cap, per-file errors) stays the single path.

/// File extensions the engine can actually parse — mirrors
/// engine/ingestion/parsing.py SUPPORTED_FORMATS exactly. Keep in lockstep:
/// the v2.0.3 picker review removed .tsv/.json/.log/.srt/.sub from the
/// dialog filters because the engine 400s on them; the same set governs the
/// folder walk so users never see those confusing 400s from a folder pick.
const SUPPORTED_CORPUS_EXTS: &[&str] = &[
    "txt", "md", "csv", "docx", "pdf", "rtf", "html", "htm", "xml",
];

/// Directories never descended into during a folder walk. Hidden entries
/// (leading '.') are already skipped by name; these are the undotted noise
/// dirs that show up on Windows USB sticks and in project trees.
const SKIP_DIR_NAMES: &[&str] = &[
    "node_modules",
    "__pycache__",
    "$RECYCLE.BIN",
    "System Volume Information",
];

/// Depth cap for the folder walk: deep enough for any sane corpus tree, low
/// enough that a symlink/junction loop cannot hang the walk.
const FOLDER_WALK_MAX_DEPTH: usize = 12;

/// File-count cap for the folder walk — a hard stop so picking a home
/// directory cannot freeze the dialog thread or mint a 10k-line batch the
/// user did not mean to upload.
const FOLDER_WALK_MAX_FILES: usize = 10_000;

/// Recursively collect files under `dir` whose extension the engine can
/// parse, sorted for a stable upload order. Symlinked directories are not
/// followed (DirEntry::file_type reports the link itself, and the depth cap
/// backstops any junction behavior); symlinked files are skipped the same
/// way — a corpus tree is plain files.
fn walk_supported_files(dir: &std::path::Path) -> Result<Vec<PathBuf>, String> {
    let mut out: Vec<PathBuf> = Vec::new();
    walk_supported_files_inner(dir, 0, &mut out)?;
    out.sort();
    Ok(out)
}

fn walk_supported_files_inner(
    dir: &std::path::Path,
    depth: usize,
    out: &mut Vec<PathBuf>,
) -> Result<(), String> {
    if depth > FOLDER_WALK_MAX_DEPTH {
        // Prune deep branches silently — the depth cap is a loop guard, not
        // a user-facing limit.
        return Ok(());
    }
    let entries = std::fs::read_dir(dir)
        .map_err(|e| format!("cannot read folder '{}': {}", dir.display(), e))?;
    for entry in entries {
        let entry = match entry {
            Ok(e) => e,
            Err(_) => continue, // unreadable entry — skip, do not abort the walk
        };
        let name = entry.file_name().to_string_lossy().into_owned();
        if name.starts_with('.')
            || SKIP_DIR_NAMES.iter().any(|s| name.eq_ignore_ascii_case(s))
        {
            continue;
        }
        let path = entry.path();
        let file_type = match entry.file_type() {
            Ok(t) => t,
            Err(_) => continue,
        };
        if file_type.is_dir() {
            walk_supported_files_inner(&path, depth + 1, out)?;
        } else if file_type.is_file() {
            let ext = path
                .extension()
                .map(|e| e.to_string_lossy().to_lowercase())
                .unwrap_or_default();
            if SUPPORTED_CORPUS_EXTS.contains(&ext.as_str()) {
                out.push(path);
                if out.len() >= FOLDER_WALK_MAX_FILES {
                    return Err(format!(
                        "folder contains more than {} supported files — pick subfolders instead",
                        FOLDER_WALK_MAX_FILES
                    ));
                }
            }
        }
    }
    Ok(())
}

/// Open a native FOLDER picker and expand it into every supported corpus
/// file it contains, recursively (subfolders included). Returns the FILE
/// paths so the UI can show a true count, and registers both the folder and
/// its files with the recent-picks allowlist (F0-1) so upload_corpus_files
/// accepts them.
#[tauri::command]
async fn pick_corpus_folder(app: tauri::AppHandle) -> String {
    use tauri_plugin_dialog::DialogExt;

    let result = app.dialog().file().blocking_pick_folder();

    match result {
        Some(dir) => {
            let dir_str = dir.to_string();
            match walk_supported_files(std::path::Path::new(&dir_str)) {
                Ok(files) if files.is_empty() => {
                    warn!(target: "dialog", "picked folder '{}' has no supported corpus files", dir_str);
                    serde_json::json!({
                        "ok": false,
                        "paths": [],
                        "count": 0,
                        "message": "No supported corpus files (.txt, .md, .csv, .docx, .pdf, .rtf, .html, .xml) found in this folder or its subfolders"
                    }).to_string()
                }
                Ok(files) => {
                    let path_strs: Vec<String> = files
                        .iter()
                        .map(|p| p.to_string_lossy().into_owned())
                        .collect();
                    let count = path_strs.len();
                    info!(target: "dialog", "picked folder '{}': {} supported file(s)", dir_str, count);
                    // Register the folder itself too: upload_corpus_files
                    // expands directories it receives, and the expansion
                    // re-validates every child against this registry.
                    let mut to_register = vec![dir_str.clone()];
                    to_register.extend(path_strs.clone());
                    register_picked(&to_register);
                    serde_json::json!({
                        "ok": true,
                        "paths": path_strs,
                        "count": count,
                        "message": format!("{} file(s) found in folder", count)
                    }).to_string()
                }
                Err(reason) => {
                    warn!(target: "dialog", "folder walk for '{}' failed: {}", dir_str, reason);
                    serde_json::json!({
                        "ok": false,
                        "paths": [],
                        "count": 0,
                        "message": reason
                    }).to_string()
                }
            }
        }
        None => serde_json::json!({
            "ok": false,
            "paths": [],
            "count": 0,
            "message": "No folder selected (user cancelled)"
        }).to_string(),
    }
}

/// Upload one or more corpus files to the engine, one POST per file.
/// Reads each file from disk (by path, from the native file picker) and
/// POSTs it as multipart/form-data to the engine's /corpora/{cid}/documents
/// endpoint. Emits `corpus-upload-progress` events. Returns an aggregate:
/// {ok, body: combined Document[] JSON, files_uploaded, files_selected,
///  errors: per-file failures, skipped: files not attempted (with reason)}.
#[tauri::command]
async fn upload_corpus_files(
    app: tauri::AppHandle,
    cid: String,
    paths: Vec<String>,
    language: Option<String>,
) -> String {
    use tauri::Emitter;

    let url = format!(
        "http://{}:{}/api/v1/corpora/{}/documents",
        ENGINE_HOST, ENGINE_PORT, cid
    );

    // Validate + stat every path BEFORE reading anything, so oversized or
    // unreadable files are reported up front instead of failing mid-batch.
    struct Prepared {
        path: PathBuf,
        filename: String,
        size: u64,
    }
    let mut prepared: Vec<Prepared> = Vec::new();
    let mut errors: Vec<String> = Vec::new();
    let mut skipped: Vec<String> = Vec::new();

    // Phase 1 — validate + expand. post-2.0.4: a picked or dropped DIRECTORY is
    // walked recursively (subfolders included) and every supported file it
    // contains joins the batch. Each expanded child is re-validated against
    // the recent-picks registry — the walk never turns a picked folder into
    // a license to read arbitrary files, and the sensitive-path denylist
    // still gates every child.
    let mut expanded: Vec<PathBuf> = Vec::new();
    let mut seen_keys: std::collections::HashSet<PathBuf> = std::collections::HashSet::new();

    for path_str in &paths {
        // v1.2.14 (F0-1): validate every path against the recent-picks
        // registry before reading. Rejects arbitrary path reads that
        // could exfiltrate ~/.ssh/id_rsa or /etc/passwd into the corpus
        // DB via a webview-compromised caller.
        let validated = match validate_upload_path(path_str) {
            Ok(p) => p,
            Err(reason) => {
                warn!(target: "upload", "rejected path: {}", reason);
                errors.push(reason);
                continue;
            }
        };
        if validated.is_dir() {
            match walk_supported_files(&validated) {
                Ok(files) => {
                    if files.is_empty() {
                        skipped.push(format!(
                            "'{}': no supported corpus files found in this folder",
                            path_str
                        ));
                    }
                    for file in files {
                        let file_str = file.to_string_lossy().into_owned();
                        match validate_upload_path(&file_str) {
                            Ok(child) => {
                                if seen_keys.insert(registry_key(&child)) {
                                    expanded.push(child);
                                }
                            }
                            Err(reason) => {
                                warn!(target: "upload", "rejected folder child: {}", reason);
                                errors.push(reason);
                            }
                        }
                    }
                }
                Err(reason) => {
                    errors.push(format!("Skipped folder '{}': {}", path_str, reason));
                }
            }
            continue;
        }
        if seen_keys.insert(registry_key(&validated)) {
            expanded.push(validated);
        }
    }

    for validated in expanded {
        let filename = validated
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_else(|| "file".to_string());

        let size = match tokio::fs::metadata(&validated).await {
            Ok(m) => m.len(),
            Err(e) => {
                let msg = format!("Skipped '{}': cannot read file info ({})", filename, e);
                error!(target: "upload", "{}", msg);
                errors.push(msg);
                continue;
            }
        };
        if size == 0 {
            skipped.push(format!("'{}' is empty", filename));
            info!(target: "upload", "skipped empty file: {}", filename);
            continue;
        }
        if size > ENGINE_MAX_FILE_BYTES {
            skipped.push(format!(
                "'{}' is {} MB — over the engine's 50 MB per-file limit. Convert large RTF files to TXT first (the Convert to TXT action in the uploader).",
                filename,
                (size + 1024 * 1024 - 1) / (1024 * 1024)
            ));
            warn!(target: "upload", "skipped oversized file: {} ({} bytes)", filename, size);
            continue;
        }
        prepared.push(Prepared { path: validated, filename, size });
    }

    let total = prepared.len();
    let no_eligible_error = if errors.is_empty() {
        "No eligible files to upload".to_string()
    } else {
        errors.join("; ")
    };
    if total == 0 {
        return serde_json::json!({
            "ok": false,
            "error": no_eligible_error,
            "files_uploaded": 0,
            "files_selected": paths.len(),
            "errors": errors,
            "skipped": skipped,
        }).to_string();
    }

    info!(target: "upload", "uploading {} file(s) (one request each) to {}", total, url);

    let client = match reqwest::Client::builder().no_proxy().build() {
        Ok(c) => c,
        Err(e) => {
            return serde_json::json!({
                "ok": false,
                "error": format!("Failed to create HTTP client: {}", e),
                "files_uploaded": 0,
                "files_selected": paths.len(),
                "errors": errors,
                "skipped": skipped,
            }).to_string();
        }
    };

    // Combined engine responses: each successful POST returns a JSON array
    // of Document objects; we splice them into one array for the caller.
    let mut docs_parts: Vec<String> = Vec::new();
    let mut uploaded = 0usize;

    for (i, p) in prepared.iter().enumerate() {
        let _ = app.emit(
            "corpus-upload-progress",
            UploadProgress {
                done: i,
                total,
                uploaded,
                failed: errors.len(),
                current_file: p.filename.clone(),
            },
        );

        let bytes = match tokio::fs::read(&p.path).await {
            Ok(b) => b,
            Err(e) => {
                let msg = format!("Failed to read '{}': {}", p.filename, e);
                error!(target: "upload", "{}", msg);
                errors.push(msg);
                continue;
            }
        };

        let mut form = reqwest::multipart::Form::new();
        if let Some(lang) = &language {
            form = form.text("language", lang.clone());
        }
        let part = reqwest::multipart::Part::bytes(bytes)
            .file_name(p.filename.clone())
            .mime_str("application/octet-stream")
            .unwrap_or_else(|_| reqwest::multipart::Part::bytes(vec![]));
        form = form.part("files", part);

        let timeout = per_file_timeout(p.size);
        match client
            .post(&url)
            .timeout(timeout)
            .multipart(form)
            .send()
            .await
        {
            Ok(resp) => {
                let status = resp.status();
                let body = resp.text().await.unwrap_or_default();
                if status.is_success() {
                    info!(target: "upload", "ingested: {} ({} bytes)", p.filename, p.size);
                    // The engine returns a JSON array; strip the outer
                    // brackets so all files' results splice into one array.
                    let trimmed = body.trim();
                    let inner = trimmed
                        .strip_prefix('[')
                        .and_then(|s| s.strip_suffix(']'))
                        .unwrap_or(trimmed);
                    if !inner.trim().is_empty() {
                        docs_parts.push(inner.trim().to_string());
                    }
                    uploaded += 1;
                } else {
                    // Truncate the engine's error body so one giant HTML
                    // error page cannot bloat the aggregate JSON. Truncate
                    // at a UTF-8 char boundary — String::truncate PANICS on
                    // a split multi-byte char, and engine error bodies can
                    // contain Arabic text.
                    let mut detail = body;
                    let mut cut = detail.len().min(600);
                    while cut > 0 && !detail.is_char_boundary(cut) {
                        cut -= 1;
                    }
                    detail.truncate(cut);
                    let msg = format!(
                        "'{}' failed (HTTP {}): {}",
                        p.filename,
                        status.as_u16(),
                        detail
                    );
                    error!(target: "upload", "{}", msg);
                    errors.push(msg);
                }
            }
            Err(e) => {
                // P1-4 (post-2.0.3-tag): a client deadline does NOT cancel the
                // engine's ingest — verified experimentally (a curl aborted
                // 5 s into a ~46 s ingest; the engine finished, committed, and
                // the document appeared in the corpus). A blind retry would
                // therefore ingest a DUPLICATE. Tell the user to check first.
                let msg = format!(
                    "'{}' failed: {} (the engine may STILL finish ingesting this file in the background — check the corpus Documents list before retrying, or the file will be ingested twice; converting large RTF files to TXT first also helps)",
                    p.filename, e
                );
                error!(target: "upload", "{}", msg);
                errors.push(msg);
            }
        }
    }

    let _ = app.emit(
        "corpus-upload-progress",
        UploadProgress {
            done: total,
            total,
            uploaded,
            failed: errors.len(),
            current_file: String::new(),
        },
    );

    let body = format!("[{}]", docs_parts.join(","));
    serde_json::json!({
        "ok": uploaded > 0,
        "status": 200,
        "body": body,
        "files_uploaded": uploaded,
        "files_selected": paths.len(),
        "errors": errors,
        "skipped": skipped,
    }).to_string()
}

// ─── Convert to low-size format (RTF → TXT) ────────────────────────
// Feature added after the 1.6 GB RTF upload failure: RTF markup is hugely
// verbose (often 5-15x the size of the actual text), it bloats the corpus
// on disk, and big RTF files blow the engine's 50 MB per-file ingest cap.
// This command strips RTF control syntax locally — no HTTP round trip, no
// engine involvement — and writes clean UTF-8 .txt files next to the
// originals (or into an optional output directory). The converted files
// are registered in the recent-picks registry so the very next
// "Upload & Tag" accepts them without re-picking.
//
// Non-Latin RTF: \'hh hex bytes are decoded with the document's declared
// code page (\ansicpg, e.g. 1256 = Windows Arabic), and \uN unicode
// escapes are mapped directly — so Arabic (and other non-Latin) RTF
// converts faithfully, not as mojibake.

/// Control-word destinations whose entire group is metadata/presentation
/// and must not contribute corpus text.
const RTF_SKIP_DESTINATIONS: &[&str] = &[
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "header", "headerl",
    "headerr", "headerf", "footer", "footerl", "footerr", "footerf", "footnote", "revtbl",
    "listtable", "listsheet", "listoverridetable", "latentstyles", "rsidtbl", "generator",
    "xmlnstbl", "themedata", "colorschememapping", "datastore", "fchars", "lchars",
    "pgdsctbl", "panose", "wgrffmtfilter", "fldinst", "nonetables", "defchp", "defchpftn",
    "filetbl", "bkmkstart", "bkmkend", "atnid", "atnauthor", "atnref", "atntime", "atnrefstart",
    "shpinst", "nonshppict", "mmathPr", "objdata", "objclass", "objname", "result",
    "do", "docvar", "bcryptver", "passwordhash", "protusertbl", "upr",
    // v2.0.3: Word writes list bullets in {\pntext ...} compatibility groups
    // (unstarred) — without this entry every converted list item grew a
    // bullet prefix.
    // Hardening (post-2.0.3-tag): {\listtext 1.\tab} is the modern non-compat
    // form of the same numbering fallback — same treatment, both parsers.
    "pntext",
    "listtext",
];

/// Map an RTF \ansicpg code page to an encoding_rs encoding. Single-byte
/// Windows code pages are stateless, so per-run byte decoding is safe;
/// the CJK multi-byte pages are listed too and handled via run buffering.
/// v2.0.6: 65001 = UTF-8. Some producers (macOS TextEdit, pandoc, several
/// docx→rtf converters) declare \ansicpg65001 and write UTF-8 bytes in
/// \'hh runs; without this entry those bytes decoded as cp1252 → mojibake.
/// Declared UTF-8 needs no sniffing at all. Mirrors _RTF_CODEPAGES in
/// engine/ingestion/parsing.py.
fn rtf_encoding_for_codepage(cp: u32) -> &'static encoding_rs::Encoding {
    match cp {
        874 => encoding_rs::WINDOWS_874,
        932 => encoding_rs::SHIFT_JIS, // Windows-31J / Shift-JIS
        936 => encoding_rs::GBK,
        949 => encoding_rs::EUC_KR,
        950 => encoding_rs::BIG5,
        65001 => encoding_rs::UTF_8,
        10000 => encoding_rs::MACINTOSH, // Mac Roman
        1250 => encoding_rs::WINDOWS_1250,
        1251 => encoding_rs::WINDOWS_1251,
        // 1256 = Windows Arabic — the important one for this app
        1253 => encoding_rs::WINDOWS_1253,
        1254 => encoding_rs::WINDOWS_1254,
        1255 => encoding_rs::WINDOWS_1255,
        1256 => encoding_rs::WINDOWS_1256,
        1257 => encoding_rs::WINDOWS_1257,
        1258 => encoding_rs::WINDOWS_1258,
        _ => encoding_rs::WINDOWS_1252, // RTF default per spec
    }
}

/// v2.0.6 lockstep: the five undefined windows-1252 slots (0x81, 0x8D, 0x8F,
/// 0x90, 0x9D). encoding_rs follows the WHATWG index, which maps them to the
/// C1 controls U+0081/U+008D/U+008F/U+0090/U+009D; Python's cp1252 codec
/// raises on those bytes, so the engine's `errors="replace"` flush yields
/// U+FFFD for them instead. Remap on the windows-1252 path only — for every
/// other legacy codepage the two implementations already agree (defined
/// bytes decode identically, remaining holes error to U+FFFD in both).
/// CI round 1 caught this via the `v206_replacement_chars_reported` fixture.
/// (&'static: Encoding::name takes &'static self; every encoding_rs encoding
/// is a static constant, so the flush site's `resolved` reference qualifies.)
fn remap_windows1252_holes(encoding: &'static encoding_rs::Encoding, mut s: String) -> String {
    if encoding.name() == "windows-1252" {
        for c in ["\u{0081}", "\u{008D}", "\u{008F}", "\u{0090}", "\u{009D}"] {
            s = s.replace(c, "\u{FFFD}");
        }
    }
    s
}

/// v2.0.6: \fcharsetN → code page, per the RTF spec. Word writes the byte
/// encoding per FONT (\fcharset178 Arabic inside the font table), not only
/// \ansicpg per document — an Arabic file with \fcharset178 but NO \ansicpg
/// decoded every \'hh byte as cp1252 in v2.0.5 and shredded Arabic into
/// Latin-1 mojibake (validated against a real 41 MB newspaper RTF:
/// 639,883 mojibake chars → 904 after this fix). Charsets absent from this
/// map (0/1 = ANSI/default, plus unknowns) fall back to the document
/// codepage. Kept in lockstep with _RTF_CHARSET_CODEPAGES in
/// engine/ingestion/parsing.py: charset 130 (Johab) and 255 (OEM)
/// deliberately fall back to the document codepage in BOTH parsers (no
/// cross-runtime codec pair exists), and charset 2 (Symbol) has no codepage
/// at all — same fallback. The mapping VALUE is the \ansicpg number, so the
/// existing codepage→encoding table stays the single point of truth.
fn rtf_encoding_for_charset(charset: i32) -> Option<u32> {
    match charset {
        77 => Some(10000), // Mac Roman
        128 => Some(932),  // Shift-JIS
        129 => Some(949),  // Korean Wansung
        134 => Some(936),  // GB2312/GBK
        136 => Some(950),  // Big5
        161 => Some(1253), // Greek
        162 => Some(1254), // Turkish
        163 => Some(1258), // Vietnamese
        177 => Some(1255), // Hebrew
        178 => Some(1256), // Arabic
        186 => Some(1257), // Baltic
        204 => Some(1251), // Cyrillic
        222 => Some(874),  // Thai
        238 => Some(1250), // Central European
        _ => None,         // 0/1/2/130/255/unknown → document codepage
    }
}

/// Static NFKC fold table for the Arabic presentation blocks
/// (U+FB50-U+FDFF Arabic Presentation Forms-A, U+FE70-U+FEFF Arabic
/// Presentation Forms-B). Generated from the Unicode character database
/// (same data as Python's unicodedata) by scripts/gen_rust_fold_table.py;
/// regenerate that table and this one together. Entries sorted by code
/// point for binary search. Only code points whose NFKC differs from
/// themselves are listed.
static RTF_PRESENTATION_NFKC: &[(u32, &str)] = &[
    (0xFB50, "ٱ"),
    (0xFB51, "ٱ"),
    (0xFB52, "ٻ"),
    (0xFB53, "ٻ"),
    (0xFB54, "ٻ"),
    (0xFB55, "ٻ"),
    (0xFB56, "پ"),
    (0xFB57, "پ"),
    (0xFB58, "پ"),
    (0xFB59, "پ"),
    (0xFB5A, "ڀ"),
    (0xFB5B, "ڀ"),
    (0xFB5C, "ڀ"),
    (0xFB5D, "ڀ"),
    (0xFB5E, "ٺ"),
    (0xFB5F, "ٺ"),
    (0xFB60, "ٺ"),
    (0xFB61, "ٺ"),
    (0xFB62, "ٿ"),
    (0xFB63, "ٿ"),
    (0xFB64, "ٿ"),
    (0xFB65, "ٿ"),
    (0xFB66, "ٹ"),
    (0xFB67, "ٹ"),
    (0xFB68, "ٹ"),
    (0xFB69, "ٹ"),
    (0xFB6A, "ڤ"),
    (0xFB6B, "ڤ"),
    (0xFB6C, "ڤ"),
    (0xFB6D, "ڤ"),
    (0xFB6E, "ڦ"),
    (0xFB6F, "ڦ"),
    (0xFB70, "ڦ"),
    (0xFB71, "ڦ"),
    (0xFB72, "ڄ"),
    (0xFB73, "ڄ"),
    (0xFB74, "ڄ"),
    (0xFB75, "ڄ"),
    (0xFB76, "ڃ"),
    (0xFB77, "ڃ"),
    (0xFB78, "ڃ"),
    (0xFB79, "ڃ"),
    (0xFB7A, "چ"),
    (0xFB7B, "چ"),
    (0xFB7C, "چ"),
    (0xFB7D, "چ"),
    (0xFB7E, "ڇ"),
    (0xFB7F, "ڇ"),
    (0xFB80, "ڇ"),
    (0xFB81, "ڇ"),
    (0xFB82, "ڍ"),
    (0xFB83, "ڍ"),
    (0xFB84, "ڌ"),
    (0xFB85, "ڌ"),
    (0xFB86, "ڎ"),
    (0xFB87, "ڎ"),
    (0xFB88, "ڈ"),
    (0xFB89, "ڈ"),
    (0xFB8A, "ژ"),
    (0xFB8B, "ژ"),
    (0xFB8C, "ڑ"),
    (0xFB8D, "ڑ"),
    (0xFB8E, "ک"),
    (0xFB8F, "ک"),
    (0xFB90, "ک"),
    (0xFB91, "ک"),
    (0xFB92, "گ"),
    (0xFB93, "گ"),
    (0xFB94, "گ"),
    (0xFB95, "گ"),
    (0xFB96, "ڳ"),
    (0xFB97, "ڳ"),
    (0xFB98, "ڳ"),
    (0xFB99, "ڳ"),
    (0xFB9A, "ڱ"),
    (0xFB9B, "ڱ"),
    (0xFB9C, "ڱ"),
    (0xFB9D, "ڱ"),
    (0xFB9E, "ں"),
    (0xFB9F, "ں"),
    (0xFBA0, "ڻ"),
    (0xFBA1, "ڻ"),
    (0xFBA2, "ڻ"),
    (0xFBA3, "ڻ"),
    (0xFBA4, "ۀ"),
    (0xFBA5, "ۀ"),
    (0xFBA6, "ہ"),
    (0xFBA7, "ہ"),
    (0xFBA8, "ہ"),
    (0xFBA9, "ہ"),
    (0xFBAA, "ھ"),
    (0xFBAB, "ھ"),
    (0xFBAC, "ھ"),
    (0xFBAD, "ھ"),
    (0xFBAE, "ے"),
    (0xFBAF, "ے"),
    (0xFBB0, "ۓ"),
    (0xFBB1, "ۓ"),
    (0xFBD3, "ڭ"),
    (0xFBD4, "ڭ"),
    (0xFBD5, "ڭ"),
    (0xFBD6, "ڭ"),
    (0xFBD7, "ۇ"),
    (0xFBD8, "ۇ"),
    (0xFBD9, "ۆ"),
    (0xFBDA, "ۆ"),
    (0xFBDB, "ۈ"),
    (0xFBDC, "ۈ"),
    (0xFBDD, "ۇٴ"),
    (0xFBDE, "ۋ"),
    (0xFBDF, "ۋ"),
    (0xFBE0, "ۅ"),
    (0xFBE1, "ۅ"),
    (0xFBE2, "ۉ"),
    (0xFBE3, "ۉ"),
    (0xFBE4, "ې"),
    (0xFBE5, "ې"),
    (0xFBE6, "ې"),
    (0xFBE7, "ې"),
    (0xFBE8, "ى"),
    (0xFBE9, "ى"),
    (0xFBEA, "ئا"),
    (0xFBEB, "ئا"),
    (0xFBEC, "ئە"),
    (0xFBED, "ئە"),
    (0xFBEE, "ئو"),
    (0xFBEF, "ئو"),
    (0xFBF0, "ئۇ"),
    (0xFBF1, "ئۇ"),
    (0xFBF2, "ئۆ"),
    (0xFBF3, "ئۆ"),
    (0xFBF4, "ئۈ"),
    (0xFBF5, "ئۈ"),
    (0xFBF6, "ئې"),
    (0xFBF7, "ئې"),
    (0xFBF8, "ئې"),
    (0xFBF9, "ئى"),
    (0xFBFA, "ئى"),
    (0xFBFB, "ئى"),
    (0xFBFC, "ی"),
    (0xFBFD, "ی"),
    (0xFBFE, "ی"),
    (0xFBFF, "ی"),
    (0xFC00, "ئج"),
    (0xFC01, "ئح"),
    (0xFC02, "ئم"),
    (0xFC03, "ئى"),
    (0xFC04, "ئي"),
    (0xFC05, "بج"),
    (0xFC06, "بح"),
    (0xFC07, "بخ"),
    (0xFC08, "بم"),
    (0xFC09, "بى"),
    (0xFC0A, "بي"),
    (0xFC0B, "تج"),
    (0xFC0C, "تح"),
    (0xFC0D, "تخ"),
    (0xFC0E, "تم"),
    (0xFC0F, "تى"),
    (0xFC10, "تي"),
    (0xFC11, "ثج"),
    (0xFC12, "ثم"),
    (0xFC13, "ثى"),
    (0xFC14, "ثي"),
    (0xFC15, "جح"),
    (0xFC16, "جم"),
    (0xFC17, "حج"),
    (0xFC18, "حم"),
    (0xFC19, "خج"),
    (0xFC1A, "خح"),
    (0xFC1B, "خم"),
    (0xFC1C, "سج"),
    (0xFC1D, "سح"),
    (0xFC1E, "سخ"),
    (0xFC1F, "سم"),
    (0xFC20, "صح"),
    (0xFC21, "صم"),
    (0xFC22, "ضج"),
    (0xFC23, "ضح"),
    (0xFC24, "ضخ"),
    (0xFC25, "ضم"),
    (0xFC26, "طح"),
    (0xFC27, "طم"),
    (0xFC28, "ظم"),
    (0xFC29, "عج"),
    (0xFC2A, "عم"),
    (0xFC2B, "غج"),
    (0xFC2C, "غم"),
    (0xFC2D, "فج"),
    (0xFC2E, "فح"),
    (0xFC2F, "فخ"),
    (0xFC30, "فم"),
    (0xFC31, "فى"),
    (0xFC32, "في"),
    (0xFC33, "قح"),
    (0xFC34, "قم"),
    (0xFC35, "قى"),
    (0xFC36, "قي"),
    (0xFC37, "كا"),
    (0xFC38, "كج"),
    (0xFC39, "كح"),
    (0xFC3A, "كخ"),
    (0xFC3B, "كل"),
    (0xFC3C, "كم"),
    (0xFC3D, "كى"),
    (0xFC3E, "كي"),
    (0xFC3F, "لج"),
    (0xFC40, "لح"),
    (0xFC41, "لخ"),
    (0xFC42, "لم"),
    (0xFC43, "لى"),
    (0xFC44, "لي"),
    (0xFC45, "مج"),
    (0xFC46, "مح"),
    (0xFC47, "مخ"),
    (0xFC48, "مم"),
    (0xFC49, "مى"),
    (0xFC4A, "مي"),
    (0xFC4B, "نج"),
    (0xFC4C, "نح"),
    (0xFC4D, "نخ"),
    (0xFC4E, "نم"),
    (0xFC4F, "نى"),
    (0xFC50, "ني"),
    (0xFC51, "هج"),
    (0xFC52, "هم"),
    (0xFC53, "هى"),
    (0xFC54, "هي"),
    (0xFC55, "يج"),
    (0xFC56, "يح"),
    (0xFC57, "يخ"),
    (0xFC58, "يم"),
    (0xFC59, "يى"),
    (0xFC5A, "يي"),
    (0xFC5B, "ذٰ"),
    (0xFC5C, "رٰ"),
    (0xFC5D, "ىٰ"),
    (0xFC5E, " ٌّ"),
    (0xFC5F, " ٍّ"),
    (0xFC60, " َّ"),
    (0xFC61, " ُّ"),
    (0xFC62, " ِّ"),
    (0xFC63, " ّٰ"),
    (0xFC64, "ئر"),
    (0xFC65, "ئز"),
    (0xFC66, "ئم"),
    (0xFC67, "ئن"),
    (0xFC68, "ئى"),
    (0xFC69, "ئي"),
    (0xFC6A, "بر"),
    (0xFC6B, "بز"),
    (0xFC6C, "بم"),
    (0xFC6D, "بن"),
    (0xFC6E, "بى"),
    (0xFC6F, "بي"),
    (0xFC70, "تر"),
    (0xFC71, "تز"),
    (0xFC72, "تم"),
    (0xFC73, "تن"),
    (0xFC74, "تى"),
    (0xFC75, "تي"),
    (0xFC76, "ثر"),
    (0xFC77, "ثز"),
    (0xFC78, "ثم"),
    (0xFC79, "ثن"),
    (0xFC7A, "ثى"),
    (0xFC7B, "ثي"),
    (0xFC7C, "فى"),
    (0xFC7D, "في"),
    (0xFC7E, "قى"),
    (0xFC7F, "قي"),
    (0xFC80, "كا"),
    (0xFC81, "كل"),
    (0xFC82, "كم"),
    (0xFC83, "كى"),
    (0xFC84, "كي"),
    (0xFC85, "لم"),
    (0xFC86, "لى"),
    (0xFC87, "لي"),
    (0xFC88, "ما"),
    (0xFC89, "مم"),
    (0xFC8A, "نر"),
    (0xFC8B, "نز"),
    (0xFC8C, "نم"),
    (0xFC8D, "نن"),
    (0xFC8E, "نى"),
    (0xFC8F, "ني"),
    (0xFC90, "ىٰ"),
    (0xFC91, "ير"),
    (0xFC92, "يز"),
    (0xFC93, "يم"),
    (0xFC94, "ين"),
    (0xFC95, "يى"),
    (0xFC96, "يي"),
    (0xFC97, "ئج"),
    (0xFC98, "ئح"),
    (0xFC99, "ئخ"),
    (0xFC9A, "ئم"),
    (0xFC9B, "ئه"),
    (0xFC9C, "بج"),
    (0xFC9D, "بح"),
    (0xFC9E, "بخ"),
    (0xFC9F, "بم"),
    (0xFCA0, "به"),
    (0xFCA1, "تج"),
    (0xFCA2, "تح"),
    (0xFCA3, "تخ"),
    (0xFCA4, "تم"),
    (0xFCA5, "ته"),
    (0xFCA6, "ثم"),
    (0xFCA7, "جح"),
    (0xFCA8, "جم"),
    (0xFCA9, "حج"),
    (0xFCAA, "حم"),
    (0xFCAB, "خج"),
    (0xFCAC, "خم"),
    (0xFCAD, "سج"),
    (0xFCAE, "سح"),
    (0xFCAF, "سخ"),
    (0xFCB0, "سم"),
    (0xFCB1, "صح"),
    (0xFCB2, "صخ"),
    (0xFCB3, "صم"),
    (0xFCB4, "ضج"),
    (0xFCB5, "ضح"),
    (0xFCB6, "ضخ"),
    (0xFCB7, "ضم"),
    (0xFCB8, "طح"),
    (0xFCB9, "ظم"),
    (0xFCBA, "عج"),
    (0xFCBB, "عم"),
    (0xFCBC, "غج"),
    (0xFCBD, "غم"),
    (0xFCBE, "فج"),
    (0xFCBF, "فح"),
    (0xFCC0, "فخ"),
    (0xFCC1, "فم"),
    (0xFCC2, "قح"),
    (0xFCC3, "قم"),
    (0xFCC4, "كج"),
    (0xFCC5, "كح"),
    (0xFCC6, "كخ"),
    (0xFCC7, "كل"),
    (0xFCC8, "كم"),
    (0xFCC9, "لج"),
    (0xFCCA, "لح"),
    (0xFCCB, "لخ"),
    (0xFCCC, "لم"),
    (0xFCCD, "له"),
    (0xFCCE, "مج"),
    (0xFCCF, "مح"),
    (0xFCD0, "مخ"),
    (0xFCD1, "مم"),
    (0xFCD2, "نج"),
    (0xFCD3, "نح"),
    (0xFCD4, "نخ"),
    (0xFCD5, "نم"),
    (0xFCD6, "نه"),
    (0xFCD7, "هج"),
    (0xFCD8, "هم"),
    (0xFCD9, "هٰ"),
    (0xFCDA, "يج"),
    (0xFCDB, "يح"),
    (0xFCDC, "يخ"),
    (0xFCDD, "يم"),
    (0xFCDE, "يه"),
    (0xFCDF, "ئم"),
    (0xFCE0, "ئه"),
    (0xFCE1, "بم"),
    (0xFCE2, "به"),
    (0xFCE3, "تم"),
    (0xFCE4, "ته"),
    (0xFCE5, "ثم"),
    (0xFCE6, "ثه"),
    (0xFCE7, "سم"),
    (0xFCE8, "سه"),
    (0xFCE9, "شم"),
    (0xFCEA, "شه"),
    (0xFCEB, "كل"),
    (0xFCEC, "كم"),
    (0xFCED, "لم"),
    (0xFCEE, "نم"),
    (0xFCEF, "نه"),
    (0xFCF0, "يم"),
    (0xFCF1, "يه"),
    (0xFCF2, "ـَّ"),
    (0xFCF3, "ـُّ"),
    (0xFCF4, "ـِّ"),
    (0xFCF5, "طى"),
    (0xFCF6, "طي"),
    (0xFCF7, "عى"),
    (0xFCF8, "عي"),
    (0xFCF9, "غى"),
    (0xFCFA, "غي"),
    (0xFCFB, "سى"),
    (0xFCFC, "سي"),
    (0xFCFD, "شى"),
    (0xFCFE, "شي"),
    (0xFCFF, "حى"),
    (0xFD00, "حي"),
    (0xFD01, "جى"),
    (0xFD02, "جي"),
    (0xFD03, "خى"),
    (0xFD04, "خي"),
    (0xFD05, "صى"),
    (0xFD06, "صي"),
    (0xFD07, "ضى"),
    (0xFD08, "ضي"),
    (0xFD09, "شج"),
    (0xFD0A, "شح"),
    (0xFD0B, "شخ"),
    (0xFD0C, "شم"),
    (0xFD0D, "شر"),
    (0xFD0E, "سر"),
    (0xFD0F, "صر"),
    (0xFD10, "ضر"),
    (0xFD11, "طى"),
    (0xFD12, "طي"),
    (0xFD13, "عى"),
    (0xFD14, "عي"),
    (0xFD15, "غى"),
    (0xFD16, "غي"),
    (0xFD17, "سى"),
    (0xFD18, "سي"),
    (0xFD19, "شى"),
    (0xFD1A, "شي"),
    (0xFD1B, "حى"),
    (0xFD1C, "حي"),
    (0xFD1D, "جى"),
    (0xFD1E, "جي"),
    (0xFD1F, "خى"),
    (0xFD20, "خي"),
    (0xFD21, "صى"),
    (0xFD22, "صي"),
    (0xFD23, "ضى"),
    (0xFD24, "ضي"),
    (0xFD25, "شج"),
    (0xFD26, "شح"),
    (0xFD27, "شخ"),
    (0xFD28, "شم"),
    (0xFD29, "شر"),
    (0xFD2A, "سر"),
    (0xFD2B, "صر"),
    (0xFD2C, "ضر"),
    (0xFD2D, "شج"),
    (0xFD2E, "شح"),
    (0xFD2F, "شخ"),
    (0xFD30, "شم"),
    (0xFD31, "سه"),
    (0xFD32, "شه"),
    (0xFD33, "طم"),
    (0xFD34, "سج"),
    (0xFD35, "سح"),
    (0xFD36, "سخ"),
    (0xFD37, "شج"),
    (0xFD38, "شح"),
    (0xFD39, "شخ"),
    (0xFD3A, "طم"),
    (0xFD3B, "ظم"),
    (0xFD3C, "اً"),
    (0xFD3D, "اً"),
    (0xFD50, "تجم"),
    (0xFD51, "تحج"),
    (0xFD52, "تحج"),
    (0xFD53, "تحم"),
    (0xFD54, "تخم"),
    (0xFD55, "تمج"),
    (0xFD56, "تمح"),
    (0xFD57, "تمخ"),
    (0xFD58, "جمح"),
    (0xFD59, "جمح"),
    (0xFD5A, "حمي"),
    (0xFD5B, "حمى"),
    (0xFD5C, "سحج"),
    (0xFD5D, "سجح"),
    (0xFD5E, "سجى"),
    (0xFD5F, "سمح"),
    (0xFD60, "سمح"),
    (0xFD61, "سمج"),
    (0xFD62, "سمم"),
    (0xFD63, "سمم"),
    (0xFD64, "صحح"),
    (0xFD65, "صحح"),
    (0xFD66, "صمم"),
    (0xFD67, "شحم"),
    (0xFD68, "شحم"),
    (0xFD69, "شجي"),
    (0xFD6A, "شمخ"),
    (0xFD6B, "شمخ"),
    (0xFD6C, "شمم"),
    (0xFD6D, "شمم"),
    (0xFD6E, "ضحى"),
    (0xFD6F, "ضخم"),
    (0xFD70, "ضخم"),
    (0xFD71, "طمح"),
    (0xFD72, "طمح"),
    (0xFD73, "طمم"),
    (0xFD74, "طمي"),
    (0xFD75, "عجم"),
    (0xFD76, "عمم"),
    (0xFD77, "عمم"),
    (0xFD78, "عمى"),
    (0xFD79, "غمم"),
    (0xFD7A, "غمي"),
    (0xFD7B, "غمى"),
    (0xFD7C, "فخم"),
    (0xFD7D, "فخم"),
    (0xFD7E, "قمح"),
    (0xFD7F, "قمم"),
    (0xFD80, "لحم"),
    (0xFD81, "لحي"),
    (0xFD82, "لحى"),
    (0xFD83, "لجج"),
    (0xFD84, "لجج"),
    (0xFD85, "لخم"),
    (0xFD86, "لخم"),
    (0xFD87, "لمح"),
    (0xFD88, "لمح"),
    (0xFD89, "محج"),
    (0xFD8A, "محم"),
    (0xFD8B, "محي"),
    (0xFD8C, "مجح"),
    (0xFD8D, "مجم"),
    (0xFD8E, "مخج"),
    (0xFD8F, "مخم"),
    (0xFD92, "مجخ"),
    (0xFD93, "همج"),
    (0xFD94, "همم"),
    (0xFD95, "نحم"),
    (0xFD96, "نحى"),
    (0xFD97, "نجم"),
    (0xFD98, "نجم"),
    (0xFD99, "نجى"),
    (0xFD9A, "نمي"),
    (0xFD9B, "نمى"),
    (0xFD9C, "يمم"),
    (0xFD9D, "يمم"),
    (0xFD9E, "بخي"),
    (0xFD9F, "تجي"),
    (0xFDA0, "تجى"),
    (0xFDA1, "تخي"),
    (0xFDA2, "تخى"),
    (0xFDA3, "تمي"),
    (0xFDA4, "تمى"),
    (0xFDA5, "جمي"),
    (0xFDA6, "جحى"),
    (0xFDA7, "جمى"),
    (0xFDA8, "سخى"),
    (0xFDA9, "صحي"),
    (0xFDAA, "شحي"),
    (0xFDAB, "ضحي"),
    (0xFDAC, "لجي"),
    (0xFDAD, "لمي"),
    (0xFDAE, "يحي"),
    (0xFDAF, "يجي"),
    (0xFDB0, "يمي"),
    (0xFDB1, "ممي"),
    (0xFDB2, "قمي"),
    (0xFDB3, "نحي"),
    (0xFDB4, "قمح"),
    (0xFDB5, "لحم"),
    (0xFDB6, "عمي"),
    (0xFDB7, "كمي"),
    (0xFDB8, "نجح"),
    (0xFDB9, "مخي"),
    (0xFDBA, "لجم"),
    (0xFDBB, "كمم"),
    (0xFDBC, "لجم"),
    (0xFDBD, "نجح"),
    (0xFDBE, "جحي"),
    (0xFDBF, "حجي"),
    (0xFDC0, "مجي"),
    (0xFDC1, "فمي"),
    (0xFDC2, "بحي"),
    (0xFDC3, "كمم"),
    (0xFDC4, "عجم"),
    (0xFDC5, "صمم"),
    (0xFDC6, "سخي"),
    (0xFDC7, "نجي"),
    (0xFDF0, "صلے"),
    (0xFDF1, "قلے"),
    (0xFDF2, "الله"),
    (0xFDF3, "اكبر"),
    (0xFDF4, "محمد"),
    (0xFDF5, "صلعم"),
    (0xFDF6, "رسول"),
    (0xFDF7, "عليه"),
    (0xFDF8, "وسلم"),
    (0xFDF9, "صلى"),
    (0xFDFA, "صلى الله عليه وسلم"),
    (0xFDFB, "جل جلاله"),
    (0xFDFC, "ریال"),
    (0xFE70, " ً"),
    (0xFE71, "ـً"),
    (0xFE72, " ٌ"),
    (0xFE74, " ٍ"),
    (0xFE76, " َ"),
    (0xFE77, "ـَ"),
    (0xFE78, " ُ"),
    (0xFE79, "ـُ"),
    (0xFE7A, " ِ"),
    (0xFE7B, "ـِ"),
    (0xFE7C, " ّ"),
    (0xFE7D, "ـّ"),
    (0xFE7E, " ْ"),
    (0xFE7F, "ـْ"),
    (0xFE80, "ء"),
    (0xFE81, "آ"),
    (0xFE82, "آ"),
    (0xFE83, "أ"),
    (0xFE84, "أ"),
    (0xFE85, "ؤ"),
    (0xFE86, "ؤ"),
    (0xFE87, "إ"),
    (0xFE88, "إ"),
    (0xFE89, "ئ"),
    (0xFE8A, "ئ"),
    (0xFE8B, "ئ"),
    (0xFE8C, "ئ"),
    (0xFE8D, "ا"),
    (0xFE8E, "ا"),
    (0xFE8F, "ب"),
    (0xFE90, "ب"),
    (0xFE91, "ب"),
    (0xFE92, "ب"),
    (0xFE93, "ة"),
    (0xFE94, "ة"),
    (0xFE95, "ت"),
    (0xFE96, "ت"),
    (0xFE97, "ت"),
    (0xFE98, "ت"),
    (0xFE99, "ث"),
    (0xFE9A, "ث"),
    (0xFE9B, "ث"),
    (0xFE9C, "ث"),
    (0xFE9D, "ج"),
    (0xFE9E, "ج"),
    (0xFE9F, "ج"),
    (0xFEA0, "ج"),
    (0xFEA1, "ح"),
    (0xFEA2, "ح"),
    (0xFEA3, "ح"),
    (0xFEA4, "ح"),
    (0xFEA5, "خ"),
    (0xFEA6, "خ"),
    (0xFEA7, "خ"),
    (0xFEA8, "خ"),
    (0xFEA9, "د"),
    (0xFEAA, "د"),
    (0xFEAB, "ذ"),
    (0xFEAC, "ذ"),
    (0xFEAD, "ر"),
    (0xFEAE, "ر"),
    (0xFEAF, "ز"),
    (0xFEB0, "ز"),
    (0xFEB1, "س"),
    (0xFEB2, "س"),
    (0xFEB3, "س"),
    (0xFEB4, "س"),
    (0xFEB5, "ش"),
    (0xFEB6, "ش"),
    (0xFEB7, "ش"),
    (0xFEB8, "ش"),
    (0xFEB9, "ص"),
    (0xFEBA, "ص"),
    (0xFEBB, "ص"),
    (0xFEBC, "ص"),
    (0xFEBD, "ض"),
    (0xFEBE, "ض"),
    (0xFEBF, "ض"),
    (0xFEC0, "ض"),
    (0xFEC1, "ط"),
    (0xFEC2, "ط"),
    (0xFEC3, "ط"),
    (0xFEC4, "ط"),
    (0xFEC5, "ظ"),
    (0xFEC6, "ظ"),
    (0xFEC7, "ظ"),
    (0xFEC8, "ظ"),
    (0xFEC9, "ع"),
    (0xFECA, "ع"),
    (0xFECB, "ع"),
    (0xFECC, "ع"),
    (0xFECD, "غ"),
    (0xFECE, "غ"),
    (0xFECF, "غ"),
    (0xFED0, "غ"),
    (0xFED1, "ف"),
    (0xFED2, "ف"),
    (0xFED3, "ف"),
    (0xFED4, "ف"),
    (0xFED5, "ق"),
    (0xFED6, "ق"),
    (0xFED7, "ق"),
    (0xFED8, "ق"),
    (0xFED9, "ك"),
    (0xFEDA, "ك"),
    (0xFEDB, "ك"),
    (0xFEDC, "ك"),
    (0xFEDD, "ل"),
    (0xFEDE, "ل"),
    (0xFEDF, "ل"),
    (0xFEE0, "ل"),
    (0xFEE1, "م"),
    (0xFEE2, "م"),
    (0xFEE3, "م"),
    (0xFEE4, "م"),
    (0xFEE5, "ن"),
    (0xFEE6, "ن"),
    (0xFEE7, "ن"),
    (0xFEE8, "ن"),
    (0xFEE9, "ه"),
    (0xFEEA, "ه"),
    (0xFEEB, "ه"),
    (0xFEEC, "ه"),
    (0xFEED, "و"),
    (0xFEEE, "و"),
    (0xFEEF, "ى"),
    (0xFEF0, "ى"),
    (0xFEF1, "ي"),
    (0xFEF2, "ي"),
    (0xFEF3, "ي"),
    (0xFEF4, "ي"),
    (0xFEF5, "لآ"),
    (0xFEF6, "لآ"),
    (0xFEF7, "لأ"),
    (0xFEF8, "لأ"),
    (0xFEF9, "لإ"),
    (0xFEFA, "لإ"),
    (0xFEFB, "لا"),
    (0xFEFC, "لا"),
];


/// Convert raw RTF bytes to plain text (UTF-8).
///
/// Hand-rolled subset of the RTF 1.9 grammar, mirroring what striprtf/
/// unrtf do for corpus purposes:
///   - group nesting via brace depth; skip-destination groups are dropped
///   - `{\*...}` optional-destination groups are dropped (extensions)
///   - \uN unicode escapes (16-bit signed) → direct UTF-8, honoring \ucN
///   - \'hh hex bytes → decoded in runs with the effective code page
///   - \par/\line/\sect/\page/\row → newlines; \tab/\cell → tabs
///   - common symbolic escapes (\emdash, \lquote, \~, \- ...) mapped
///   - unknown control words ignored (text flows through)
///
/// Text output is IDENTICAL to the engine parser (parse_rtf in
/// engine/ingestion/parsing.py) — every change is mirrored there and the
/// fixtures in the rtf_tests module below match the Python test fixtures.
fn rtf_to_text(raw: &[u8]) -> String {
    rtf_to_text_with_diagnostics(raw).0
}

/// v2.0.6: rtf_to_text plus honest diagnostics — the converter never
/// silently deforms. The warnings are surfaced per converted file in the
/// convert_corpus_files result (and logged by the engine on ingest):
///   - "no codepage declared ...": \ansicpg/\fcharset absent → cp1252 fallback
///   - "N byte run(s) decoded as UTF-8 ...": producer disagrees with its header
///   - "N undecodable byte(s)": became U+FFFD
///   - "N Arabic presentation-form glyph(s) folded": shaped glyphs → letters
fn rtf_to_text_with_diagnostics(raw: &[u8]) -> (String, Vec<String>) {
    let mut out = String::with_capacity(raw.len() / 3);
    let mut depth = 0usize;
    // stack entry: (skip_group, saw_control_word, control_word, codepage_at_entry)
    let mut group_stack: Vec<(bool, bool, String, u32)> = Vec::new();
    let mut codepage: u32 = 1252;
    let mut declared_codepage: Option<u32> = None;
    let mut uc_n: i32 = 1;
    let mut skip_pending: i32 = 0;
    // v2.0.3: RTF encodes astral-plane code points (emoji, some CJK) as two
    // \u escapes — a UTF-16 high surrogate followed by a low surrogate.
    // char::from_u32 returns None for lone surrogates, so the old code
    // silently dropped emoji; hold the high half and combine it with the
    // low half. Unresolved halves become U+FFFD, never a lone surrogate.
    let mut pending_high: Option<u32> = None;
    let mut pending_bytes: Vec<u8> = Vec::new();
    // v2.0.6: per-font byte encoding. \fN switches fonts; each font's
    // \fcharsetN (captured from the font table) picks that font's codepage.
    let mut font_charsets: std::collections::HashMap<i32, i32> = std::collections::HashMap::new();
    let mut cur_font: Option<i32> = None; // font in effect for NEW text
    let mut pending_font: Option<i32> = None; // font stamped when a byte run starts
    let mut pending_fontentry: Option<i32> = None; // font number being read in fonttbl
    let mut utf8_sniffed_runs: usize = 0;
    let n = raw.len();
    let mut i = 0usize;

    macro_rules! flush_bytes {
        () => {
            if !pending_bytes.is_empty() {
                // v2.0.6: resolve the run's codepage from its stamped font
                // (font-table \fcharset), falling back to the document
                // \ansicpg. Mirrors resolve_codepage() in the Python parser.
                let resolved = pending_font
                    .and_then(|f| font_charsets.get(&f).copied())
                    .and_then(rtf_encoding_for_charset)
                    .map(rtf_encoding_for_codepage)
                    .unwrap_or_else(|| rtf_encoding_for_codepage(codepage));
                let decoded_str: String;
                if resolved.name() != "UTF-8" {
                    // v2.0.6: UTF-8 sniff — strict UTF-8 validation with TWO
                    // OR MORE multi-byte characters. Two is the evidence-based
                    // threshold: on a real 41 MB cp1256 newspaper RTF, single
                    // letter+punctuation pairs (e.g. \'c7\'a1 = "ا،") happen
                    // to be VALID UTF-8 and a naive sniff mis-decoded 60 of
                    // them; word-length runs (2+ chars) never occur as
                    // accidental cp1256/cp1255 pairs, while genuine
                    // UTF-8-in-\'hh producers emit whole words. Files that
                    // declare \ansicpg65001 take the UTF-8 branch below
                    // directly, no sniffing.
                    let sniffed = std::str::from_utf8(&pending_bytes).ok();
                    match sniffed {
                        Some(s) if s.chars().filter(|c| !c.is_ascii()).count() >= 2 => {
                            decoded_str = s.to_string();
                            utf8_sniffed_runs += 1;
                        }
                        _ => {
                            let (decoded, _, _) = resolved.decode(&pending_bytes);
                            decoded_str = remap_windows1252_holes(resolved, decoded.into_owned());
                        }
                    }
                } else {
                    let (decoded, _, _) = resolved.decode(&pending_bytes);
                    decoded_str = decoded.into_owned();
                }
                out.push_str(&decoded_str);
                pending_bytes.clear();
                pending_font = None;
            }
        };
    }

    while i < n {
        let b = raw[i];
        if b == b'{' {
            flush_bytes!();
            depth += 1;
            group_stack.push((false, false, String::new(), codepage));
            i += 1;
            continue;
        }
        if b == b'}' {
            flush_bytes!();
            if depth > 0 {
                depth -= 1;
            }
            if let Some(g) = group_stack.pop() {
                // v2.0.6: \ansicpg is group-scoped — a nested declaration can
                // no longer leak past its closing brace onto the rest of the
                // document. (Mirrors the Python parser.)
                codepage = g.3;
            }
            i += 1;
            continue;
        }
        // Are we inside a skip-destination group?
        let in_skip_group = group_stack.iter().any(|g| g.0);
        if b != b'\\' {
            if in_skip_group {
                i += 1;
                continue;
            }
            if skip_pending > 0 {
                skip_pending -= 1;
                i += 1;
                continue;
            }
            if b >= 0x80 {
                // v2.0.6: raw high bytes are NOT Unicode — they are bytes in
                // the codepage in effect (the RTF spec limits binary content
                // to \'hh, but real-world producers emit bare cp1256/cp1252
                // bytes in the body). `b as char` turned 0xD3 into "Ó" and
                // shredded entire cp1256 documents into Latin-1 mojibake;
                // route them through the pending codepage run instead.
                // ASCII stays on the fast path, and every ASCII push flushes
                // the run first, so ordering is preserved exactly.
                if pending_bytes.is_empty() {
                    pending_font = cur_font;
                }
                pending_bytes.push(b);
            } else {
                flush_bytes!();
                out.push(b as char);
            }
            i += 1;
            continue;
        }
        // control word / control symbol
        i += 1;
        if i >= n {
            break;
        }
        let c = raw[i] as char;
        if in_skip_group {
            // still consume control words properly for brace matching;
            // v2.0.6 also captures \fN (font number) and \fcharsetN (byte
            // encoding) from font-table entries so body byte runs can
            // resolve their codepage. (Mirrors the Python parser.)
            if c.is_ascii_alphabetic() {
                let word_start = i;
                while i < n && (raw[i] as char).is_ascii_alphabetic() {
                    i += 1;
                }
                let word = std::str::from_utf8(&raw[word_start..i]).unwrap_or("");
                // optional numeric parameter
                if i < n && (raw[i] == b'-' || raw[i] == b'+') {
                    i += 1;
                }
                let digits_start = i;
                while i < n && raw[i].is_ascii_digit() {
                    i += 1;
                }
                let num: Option<i32> = if i > digits_start {
                    std::str::from_utf8(&raw[digits_start..i])
                        .ok()
                        .and_then(|s| s.parse().ok())
                } else {
                    None
                };
                if i < n && raw[i] == b' ' {
                    i += 1;
                }
                if group_stack.iter().any(|g| g.2 == "fonttbl") {
                    if word == "f" {
                        if let Some(fnum) = num {
                            if fnum >= 0 {
                                pending_fontentry = Some(fnum);
                            }
                        }
                    } else if word == "fcharset" {
                        if let (Some(cs), Some(fe)) = (num, pending_fontentry) {
                            if cs >= 0 {
                                font_charsets.insert(fe, cs);
                            }
                        }
                    }
                }
            } else {
                i += 1;
            }
            continue;
        }
        if c == '\\' || c == '{' || c == '}' {
            if skip_pending > 0 {
                skip_pending -= 1;
            } else {
                flush_bytes!();
                out.push(c);
            }
            i += 1;
            continue;
        }
        if c == '~' {
            if skip_pending > 0 {
                skip_pending -= 1;
            } else {
                flush_bytes!();
                out.push('\u{00A0}');
            }
            i += 1;
            continue;
        }
        if c == '*' {
            // optional destination: mark the CURRENT group to be skipped
            // once its control word is known (handled when the word parses)
            if let Some(g) = group_stack.last_mut() {
                g.1 = true; // starred
            }
            i += 1;
            continue;
        }
        if c == '\'' {
            if i + 2 < n {
                let hi = (raw[i + 1] as char).to_digit(16);
                let lo = (raw[i + 2] as char).to_digit(16);
                if let (Some(h), Some(l)) = (hi, lo) {
                    if skip_pending > 0 {
                        skip_pending -= 1;
                    } else {
                        if pending_bytes.is_empty() {
                            pending_font = cur_font;
                        }
                        pending_bytes.push((h * 16 + l) as u8);
                    }
                    i += 3;
                    continue;
                }
            }
            i += 1;
            continue;
        }
        if c == '|' || c == '-' || c == ':' || c == '\n' || c == '\r' {
            match c {
                '-' => {
                    if skip_pending > 0 {
                        skip_pending -= 1;
                    } else {
                        flush_bytes!();
                        out.push('\u{00AD}');
                    }
                }
                '\n' | '\r' => {
                    flush_bytes!();
                    out.push_str("\n\n");
                }
                _ => {}
            }
            i += 1;
            continue;
        }
        if !c.is_ascii_alphabetic() {
            i += 1;
            continue;
        }
        // control word
        let start = i;
        while i < n && (raw[i] as char).is_ascii_alphabetic() {
            i += 1;
        }
        let word = std::str::from_utf8(&raw[start..i]).unwrap_or("");
        let mut num: Option<i32> = None;
        // v2.0.3: keep the sign INSIDE the parsed span. RTF writes every code
        // point >= U+8000 as the negative equivalent (\u-28706 for U+8FDE),
        // and i32::parse accepts a leading '-'. Skipping the sign parsed
        // \u-28706 as 28706 — a wrong character — and left the `v < 0`
        // handling in the \u arm as unreachable dead code.
        let num_start = i;
        if i < n && (raw[i] == b'-' || raw[i] == b'+') {
            i += 1;
        }
        let digits_start = i;
        while i < n && raw[i].is_ascii_digit() {
            i += 1;
        }
        if i > digits_start {
            num = std::str::from_utf8(&raw[num_start..i])
                .ok()
                .and_then(|s| s.parse::<i32>().ok());
        }
        if i < n && raw[i] == b' ' {
            i += 1;
        }

        // Destination check: a starred group whose word is unknown-or-listed
        // is skipped entirely; known text destinations from the skip list
        // are skipped even unstarred.
        if let Some(g) = group_stack.last_mut() {
            if g.2.is_empty() {
                // Only the FIRST control word of a group names its
                // destination. The old code reset the marker on the second
                // control word, so the 3rd/5th/... word was treated as
                // "first" again — {\b\i\info visible text} lost "visible
                // text" because \info looked like the group's destination.
                // Words after the first are properties and never change the
                // destination.
                g.2 = word.to_string();
                let starred = g.1;
                let is_dest = RTF_SKIP_DESTINATIONS.contains(&word);
                if starred || is_dest {
                    g.0 = true;
                    pending_bytes.clear();
                    pending_font = None;
                    continue;
                }
            }
        }

        match word {
            "par" | "sect" | "page" => {
                flush_bytes!();
                out.push_str("\n\n");
            }
            "line" | "row" | "softline" | "column" => {
                flush_bytes!();
                out.push('\n');
            }
            "tab" => {
                flush_bytes!();
                out.push('\t');
            }
            "cell" => {
                flush_bytes!();
                out.push('\t');
            }
            "u" | "uN" => {
                flush_bytes!();
                if let Some(v) = num {
                    let code = if v < 0 { (v + 65536) as u32 } else { v as u32 };
                    if code <= 0x10FFFF {
                        // Hardening (post-2.0.3-tag): the old `if skip_pending
                        // > 0 { skip_pending -= 1 }` arm here swallowed an
                        // ADJACENT \u escape when fallback chars were still
                        // pending (e.g. \uc1\u1575\u1604 lost the second
                        // letter) — and its value was overwritten by the
                        // assignment below anyway. An incoming \u control
                        // word is a new escape, never fallback text; both
                        // parsers treat it that way.
                        if (0xD800..=0xDBFF).contains(&code) {
                            // high surrogate: hold until the low half arrives
                            if pending_high.is_some() {
                                out.push('\u{FFFD}'); // two high halves in a row
                            }
                            pending_high = Some(code);
                        } else if (0xDC00..=0xDFFF).contains(&code) {
                            if let Some(h) = pending_high {
                                let cp = 0x1_0000 + ((h - 0xD800) << 10) + (code - 0xDC00);
                                out.push(char::from_u32(cp).unwrap_or('\u{FFFD}'));
                                pending_high = None;
                            } else {
                                out.push('\u{FFFD}'); // lone low surrogate
                            }
                        } else {
                            if pending_high.is_some() {
                                out.push('\u{FFFD}'); // high half never closed
                                pending_high = None;
                            }
                            out.push(char::from_u32(code).unwrap_or('\u{FFFD}'));
                        }
                    }
                }
                skip_pending = uc_n.max(0);
            }
            "uc" => {
                uc_n = num.unwrap_or(1);
            }
            "f" => {
                // v2.0.6: font switch — flush so bytes already buffered under
                // the previous font's codepage never blend with the next
                // run's, and stamp new text with the font whose \fcharset
                // picks its codepage. (Mirrors the Python parser.)
                if let Some(fnum) = num {
                    if fnum >= 0 {
                        flush_bytes!();
                        cur_font = Some(fnum);
                    }
                }
            }
            "plain" => {
                // v2.0.6: \plain resets character formatting including the font.
                flush_bytes!();
                cur_font = None;
            }
            "ansicpg" => {
                if let Some(cp) = num {
                    if cp > 0 {
                        codepage = cp as u32;
                        if declared_codepage.is_none() {
                            declared_codepage = Some(cp as u32);
                        }
                    }
                }
            }
            "emdash" => {
                flush_bytes!();
                out.push('\u{2014}');
            }
            "endash" => {
                flush_bytes!();
                out.push('\u{2013}');
            }
            "bullet" => {
                flush_bytes!();
                out.push('\u{2022}');
            }
            "lquote" => {
                flush_bytes!();
                out.push('\u{2018}');
            }
            "rquote" => {
                flush_bytes!();
                out.push('\u{2019}');
            }
            "ldblquote" => {
                flush_bytes!();
                out.push('\u{201C}');
            }
            "rdblquote" => {
                flush_bytes!();
                out.push('\u{201D}');
            }
            "bin" => {
                if let Some(len) = num {
                    i = (i + len.max(0) as usize).min(n);
                }
            }
            _ => {}
        }
    }
    if pending_high.is_some() {
        out.push('\u{FFFD}'); // truncated pair at end of input
    }
    flush_bytes!();
    // v2.0.6: fold Arabic presentation forms (shaped glyphs / ligatures) to
    // their base letters — the same word stored as ﻟ / ﻠ / ﻼ must count as
    // one type, not three. Restricted NFKC via the generated
    // RTF_PRESENTATION_NFKC table; mirrored by _fold_arabic_presentation in
    // the Python parser (same Unicode data → identical results).
    let (text, folded) = fold_arabic_presentation(&out);
    let replacement_chars = text.matches('\u{FFFD}').count();
    let mut warnings: Vec<String> = Vec::new();
    if declared_codepage.is_none() && font_charsets.is_empty() {
        warnings.push(
            "no codepage declared (no \\ansicpg, no \\fcharset): non-UTF-8 \
             byte runs were decoded as Windows-1252 (RTF spec default)"
                .to_string(),
        );
    }
    if utf8_sniffed_runs > 0 {
        warnings.push(format!(
            "{} byte run(s) decoded as UTF-8 although a legacy codepage was \
             declared — the producer disagrees with its own header",
            utf8_sniffed_runs
        ));
    }
    if replacement_chars > 0 {
        warnings.push(format!(
            "{} undecodable byte(s) became U+FFFD",
            replacement_chars
        ));
    }
    if folded > 0 {
        warnings.push(format!(
            "{} Arabic presentation-form glyph(s) folded to base letters",
            folded
        ));
    }
    (text, warnings)
}

/// v2.0.6: fold Arabic presentation-form glyphs (U+FB50-U+FDFF /
/// U+FE70-FEFF) to their base letters using the generated
/// RTF_PRESENTATION_NFKC table. Returns (folded_text, chars_changed).
/// Code points in the blocks but absent from the table have identity NFKC
/// and pass through unchanged — identical to the Python per-char NFKC.
fn fold_arabic_presentation(s: &str) -> (String, usize) {
    let mut folded = String::with_capacity(s.len());
    let mut count = 0usize;
    for ch in s.chars() {
        let cp = ch as u32;
        let in_block =
            (0xFB50..=0xFDFF).contains(&cp) || (0xFE70..=0xFEFF).contains(&cp);
        if in_block {
            if let Ok(idx) = RTF_PRESENTATION_NFKC.binary_search_by_key(&cp, |e| e.0) {
                folded.push_str(RTF_PRESENTATION_NFKC[idx].1);
                count += 1;
                continue;
            }
        }
        folded.push(ch);
    }
    (folded, count)
}

/// Convert RTF files to plain UTF-8 text ("convert to low-size format").
/// Each .rtf input produces `<stem>.txt` in `out_dir` (or next to the
/// source file when `out_dir` is not given). Existing targets are never
/// overwritten — a numeric suffix ` (1)`, ` (2)`... is appended instead.
/// Converted outputs are registered in the recent-picks registry so the
/// next "Upload & Tag" accepts them without re-picking.
#[tauri::command]
async fn convert_corpus_files(
    app: tauri::AppHandle,
    paths: Vec<String>,
    out_dir: Option<String>,
) -> String {
    use tauri::Emitter;

    #[derive(Clone, serde::Serialize)]
    struct ConvertProgress {
        done: usize,
        total: usize,
        current_file: String,
    }

    let mut converted: Vec<serde_json::Value> = Vec::new();
    let mut converted_paths: Vec<String> = Vec::new();
    let mut errors: Vec<String> = Vec::new();
    let mut skipped: Vec<String> = Vec::new();
    // v2.0.6: honest conversion diagnostics — "converted" must never
    // silently mean "deformed" (e.g. a file with no declared codepage falls
    // back to cp1252 per the spec, and the user deserves to know).
    let mut warnings: Vec<String> = Vec::new();

    let rtf_paths: Vec<&String> = paths
        .iter()
        .filter(|p| {
            std::path::Path::new(p)
                .extension()
                .map(|e| e.to_string_lossy().to_lowercase() == "rtf")
                .unwrap_or(false)
        })
        .collect();
    for p in &paths {
        let is_rtf = std::path::Path::new(p)
            .extension()
            .map(|e| e.to_string_lossy().to_lowercase() == "rtf")
            .unwrap_or(false);
        if !is_rtf {
            skipped.push(format!(
                "'{}' is not an RTF file (only .rtf needs conversion — it is already ingested as-is)",
                std::path::Path::new(p)
                    .file_name()
                    .map(|n| n.to_string_lossy().into_owned())
                    .unwrap_or_else(|| p.clone())
            ));
        }
    }

    let total = rtf_paths.len();
    for (i, path_str) in rtf_paths.iter().enumerate() {
        let filename = std::path::Path::new(path_str)
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_else(|| path_str.to_string());
        let _ = app.emit(
            "corpus-convert-progress",
            ConvertProgress {
                done: i,
                total,
                current_file: filename.clone(),
            },
        );

        let validated = match validate_upload_path(path_str) {
            Ok(p) => p,
            Err(reason) => {
                errors.push(format!("'{}': {}", filename, reason));
                continue;
            }
        };

        let raw = match tokio::fs::read(&validated).await {
            Ok(b) => b,
            Err(e) => {
                errors.push(format!("'{}': cannot read ({})", filename, e));
                continue;
            }
        };
        if raw.is_empty() {
            skipped.push(format!("'{}' is empty", filename));
            continue;
        }

        let (text, file_warnings) = rtf_to_text_with_diagnostics(&raw);
        for w in &file_warnings {
            warn!(
                target: "convert",
                "{}: {}",
                filename, w
            );
            warnings.push(format!("'{}': {}", filename, w));
        }
        if text.trim().is_empty() {
            errors.push(format!(
                "'{}': conversion produced no text (the file may not be a valid RTF document)",
                filename
            ));
            continue;
        }

        // Output path: out_dir when given, else the source file's folder.
        let stem = validated
            .file_stem()
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_else(|| filename.clone());
        let parent = match &out_dir {
            Some(dir) if !dir.trim().is_empty() => PathBuf::from(dir),
            _ => validated
                .parent()
                .map(|p| p.to_path_buf())
                .unwrap_or_else(PathBuf::new),
        };
        let mut target = parent.join(format!("{}.txt", stem));
        let mut suffix = 1;
        while target.exists() {
            target = parent.join(format!("{} ({}).txt", stem, suffix));
            suffix += 1;
        }

        match tokio::fs::write(&target, text.as_bytes()).await {
            Ok(_) => {
                let bytes_in = raw.len();
                let bytes_out = text.len();
                info!(
                    target: "convert",
                    "converted {} ({} bytes) -> {} ({} bytes)",
                    filename, bytes_in,
                    target.display(), bytes_out
                );
                let target_str = target.to_string_lossy().into_owned();
                converted_paths.push(target_str.clone());
                converted.push(serde_json::json!({
                    "src": path_str,
                    "dst": target_str,
                    "bytes_in": bytes_in,
                    "bytes_out": bytes_out,
                    "warnings": file_warnings,
                }));
            }
            Err(e) => {
                errors.push(format!("'{}': cannot write {} ({})", filename, target.display(), e));
            }
        }
    }

    let _ = app.emit(
        "corpus-convert-progress",
        ConvertProgress { done: total, total, current_file: String::new() },
    );

    // Register outputs so upload_corpus_files accepts them without a new pick.
    if !converted_paths.is_empty() {
        register_picked(&converted_paths);
    }

    let total_in: u64 = converted
        .iter()
        .map(|c| c["bytes_in"].as_u64().unwrap_or(0))
        .sum();
    let total_out: u64 = converted
        .iter()
        .map(|c| c["bytes_out"].as_u64().unwrap_or(0))
        .sum();

    serde_json::json!({
        "ok": !converted.is_empty(),
        "converted": converted,
        "converted_paths": converted_paths,
        "bytes_in": total_in,
        "bytes_out": total_out,
        "errors": errors,
        "skipped": skipped,
        "warnings": warnings,
    }).to_string()
}

/// Open a native file-save dialog and write the given data to the chosen path.
/// Used by the export functions to save analysis results (xlsx, csv, svg, etc.)
/// directly to the user's disk. This bypasses the webview's download mechanism,
/// which can be unreliable inside Tauri.
///
/// Issue 5 fix: the previous implementation called `blocking_save_file()`
/// directly inside this async command, which risks stalling the IPC/async
/// runtime thread. Now we move the blocking dialog + file write onto a
/// dedicated blocking thread via `tauri::async_runtime::spawn_blocking`,
/// then await the result via a oneshot channel.
#[tauri::command]
async fn save_file_to_disk(
    app: tauri::AppHandle,
    filename: String,
    data: Vec<u8>,
) -> String {
    use tauri_plugin_dialog::DialogExt;
    use tokio::sync::oneshot;

    let (tx, rx) = oneshot::channel::<String>();
    let app_handle = app.clone();

    // Spawn the blocking dialog + file write on a dedicated blocking thread
    // so the async runtime's worker thread is not stalled.
    tauri::async_runtime::spawn_blocking(move || {
        let result = app_handle.dialog()
            .file()
            .add_filter("All files", &["*"])
            .set_file_name(&filename)
            .blocking_save_file();

        let response = match result {
            Some(file_path) => {
                let path_str = file_path.to_string();
                match std::fs::write(&path_str, &data) {
                    Ok(_) => {
                        info!(target: "dialog", "file saved: {} ({} bytes)", path_str, data.len());
                        serde_json::json!({
                            "ok": true,
                            "path": path_str,
                            "message": format!("File saved to {}", path_str)
                        }).to_string()
                    }
                    Err(e) => {
                        error!(target: "dialog", "failed to write file: {}", e);
                        serde_json::json!({
                            "ok": false,
                            "path": path_str,
                            "message": format!("Failed to write file: {}", e)
                        }).to_string()
                    }
                }
            }
            None => {
                serde_json::json!({
                    "ok": false,
                    "path": null,
                    "message": "Save cancelled by user"
                }).to_string()
            }
        };
        let _ = tx.send(response);
    });

    // Await the result from the blocking thread.
    match rx.await {
        Ok(response) => response,
        Err(e) => {
            error!(target: "dialog", "blocking thread panicked: {}", e);
            serde_json::json!({
                "ok": false,
                "path": null,
                "message": format!("Internal error: {}", e)
            }).to_string()
        }
    }
}

/// Read the engine's stdout and stderr log files so the UI can display
/// WHY the engine failed to start. This is the #1 diagnostic tool for
/// "engine offline" issues — the logs contain Python tracebacks, import
/// errors, port conflicts, etc.
#[tauri::command]
fn engine_logs(app: tauri::AppHandle) -> String {
    let log_path = match app.path().app_log_dir() {
        Ok(p) => p,
        Err(e) => return serde_json::json!({
            "ok": false,
            "stdout": "",
            "stderr": "",
            "message": format!("Cannot resolve log dir: {e}")
        }).to_string(),
    };

    let stdout_path = log_path.join("engine.stdout.log");
    let stderr_path = log_path.join("engine.stderr.log");

    let stdout = std::fs::read_to_string(&stdout_path).unwrap_or_default();
    let stderr = std::fs::read_to_string(&stderr_path).unwrap_or_default();

    // Truncate to last 8 KB to avoid sending megabytes to the webview
    let truncate = |s: String| -> String {
        const MAX: usize = 8 * 1024;
        if s.len() > MAX {
            let start = s.len() - MAX;
            format!("...[truncated, showing last 8KB]...\n{}", &s[start..])
        } else {
            s
        }
    };

    serde_json::json!({
        "ok": true,
        "stdout_path": stdout_path.display().to_string(),
        "stderr_path": stderr_path.display().to_string(),
        "stdout": truncate(stdout),
        "stderr": truncate(stderr),
    }).to_string()
}

/// Verify that the bundled PyInstaller sidecar binary exists in the app's
/// resources directory. This is the #1 diagnostic for "engine offline" on
/// fresh installs — if the sidecar isn't there, the installer was built
/// without it (local build script failure) and the app falls back to
/// looking for Python on the system (which usually isn't installed).
#[tauri::command]
fn verify_sidecar(app: tauri::AppHandle) -> String {
    let target = target_triple();

    let mut sidecar_found = false;
    let mut sidecar_path = String::new();
    let mut resource_dir = String::new();
    let mut layout = "none";

    if let Ok(resource) = app.path().resource_dir() {
        resource_dir = resource.display().to_string();

        // Check onedir layout first (preferred)
        let exe_name = if cfg!(windows) { "corpusmind-engine.exe" } else { "corpusmind-engine" };
        let onedir_candidate = resource.join("corpusmind-engine").join(exe_name);
        if onedir_candidate.exists() {
            sidecar_found = true;
            sidecar_path = onedir_candidate.display().to_string();
            layout = "onedir";
        }

        // Check onefile layout (legacy)
        if !sidecar_found {
            let onefile_name = if cfg!(windows) {
                format!("corpusmind-engine-{target}.exe")
            } else {
                format!("corpusmind-engine-{target}")
            };
            let onefile_candidate = resource.join(&onefile_name);
            if onefile_candidate.exists() {
                sidecar_found = true;
                sidecar_path = onefile_candidate.display().to_string();
                layout = "onefile";
            }
        }
    }

    // Also check what resolve_command would pick
    let sidecar_state: State<EngineSidecar> = app.state();
    let (program, args, wd) = sidecar_state.resolve_command(&app);

    serde_json::json!({
        "ok": sidecar_found,
        "sidecar_found": sidecar_found,
        "sidecar_path": sidecar_path,
        "resource_dir": resource_dir,
        "layout": layout,
        "target_triple": target,
        "resolved_program": program,
        "resolved_args": args.join(" "),
        "resolved_working_dir": wd.map(|d| d.display().to_string()).unwrap_or_else(|| "(none)".to_string()),
        "message": if sidecar_found {
            format!("Bundled sidecar found ({layout} layout) - engine should work.")
        } else {
            "Bundled sidecar NOT found. The installer was built without the engine embedded. Use the GitHub Actions release build, or rebuild with the full build script.".to_string()
        }
    }).to_string()
}

/// Returns the full system status: engine running? ollama running? ollama path?
#[tauri::command]
async fn system_status(app: tauri::AppHandle) -> String {
    // Check engine
    let engine_url = format!("http://{}:{}/api/v1/health", ENGINE_HOST, ENGINE_PORT);
    let engine_ok = match reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(3))
        .build()
    {
        Ok(c) => c.get(&engine_url).send().await
            .map(|r| r.status().is_success())
            .unwrap_or(false),
        Err(_) => false,
    };

    // Check Ollama
    let ollama_ok = match reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(3))
        .build()
    {
        Ok(c) => c.get("http://127.0.0.1:11434/api/tags").send().await
            .map(|r| r.status().is_success())
            .unwrap_or(false),
        Err(_) => false,
    };

    // Check LM Studio
    let lmstudio_ok = match reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(3))
        .build()
    {
        Ok(c) => c.get("http://127.0.0.1:1234/v1/models").send().await
            .map(|r| r.status().is_success())
            .unwrap_or(false),
        Err(_) => false,
    };

    // Get sidecar info
    let sidecar: State<EngineSidecar> = app.state();
    let (program, args, wd) = sidecar.resolve_command(&app);
    let wd_str = wd.map(|d| d.display().to_string()).unwrap_or_else(|| "(none)".to_string());

    // Get ollama path
    let ollama_path = OllamaManager::find_ollama().unwrap_or_else(|| "not found".to_string());

    serde_json::json!({
        "engine_running": engine_ok,
        "ollama_running": ollama_ok,
        "lmstudio_running": lmstudio_ok,
        "ollama_path": ollama_path,
        "engine_program": program,
        "engine_args": args.join(" "),
        "engine_working_dir": wd_str,
    }).to_string()
}

// ─── Unified provider health check ─────────────────────────────────
//
// The UI needs a single, authoritative source of truth for whether each
// provider (engine, Ollama, LM Studio) is reachable. Previously the UI
// relied on the engine's /api/v1/providers endpoint for Ollama + LM Studio
// health, but that creates a circular dependency: if the engine is down,
// ALL providers appear "not detected" even if they're running fine.
//
// This command checks ALL providers directly from Rust (via reqwest with
// no_proxy), giving the UI a reliable status that doesn't depend on the
// engine being up. The webview calls this on mount and polls every 5s.

/// Probe a URL with a no-proxy reqwest client. Returns Ok(()) on HTTP 2xx,
/// Err(message) on any failure.
async fn probe_url(client: &reqwest::Client, url: &str) -> Result<(), String> {
    match client.get(url).send().await {
        Ok(r) if r.status().is_success() => Ok(()),
        Ok(r) => Err(format!("HTTP {}", r.status())),
        Err(e) => {
            let msg = if e.is_connect() {
                "Connection refused".to_string()
            } else if e.is_timeout() {
                "Timeout".to_string()
            } else {
                e.to_string()
            };
            Err(msg)
        }
    }
}

/// Check ALL providers (engine + Ollama + LM Studio) from Rust in one call.
/// This is the authoritative source of truth for the UI's status badges.
///
/// Each provider is checked with .no_proxy() to bypass corporate VPNs that
/// would silently intercept loopback traffic. OLLAMA_HOST env var is
/// respected for custom Ollama configurations.
#[tauri::command]
async fn all_providers_health() -> String {
    let client = match reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(5))
        .build()
    {
        Ok(c) => c,
        Err(e) => {
            return serde_json::json!({
                "engine": {"healthy": false, "error": format!("HTTP client: {e}")},
                "ollama": {"healthy": false, "error": format!("HTTP client: {e}")},
                "lmstudio": {"healthy": false, "error": format!("HTTP client: {e}")},
            }).to_string();
        }
    };

    // Engine: check /api/v1/health
    let engine_url = format!("http://{}:{}/api/v1/health", ENGINE_HOST, ENGINE_PORT);
    let engine = match probe_url(&client, &engine_url).await {
        Ok(()) => serde_json::json!({"healthy": true, "url": engine_url, "error": null}),
        Err(e) => serde_json::json!({"healthy": false, "url": engine_url, "error": e}),
    };

    // Ollama: try OLLAMA_HOST env var first, then 127.0.0.1, then localhost
    let ollama_urls = {
        let mut urls = vec![
            "http://127.0.0.1:11434/api/tags".to_string(),
            "http://localhost:11434/api/tags".to_string(),
        ];
        if let Ok(host) = std::env::var("OLLAMA_HOST") {
            let normalized = if host.starts_with("http://") || host.starts_with("https://") {
                host
            } else if host.contains(':') {
                format!("http://{}", host)
            } else {
                format!("http://{}:11434", host)
            };
            urls.insert(0, format!("{}/api/tags", normalized));
        }
        urls
    };
    let mut ollama_healthy = false;
    let mut ollama_error = "All URLs failed".to_string();
    let mut ollama_url_used = String::new();
    for url in &ollama_urls {
        match probe_url(&client, url).await {
            Ok(()) => {
                ollama_healthy = true;
                ollama_url_used = url.clone();
                ollama_error.clear();
                break;
            }
            Err(e) => {
                ollama_error = format!("{} | {}", url, e);
            }
        }
    }
    let ollama_path = OllamaManager::find_ollama().unwrap_or_else(|| "not found".to_string());
    let ollama = serde_json::json!({
        "healthy": ollama_healthy,
        "url": if ollama_healthy { ollama_url_used } else { "http://127.0.0.1:11434".to_string() },
        "error": if ollama_healthy { serde_json::Value::Null } else { serde_json::Value::String(ollama_error) },
        "path": ollama_path,
    });

    // LM Studio: check /v1/models (OpenAI-compatible)
    let lmstudio_urls = vec![
        "http://127.0.0.1:1234/v1/models".to_string(),
        "http://localhost:1234/v1/models".to_string(),
    ];
    let mut lmstudio_healthy = false;
    let mut lmstudio_error = "All URLs failed".to_string();
    let mut lmstudio_url_used = String::new();
    for url in &lmstudio_urls {
        match probe_url(&client, url).await {
            Ok(()) => {
                lmstudio_healthy = true;
                lmstudio_url_used = url.clone();
                lmstudio_error.clear();
                break;
            }
            Err(e) => {
                lmstudio_error = format!("{} | {}", url, e);
            }
        }
    }
    let lmstudio = serde_json::json!({
        "healthy": lmstudio_healthy,
        "url": if lmstudio_healthy { lmstudio_url_used } else { "http://127.0.0.1:1234/v1".to_string() },
        "error": if lmstudio_healthy { serde_json::Value::Null } else { serde_json::Value::String(lmstudio_error) },
    });

    serde_json::json!({
        "engine": engine,
        "ollama": ollama,
        "lmstudio": lmstudio,
    }).to_string()
}

pub fn run() {
    env_logger::Builder::from_env(env_logger::Env::default().default_filter_or("info"))
        .format_timestamp_secs()
        .init();

    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_fs::init())
        .plugin(tauri_plugin_http::init())
        .manage(EngineSidecar::new())
        .manage(OllamaManager::new())
        .setup(|app| {
            let handle = app.handle().clone();

            // Start Ollama first (blocking, but fast — just spawns a process)
            {
                let ollama: State<OllamaManager> = handle.state();
                match ollama.start() {
                    Ok(_) => {
                        // Wait for Ollama to be ready (non-blocking — spawn in thread)
                        let handle_clone = handle.clone();
                        std::thread::spawn(move || {
                            let ollama: State<OllamaManager> = handle_clone.state();
                            ollama.wait_for_ready();
                        });
                    }
                    Err(e) => {
                        warn!(target: "ollama", "could not start Ollama: {e}");
                    }
                }
            }

            // Spawn the engine in a background thread so we don't block app startup.
            tauri::async_runtime::spawn(async move {
                let sidecar: State<EngineSidecar> = handle.state();
                if let Err(e) = sidecar.spawn(&handle) {
                    error!(target: "sidecar", "spawn failed: {e}");
                    return;
                }
                let handle_for_blocking = handle.clone();
                let result = tauri::async_runtime::spawn_blocking(move || {
                    let sidecar_ref = handle_for_blocking.state::<EngineSidecar>();
                    sidecar_ref.wait_for_health()
                }).await;
                match result {
                    Ok(Ok(())) => info!(target: "sidecar", "engine ready"),
                    // FIX 10 Step 4: If the engine died mid-wait (SidecarError::Health),
                    // write the diagnostic into the stderr log file so "Run Diagnostics"
                    // shows it. (SidecarError::Timeout = genuine hang — process still
                    // alive — don't overwrite the log, since stderr may still be empty.)
                    Ok(Err(SidecarError::Health(msg))) => {
                        error!(target: "sidecar", "engine not ready: {msg}");
                        if let Ok(log_dir) = handle.path().app_log_dir() {
                            let _ = std::fs::write(
                                log_dir.join("engine.stderr.log"),
                                format!("CorpusMind engine died while starting up.\n\n{msg}\n"),
                            );
                        }
                    }
                    Ok(Err(e)) => error!(target: "sidecar", "engine not ready: {e}"),
                    Err(e) => error!(target: "sidecar", "health check task panicked: {e}"),
                }
            });

            Ok(())
        })
        // NOTE (Issue 22, v1.2.4): there used to be an `.on_window_event`
        // hook here that called sidecar.shutdown() / ollama.shutdown() on
        // `WindowEvent::Destroyed`, kept "as a fallback" next to the
        // RunEvent-based cleanup below. That fallback WAS the bug: on macOS,
        // closing the window fires `Destroyed` while the app itself keeps
        // running (dock icon stays up, native macOS convention — verified in
        // Tauri source: `on_window_close` only deregisters the window, no
        // exit, no ExitRequested). So every plain window-close silently
        // killed a live engine AND a live `ollama serve`, which then stayed
        // dead until a full Cmd+Q quit + relaunch. Do NOT re-add a shutdown
        // call on `WindowEvent::Destroyed` — real quits are covered by the
        // RunEvent handler below, and window-reopen recovery is handled by
        // RunEvent::Reopen.
        // Post-2.0.3 hardening: native drag-drop registration. OS file drops
        // are handled HERE in Rust and registered into the same recent-picks
        // allowlist the file dialog uses — the webview can no longer add
        // paths to the allowlist itself (the removed JS-callable command let
        // any script do that, defeating F0-1; the dialog runs in Rust with a
        // user gesture, a webview event does not).
        // NOTE: like the Issue 22 note above, this is NOT a
        // `WindowEvent::Destroyed` hook and must NEVER call sidecar/ollama
        // shutdown — it is a per-webview event hook whose only job is
        // allowlist registration.
        .on_webview_event(|_webview, event| {
            if let tauri::WebviewEvent::DragDrop(tauri::DragDropEvent::Drop { paths, .. }) = event {
                // post-2.0.4: a dropped DIRECTORY is expanded into the supported
                // files it contains (recursive, subfolders included) BEFORE
                // registration, and both the folder and its files join the
                // allowlist — upload_corpus_files expands directories it
                // receives and re-validates every child against this set.
                let mut to_register: Vec<String> = Vec::new();
                let mut file_count = 0usize;
                for p in paths {
                    let s = p.to_string_lossy().into_owned();
                    to_register.push(s.clone());
                    let pb = std::path::PathBuf::from(&s);
                    if pb.is_dir() {
                        match walk_supported_files(&pb) {
                            Ok(files) => {
                                file_count += files.len();
                                to_register.extend(
                                    files.iter().map(|f| f.to_string_lossy().into_owned()),
                                );
                            }
                            Err(reason) => {
                                warn!(target: "dialog", "dropped folder '{}' walk failed: {}", s, reason);
                            }
                        }
                    } else {
                        file_count += 1;
                    }
                }
                register_picked(&to_register);
                info!(target: "dialog", "registered {} dropped path(s) ({} file(s) after folder expansion)", to_register.len(), file_count);
            }
        })
        .invoke_handler(tauri::generate_handler![
            engine_health,
            sidecar_status,
            ollama_health,
            system_status,
            all_providers_health,
            restart_engine,
            ensure_engine,
            restart_ollama,
            check_lmstudio,
            pick_model_file,
            pick_corpus_files,
            pick_corpus_folder,
            upload_corpus_files,
            convert_corpus_files,
            save_file_to_disk,
            engine_logs,
            verify_sidecar
        ])
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|app_handle, event| {
            // Issue 21.5 + Issue 22 (v1.2.4): the RunEvent handler is now the
            // ONLY place that kills the engine/Ollama on shutdown. History:
            // cleanup originally ran on WindowEvent::Destroyed — the wrong
            // hook (macOS keeps the app alive after the last window closes,
            // so every window-close killed a live backend under a live app;
            // programmatic AppHandle::exit() never emits Destroyed at all).
            // Issue 21.5 added these RunEvent arms but left the window hook
            // as a "fallback", preserving the bug; v1.2.4 removes the window
            // hook entirely and adds macOS Reopen recovery below.
            use tauri::RunEvent;
            match event {
                RunEvent::ExitRequested { .. } | RunEvent::Exit => {
                    // Fires reliably on a real quit: Cmd+Q / Quit menu item,
                    // or a programmatic app_handle.exit(). On Windows/Linux
                    // it also fires when the last window closes (platform
                    // convention is to exit). shutdown() is a no-op when
                    // there is no child, so double-firing is harmless.
                    let sidecar: State<EngineSidecar> = app_handle.state();
                    sidecar.shutdown();
                    let ollama: State<OllamaManager> = app_handle.state();
                    ollama.shutdown();
                }
                // macOS only: fires when the user clicks the dock icon while
                // the app has no visible windows — exactly the state left
                // behind after closing the window. Recreate the main window
                // if it is gone, then make sure the engine + Ollama are
                // actually ALIVE before restarting anything: restart_engine()
                // and restart_ollama() are force-restarts (each begins with
                // shutdown()), so calling them on healthy backends would
                // flush a warm bge-m3 out of memory and recreate the very
                // cold-start latency this handler exists to avoid.
                #[cfg(target_os = "macos")]
                RunEvent::Reopen { has_visible_windows, .. } => {
                    if !has_visible_windows && app_handle.get_webview_window("main").is_none() {
                        if let Some(cfg) = app_handle.config().app.windows.first().cloned() {
                            match tauri::WebviewWindowBuilder::from_config(app_handle, &cfg)
                                .and_then(|builder| builder.build())
                            {
                                Ok(_) => info!(target: "lifecycle", "main window recreated on reopen"),
                                Err(e) => error!(target: "lifecycle", "failed to recreate main window on reopen: {e}"),
                            }
                        }
                    }
                    if !has_visible_windows {
                        let handle = app_handle.clone();
                        tauri::async_runtime::spawn(async move {
                            let client = reqwest::Client::builder()
                                .no_proxy()
                                .timeout(Duration::from_secs(3))
                                .build();
                            let engine_ok = match &client {
                                Ok(c) => c
                                    .get(format!("http://{ENGINE_HOST}:{ENGINE_PORT}/api/v1/health"))
                                    .send()
                                    .await
                                    .map(|r| r.status().is_success())
                                    .unwrap_or(false),
                                Err(_) => false,
                            };
                            if !engine_ok {
                                info!(target: "lifecycle", "reopen: engine down - restarting it");
                                let msg = restart_engine(handle.clone()).await;
                                info!(target: "lifecycle", "reopen: engine restart result: {msg}");
                            }
                            let ollama_ok = match &client {
                                Ok(c) => c
                                    .get("http://127.0.0.1:11434/api/tags")
                                    .send()
                                    .await
                                    .map(|r| r.status().is_success())
                                    .unwrap_or(false),
                                Err(_) => false,
                            };
                            if !ollama_ok {
                                info!(target: "lifecycle", "reopen: Ollama down - restarting it");
                                let msg = restart_ollama(handle).await;
                                info!(target: "lifecycle", "reopen: Ollama restart result: {msg}");
                            }
                        });
                    }
                }
                _ => {}
            }
        });
}

/// Return the canonical Rust target triple for the build host.
///
/// Tauri's `externalBin` mechanism appends this triple to the binary name when
/// looking up sidecar executables (e.g. `corpusmind-engine-aarch64-apple-darwin`).
/// We hardcode the mapping instead of using `std::env::consts::{ARCH,OS,FAMILY}`
/// because those constants don't compose into a valid triple.
fn target_triple() -> &'static str {
    match (std::env::consts::ARCH, std::env::consts::OS) {
        ("aarch64", "macos") => "aarch64-apple-darwin",
        ("x86_64", "macos") => "x86_64-apple-darwin",
        ("aarch64", "linux") => "aarch64-unknown-linux-gnu",
        ("x86_64", "linux") => "x86_64-unknown-linux-gnu",
        ("x86_64", "windows") => "x86_64-pc-windows-msvc",
        ("aarch64", "windows") => "aarch64-pc-windows-msvc",
        (arch, os) => {
            // Best-effort fallback for unusual targets. This will likely not
            // match any bundled binary, but logging it here lets the dev fallback
            // take over cleanly.
            warn!(target: "sidecar", "unknown target triple for arch={arch} os={os}, sidecar lookup will fail");
            "unknown-target"
        }
    }
}

/// Strip the Windows extended-length path prefix (\\?\) from a path.
///
/// Tauri's `resource_dir()` returns paths with this prefix on Windows (e.g.,
/// `\\?\C:\Program Files\CorpusMind`). The PyInstaller bootloader doesn't
/// handle this prefix correctly — it can't find its `_internal/` directory
/// and crashes silently with no output. Stripping the prefix fixes the most
/// common cause of "engine fails to load with empty logs" on Windows.
fn strip_verbatim_prefix(path: &std::path::Path) -> std::path::PathBuf {
    let s = path.to_string_lossy();
    if s.starts_with(r"\\?\") {
        std::path::PathBuf::from(&s[4..])
    } else {
        path.to_path_buf()
    }
}


// --------------------------------------------------------------------------- //
// Tests — RTF → TXT conversion (the "convert to low-size format" feature).
// Run with: cargo test (inside desktop/src-tauri)
// --------------------------------------------------------------------------- //

// Post-2.0.3 hardening: the recent-picks registry is only writable from
// Rust (dialog + native drag-drop hook). These tests pin the validation
// contract: registered paths validate (in raw AND Windows `\\?\` extended
// form), unregistered/expired paths are rejected, and the sensitive-path
// denylist wins over a registered entry.
// Post-2.0.3 hardening: the per-file deadline must cover real ingest
// throughput (see per_file_timeout) — unit tests pin base/per-MB/cap.
#[cfg(test)]
mod upload_timeout_tests {
    use super::per_file_timeout;
    use std::time::Duration;

    #[test]
    fn small_file_gets_base_budget_only() {
        // Sub-MB files: 120 s base, no per-MB term.
        assert_eq!(per_file_timeout(0), Duration::from_secs(120));
        assert_eq!(per_file_timeout(1024 * 1024 - 1), Duration::from_secs(120));
    }

    #[test]
    fn one_mb_gets_base_plus_per_mb_budget() {
        assert_eq!(
            per_file_timeout(1024 * 1024),
            Duration::from_secs(120 + 150)
        );
    }

    #[test]
    fn five_mb_gets_870_seconds() {
        // 5 MB at the measured ~21 KB/s needs ~235 s; 120 + 5*150 = 870 s
        // leaves >3.5x head-room.
        assert_eq!(
            per_file_timeout(5 * 1024 * 1024),
            Duration::from_secs(870)
        );
    }

    #[test]
    fn large_file_is_capped_at_one_hour() {
        // 30 MB would be 4620 s by formula; the 3600 s cap bounds hangs.
        assert_eq!(
            per_file_timeout(30 * 1024 * 1024),
            Duration::from_secs(3600)
        );
        assert_eq!(
            per_file_timeout(50 * 1024 * 1024),
            Duration::from_secs(3600)
        );
        assert_eq!(
            per_file_timeout(500 * 1024 * 1024),
            Duration::from_secs(3600)
        );
    }
}

#[cfg(test)]
mod upload_registry_tests {
    use super::{picked_paths, register_picked, registry_key, validate_upload_path, PICK_TTL};
    use std::path::Path;
    use std::sync::atomic::{AtomicU32, Ordering};
    use std::time::{Duration, SystemTime};

    fn unique_temp_file(tag: &str) -> std::path::PathBuf {
        static COUNTER: AtomicU32 = AtomicU32::new(0);
        let n = COUNTER.fetch_add(1, Ordering::Relaxed);
        let p = std::env::temp_dir().join(format!(
            "corpusmind_registry_test_{}_{}_{}",
            std::process::id(),
            tag,
            n
        ));
        std::fs::write(&p, b"corpus text for the registry test").expect("write temp file");
        p
    }

    #[test]
    fn registered_temp_file_validates() {
        let p = unique_temp_file("ok");
        let s = p.to_string_lossy().into_owned();
        register_picked(&[s.clone()]);
        let validated = validate_upload_path(&s).expect("registered path must validate");
        assert_eq!(
            validated,
            p.canonicalize().unwrap_or_else(|_| p.clone()),
            "validation must return the canonical path"
        );
        let _ = std::fs::remove_file(&p);
    }

    #[test]
    fn registered_path_validates_with_or_without_canonical_prefix() {
        // Windows canonicalize() yields \\?\-prefixed paths; the native
        // drag-drop event delivers the plain form. Either stored form must
        // validate the other.
        let p1 = unique_temp_file("prefix1");
        let plain = p1.to_string_lossy().into_owned();
        register_picked(&[plain.clone()]);
        let extended = format!(r"\\?\{}", plain);
        assert!(
            super::is_path_picked(Path::new(&extended)),
            "extended-length form must hit a plain-form registry entry"
        );
        assert!(validate_upload_path(&extended).is_ok());

        let p2 = unique_temp_file("prefix2");
        let extended2 = format!(r"\\?\{}", p2.to_string_lossy());
        register_picked(&[extended2]);
        assert!(
            super::is_path_picked(&p2),
            "plain form must hit an extended-form registry entry"
        );
        assert!(validate_upload_path(&p2.to_string_lossy()).is_ok());

        let _ = std::fs::remove_file(&p1);
        let _ = std::fs::remove_file(&p2);
    }

    #[test]
    fn unregistered_temp_file_is_rejected_with_the_pick_message() {
        let p = unique_temp_file("reject");
        let s = p.to_string_lossy().into_owned();
        let err = validate_upload_path(&s)
            .expect_err("unregistered path must be rejected");
        assert!(
            err.contains("not recently picked"),
            "actual error: {err}"
        );
        let _ = std::fs::remove_file(&p);
    }

    #[test]
    fn sensitive_denylist_still_rejects_a_registered_ssh_style_path() {
        // Simulate a compromised dialog registering an id_rsa path: the
        // denylist must win over the registry.
        let dir = std::env::temp_dir().join(format!(
            "corpusmind_registry_test_ssh_{}",
            std::process::id()
        ));
        std::fs::create_dir_all(dir.join(".ssh")).expect("mkdir .ssh");
        let key = dir.join(".ssh").join("id_rsa");
        std::fs::write(&key, b"PRIVATE KEY").expect("write key");
        let s = key.to_string_lossy().into_owned();
        register_picked(&[s.clone()]);
        let err = validate_upload_path(&s)
            .expect_err("sensitive path must be rejected even when registered");
        assert!(err.contains("sensitive location"), "actual error: {err}");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn ttl_expiry_rejects_registered_path() {
        let p = unique_temp_file("ttl");
        let s = p.to_string_lossy().into_owned();
        register_picked(&[s.clone()]);
        assert!(super::is_path_picked(Path::new(&s)));
        // Backdate the entry past the TTL, bypassing register_picked.
        let backdated = SystemTime::now() - PICK_TTL - Duration::from_secs(5);
        picked_paths()
            .lock()
            .expect("registry mutex poisoned")
            .insert(registry_key(Path::new(&s)), backdated);
        assert!(
            !super::is_path_picked(Path::new(&s)),
            "expired pick must not validate"
        );
        let err = validate_upload_path(&s)
            .expect_err("expired pick must be rejected at validate time");
        assert!(err.contains("not recently picked"), "actual error: {err}");
        let _ = std::fs::remove_file(&p);
    }
}

#[cfg(test)]
mod rtf_tests {
    use super::{fold_arabic_presentation, rtf_encoding_for_charset, rtf_to_text, rtf_to_text_with_diagnostics, RTF_PRESENTATION_NFKC};

    #[test]
    fn plain_ascii_text_flows_through() {
        let rtf = br"{\rtf1\ansi Hello world, this is a corpus text.}";
        assert_eq!(rtf_to_text(rtf), "Hello world, this is a corpus text.");
    }

    #[test]
    fn font_table_and_stylesheet_are_dropped() {
        let rtf = br"{\rtf1\ansi{\fonttbl{\f0 Times New Roman;}{\f1 Arial;}}{\colortbl;\red0\green0\blue0;}{\stylesheet{\s1 Next;}}Body text here.}";
        assert_eq!(rtf_to_text(rtf), "Body text here.");
    }

    #[test]
    fn header_footer_pict_info_groups_are_dropped() {
        let rtf = br"{\rtf1{\info{\title Hidden Title}{\author Hidden Author}}{\header Head text}{\*\generator Riched20}Visible body}";
        let out = rtf_to_text(rtf);
        assert_eq!(out, "Visible body");
        assert!(!out.contains("Hidden"));
        assert!(!out.contains("Head text"));
        assert!(!out.contains("Riched20"));
    }

    #[test]
    fn par_makes_paragraph_breaks() {
        let rtf = br"{\rtf1 First paragraph.\par Second paragraph.\par Third.}";
        assert_eq!(rtf_to_text(rtf), "First paragraph.\n\nSecond paragraph.\n\nThird.");
    }

    #[test]
    fn unicode_escapes_produce_arabic_and_skip_fallback() {
        // \u1575 = ARABIC LETTER ALEF, followed by a 1-char fallback ('?')
        let rtf: &[u8] = b"{\\rtf1\\ansi\\ansicpg1256 \\u1575?\\u1604?\\u1593?";
        assert_eq!(rtf_to_text(rtf), "\u{0627}\u{0644}\u{0639}");
    }

    #[test]
    fn hex_escapes_decode_with_ansicpg1256_arabic() {
        // "ال" (alef + lam) in Windows-1256 is 0xC7 0xE1
        let rtf: &[u8] = b"{\\rtf1\\ansi\\ansicpg1256 \\'c7\\'e1}";
        assert_eq!(rtf_to_text(rtf), "\u{0627}\u{0644}");
    }

    #[test]
    fn hex_escapes_default_to_cp1252() {
        // 0xE9 in cp1252 = é
        let rtf: &[u8] = b"{\\rtf1\\ansi caf\\'e9}";
        assert_eq!(rtf_to_text(rtf), "caf\u{00E9}");
    }

    #[test]
    fn uc0_means_no_fallback_to_skip() {
        let rtf: &[u8] = b"{\\rtf1\\uc0\\u1575 \\u1604 }";
        assert_eq!(rtf_to_text(rtf), "\u{0627}\u{0644}");
    }

    #[test]
    fn starred_unknown_destination_group_is_skipped() {
        let rtf: &[u8] = b"{\\rtf1{\\*\\unknownProp should not appear}Real text}";
        assert_eq!(rtf_to_text(rtf), "Real text");
    }

    #[test]
    fn escaped_braces_and_backslash_are_literal() {
        let rtf: &[u8] = br"{\rtf1 a\{b\}c\\d}";
        assert_eq!(rtf_to_text(rtf), "a{b}c\\d");
    }

    #[test]
    fn tab_line_and_symbols_map() {
        let rtf: &[u8] = br"{\rtf1 a\tab b\line c\endash d\emdash e}";
        assert_eq!(rtf_to_text(rtf), "a\tb\nc\u{2013}d\u{2014}e");
    }

    #[test]
    fn nested_text_groups_keep_text() {
        let rtf: &[u8] = br"{\rtf1{\b bold }{\i italic } plain}";
        assert_eq!(rtf_to_text(rtf), "bold italic  plain");
    }

    #[test]
    fn field_results_are_kept_fldinst_dropped() {
        let rtf: &[u8] = b"{\\rtf1{\\field{\\*\\fldinst{PAGE }}{\\fldrslt 7}} done}";
        let out = rtf_to_text(rtf);
        assert!(out.contains("7"));
        assert!(!out.contains("PAGE"));
    }

    // ── v2.0.3 rebuild: negative \u escapes + surrogate pairs + pntext ──

    #[test]
    fn negative_unicode_escape_cjk() {
        // RTF writes code points >= U+8000 as the negative equivalent:
        // U+8FDE (连) = 36830 → \u-28706. The old parser skipped the minus
        // sign and produced U+7022 instead.
        let rtf: &[u8] = br"{\rtf1\ansi \u-28706 ?}";
        assert_eq!(rtf_to_text(rtf), "\u{8FDE}");
    }

    #[test]
    fn negative_unicode_escape_arabic_presentation() {
        // U+FDF2 (ﷲ, ARABIC LIGATURE ALLAH) = 65010 → \u-526.
        // v2.0.6: the converter folds Arabic presentation forms to their
        // base letters (restricted NFKC), so the ligature arrives as the
        // word itself — the same word must count as one type, not as a
        // shaped-glyph variant. (Python fixture: test_rtf_parsing.py)
        let rtf: &[u8] = br"{\rtf1\ansi \u-526 ?}";
        assert_eq!(rtf_to_text(rtf), "\u{0627}\u{0644}\u{0644}\u{0647}");
    }

    #[test]
    fn surrogate_pair_emoji() {
        // U+1F600 = \uD83D\uDE00 → written as \u-10179 ?\u-8704 ?
        // The old Rust code hit char::from_u32 → None and silently dropped
        // both halves.
        let rtf: &[u8] = br"{\rtf1\ansi \u-10179 ?\u-8704 ?}";
        assert_eq!(rtf_to_text(rtf), "\u{1F600}");
    }

    #[test]
    fn lone_surrogate_becomes_replacement_char() {
        let rtf: &[u8] = br"{\rtf1\ansi \u-10179 ?}";
        assert_eq!(rtf_to_text(rtf), "\u{FFFD}");
    }

    #[test]
    fn truncated_pair_at_end_of_input() {
        let rtf: &[u8] = br"{\rtf1\ansi \u-10179 ";
        assert_eq!(rtf_to_text(rtf), "\u{FFFD}");
    }

    #[test]
    fn pntext_bullet_group_is_skipped() {
        // Word writes list bullets in unstarred {\pntext ...} groups; the
        // old converter leaked \'95 / \bullet noise into every list item.
        let rtf: &[u8] =
            br"{\rtf1\ansi{\pntext \'95\tab}Item one.\par{\pntext \bullet\tab}Item two.\par}";
        let out = rtf_to_text(rtf);
        assert!(out.contains("Item one."));
        assert!(out.contains("Item two."));
        assert!(!out.contains('\u{2022}')); // \bullet
        assert!(!out.contains('\u{0095}')); // \'95 via cp1252
    }

    // ── post-2.0.3-tag hardening: group destinations + listtext ──
    // Same fixtures exist in engine/tests/test_rtf_parsing.py (lockstep).

    #[test]
    fn only_first_control_word_names_destination() {
        // The old parser reset the destination marker on the SECOND control
        // word of a group, so the 3rd word (\info here) was treated as the
        // group's destination again and "visible text" was wrongly dropped.
        let rtf: &[u8] = br"{\rtf1\ansi {\b\i\info visible text} after}";
        assert_eq!(rtf_to_text(rtf), "visible text after");
    }

    #[test]
    fn destination_word_after_properties_is_inert() {
        // Only the FIRST control word names a destination: a destination-looking
        // word at position 3/5/... is an inert property word per the RTF spec,
        // so its group's text must flow (the old parser flipped the group into
        // skip mode there and dropped "hidden").
        let rtf: &[u8] = br"{\rtf1\ansi {\b\i\b\i\pict hidden}kept}";
        assert_eq!(rtf_to_text(rtf), "hiddenkept");
    }

    #[test]
    fn listtext_numbering_fallback_is_skipped() {
        // {\listtext 1.\tab} is Word's modern (non-\pntext) list-numbering
        // fallback; the old converter leaked the "1." prefix into every item.
        let rtf: &[u8] =
            br"{\rtf1\ansi {\listtext 1.\tab}First item\par{\listtext \bullet\tab}Second item\par}";
        let out = rtf_to_text(rtf);
        assert_eq!(out, "First item\n\nSecond item\n\n");
        assert!(!out.contains('\u{2022}'));
    }

    #[test]
    fn leading_destinations_are_still_skipped() {
        // Guard: the destination fix must NOT resurrect header/info content.
        let rtf: &[u8] = br"{\rtf1{\info{\title Secret}}Body}";
        assert_eq!(rtf_to_text(rtf), "Body");
    }

    #[test]
    fn adjacent_unicode_escape_with_pending_fallback_keeps_second_char() {
        // An incoming \u control word is a NEW escape, never fallback text:
        // \uc1\u1575\u1604 must yield BOTH letters. The old parser swallowed
        // the second \u as if it were the pending fallback char (and its
        // skip_pending decrement was value-dead anyway — overwritten at the
        // end of the \u arm).
        let rtf: &[u8] = br"{\rtf1\ansi\uc1\u1575\u1604 }";
        assert_eq!(rtf_to_text(rtf), "\u{0627}\u{0644}");
    }

    // ───────────────── v2.0.6: Arabic encoding robustness ─────────────────
    // Same fixtures as engine/tests/test_v206_arabic_encoding.py — the two
    // parsers must stay in lockstep. Field report: Arabic RTF converted to
    // TXT by v2.0.5 came out deformed; root causes fixed here are raw high
    // bytes (F1), UTF-8 sniffing (F2), \fcharset resolution (F3),
    // presentation-form folding (F4), \ansicpg group scoping (F5), and
    // honest diagnostics (F6).

    fn hh(bytes: &[u8]) -> String {
        bytes.iter().map(|b| format!("\\'{b:02x}")).collect()
    }

    #[test]
    fn v206_fcharset178_without_ansicpg_decodes_arabic() {
        // Word writes the byte encoding per FONT: an Arabic document can
        // carry \fcharset178 and no \ansicpg at all. v2.0.5 fell back to
        // cp1252 and shredded every letter. This is the user's real case.
        let mut rtf = String::from(
            "{\\rtf1\\ansi{\\fonttbl{\\f0\\fswiss\\fcharset178 Arabic Font;}}\\f0\\fs24 ",
        );
        rtf.push_str(&hh(&[0xC7, 0xE1, 0xCC, 0xE3, 0xC7, 0xE4]));
        rtf.push('}');
        assert_eq!(
            rtf_to_text(rtf.as_bytes()),
            "\u{0627}\u{0644}\u{062c}\u{0645}\u{0627}\u{0646}" // الجمان
        );
    }

    #[test]
    fn v206_fcharset178_wins_over_cp1252_default_per_font() {
        // Latin font 0 (charset 0 → document codepage) and Arabic font 1
        // (\fcharset178): each run decodes under its own font's charset.
        let mut rtf = String::from(
            "{\\rtf1\\ansi{\\fonttbl{\\f0\\fcharset0 Times New Roman;}{\\f1\\fcharset178 Arabic;}}\\f0 ",
        );
        rtf.push_str(&hh(&[0xE9]));
        rtf.push_str(" \\f1 ");
        rtf.push_str(&hh(&[0xC7, 0xE1]));
        rtf.push('}');
        assert_eq!(rtf_to_text(rtf.as_bytes()), "\u{00e9} \u{0627}\u{0644}");
    }

    #[test]
    fn v206_ansicpg_still_used_when_font_charset_is_ansi() {
        // \fcharset0 = ANSI = the document codepage per the spec.
        let mut rtf = String::from(
            "{\\rtf1\\ansi\\ansicpg1256{\\fonttbl{\\f0\\fcharset0 Arial;}}\\f0 ",
        );
        rtf.push_str(&hh(&[0xC7, 0xE1]));
        rtf.push('}');
        assert_eq!(rtf_to_text(rtf.as_bytes()), "\u{0627}\u{0644}");
    }

    #[test]
    fn v206_font_table_never_leaks_into_output() {
        let rtf: &[u8] =
            br"{\rtf1\ansi{\fonttbl{\f0\fswiss\fcharset178 Arabic Font;}}\f0 text}";
        let out = rtf_to_text(rtf);
        assert_eq!(out, "text");
        assert!(!out.contains("Arabic Font"));
    }

    #[test]
    fn v206_unknown_charset_falls_back_to_document_codepage() {
        // charset 130 (Johab) and 255 (OEM) have no cross-runtime codec —
        // both parsers deliberately fall back to the document codepage.
        assert_eq!(rtf_encoding_for_charset(130), None);
        assert_eq!(rtf_encoding_for_charset(255), None);
        assert_eq!(rtf_encoding_for_charset(178), Some(1256));
        let mut rtf = String::from(
            "{\\rtf1\\ansi\\ansicpg1256{\\fonttbl{\\f0\\fcharset130 Weird;}}\\f0 ",
        );
        rtf.push_str(&hh(&[0xC7, 0xE1]));
        rtf.push('}');
        assert_eq!(rtf_to_text(rtf.as_bytes()), "\u{0627}\u{0644}");
    }

    #[test]
    fn v206_raw_cp1256_body_bytes_decode() {
        // F1: bare codepage bytes in the body are bytes, not Latin-1.
        // The bytes are سلام's cp1256 encoding (d3 e1 c7 e3), asserted via
        // the decoder itself in the Python fixture.
        let mut rtf: Vec<u8> = br"{\rtf1\ansi\ansicpg1256 ".to_vec();
        rtf.extend_from_slice(&[0xD3, 0xE1, 0xC7, 0xE3]);
        rtf.push(b'}');
        assert_eq!(
            rtf_to_text(&rtf),
            "\u{0633}\u{0644}\u{0627}\u{0645}"
        );
    }

    #[test]
    fn v206_raw_bytes_blend_with_hex_escapes_in_order() {
        // mixing \'hh and raw bytes inside one run keeps document order.
        // Literal care: br"\'d3" is the 4-byte escape sequence \ ' d 3 — a
        // plain b"\'d3" would DROP the backslash (\' is just an escaped
        // quote in a non-raw byte string) and the fixture would feed ASCII
        // text instead of an RTF escape. (CI round 1 caught exactly that.)
        let mut rtf: Vec<u8> = br"{\rtf1\ansi\ansicpg1256 ".to_vec();
        rtf.extend_from_slice(br"\'d3");
        rtf.extend_from_slice(b" \xe1 "); // raw cp1256 byte ل in the body
        rtf.extend_from_slice(br"\'c7\'e3");
        rtf.push(b'}');
        assert_eq!(
            rtf_to_text(&rtf),
            "\u{0633} \u{0644} \u{0627}\u{0645}" // س ل ا م
        );
    }

    #[test]
    fn v206_utf8_word_in_hex_escapes_is_sniffed() {
        // F2: UTF-8 bytes in \'hh under a cp1256 declaration (broken
        // producer) — word-length run decodes as UTF-8 + a warning is raised.
        let utf8 = "\u{0633}\u{0644}\u{0627}\u{0645}".as_bytes(); // سلام
        let mut rtf = String::from("{\\rtf1\\ansi\\ansicpg1256 ");
        rtf.push_str(&hh(utf8));
        rtf.push('}');
        let (text, warnings) = rtf_to_text_with_diagnostics(rtf.as_bytes());
        assert_eq!(text, "\u{0633}\u{0644}\u{0627}\u{0645}");
        assert!(warnings.iter().any(|w| w.contains("UTF-8")));
    }

    #[test]
    fn v206_single_utf8_char_pair_does_not_sniff() {
        // ONE multi-byte char — stays on the declared codepage. The
        // evidence-based threshold: real cp1256 files contain hundreds of
        // accidental valid-UTF-8 letter+punct PAIRS (60 in the user's file).
        let mut rtf = String::from("{\\rtf1\\ansi\\ansicpg1256 ");
        rtf.push_str(&hh(&[0xC3, 0xA9]));
        rtf.push('}');
        let (text, warnings) = rtf_to_text_with_diagnostics(rtf.as_bytes());
        // cp1256 decode (c3 → أ, a9 → ©), NOT the UTF-8 é
        assert_eq!(text, "\u{0623}\u{00a9}");
        assert!(warnings.iter().all(|w| !w.contains("UTF-8")));
    }

    #[test]
    fn v206_cp1256_letter_punct_pair_never_sniffs() {
        // THE measured false positive: ا، (c7 a1) is valid UTF-8 — a naive
        // sniff turned 60 of these into Latin-ext gibberish on the real file.
        let rtf: &[u8] = br"{\rtf1\ansi\ansicpg1256 \'c7\'a1}";
        let (text, warnings) = rtf_to_text_with_diagnostics(rtf);
        assert_eq!(text, "\u{0627}\u{060c}"); // ا،
        assert!(warnings.iter().all(|w| !w.contains("UTF-8")));
    }

    #[test]
    fn v206_ansicpg65001_decodes_utf8_directly() {
        // declared UTF-8 — no sniffing, exact decode
        let utf8 = "\u{0627}\u{0644}\u{0633}\u{0644}\u{0627}\u{0645} \u{0639}\u{0644}\u{064a}\u{0643}\u{0645}".as_bytes();
        let mut rtf = String::from("{\\rtf1\\ansi\\ansicpg65001 ");
        rtf.push_str(&hh(utf8));
        rtf.push('}');
        let (text, warnings) = rtf_to_text_with_diagnostics(rtf.as_bytes());
        assert_eq!(
            text,
            "\u{0627}\u{0644}\u{0633}\u{0644}\u{0627}\u{0645} \u{0639}\u{0644}\u{064a}\u{0643}\u{0645}"
        );
        assert!(warnings.iter().all(|w| !w.contains("UTF-8")));
    }

    #[test]
    fn v206_lam_alef_ligature_folds() {
        // F4: U+FEFB lam-alef isolated ligature → لا
        let rtf: &[u8] = br"{\rtf1\ansi \u65275?}";
        let (text, warnings) = rtf_to_text_with_diagnostics(rtf);
        assert_eq!(text, "\u{0644}\u{0627}");
        assert!(warnings
            .iter()
            .any(|w| w.contains("presentation-form")));
    }

    #[test]
    fn v206_shaped_letters_fold() {
        // U+FEDD/FEDE/FEDF/FEE0 = ل in its four presentation shapes
        let rtf: &[u8] =
            br"{\rtf1\ansi \u65245?\u65246?\u65247?\u65248?}";
        let (text, warnings) = rtf_to_text_with_diagnostics(rtf);
        assert_eq!(text, "\u{0644}\u{0644}\u{0644}\u{0644}");
        assert!(warnings
            .iter()
            .any(|w| w.contains("4 Arabic presentation-form")));
    }

    #[test]
    fn v206_fold_is_restricted_to_arabic_blocks() {
        // ﬁ (U+FB01) and ① (U+2460) are compatibility mappings too but MUST
        // NOT fold — blanket NFKC is a linguistic change far beyond Arabic.
        // ﬁ lives OUTSIDE the two presentation blocks → untouched.
        assert_eq!(fold_arabic_presentation("\u{FB01}").0, "\u{FB01}");
        assert_eq!(fold_arabic_presentation("\u{2460}").0, "\u{2460}");
        assert_eq!(fold_arabic_presentation("\u{0644}").0, "\u{0644}");
    }

    #[test]
    fn v206_ansicpg_is_group_scoped() {
        // F5: a nested \ansicpg cannot leak past its closing brace
        let rtf: &[u8] = br"{\rtf1\ansi{\ansicpg1256 \'c7\'e1}\par \'e9}";
        assert_eq!(rtf_to_text(rtf), "\u{0627}\u{0644}\n\n\u{00e9}");
    }

    #[test]
    fn v206_font_switch_flushes_byte_run() {
        // bytes under font 1 (cp1256) must not blend into font 0's run
        let mut rtf = String::from(
            "{\\rtf1\\ansi{\\fonttbl{\\f0\\fcharset0 Times;}{\\f1\\fcharset178 Arabic;}}\\f1 ",
        );
        rtf.push_str(&hh(&[0xC7, 0xE1]));
        rtf.push_str("\\f0 x}");
        assert_eq!(rtf_to_text(rtf.as_bytes()), "\u{0627}\u{0644}x");
    }

    #[test]
    fn v206_plain_resets_font() {
        let mut rtf = String::from(
            "{\\rtf1\\ansi{\\fonttbl{\\f0\\fcharset0 Times;}{\\f1\\fcharset178 Arabic;}}\\f1 x\\plain ",
        );
        rtf.push_str(&hh(&[0xE9]));
        rtf.push('}');
        assert_eq!(rtf_to_text(rtf.as_bytes()), "x\u{00e9}");
    }

    #[test]
    fn v206_no_codepage_declaration_warns_cp1252() {
        // F6: spec-correct cp1252 fallback, honestly reported
        let rtf: &[u8] = br"{\rtf1\ansi \'c7\'e1}";
        let (text, warnings) = rtf_to_text_with_diagnostics(rtf);
        assert_eq!(text, "\u{00c7}\u{00e1}");
        assert!(warnings.iter().any(|w| w.contains("Windows-1252")));
    }

    #[test]
    fn v206_replacement_chars_reported() {
        // cp1252 has undefined slots (0x81, 0x8D, 0x8F, 0x90, 0x9D)
        let rtf: &[u8] = br"{\rtf1\ansi\ansicpg1252 \'81\'8d\'8f}";
        let (text, warnings) = rtf_to_text_with_diagnostics(rtf);
        assert_eq!(text.matches('\u{FFFD}').count(), 3);
        assert!(warnings.iter().any(|w| w.contains("U+FFFD")));
    }

    #[test]
    fn v206_clean_file_has_no_warnings() {
        let mut rtf = String::from("{\\rtf1\\ansi\\ansicpg1256 ");
        rtf.push_str(&hh(&[0xD3, 0xE1, 0xC7, 0xE3]));
        rtf.push('}');
        let (_text, warnings) = rtf_to_text_with_diagnostics(rtf.as_bytes());
        assert!(warnings.is_empty(), "unexpected warnings: {warnings:?}");
    }

    #[test]
    fn v206_fold_table_matches_python_unicodedata_samples() {
        // The RTF_PRESENTATION_NFKC table was generated from the Unicode
        // character database (scripts/gen_rust_fold_table.py). These sample
        // entries pin the data both parsers rely on; the Python side uses
        // unicodedata directly and asserts the same values.
        let cases: &[(u32, &str)] = &[
            (0xFEFB, "\u{0644}\u{0627}"), // lam-alef isolated ligature
            (0xFEFC, "\u{0644}\u{0627}"), // lam-alef final ligature
            (0xFDF2, "\u{0627}\u{0644}\u{0644}\u{0647}"), // Allah ligature
            (0xFEDD, "\u{0644}"),         // lam isolated
            (0xFEE0, "\u{0644}"),         // lam medial
            (0xFE70, " \u{064B}"),        // fathatan isolated (leading space!)
        ];
        for (cp, want) in cases {
            let idx = RTF_PRESENTATION_NFKC
                .binary_search_by_key(cp, |e| e.0)
                .expect("code point must be in the fold table");
            assert_eq!(RTF_PRESENTATION_NFKC[idx].1, *want, "cp {cp:#x}");
        }
    }
}

// CI (v2.0.5 prep) caught this: the folder-walk tests were appended INSIDE
// mod rtf_tests, whose only import is rtf_to_text — cargo check passes (test
// modules are not compiled) but cargo test fails with E0425 for
// walk_supported_files / FOLDER_WALK_MAX_*. Own module, own imports.

#[cfg(test)]
mod folder_walk_tests {
    use super::{walk_supported_files, FOLDER_WALK_MAX_DEPTH, FOLDER_WALK_MAX_FILES};

    // ── post-2.0.4: folder ingestion walk ──────────────────────────────────────

    /// Unique scratch dir; cleaned up when the guard drops.
    struct WalkScratch(std::path::PathBuf);
    impl WalkScratch {
        fn new(tag: &str) -> Self {
            let base = std::env::temp_dir().join(format!(
                "cm-walk-test-{}-{}-{}",
                tag,
                std::process::id(),
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_nanos())
                    .unwrap_or(0)
            ));
            std::fs::create_dir_all(&base).expect("create scratch dir");
            WalkScratch(base)
        }
        fn file(&self, rel: &str) -> std::path::PathBuf {
            let p = self.0.join(rel);
            if let Some(parent) = p.parent() {
                std::fs::create_dir_all(parent).expect("create parent");
            }
            std::fs::write(&p, b"corpus text").expect("write file");
            p
        }
    }
    impl Drop for WalkScratch {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn folder_walk_collects_supported_files_recursively() {
        let scratch = WalkScratch::new("collect");
        scratch.file("a.txt");
        scratch.file("sub/b.DOCX"); // extension match is case-insensitive
        scratch.file("sub/deeper/c.rtf");
        scratch.file("no_ext"); // ignored — no extension
        scratch.file("unsupported.exe"); // ignored — not parseable
        scratch.file("sub/unsupported.json"); // ignored — not parseable

        let out = walk_supported_files(&scratch.0).expect("walk ok");
        let names: Vec<String> = out
            .iter()
            .map(|p| p.file_name().unwrap().to_string_lossy().into_owned())
            .collect();
        assert_eq!(names, vec!["a.txt", "b.DOCX", "c.rtf"]); // sorted, only supported
    }

    #[test]
    fn folder_walk_skips_hidden_and_junk_directories() {
        let scratch = WalkScratch::new("junk");
        scratch.file("keep.txt");
        scratch.file(".hidden/secret.txt"); // dotted dir skipped
        scratch.file(".hiddot.txt"); // dotted FILE skipped
        scratch.file("node_modules/pkg.txt"); // junk dir skipped
        scratch.file("__pycache__/junk.txt"); // junk dir skipped
        scratch.file("$RECYCLE.BIN/deleted.txt"); // Windows junk skipped
        scratch.file("System Volume Information/sys.txt"); // Windows junk skipped

        let out = walk_supported_files(&scratch.0).expect("walk ok");
        assert_eq!(out.len(), 1);
        assert!(out[0].ends_with("keep.txt"));
    }

    #[test]
    fn folder_walk_errors_past_file_cap() {
        let scratch = WalkScratch::new("cap");
        // FOLDER_WALK_MAX_FILES + 1 supported files → the walk must fail
        // loudly rather than return a truncated batch.
        for i in 0..=FOLDER_WALK_MAX_FILES {
            scratch.file(&format!("f{:05}.txt", i));
        }
        let result = walk_supported_files(&scratch.0);
        assert!(result.is_err(), "walk must error past the file cap");
        let msg = result.err().unwrap();
        assert!(msg.contains(&FOLDER_WALK_MAX_FILES.to_string()));
    }

    #[test]
    fn folder_walk_prunes_deeper_than_depth_cap() {
        let scratch = WalkScratch::new("deep");
        // Build a chain deeper than FOLDER_WALK_MAX_DEPTH with a supported
        // file at the very bottom; the walk must terminate (loop guard) and
        // simply not collect past the cap.
        let mut rel = String::new();
        for i in 0..(FOLDER_WALK_MAX_DEPTH + 3) {
            rel = if rel.is_empty() {
                format!("d{}", i)
            } else {
                format!("{}/d{}", rel, i)
            };
        }
        scratch.file(&format!("{}/bottom.txt", rel));
        scratch.file("shallow.txt");

        let out = walk_supported_files(&scratch.0).expect("walk ok (terminates)");
        assert_eq!(out.len(), 1);
        assert!(out[0].ends_with("shallow.txt"));
    }

    #[test]
    fn folder_walk_reports_unreadable_folder_as_error() {
        let missing = std::env::temp_dir().join(format!(
            "cm-walk-missing-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_nanos())
                .unwrap_or(0)
        ));
        let result = walk_supported_files(&missing);
        assert!(result.is_err());
    }
}
