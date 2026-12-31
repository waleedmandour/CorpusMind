/**
 * Engine API client.
 *
 * Talks to corpusmind-engine over HTTP.
 *
 *  - `vite dev` (localhost:5173):        relative "/api/..." paths, proxied to
 *                                        :8765 by vite.config.ts's server.proxy.
 *  - Hosted PWA (e.g. Vercel):            VITE_ENGINE_URL baked in at build time
 *                                        (see docs/BUILD_GUIDE.md).
 *  - Tauri desktop app (packaged build):  the bundled frontend is served from a
 *                                        tauri://localhost / *.localhost origin,
 *                                        NOT the Vite dev server, so relative
 *                                        "/api/..." fetches never reach the
 *                                        sidecar unless VITE_ENGINE_URL was
 *                                        baked in at build time. We self-heal:
 *                                        if no VITE_ENGINE_URL was configured
 *                                        AND we detect we're running inside
 *                                        Tauri, default to the sidecar's fixed,
 *                                        hardcoded address (see ENGINE_HOST /
 *                                        ENGINE_PORT constants in
 *                                        desktop/src-tauri/src/lib.rs — always
 *                                        127.0.0.1:8765 for the desktop shell).
 *
 * CRITICAL (Windows desktop fix, 2026-07):
 *   Inside the Tauri webview we use @tauri-apps/plugin-http's `fetch()`
 *   instead of the browser's native `fetch()`. The plugin routes the request
 *   through Rust's `reqwest`, which is NOT subject to the webview's CORS
 *   preflight, Private/Local Network Access (PNA/LNA) restrictions, or
 *   mixed-content rules. This is the Tauri team's official recommendation
 *   (tauri-apps/tauri#11260) and eliminates the "Detected (API unreachable)"
 *   amber state on Windows desktop builds where the webview origin
 *   (http://tauri.localhost) cannot reach the sidecar (http://127.0.0.1:8765)
 *   via native fetch due to these browser-security checks.
 *   In browser/PWA mode (not Tauri) we fall back to the native fetch.
 */

/**
 * Detect whether the frontend is running inside the Tauri desktop webview.
 *
 * Tauri v2 injects `window.__TAURI_INTERNALS__` (the IPC bridge) even when
 * `withGlobalTauri` is false (this project's config). `window.__TAURI__` is
 * only present when `withGlobalTauri` is true, but we check it too for
 * robustness across configs. This helper is exported so other modules
 * (HomeView, SettingsView) can reuse it instead of re-implementing the same
 * global sniff.
 */
export function isTauriRuntime(): boolean {
  if (typeof window === "undefined") return false;
  const w = window as any;
  return typeof w.__TAURI_INTERNALS__ !== "undefined" || typeof w.__TAURI__ !== "undefined";
}

const configuredEngineUrl = import.meta.env.VITE_ENGINE_URL as string | undefined;

export const ENGINE_BASE =
  configuredEngineUrl ?? (isTauriRuntime() ? "http://127.0.0.1:8765" : "");
// empty string ("") → same-origin, relies on the Vite dev proxy in `vite dev`.

// ----------------------------------------------------------------------- //
// Runtime engine attachment (Settings → Engine Connection).
//
// A static hosted build (e.g. the Vercel PWA) ships with NO engine URL —
// but it does not have to stay a disconnected showcase. Any user can attach
// an engine at runtime, straight from the UI, and the SAME hosted PWA
// becomes a full analysis client for:
//   - the engine inside the running desktop app (http://127.0.0.1:8765).
//     Loopback targets are exempt from mixed-content blocking in Chromium
//     and Firefox, so an https page may talk to a local engine; the engine
//     answers Private-Network-Access preflights (app/main.py) and ships
//     the hosted PWA origin in its default CORS list.
//   - any self-hosted engine (docs/BUILD_GUIDE.md §5): needs a
//     browser-reachable URL (https, or localhost), its URL in the engine's
//     CORPUSMIND_CORS_ORIGINS allow-list, and its CORPUSMIND_AUTH_TOKEN if
//     it binds a non-loopback host.
// The URL (+ optional bearer token) persists in localStorage so the
// attachment survives reloads. Resolution precedence mirrors the classroom
// session: student session (teacher-administered) > runtime attachment >
// build-time VITE_ENGINE_URL / same-origin default.
// ----------------------------------------------------------------------- //

const ATTACHED_ENGINE_KEY = "corpusmind-engine-url";
const ATTACHED_ENGINE_TOKEN_KEY = "corpusmind-engine-token";

/** Normalize a user-provided engine URL: trim + strip trailing slashes.
 * Deliberately NO scheme guessing: "127.0.0.1:8765" alone is not a valid
 * fetch URL, so the UI placeholder and hints always show the full
 * "http://127.0.0.1:8765" form. */
function normalizeEngineUrl(raw: string): string {
  return raw.trim().replace(/\/+$/, "");
}

/** The runtime-attached engine URL, or "" when none was attached. */
export function getAttachedEngineUrl(): string {
  try {
    return normalizeEngineUrl(localStorage.getItem(ATTACHED_ENGINE_KEY) ?? "");
  } catch {
    return "";
  }
}

/** Optional bearer token for the attached engine (remote engines that set
 * CORPUSMIND_AUTH_TOKEN require it; loopback engines never do). */
export function getAttachedEngineToken(): string {
  try {
    return localStorage.getItem(ATTACHED_ENGINE_TOKEN_KEY) ?? "";
  } catch {
    return "";
  }
}

/** Persist a runtime attachment. The caller (EngineAttachCard) reloads the
 * page afterwards so every boot-time gate (main.tsx, HomeView, Smart
 * Troubleshooting) re-evaluates against the now-attached engine. */
export function setAttachedEngine(url: string, token = ""): void {
  try {
    const normalized = normalizeEngineUrl(url);
    if (normalized) localStorage.setItem(ATTACHED_ENGINE_KEY, normalized);
    else localStorage.removeItem(ATTACHED_ENGINE_KEY);
    if (normalized && token.trim()) localStorage.setItem(ATTACHED_ENGINE_TOKEN_KEY, token.trim());
    else localStorage.removeItem(ATTACHED_ENGINE_TOKEN_KEY);
  } catch {
    /* private mode — attachment lives for this page load only */
  }
}

/** Drop the runtime attachment (back to the build-time configuration). */
export function clearAttachedEngine(): void {
  try {
    localStorage.removeItem(ATTACHED_ENGINE_KEY);
    localStorage.removeItem(ATTACHED_ENGINE_TOKEN_KEY);
  } catch {
    /* ignore */
  }
}

// ----------------------------------------------------------------------- //
// v1.2.9 Student Mode (classroom client)
//
// When the PWA is opened in student mode (?mode=student served by the
// classroom Caddy sidecar), it connects to a CONFIGURED server instead of
// localhost and presents the student bearer token on every API call. The
// server URL + token persist in localStorage so a refresh keeps the
// session. All teacher-only UI is hidden elsewhere in the app (Sidebar,
// CommandPalette, corpus views); this block is just the transport layer.
// ----------------------------------------------------------------------- //

const STUDENT_SERVER_KEY = "corpusmind-student-server";
const STUDENT_TOKEN_KEY = "corpusmind-student-token";

export function getStudentServer(): string {
  try {
    return (localStorage.getItem(STUDENT_SERVER_KEY) ?? "").replace(/\/+$/, "");
  } catch {
    return "";
  }
}

export function setStudentSession(serverUrl: string, token: string): void {
  try {
    localStorage.setItem(STUDENT_SERVER_KEY, serverUrl.replace(/\/+$/, ""));
    if (token) localStorage.setItem(STUDENT_TOKEN_KEY, token);
  } catch {
    /* private mode — session lives for this page load only */
  }
}

export function getStudentToken(): string {
  try {
    return localStorage.getItem(STUDENT_TOKEN_KEY) ?? "";
  } catch {
    return "";
  }
}

export function clearStudentSession(): void {
  try {
    localStorage.removeItem(STUDENT_SERVER_KEY);
    localStorage.removeItem(STUDENT_TOKEN_KEY);
  } catch {
    /* ignore */
  }
}

const STUDENT_SESSION_KEY = "corpusmind-classroom-session";

/** Random per-browser-session ID sent as X-CorpusMind-Session. The engine
 * uses it ONLY to assign a stable anonymous alias (S-1, S-2, …) in the
 * classroom audit log — it is not an credential and grants nothing. */
function classroomSessionId(): string {
  try {
    let id = sessionStorage.getItem(STUDENT_SESSION_KEY);
    if (!id) {
      id =
        typeof crypto !== "undefined" && "randomUUID" in crypto
          ? crypto.randomUUID()
          : `s-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
      sessionStorage.setItem(STUDENT_SESSION_KEY, id);
    }
    return id;
  } catch {
    return "";
  }
}

/** Resolve the API base per request: the classroom server in student
 * mode, the runtime-attached engine (Settings → Engine Connection), or the
 * classic localhost/VITE_ENGINE_URL base. */
export function getEngineBase(): string {
  const student = getStudentServer();
  if (student) return student;
  const attached = getAttachedEngineUrl();
  if (attached) return attached;
  return ENGINE_BASE;
}

// ----------------------------------------------------------------------- //
// v1.2.14-2 (PWA hotfix): "is there an engine this build can talk to?"
//
// A production browser build served from a STATIC host (e.g. the Vercel
// demo) with no VITE_ENGINE_URL baked in has NO engine: ENGINE_BASE is ""
// (same-origin) and the static host has no /api/v1 routes, so every probe
// is a guaranteed 404. Probing anyway produced exactly that — the deploy's
// own 404 page, captured by Smart Troubleshooting as a phantom "HTTP 404:
// NOT_FOUND" issue (reported 2026-10-15).
//
// engineAttached() is false exactly in that case, and every always-on
// health/version/provider probe short-circuits to a synthetic offline
// response instead of hitting the network. Callers keep their existing
// logic (status !== "ok" → offline UI) with zero per-view changes.
//
// True (probe as before) when:
//   - Tauri desktop  → sidecar at 127.0.0.1:8765 (fixed address),
//   - runtime attachment → user attached an engine in Settings
//     (EngineAttachCard); probes go to that URL via getEngineBase(),
//   - vite dev       → same-origin + dev-server proxy (vite.config.ts),
//   - VITE_ENGINE_URL configured → hosted PWA with a real engine URL.
// ----------------------------------------------------------------------- //
// v1.2.14-8 (r8, P0-4): a STUDENT session implies an attached engine —
// getEngineBase() routes every student call to the student server (see
// below), so the status probes must go there too. Without this clause the
// student browser saw the "engine offline" badge and false provider chips
// while its actual data calls worked fine — the status UI lied.
export function engineAttached(): boolean {
  if (isTauriRuntime()) return true;
  if (getStudentServer()) return true;
  if (getAttachedEngineUrl()) return true;
  if (configuredEngineUrl) return true;
  if (import.meta.env.DEV) return true;
  return false;
}

/** Synthetic offline HealthResponse for unattached builds. */
const UNATTACHED_HEALTH: HealthResponse = {
  status: "offline",
  engine: "none",
  version: "not-attached",
};

/** Synthetic ProvidersResponse for unattached builds — mirrors what the
 * engine would answer when every provider is unreachable, so all existing
 * chip/notice logic keeps working untouched. */
const UNATTACHED_PROVIDERS: ProvidersResponse = {
  providers: [
    { name: "ollama", healthy: false, error: "No engine attached to this deployment" },
    { name: "lmstudio", healthy: false, error: "No engine attached to this deployment" },
    { name: "cloud", healthy: false, error: "No engine attached to this deployment" },
  ],
};

/** Synthetic classroom status for unattached builds — phase "off" makes the
 * taskbar chip hide itself; every field the Settings card reads has a
 * neutral value. */
const SERVER_MODE_OFF: ServerModeStatus = {
  enabled: false,
  phase: "off",
  mode: "simple",
  https_port: 0,
  http_port: 0,
  caddy_running: false,
  caddy_binary_found: false,
  caddy_version: null,
  caddy_error: "",
  web_dist_bundled: false,
  lan_ips: [],
  urls: { app: "", server: "" },
  student_model: "",
  num_parallel: 0,
  students_active: 0,
  max_students: null,
  students_max: null,
  students_cap_source: "unknown",
  students_joined_total: 0,
  chats_total: 0,
  audit_enabled: false,
  audit_dir: "",
  ollama_queue_depth: null,
  ollama_running_models: null,
  config_path: "",
};

// ----------------------------------------------------------------------- //
// Types
// ----------------------------------------------------------------------- //

export interface HealthResponse {
  status: string;
  engine: string;
  version: string;
}

export interface ProviderInfo {
  name: "ollama" | "lmstudio" | "cloud";
  healthy: boolean;
  base_url?: string;
  default_model?: string;
  error?: string;
}

export interface ProvidersResponse {
  providers: ProviderInfo[];
}

// ----------------------------------------------------------------------- //
// Native (Rust-side) provider health — the authoritative source of truth.
//
// The `all_providers_health` Tauri command checks engine + Ollama + LM Studio
// directly from Rust (via reqwest with .no_proxy()), bypassing the webview's
// fetch path entirely. This avoids the circular dependency where Ollama/LM
// Studio health was previously read from the engine's /api/v1/providers
// endpoint — which fails when the engine itself is down, making ALL
// providers appear "not detected" even when they're running fine.
//
// The UI uses this as the PRIMARY status source; the engine's /providers
// endpoint is now only used for the model list (default_model, base_url).
// ----------------------------------------------------------------------- //

export interface NativeProviderHealth {
  healthy: boolean;
  url: string;
  error: string | null;
  path?: string;
}

export interface NativeProvidersHealth {
  engine: NativeProviderHealth;
  ollama: NativeProviderHealth;
  lmstudio: NativeProviderHealth;
}

/** Lazy-loaded Tauri invoke, cached after first call. */
let _invoke: ((cmd: string, args?: Record<string, unknown>) => Promise<unknown>) | null = null;
async function getInvoke(): Promise<typeof import("@tauri-apps/api/core").invoke> {
  if (_invoke) return _invoke as typeof import("@tauri-apps/api/core").invoke;
  const mod = await import("@tauri-apps/api/core");
  _invoke = mod.invoke;
  return mod.invoke;
}

/**
 * Query the Rust-side `all_providers_health` command for the authoritative
 * status of all three providers. Returns null when not running inside Tauri
 * (browser/PWA mode — the UI falls back to the engine's /providers endpoint).
 */
export async function nativeProvidersHealth(): Promise<NativeProvidersHealth | null> {
  if (!isTauriRuntime()) return null;
  try {
    const invoke = await getInvoke();
    const raw = (await invoke("all_providers_health")) as string;
    return JSON.parse(raw) as NativeProvidersHealth;
  } catch (e) {
    console.error("[nativeProvidersHealth] failed:", e);
    return null;
  }
}

/** Restart the engine sidecar from Rust. Returns the result message. */
export async function nativeRestartEngine(): Promise<{
  ok: boolean;
  engine_running: boolean;
  message: string;
  diagnostics?: { program: string; args: string; working_dir: string; hint: string };
}> {
  if (!isTauriRuntime()) {
    throw new Error("Engine restart is only available in the desktop app.");
  }
  const invoke = await getInvoke();
  const raw = (await invoke("restart_engine")) as string;
  return JSON.parse(raw);
}

/**
 * v1.2.5: ask the shell to probe the engine and restart it ONLY if it is
 * actually down. Used by jsonFetch's connection-error self-heal so a dead
 * or still-booting engine recovers without user intervention (and without
 * restarting a healthy engine — the shell probes health first).
 */
export async function ensureEngine(): Promise<{
  restarted: boolean;
  engine_running: boolean;
  message: string;
}> {
  if (!isTauriRuntime()) {
    throw new Error("Engine self-heal is only available in the desktop app.");
  }
  const invoke = await getInvoke();
  const raw = (await invoke("ensure_engine")) as string;
  return JSON.parse(raw);
}

/**
 * v1.2.5: map raw connection-level failures (the Tauri HTTP plugin's
 * reqwest "error sending request for url …", browser "Failed to fetch", …)
 * to an actionable message instead of leaking plugin internals into error
 * cards. HTTP-status errors ("HTTP 502: {…}") pass through untouched —
 * callers parse those bodies into friendly cards.
 */
function friendlyEngineError(e: unknown): Error {
  const msg = e instanceof Error ? e.message : String(e);
  if (
    /error sending request|Failed to fetch|NetworkError|ECONNREFUSED|connection refused|load failed/i.test(
      msg,
    )
  ) {
    return new Error(
      "The analysis engine is not responding. It was restarted automatically - " +
        "try again in a few seconds. If this persists, open Settings → System and " +
        "click 'Restart engine', then check the engine logs there.",
    );
  }
  return e instanceof Error ? e : new Error(msg);
}

/** Restart Ollama from Rust. Returns the result message + path. */
export async function nativeRestartOllama(): Promise<{
  ok: boolean;
  ollama_running: boolean;
  ollama_path: string;
  message: string;
  hint?: string;
}> {
  if (!isTauriRuntime()) {
    throw new Error("Ollama restart is only available in the desktop app.");
  }
  const invoke = await getInvoke();
  const raw = (await invoke("restart_ollama")) as string;
  return JSON.parse(raw);
}

/** Check LM Studio health from Rust (no auto-start — it's a GUI app). */
export async function nativeCheckLmStudio(): Promise<{
  ok: boolean;
  lmstudio_running: boolean;
  url?: string;
  message: string;
}> {
  if (!isTauriRuntime()) {
    throw new Error("LM Studio check is only available in the desktop app.");
  }
  const invoke = await getInvoke();
  const raw = (await invoke("check_lmstudio")) as string;
  return JSON.parse(raw);
}

/** Fetch engine stdout/stderr logs from Rust (for the diagnostics panel). */
export async function nativeEngineLogs(): Promise<{
  ok: boolean;
  stdout_path: string;
  stderr_path: string;
  stdout: string;
  stderr: string;
}> {
  if (!isTauriRuntime()) {
    throw new Error("Engine logs are only available in the desktop app.");
  }
  const invoke = await getInvoke();
  const raw = (await invoke("engine_logs")) as string;
  return JSON.parse(raw);
}

/** Verify the bundled sidecar binary exists (for the diagnostics panel). */
export async function nativeVerifySidecar(): Promise<{
  ok: boolean;
  sidecar_found: boolean;
  sidecar_path: string;
  resource_dir: string;
  layout: string;
  target_triple: string;
  expected_name?: string;
  resolved_program: string;
  resolved_args: string;
  resolved_working_dir: string;
  message: string;
}> {
  if (!isTauriRuntime()) {
    throw new Error("Sidecar verification is only available in the desktop app.");
  }
  const invoke = await getInvoke();
  const raw = (await invoke("verify_sidecar")) as string;
  return JSON.parse(raw);
}

/**
 * Open a native file picker dialog to select a local model file (.gguf).
 * Returns the selected file path, or throws if the user cancelled.
 * Used by the Ollama "Import from file" flow so the user doesn't have to
 * type the full path manually.
 */
export async function nativePickModelFile(): Promise<{
  ok: boolean;
  path: string | null;
  message: string;
}> {
  if (!isTauriRuntime()) {
    throw new Error("File picker is only available in the desktop app.");
  }
  const invoke = await getInvoke();
  const raw = (await invoke("pick_model_file")) as string;
  return JSON.parse(raw);
}

/**
 * Open a native file picker dialog to select multiple corpus text files.
 * Returns the selected file paths (array), or empty array if cancelled.
 * Used by the "Your Corpus" and "Reference Corpus" upload flows.
 */
export async function nativePickCorpusFiles(): Promise<{
  ok: boolean;
  paths: string[];
  count: number;
  message: string;
}> {
  if (!isTauriRuntime()) {
    throw new Error("File picker is only available in the desktop app.");
  }
  const invoke = await getInvoke();
  const raw = (await invoke("pick_corpus_files")) as string;
  return JSON.parse(raw);
}

/**
 * Open a native FOLDER picker and expand it into every supported corpus
 * file it contains, recursively (subfolders included). Returns the FILE
 * paths so the caller can show a true count, or ok:false with an
 * explanatory message when the folder has nothing the engine can parse.
 * post-2.0.4: the "upload all files from folders and subfolders at once"
 * field request.
 */
export async function nativePickCorpusFolder(): Promise<{
  ok: boolean;
  paths: string[];
  count: number;
  message: string;
}> {
  if (!isTauriRuntime()) {
    throw new Error("Folder picker is only available in the desktop app.");
  }
  const invoke = await getInvoke();
  const raw = (await invoke("pick_corpus_folder")) as string;
  return JSON.parse(raw);
}

/**
 * Read a local file (by path) into a File object. Used to convert
 * native-picked file paths into File objects for upload via FormData.
 * Inside Tauri, the file is read via the fs plugin; in browser mode,
 * this throws (the caller should use the <input type="file"> path instead).
 */
export async function nativeReadFile(path: string): Promise<File> {
  if (!isTauriRuntime()) {
    throw new Error("File reading is only available in the desktop app.");
  }
  // Use the Tauri fs plugin to read the file as binary
  const fs = await import("@tauri-apps/plugin-fs");
  const data = await fs.readFile(path);
  const filename = path.split(/[/\\]/).pop() ?? "file";
  return new File([data], filename);
}

/**
 * Upload corpus files directly via Rust (bypasses the webview's FormData
 * limitation). Reads files from disk by path and POSTs them to the engine
 * via reqwest multipart — one request PER FILE (v2.0.3): peak memory is the
 * largest single file, per-file errors stay isolated, and the engine's
 * synchronous tag+parse bounds each request so a 1.6 GB corpus can no longer
 * die behind one 5-minute deadline. Progress for long uploads arrives via
 * the `corpus-upload-progress` event (see CORPUS_UPLOAD_PROGRESS_EVENT).
 */
export const CORPUS_UPLOAD_PROGRESS_EVENT = "corpus-upload-progress";

export interface CorpusUploadProgress {
  done: number;
  total: number;
  uploaded: number;
  failed: number;
  current_file: string;
}

export interface NativeUploadDetailed {
  docs: Document[];
  uploaded: number;
  selected: number;
  errors: string[];
  skipped: string[];
}

export async function nativeUploadCorpusFilesDetailed(
  cid: string,
  paths: string[],
  language?: string,
): Promise<NativeUploadDetailed> {
  if (!isTauriRuntime()) {
    throw new Error("Direct upload is only available in the desktop app.");
  }
  const invoke = await getInvoke();
  const raw = (await invoke("upload_corpus_files", {
    cid,
    paths,
    language: language ?? null,
  })) as string;
  const result = JSON.parse(raw) as {
    ok: boolean;
    status?: number;
    body?: string;
    error?: string;
    files_uploaded?: number;
    files_selected?: number;
    errors?: string[];
    skipped?: string[];
  };
  if (!result.ok) {
    const detail = result.error
      || (result.errors && result.errors.length > 0 ? result.errors.join("\n") : "")
      || "Upload failed";
    throw new Error(detail);
  }
  // The engine returns a JSON array of Document objects in result.body
  let docs: Document[] = [];
  try {
    docs = JSON.parse(result.body || "[]") as Document[];
  } catch {
    docs = [];
  }
  return {
    docs,
    uploaded: result.files_uploaded ?? 0,
    selected: result.files_selected ?? paths.length,
    errors: result.errors ?? [],
    skipped: result.skipped ?? [],
  };
}

/**
 * Back-compat wrapper (previous signature): returns the parsed Document[]
 * list and reports the per-file errors/skips v2.0.3 now surfaces through
 * the optional callback. Throws when nothing could be uploaded.
 */
export async function nativeUploadCorpusFiles(
  cid: string,
  paths: string[],
  language?: string,
  onDetail?: (detail: NativeUploadDetailed) => void,
): Promise<Document[]> {
  const detail = await nativeUploadCorpusFilesDetailed(cid, paths, language);
  onDetail?.(detail);
  return detail.docs;
}


// ─── Convert to low-size format (RTF → TXT) ────────────────────────
// v2.0.3: RTF markup is 5-15x the size of its text and single RTF files
// routinely blow the engine's 50 MB per-file ingest cap. This Rust command
// strips RTF locally (no HTTP round trip) and writes clean UTF-8 .txt files
// next to the originals; the outputs are auto-registered so the very next
// "Upload & Tag" accepts them without re-picking. Arabic RTF is handled
// faithfully: \'hh byte runs are decoded with the document's declared code
// page (\fcharset178 per font, \ansicpg as the document-wide fallback —
// 1256 = Windows Arabic), \ansicpg65001 is UTF-8, and \'hh runs that are
// strictly UTF-8 with 2+ characters are sniffed as UTF-8. \uN escapes map
// directly. v2.0.6: per-file encoding diagnostics come back in `warnings`.

export interface NativeConvertResult {
  ok: boolean;
  converted: Array<{ src: string; dst: string; bytes_in: number; bytes_out: number; warnings?: string[] }>;
  converted_paths: string[];
  bytes_in: number;
  bytes_out: number;
  errors: string[];
  skipped: string[];
  // v2.0.6: honest conversion diagnostics — the converter reports (per file
  // and aggregated) whenever a decision could affect the text: missing
  // codepage declaration, UTF-8-sniffed byte runs, U+FFFD, presentation
  // forms folded. "Converted" must never silently mean "deformed".
  warnings?: string[];
}

export async function nativeConvertCorpusFiles(
  paths: string[],
  outDir?: string,
): Promise<NativeConvertResult> {
  if (!isTauriRuntime()) {
    throw new Error("RTF conversion is only available in the desktop app.");
  }
  const invoke = await getInvoke();
  const raw = (await invoke("convert_corpus_files", {
    paths,
    outDir: outDir ?? null,
  })) as string;
  return JSON.parse(raw) as NativeConvertResult;
}

export interface ChatRequest {
  // v2.0.8 (B1/B4/B8): optional analysis-panel context.
  node?: string | null;
  analysis_params?: Record<string, unknown> | null;
  /** v2.0.10 (Part 3): transient analysis-panel context (feature/corpus/
   *  params) — fills tool arguments the contract allows from the panel. */
  panel_context?: {
    feature: string;
    corpus_id: string | null;
    params: Record<string, unknown>;
    /** v2.0.14-rc3: the numbers actually on screen (shared usePanelResults
     *  hook) — injected into the prompt as "Results on screen" (DATA). */
    results?: {
      params: Record<string, unknown>;
      scope?: Record<string, unknown>;
      totals?: Record<string, unknown>;
      displayed_rows: Array<Record<string, string | number | boolean | null>>;
      total_rows: number;
      rows_label?: string;
    } | null;
  } | null;
  message: string;
  provider?: "ollama" | "lmstudio" | "cloud";
  model?: string | null;
  conversation_id?: string | null;
  corpus_id?: string | null;
  /** v1.2.0: short UI context ("user is viewing X") prepended to the system prompt. */
  context?: string | null;
}

export interface EvidenceItem {
  // v2.0.13-rc1: "metadata" and "coverage" join the evidence kinds (the
  // engine's Evidence Literal widened; refs meta:<corpus>:field=<k> /
  // coverage:<corpus>). ConversationTurn.evidence is JSON — additive only.
  kind: "concordance_line" | "stat" | "image_region" | "tool_result" | "metadata" | "coverage";
  ref: string;
  snippet: string;
}

export interface ChatTurnResponse {
  conversation_id: string;
  // Issue 5 fix: DB id of the persisted assistant turn — required for the
  // human-in-the-loop verification loop (api.verifyTurn). Was missing, so
  // Accept/Reject/Edit could never render.
  turn_id?: number | null;
  content: string;
  grounded: boolean;
  tool_calls: Array<Record<string, unknown>>;
  evidence: EvidenceItem[];
  elapsed_ms: number;
  provider: string;
  model: string;
  confidence: number;
  confidence_reasoning: string;
  needs_validation: boolean;
  mcqs: MCQ[];
}

export interface MCQ {
  question: string;
  options: string[];
  correct_answer: number;
  evidence_ref: string;
  explanation: string;
}

// v2.0.14-rc6: progressive assistant streaming (POST /api/v1/ai/chat/stream).
// One JSON object per SSE frame; `final.payload` is exactly the POST /chat body.
export type ChatStreamEvent =
  | { type: "stage"; stage: "planning" | "grounding" | "writing" }
  | { type: "tool"; name: string }
  | { type: "stream_start" }
  | { type: "delta"; text: string }
  | { type: "ping" }
  | { type: "final"; payload: ChatTurnResponse }
  | { type: "error"; status?: number; detail: string; error_class?: string };

/**
 * Thrown when the engine has no /chat/stream route (pre-rc6 engine) or the
 * stream dies before the final event. Callers fall back to api.chat ONLY on
 * this class — a mid-stream failure after real events must NOT re-send the
 * whole turn (the user message is already persisted).
 */
export class ChatStreamUnavailableError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ChatStreamUnavailableError";
  }
}

export interface ToolInfo {
  name: string;
  description: string;
}

export interface ToolsResponse {
  tools: ToolInfo[];
}

export interface Project {
  id: string;
  name: string;
  description: string;
  language: string;
  visibility: string;
  created_at: string;
  corpus_count: number;
}

export interface Corpus {
  id: string;
  project_id: string;
  name: string;
  language: string;
  genre: string;
  pipeline_recipe: Record<string, unknown>;
  stats: Record<string, number>;
  created_at: string;
  document_count: number;
  /** v1.1.0 (issue #8): image sets attached to this corpus — Lens list badge. */
  image_set_count: number;
  /** v1.2.12: tagged by a degraded pipeline (no POS/lemma model) — needs recompile. */
  tagging_degraded?: boolean;
}

export interface Document {
  id: string;
  corpus_id: string;
  filename: string;
  format: string;
  encoding: string;
  detected_language: string | null;
  raw_size_bytes: number;
  meta: Record<string, unknown>;
  created_at: string;
}

// --------------------------------------------------------------------------- //
// v2.0.13-rc1: metadata schema / coverage / audit / import report types.

// v2.0.13-rc1: the global per-corpus subcorpus scope (AnalysisView selector).
import { getSubcorpusScope } from "@/store/subcorpusScope";
import { extractSseFrames, parseSseData } from "./sse";

// --------------------------------------------------------------------------- //

export interface MetadataSchemaField {
  key: string;
  label_en?: string;
  label_ar?: string;
  type: "string" | "text" | "integer" | "date" | "language" | "enum";
  values?: string[];
  required?: boolean;
  min?: number | null;
  max?: number | null;
  max_length?: number | null;
  personal_data?: boolean;
}

export interface MetadataSchema {
  project_id?: string;
  version: number;
  fields: MetadataSchemaField[];
}

export interface MetadataCoverageField {
  filled: number;
  missing: number;
  total: number;
  pct: number;
  label_en?: string;
  label_ar?: string;
  type?: string;
  value_counts_top?: Array<{ value: string; count: number }>;
  values_hidden?: boolean;
}

export interface MetadataCoverage {
  corpus_id: string;
  schema_version?: number;
  total_documents: number;
  fields: Record<string, MetadataCoverageField>;
  custom_fields: Array<{ key: string; documents: number }>;
}

export interface MetadataAuditItem {
  id: number;
  entity_type: "document" | "image" | "corpus";
  entity_id: string;
  action: "update" | "bulk_update" | "import" | "tei_harvest";
  changed: Record<string, { old: unknown; new: unknown }>;
  origin: string;
  created_at: string;
}

export interface MetadataAudit {
  corpus_id: string;
  items: MetadataAuditItem[];
}

export interface MetadataImportReport {
  rows_total: number;
  matched: number;
  updated: number;
  skipped: number;
  unmatched: number;
  errors: Array<{ row: number; filename: string; field: string; message: string }>;
  schema_warnings: Array<{ row: number; filename: string; field: string; message: string }>;
  dry_run: boolean;
}

// --------------------------------------------------------------------------- //

export interface ConcordanceLine {
  line_id: string;
  document_id: string;
  document_filename: string;
  sentence_idx: number;
  token_idx: number;
  left: string;
  node: string;
  right: string;
  pos: string;
  lemma: string;
}

export interface ConcordanceResult {
  lines: ConcordanceLine[];
  total: number;
  query: Record<string, unknown>;
}

export interface FrequencyRow {
  item: string;
  freq: number;
  per_million: number;
  percent: number;
  range: number;
  range_percent: number | null;
}

export interface LexicalDiversity {
  ttr: number;
  sttr: number;
  mattr: number;
  mtld: number;
  guiraud: number;
}

export interface FrequencyResult {
  unit: string;
  total_tokens: number;
  total_types: number;
  rows: FrequencyRow[];
  sttr: number;
  // v2.0.8 (A1): the engine fills the diversity battery ONLY for unit="word"
  // (lemma/pos/root/pattern return {} — the battery needs the word-level
  // token stream). Optional fields so the type matches the engine payload;
  // consumers must guard before calling .toFixed.
  lexical_diversity: Partial<LexicalDiversity>;
}

export interface CollocationRow {
  collocate: string;
  O: number;
  fx: number;
  fy: number;
  N: number;
  mi?: number;
  t_score?: number;
  log_likelihood?: number;
  dice?: number;
  log_dice?: number;
  chi_square?: number;
  chi2_min_expected?: number;
  fisher?: number;
  delta_p_y_given_x?: number;
  delta_p_x_given_y?: number;
}

export interface CollocationResult {
  node: string;
  window: number;
  span_left: number;
  span_right: number;
  min_freq: number;
  measures: string[];
  rows: CollocationRow[];
  warnings: string[];
}

// ── Collocation network (NetworkX graph assembly, v1.0.0) ────────────────

export interface CollocationNetworkNode {
  id: string;
  freq: number;
  degree: number;
  strength: number;
  is_center: boolean;
}

export interface CollocationNetworkEdge {
  source: string;
  target: string;
  O: number;
  fx: number;
  fy: number;
  N: number;
  mi?: number;
  t_score?: number;
  log_likelihood?: number;
  dice?: number;
  log_dice?: number;
  chi_square?: number;
  delta_p?: number;
}

export type CollocationMeasure =
  | "mi" | "t_score" | "log_likelihood"
  | "dice" | "log_dice" | "chi_square" | "delta_p";

export interface CollocationNetworkRequest {
  node: string;
  level: "word" | "lemma";
  window: number;
  min_freq: number;
  measure: CollocationMeasure;
  top_n?: number;
  depth?: 1 | 2;
  max_nodes?: number;
  known_nodes?: string[];
  /** v1.2.14-9 (r9): normalization parity with the flat collocation
   *  table — without these the Arabic network matched raw tokens while
   *  the table matched unified forms, so a pivot picked from the table
   *  rendered an empty graph. */
  normalize_arabic?: boolean;
  normalize?: boolean | null;
  zwnj?: "keep" | "space" | "strip";
}

export interface CollocationNetworkResult {
  params: Record<string, unknown>;
  nodes: CollocationNetworkNode[];
  edges: CollocationNetworkEdge[];
  new_nodes?: string[];
  stats: { nodes: number; edges: number; density: number };
}

export interface KeynessRow {
  term: string;
  f1: number;
  f2: number;
  log_likelihood: number | null;
  chi_square: number | null;
  log_ratio: number | null;
  pct_diff: number | null;
  simple_maths: number | null;
  odds_ratio: number | null;
}

export interface KeynessResult {
  target_corpus_id: string;
  reference_corpus_id: string;
  measures: string[];
  positive_keywords: KeynessRow[];
  negative_keywords: KeynessRow[];
  N1: number;
  N2: number;
  warnings: string[];
}

export interface DispersionResult {
  term: string;
  juillands_d: number;
  gries_dp: number;
  gries_dp_norm: number;
  range: number;
  range_percent: number;
  per_part_freqs: number[];
  part_sizes: number[];
}

// ── v1.0.1: KWIC sort spec (AntConc-style L1/R1/L2/R2) ─────────────────
type ConcordanceLevel = "word" | "lemma" | "pos" | "root" | "pattern";

export interface ConcordanceSortSpec {
  side: "left" | "right";
  offset: number;
}

// ── v1.0.1: word lists / readability / document stats / group pivot ──────

export interface StopwordList {
  id: string;
  name: string;
  language: string;
  words: string[];
  builtin: boolean;
}

export interface DocumentStatsRow {
  document_id: string;
  filename: string;
  language: string;
  tokens: number;
  types: number;
  sentences: number;
  ttr: number;
  avg_sentence_length: number;
  lix: number;
  rix: number;
}

export interface ReadabilityPanel {
  words: number;
  sentences: number;
  avg_sentence_length: number;
  long_words: number;
  lix: number;
  rix: number;
  flesch_reading_ease: number | null;
  flesch_kincaid_grade: number | null;
  note?: string;
  documents?: number;
}

export interface GroupFrequencyResult {
  meta_field: string;
  unit: string;
  groups: Array<{ name: string; documents: number; tokens: number }>;
  rows: Array<{
    item: string;
    total: number;
    groups: Record<string, { freq: number; per_million: number }>;
  }>;
}

// ----------------------------------------------------------------------- //
// Phase 2 types
// ----------------------------------------------------------------------- //

export interface NGramRow {
  ngram: string;
  freq: number;
  per_million: number;
  range: number;
  range_percent: number;
}

export interface NGramResult {
  n: number;
  total_tokens: number;
  rows: NGramRow[];
  min_freq: number;
  min_range: number;
}

export interface POSDistributionRow {
  pos: string;
  freq: number;
  percent: number;
}

export interface POSNGramRow {
  pattern: string;
  freq: number;
}

export interface POSAnalysisResult {
  total_tokens: number;
  distribution: POSDistributionRow[];
  pos_ngrams: POSNGramRow[];
  n: number;
  tagset?: string;
}

// v1.2.0 (Issue 4): USAS top-level semantic distribution
export interface SemanticDistributionRow {
  tag: string;
  label: string;
  freq: number;
  percent: number;
}

export interface SemanticAnalysisResult {
  total_tokens: number;
  matched_tokens: number;
  distribution: SemanticDistributionRow[];
  unmatched_percent: number;
  tagset: string;
}

export interface GrammarMatch {
  pattern: string;
  doc: string;
  sent: number;
  evidence_id: string;
  [key: string]: unknown;
}

export interface GrammarResult {
  patterns: Record<string, GrammarMatch[]>;
  counts: Record<string, number>;
}

export interface DependencyRow {
  governor: string;
  dependent: string;
  relation: string;
  freq: number;
  examples: string[];
}

export interface DependencyResult {
  relation: string;
  rows: DependencyRow[];
}

export interface DiscourseCategory {
  freq: number;
  per_million: number | null;
  examples: Array<{ cue: string; evidence_id: string; sentence_preview: string }>;
  // v1.2.6: USAS semantic lens only — top-level label + discourse group
  label?: string;
  group?: string;
  // v1.2.7 (§3): dispersion + optional keyness comparison. per_million and
  // dp are null for the persuasion lens (scores, not token counts).
  dp?: number | null;
  log_likelihood?: number;
  log_ratio?: number | null;
  pct_diff?: number | null;
  simple_maths?: number;
  cochran_warning?: boolean;
  // v1.2.9: reference side of a comparison (grouped green/purple bars).
  ref_freq?: number;
  ref_per_million?: number;
}

export interface DiscourseTaxonomyInfo {
  key: string;
  name: string;
  // v1.2.10: language coverage declared in the engine registry so the UI
  // badge is traceable to a single source of truth (en-only cue lenses vs
  // the bilingual en/ar USAS lexicon).
  languages?: string[];
  citation: string;
  categories: string[];
}

export interface DiscourseResult {
  categories: Record<string, DiscourseCategory>;
  total_tokens: number;
  taxonomy: string;
  // v1.2.6: multi-taxonomy support
  taxonomy_key: string;
  citation: string;
  unmatched_percent?: number | null;
  // v1.2.7 (§3): set when the request carried compare_corpus_id and the
  // comparison corpus had a processed version
  compare_corpus_id?: string | null;
  compare_total_tokens?: number | null;
  // v1.2.7 (§4): persuasion lens — documents actually scored
  scored_documents?: number | null;
  // v1.2.10: generic cue-lens co-occurrence — sentences where cues from
  // two categories co-occur. Null for usas/sfg/persuasion (different
  // detection loops); a list (possibly empty) for every cue lens.
  cooccurrence?: Array<{ a: string; b: string; sentences: number }> | null;
}

// v1.2.7 (§2): UD v2 syntax upgrade
export interface UDProfileResult {
  total_relations: number;
  relations: Array<{
    relation: string;
    group: string;
    group_label: string;
    description: string;
    freq: number;
    per_million: number;
  }>;
  groups: Array<{ group: string; label: string; freq: number; percent: number }>;
  citation: string;
}

export interface ValencyResult {
  lemma: string;
  total_occurrences: number;
  frames: Array<{ frame: string; freq: number; percent: number; examples: string[] }>;
  obliques: Array<{ prep: string; freq: number }>;
  citation: string;
}

export interface SentenceListItem {
  doc: string;
  sent: number;
  token_count: number;
  preview: string;
}

export interface SentenceListResult {
  total_sentences: number;
  items: SentenceListItem[];
}

export interface SentenceTreeToken {
  id: number;
  text: string;
  lemma: string;
  pos: string;
  head: number; // 0 = root
  rel: string;
  rel_base: string;
}

export interface SentenceTreeResult {
  doc: string;
  sent: number;
  tokens: SentenceTreeToken[];
  citation: string;
}

export interface VocabBand {
  band: string;
  freq: number;
  percent: number;
}

export interface VocabProfileResult {
  total_tokens: number;
  total_types: number;
  bands: VocabBand[];
  rare_words: Array<{ word: string; freq: number }>;
  academic_words: Array<{ word: string; freq: number }>;
}

export interface SentimentResult {
  total_sentences: number;
  positive: number;
  negative: number;
  neutral: number;
  avg_score: number;
  timeline: Array<{
    doc: string;
    sent: number;
    score: number;
    pos_hits: number;
    neg_hits: number;
    dominant_emotion?: string | null;
    attitude?: string[];
  }>;
  // v1.2.8 (review #8): layered, Appraisal-grounded analysis (additive).
  language?: string;
  method?: string;
  framework_citation?: string;
  lexicons?: {
    emolex: {
      available: boolean;
      source: string;
      coverage: "full" | "starter";
      expected_path: string;
      upgrade_hint: string;
    };
    appraisal_cues: { available: boolean; categories: string[]; note: string };
  };
  appraisal?: {
    available: boolean;
    categories: Record<
      string,
      { count: number; sentence_coverage: number; group: string }
    >;
  };
  emotions?: Record<string, number>;
  emotion_mentions?: Record<string, number>;
  top_emotional?: Array<{
    lemma: string;
    freq: number;
    polarity: number;
    emotions: string[];
  }>;
}

export interface MetaphorCandidate {
  word: string;
  lemma: string;
  pos: string;
  subject: string;
  subject_lemma: string;
  sentence: string;
  evidence_id: string;
  reason: string;
}

export interface MetaphorResult {
  candidates: MetaphorCandidate[];
  pipeline: string;
  verified_count: number;
}

// ----------------------------------------------------------------------- //
// Phase 3 types — Arabic (8.21)
// ----------------------------------------------------------------------- //

export interface ArabicToken {
  text: string;
  lemma: string;
  root: string;
  pattern: string;
  pos: string;
  stem: string;
  buckwalter: string;
  dediacritized: string;
}

export interface ArabicAnalysisResult {
  text: string;
  backend: string;
  detected_dialect: string;
  token_count: number;
  tokens: ArabicToken[];
}

export interface ArabicRootRow {
  token: string;
  root: string;
  pattern: string;
  lemma: string;
  pos: string;
  buckwalter: string;
}

export interface ArabicBackendInfo {
  name: string;
  available: boolean;
  version?: string;
  model?: string;
  dialects_supported?: string[];
}

// v1.2.11 follow-up: in-app Arabic data pack installer (background job).
export interface ArabicDataInstallPackage {
  name: string;
  version: string;
  size: number;
  sha256: string;
  license: string;
  state: "installed" | "missing";
}

export interface ArabicDataInstallStatus {
  state: "idle" | "running" | "done" | "error" | "cancelled";
  busy: boolean;
  stage?: string;
  target_dir?: string | null;
  packages_total?: number;
  packages_done?: number;
  current_package?: string | null;
  bytes_done?: number;
  bytes_total?: number;
  started_at?: number | null;
  finished_at?: number | null;
  error?: string | null;
  installed?: string[];
  source?: string;
  // Present when idle: what an install WOULD download (pinned versions).
  offer?: {
    target_dir: string;
    packages: ArabicDataInstallPackage[];
    total_bytes: number;
  };
  // Filesystem truth from /health/resources (drives the button states).
  camel_tools?: {
    installed: boolean;
    data_dir: string | null;
    morphology_db_msa: boolean;
    dialectid_model6: boolean;
    // Per-dialect morphology DB availability, keyed by the UI's dialect
    // codes. Drives the Arabic Tools dialect dropdown (v1.2.11-rc1 fix:
    // a DB that is not on disk is disabled instead of offering a request
    // that can only ever end in 503).
    morphology_dbs?: {
      msa: boolean;
      egy: boolean;
      glf: boolean;
      lev: boolean;
    };
  };
}

// r4: corpus-driven bulk Arabic analysis (Arabic Tools -> 'Your Corpus').
// POST /arabic/analyze/job accepts corpus_id; the engine loads the corpus's
// stored cleaned text server-side (the browser never round-trips megabytes)
// and the job reports progress through /status with the corpus name as
// `source`. The result is an AGGREGATE (frequency tables, not a token dump).
export interface ArabicBulkStatus {
  state: "idle" | "running" | "done" | "cancelled" | "error";
  busy: boolean;
  stage?: string;
  /** r4: human label of what is being analyzed (corpus name for corpus starts). */
  source?: string | null;
  chunks_total?: number;
  chunks_done?: number;
  tokens_total?: number;
  tokens_done?: number;
  elapsed_s?: number;
  eta_s?: number | null;
  error?: string | null;
  started_at?: number | null;
  finished_at?: number | null;
  result_available?: boolean;
  result_path?: string;
  result_bytes?: number;
  unique_tokens?: number;
}

export interface ArabicBulkResult {
  kind: "arabic_bulk_analysis";
  chunks: number;
  token_count: number;
  unique_tokens: number;
  broken_plural_count: number;
  pos_distribution: Record<string, number>;
  top_roots: [string, number][];
  top_patterns: [string, number][];
  top_lemmas: [string, number][];
  top_tokens: [string, number][];
  generated_at: number;
}

// Phase 3 polish — bilingual (8.22)
export interface AlignedPair {
  ar_sentence: string;
  en_sentence: string;
  ar_sent_idx: number;
  en_sent_idx: number;
  confidence: number;
  pair_type: string;
}

export interface AlignmentResult {
  method: string;
  ar_doc_count: number;
  en_doc_count: number;
  pair_count: number;
  pairs: AlignedPair[];
}

export interface ParallelConcordancePair {
  ar_line_id: string;
  ar_left: string;
  ar_node: string;
  ar_right: string;
  ar_sentence: string;
  en_sentence: string;
  en_line_id: string;
  confidence: number;
}

export interface ParallelConcordanceResult {
  query: string;
  total: number;
  pairs: ParallelConcordancePair[];
}

export interface TranslationResult {
  word: string;
  direction: string;
  equivalents: string[];
  source: string;
}

// ----------------------------------------------------------------------- //
// Phase 4 types — Vision (9.1–9.10)
// ----------------------------------------------------------------------- //

export interface ImageSet {
  id: string;
  corpus_id: string;
  name: string;
  /** v1.0.9: sampling/provenance notes (corpus-construction documentation). */
  description: string;
  image_count: number;
  created_at: string;
}

export interface ImageRecord {
  id: string;
  image_set_id: string;
  filename: string;
  format: string;
  width: number;
  height: number;
  size_bytes: number;
  caption: string;
  /** v1.0.9: { user?: {source,date,license,genre,language,notes}, exif?: {}, xmp?: {} }
   *  v1.1.0: + tags (free multi-value researcher tags) and annotations
   *  (the five-dimension visual annotation framework). */
  meta: {
    user?: { source?: string; date?: string; license?: string; genre?: string; language?: string; notes?: string };
    exif?: Record<string, string>;
    xmp?: Record<string, unknown>;
    tags?: string[];
    annotations?: Record<string, { values: string[]; note: string; updated_at?: string }>;
  };
  created_at: string;
}

// --- v1.0.9 Lens round: image-corpus tools --------------------------------

export interface ImageSetStats {
  image_set_id: string;
  name: string;
  description: string;
  image_count: number;
  total_bytes: number;
  formats: Record<string, number>;
  orientations: Record<string, number>;
  resolution: { min_width: number; max_width: number; min_height: number; max_height: number };
  coverage: { with_ocr: number; with_caption: number; with_vlm: number; with_user_meta: number };
  ocr_word_total: number;
  genres: Record<string, number>;
  sources: Record<string, number>;
  date_min: string;
  date_max: string;
}

export interface OcrSearchResult {
  query: string;
  regex: boolean;
  hit_count: number;
  images_searched: number;
  hits: Array<{ image_id: string; filename: string; field: string; left: string; match: string; right: string; match_count: number }>;
}

export interface OcrFrequencyResult {
  image_set_id: string;
  images_with_text: number;
  total_tokens: number;
  types: number;
  stopwords_filtered: boolean;
  min_len: number;
  frequency: Array<{ word: string; count: number; percent: number }>;
}

export interface OcrKeynessResult {
  target: { id: string; name: string; tokens: number };
  reference: { id: string; name: string; tokens: number };
  rows: Array<{ term: string; f_target: number; f_reference: number; log_likelihood: number; log_ratio: number; chi_square: number; odds_ratio: number; pct_diff: number; simple_maths: number }>;
  note?: string;
}

// --- v1.1.0 Lens round: the five-dimension visual annotation framework ---

export interface AnnotationCategory {
  id: string;
  label_en: string;
  label_ar: string;
  description_en: string;
  description_ar: string;
}

export interface AnnotationDimension {
  id: string;
  label_en: string;
  label_ar: string;
  description_en: string;
  description_ar: string;
  framework: string;
  multi: boolean;
  categories: AnnotationCategory[];
}

export interface AnnotationSchema {
  image_set_id: string;
  dimensions: AnnotationDimension[];
  reading_order: string;
  transition_semantics: string;
}

export interface ImageAnnotationBlock {
  values: string[];
  note: string;
  updated_at?: string;
}

export interface ImageAnnotations {
  image_id: string;
  tags: string[];
  annotations: Record<string, ImageAnnotationBlock>;
}

export interface UploadFailure {
  filename: string;
  error: string;
}

/** v1.1.0 — per-file isolation: a bad file lands in `failed` and is skipped
 * instead of aborting (and rolling back) the whole batch. */
export interface UploadImagesResult {
  uploaded: ImageRecord[];
  failed: UploadFailure[];
}

export interface VisualStatsDimension {
  label_en: string;
  label_ar: string;
  images_annotated: number;
  coverage: number;
  total_values: number;
  distinct: number;
  frequency: Array<{ category: string; label_en: string; count: number; percent: number; images: number }>;
}

export interface VisualStatsResult {
  image_set_id: string;
  name: string;
  image_count: number;
  images_annotated: number;
  annotation_coverage: number;
  dimensions: Record<string, VisualStatsDimension>;
}

export interface VisualProfileDimension {
  label_en: string;
  tokens: number;
  types: number;
  frames_with_values: number;
  values_per_frame: number;
  ttr: number;
  guiraud: number;
  mattr_w10: number;
  sttr_c20: number;
}

export interface VisualProfileResult {
  image_set_id: string;
  name: string;
  dimensions: Record<string, VisualProfileDimension>;
  note: string;
}

export interface VisualNgramsResult {
  image_set_id: string;
  name: string;
  dimension: string;
  n: number;
  include_gaps: boolean;
  stream_length: number;
  ngram_total: number;
  ngrams: Array<{ ngram: string[]; ngram_labels: string[]; count: number; percent: number; positions: number[] }>;
}

export interface VisualCollocationRow {
  category_a: string;
  category_b: string;
  label_a: string;
  label_b: string;
  joint: number;
  f_a: number;
  f_b: number;
  frames: number;
  mi: number;
  t_score: number;
  dice: number;
  log_dice: number;
  ll: number;
  delta_p_a_given_b: number;
  delta_p_b_given_a: number;
}

export interface VisualCollocationsResult {
  image_set_id: string;
  name: string;
  dim_a: string;
  dim_b: string;
  frames: number;
  sorted_by: string;
  rows: VisualCollocationRow[];
  note?: string;
}

export interface VisualKeynessRow {
  category: string;
  label_en: string;
  f_target: number;
  f_reference: number;
  log_likelihood: number;
  log_ratio: number;
  chi_square: number;
  odds_ratio: number;
  pct_diff: number;
  simple_maths: number;
}

export interface VisualKeynessResult {
  target: { id: string; name: string; values: number };
  reference: { id: string; name: string; values: number };
  dimension: string;
  rows: VisualKeynessRow[];
  note?: string;
}

export interface VisualDispersionCategory {
  category: string;
  label_en: string;
  total: number;
  per_bin: number[];
  range: number;
  juillands_d: number;
  dp: number;
  dp_norm: number;
}

export interface VisualDispersionResult {
  image_set_id: string;
  name: string;
  dimension: string;
  stream_length: number;
  bins: number;
  include_gaps: boolean;
  part_sizes: number[];
  categories: VisualDispersionCategory[];
}

export interface VisualKwicResult {
  image_set_id: string;
  name: string;
  dimension: string;
  category: string;
  category_label: string;
  hit_count: number;
  stream_length: number;
  hits: Array<{
    image_id: string;
    filename: string;
    position: number;
    left: Array<{ category: string; label_en: string }>;
    node: { category: string; label_en: string };
    right: Array<{ category: string; label_en: string }>;
    tags: string[];
  }>;
}

export interface ImageAnalysis {
  image_id: string;
  filename: string;
  dimensions: string;
  analysis: {
    ocr: { text: string; confidence: number; word_count: number; engine: string; language: string };
    colours: {
      dominant_colours: Array<{ hex: string; rgb: number[]; percent: number }>;
      warm_cold_balance: number;
      brightness: number;
      contrast: number;
      saturation: number;
      colour_symbolism_notes: string[];
    };
    composition: {
      information_value: Record<string, number>;
      rule_of_thirds_intersections: Array<{ x: number; y: number; salience: number }>;
      salience_centre: [number, number];
      visual_balance: number;
      framing_balance: number;
      vectors: any[];
    };
  };
  caption: string;
}

export interface VisualGrammarClaim {
  metafunction: string;
  category: string;
  claim: string;
  evidence: string[];
  confidence: number;
}

export interface VisualGrammarResult {
  image_id: string;
  framework: string;
  claims: VisualGrammarClaim[];
  scores: {
    representational: { claim_count: number; avg_confidence: number };
    interactive: { claim_count: number; avg_confidence: number };
    compositional: { claim_count: number; avg_confidence: number };
  };
}

export interface ImageRegion {
  region_id: string;
  bbox: [number, number, number, number];
  centroid: [number, number];
  mean_colour: [number, number, number];
  salience: number;
  descriptor: string;
}

export interface Alignment {
  region_id: string;
  span_id: string;
  confidence: number;
  match_reason: string;
  region_descriptor: string;
  span_text: string;
}

export interface CrossModalRelation {
  relation_type: string;
  alignment_refs: string[];
  description: string;
  confidence: number;
}

export interface AlignmentResult {
  image_id: string;
  text: string;
  method: string;
  note: string;
  regions: ImageRegion[];
  spans: Array<{ span_id: string; text: string; start: number; end: number; pos_hint: string }>;
  alignments: Alignment[];
  cross_modal_relations: CrossModalRelation[];
  // Step 6: LLM mode fields (present when ?mode=llm is used)
  provenance?: { mode: string; model?: string; provider?: string };
  fallback_reason?: string;
  person_descriptive_redacted?: boolean;
}

// Phase 4 batch view (build step 7)
export interface BatchAnalysisResult {
  image_set_id: string;
  image_set_name: string;
  image_count: number;
  images_with_vlm: number;
  images_with_discourse: number;
  recurring_themes: Array<{
    framework: string;
    total_claims: number;
    categories: Array<{ category: string; count: number; example_claim: string }>;
  }>;
  ocr_frequency: Array<{ word: string; count: number }>;
  descriptions: Array<{ image_id: string; filename: string; description: string; model: string }>;
  note: string;
}

// Phase 5 — multimodal discourse (9.11–9.18)
export interface DiscourseClaim {
  framework: string;
  category: string;
  claim: string;
  evidence: string[];
  confidence: number;
}

export interface DiscourseResult {
  analysis_type: string;
  framework: string;
  claims: DiscourseClaim[];
  summary: string;
  // v1.2.0: present on LLM-mode responses (and heuristic fallbacks).
  provenance?: {
    mode: string;
    model?: string;
    provider?: string;
    prompt_hash?: string;
    timestamp?: string;
    cached?: boolean;
  } | null;
  fallback_reason?: string | null;
  person_descriptive_redacted?: boolean;
}

// ----------------------------------------------------------------------- //
// Fetch helper
//
// Inside the Tauri desktop webview, we use @tauri-apps/plugin-http's `fetch()`
// which executes on the Rust side (reqwest) and is immune to CORS / PNA / LNA.
// In browser/PWA mode we use the native `fetch()` (same-origin via Vite proxy
// or cross-origin with proper CORS headers on the engine).
//
// The plugin is lazy-loaded so the PWA build doesn't bundle Tauri APIs.
// ----------------------------------------------------------------------- //

/** Lazy-loaded Tauri HTTP plugin fetch. Cached after first call. */
let _tauriFetch: ((input: string, init?: RequestInit) => Promise<Response>) | null = null;
async function getTauriFetch(): Promise<(input: string, init?: RequestInit) => Promise<Response>> {
  if (_tauriFetch) return _tauriFetch;
  const mod = await import("@tauri-apps/plugin-http");
  // The plugin's fetch has the same signature as the native fetch but executes
  // on the Rust side (reqwest). We cast to our narrower type for TS compatibility.
  _tauriFetch = mod.fetch as unknown as (input: string, init?: RequestInit) => Promise<Response>;
  return _tauriFetch;
}

/**
 * v1.2.11 (Arabic Tools hang fix): client-side deadline for the Arabic Tools
 * calls. Deliberately LONGER than the engine's per-route deadline
 * (CORPUSMIND_ARABIC_TIMEOUT_S — 120s since v1.2.12, sized for cold
 * ~400MB morphology-DB loads on slow/antivirus-scanned disks) so the
 * server's specific 504 hint normally arrives first; this backstop only
 * fires when the engine itself is stuck.
 */
const ARABIC_TIMEOUT_MS = 150_000;
// v1.2.13-2: CQL client deadline — comfortably above the engine's 20 s
// matcher wall-clock deadline (504 arrives from the engine first in the
// normal case; the client deadline only guards a hung connection).
const CQL_TIMEOUT_MS = 60_000;
// v1.2.14 (P2.1): AI chat client deadline — comfortably above the
// engine's overall deadline (CORPUSMIND_CHAT_TIMEOUT_S). The client
// backstop fires only if the engine itself is hung. Mirrors the
// ARABIC_TIMEOUT_MS pattern from v1.2.11.
// v2.0.14-rc5: 200 s → 450 s — the server deadline rose 180 → 420 so a
// CPU-only Windows box can finish grounded turns (see api/ai.py); the
// client must stay ABOVE it so the engine's deadline-recovery payload
// always arrives first. The Cancel button remains the user's escape hatch.
const AI_CHAT_TIMEOUT_MS = 450_000;

/**
 * Unified fetch that picks the Tauri plugin inside the desktop webview and
 * the native fetch everywhere else. The Tauri plugin requires an absolute
 * URL, so we always pass the full `${ENGINE_BASE}${path}` (in Tauri mode
 * ENGINE_BASE is "http://127.0.0.1:8765").
 */
async function smartFetch(path: string, init?: RequestInit): Promise<Response> {
  const url = `${getEngineBase()}${path}`;
  // v1.2.9 Student Mode: classroom servers require the student (or teacher)
  // bearer token on every call. The desktop/loopback flow stays unauthenticated.
  // Runtime attachment: a self-hosted engine that sets CORPUSMIND_AUTH_TOKEN
  // gets its token from the attach card instead (student session wins when
  // one is active — the classroom URL is administered by the teacher).
  const studentToken = getStudentToken();
  const token = studentToken || getAttachedEngineToken();
  const headers: Record<string, string> = {
    ...((init?.headers as Record<string, string>) ?? {}),
  };
  if (token && !headers["Authorization"]) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  // Classroom clients also announce an anonymous per-session ID so the
  // teacher's audit log shows a stable S-alias per device (never an IP).
  // Sent for classroom sessions only — a plain attached engine is not a
  // classroom and its audit middleware never sees that header.
  if (studentToken && !headers["X-CorpusMind-Session"]) {
    const sid = classroomSessionId();
    if (sid) headers["X-CorpusMind-Session"] = sid;
  }
  const finalInit: RequestInit = { ...init, headers };
  if (isTauriRuntime()) {
    const tFetch = await getTauriFetch();
    return tFetch(url, finalInit);
  }
  return fetch(url, finalInit);
}


/** Issue 19: binary GET via the authenticated smartFetch path (PWA + Tauri + auth). */
async function rawFetchBlob(path: string): Promise<Blob> {
  const resp = await smartFetch(path, { method: "GET" });
  if (!resp.ok) throw new Error(`Request failed: HTTP ${resp.status}`);
  return await resp.blob();
}

// Task 1: Track engine readiness so callers can wait for it.
let _engineReady: boolean | null = null;

/** Check if the engine is accepting connections. Cached after first success. */
export async function isEngineReady(): Promise<boolean> {
  if (_engineReady) return true;
  // v1.2.14-2 (PWA hotfix): unattached static builds have no engine to
  // probe — waitForEngine() would otherwise poll this every 500ms for up
  // to 60s, minting ~120 guaranteed-404 requests against our own origin
  // (the "phantom 404" reported from the Vercel demo).
  if (!engineAttached()) return false;
  try {
    const r = await smartFetch("/api/v1/health");
    if (r.ok) {
      _engineReady = true;
      return true;
    }
  } catch {
    // Engine not ready yet
  }
  return false;
}

/** Wait for the engine to be ready, polling every 500ms up to maxAttempts. */
export async function waitForEngine(maxAttempts = 30): Promise<boolean> {
  for (let i = 0; i < maxAttempts; i++) {
    if (await isEngineReady()) return true;
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  return false;
}

/**
 * Client-side deadline for one JSON request (v1.2.11 Arabic Tools hang fix).
 *
 * The engine has its own per-route deadline (HTTP 504), but that cannot
 * cover every real-world stall (a frozen sidecar, a lost socket that never
 * errors). This backstop guarantees the UI spinner ALWAYS resolves. The
 * message carries the "HTTP " prefix on purpose: jsonFetch's retry
 * classification treats any error message WITHOUT it as a connection error
 * and would otherwise silently re-issue the whole request.
 */
function makeAbortError(): Error {
  // The name is the contract: jsonFetch classifies `name === "AbortError"`
  // as a user Cancel (never a connection failure), so it is neither retried
  // nor routed into the shell's probe/restart path.
  const e = new Error("The request was aborted");
  e.name = "AbortError";
  return e;
}

function withDeadline<T>(p: Promise<T>, timeoutMs?: number, signal?: AbortSignal | null): Promise<T> {
  // v1.2.12 (rc7): honour the caller's Cancel even when the transport
  // (Tauri plugin-http) ignores the abort — reject with an AbortError the
  // moment the signal fires, so a Cancel is always immediate.
  if ((!timeoutMs || timeoutMs <= 0) && !signal) return p;
  return new Promise<T>((resolve, reject) => {
    let settled = false;
    const timer = timeoutMs && timeoutMs > 0
      ? setTimeout(() => {
          if (settled) return;
          settled = true;
          reject(new Error(`HTTP 504: no response from the engine within ${Math.round(timeoutMs / 1000)}s (client deadline)`));
        }, timeoutMs)
      : null;
    const onAbort = () => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      reject(makeAbortError());
    };
    if (signal) {
      if (signal.aborted) {
        onAbort();
        return;
      }
      signal.addEventListener("abort", onAbort);
    }
    p.then(
      (v) => {
        if (settled) return;
        settled = true;
        if (timer) clearTimeout(timer);
        signal?.removeEventListener("abort", onAbort);
        resolve(v);
      },
      (e) => {
        if (settled) return;
        settled = true;
        if (timer) clearTimeout(timer);
        signal?.removeEventListener("abort", onAbort);
        reject(e);
      },
    );
  });
}

async function jsonFetch<T>(path: string, init?: RequestInit, timeoutMs?: number): Promise<T> {
  // v1.2.14-7 (r7 boot-race fix): the webview boots in about a second, but the
  // PyInstaller sidecar can take tens of seconds to bind its port on first
  // launch (antivirus scans of the extracted tree). Boot-time queries (the
  // sidebar's active-corpus pill, HomeView's provider chips, assistant
  // suggestions) used to fire immediately, fail with a connection error, and
  // mint raw reqwest error cards on EVERY launch. Non-health endpoints now
  // wait once for the engine's first successful health answer before their
  // first attempt. /health itself keeps its immediate behaviour — the health
  // poller and waitForEngine depend on it not blocking. After the first
  // success _engineReady latches true and this gate is a no-op, so
  // mid-session behaviour (including the self-heal path below) is unchanged.
  const isHealthProbe = path.includes("/health");
  if (engineAttached() && !isHealthProbe && !_engineReady) {
    if (init?.signal?.aborted) throw makeAbortError();
    const ready = await waitForEngine(120);
    if (init?.signal?.aborted) throw makeAbortError();
    if (!ready) {
      throw friendlyEngineError(
        new Error("error sending request for url (engine unreachable during startup wait)"),
      );
    }
  }
  // Task 1: Retry on connection errors (engine still starting up).
  // Only retry on /health and /version endpoints — other endpoints
  // should fail fast so the user sees errors, not silent retries.
  const isStartupEndpoint = path.includes("/health") || path.includes("/version");
  // v1.2.12: the classroom control plane (enable/disable/status/...) must NEVER
  // cause a shell-level engine restart. A restart kills the engine AND the
  // Caddy it supervises, and its blocking wait (up to 120 s) leaves pending
  // Tauri IPC callbacks that surface as "Couldn't find callback id" after the
  // window is reloaded. A failed classroom call just reports its own error.
  const isClassroomControl = path.includes("/server-mode/");
  try {
    return await jsonFetchAttempt<T>(path, init, isStartupEndpoint ? 5 : 0, timeoutMs);
  } catch (e: any) {
    // v1.2.12 (rc7): a user Cancel (AbortController) is not a connection
    // failure — never classify it as one (that path asks the shell to
    // probe/restart the engine while an analysis is legitimately still
    // running) and never retry it.
    if (e?.name === "AbortError" || init?.signal?.aborted) throw e;
    // v1.2.14-7: the Tauri HTTP plugin rejects with a bare STRING ("error
    // sending request for url …"), not an Error instance — e.message is
    // undefined on it, so this check used to classify every transport
    // failure as an HTTP error and rethrow BEFORE the self-heal probe and
    // the friendly wrapper, leaking the raw plugin string into Smart
    // Troubleshooting cards. Normalize to a string first.
    const rawMsg = e instanceof Error ? e.message : String(e ?? "");
    const isConnError = !!rawMsg && !rawMsg.includes("HTTP ");
    if (!isConnError) throw e;
    // v1.2.5: the engine may have died mid-session or still be starting up
    // (PyInstaller one-file extraction + antivirus can outrun any fixed
    // health-wait). Ask the shell to probe-and-restart — it restarts ONLY a
    // genuinely down engine — then retry the request once. Startup
    // endpoints keep their own fast retry budget instead (boot polling
    // expects quick answers, not a blocking restart).
    if (isTauriRuntime() && !isStartupEndpoint && !isClassroomControl) {
      try {
        const st = await ensureEngine();
        if (st.engine_running) {
          return await jsonFetchAttempt<T>(path, init, 2);
        }
      } catch {
        // Shell unavailable too — fall through to the friendly error.
      }
    }
    throw friendlyEngineError(e);
  }
}

/** One budgeted attempt loop — the pre-1.2.5 jsonFetch body, unchanged. */
async function jsonFetchAttempt<T>(
  path: string,
  init: RequestInit | undefined,
  maxRetries: number,
  timeoutMs?: number,
): Promise<T> {
  let lastError: Error | null = null;
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    try {
      const r = await withDeadline(smartFetch(path, {
        ...init,
        headers: {
          // v2.0.14-rc2 fix: the JSON Content-Type is added ONLY when the body
          // is not a FormData. Forcing "application/json" onto a FormData body
          // overrode the runtime-generated multipart header (boundary
          // included), so the engine's UploadFile parser saw no multipart part
          // at all and answered 422 {"detail":[{"type":"missing","loc":
          // ["body","file"],"msg":"Field required"}]} for EVERY sidecar
          // metadata import. api.importMetadata is the only jsonFetch caller
          // that sends FormData (the other multipart uploads — uploadDocuments,
          // uploadImages, importFullReferenceArchive — go through smartFetch
          // directly, which never sets Content-Type for the same reason).
          ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
          ...(init?.headers ?? {}),
        },
      }), timeoutMs, init?.signal);
      if (!r.ok) {
        const body = await r.text();
        throw new Error(`HTTP ${r.status}: ${body}`);
      }
      return (await r.json()) as T;
    } catch (e: any) {
      lastError = e;
      // v1.2.12 (rc7): an aborted request must never be retried — rethrow
      // immediately so the Cancel resolves this attempt for good.
      if (e?.name === "AbortError" || init?.signal?.aborted) throw e;
      // Only retry on connection errors (engine not ready), not on HTTP errors.
      // v1.2.14-7: same string-rejection normalization as jsonFetch — a bare
      // string from the Tauri transport has no .message, which used to make
      // this classify it as a non-retryable error.
      const rawMsg = e instanceof Error ? e.message : String(e ?? "");
      const isConnError = !rawMsg.includes("HTTP ");
      if (isConnError && attempt < maxRetries) {
        await new Promise((resolve) => setTimeout(resolve, 500 * (attempt + 1)));
        continue;
      }
      throw e;
    }
  }
  throw lastError ?? new Error("Unknown fetch error");
}

// ----------------------------------------------------------------------- //
// API surface
// ----------------------------------------------------------------------- //

/**
 * v2.0.14-rc6: progressive assistant turn (SSE twin of api.chat).
 *
 * Streams the SAME engine turn — same deadline, persistence and error
 * classes — and calls onEvent for every stage/tool/delta event so the UI
 * can show the answer while it decodes ("show the words", like other LM
 * platforms). Resolves with the authoritative final turn; onEvent has
 * already seen every draft delta by then.
 *
 * Fallback contract: throws ChatStreamUnavailableError when the engine has
 * no /chat/stream route (pre-rc6) or the stream ends without a final event
 * BEFORE any payload; callers re-send via api.chat only in that case.
 * A failure AFTER real events arrived throws a plain Error (the user
 * message is already persisted — re-sending would duplicate it).
 */
export async function chatStream(
  req: ChatRequest,
  onEvent: (e: ChatStreamEvent) => void,
  signal?: AbortSignal,
): Promise<ChatTurnResponse> {
  // Keep the JSON client's deadline backstop (450 s > the engine's 420 s)
  // alongside the caller's Cancel signal when the runtime supports both.
  const timeoutSignal = AbortSignal.timeout(AI_CHAT_TIMEOUT_MS);
  const composed =
    signal && typeof AbortSignal.any === "function"
      ? AbortSignal.any([signal, timeoutSignal])
      : (signal ?? timeoutSignal);
  const res = await smartFetch("/api/v1/ai/chat/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
    signal: composed,
  });
  if (res.status === 404) {
    throw new ChatStreamUnavailableError("engine has no /chat/stream route");
  }
  if (!res.ok || !res.body) {
    throw new ChatStreamUnavailableError(`stream unavailable (HTTP ${res.status})`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let final: ChatTurnResponse | null = null;
  const handle = (frame: string): void => {
    const evt = parseSseData(frame) as ChatStreamEvent | null;
    if (!evt || typeof evt !== "object" || typeof evt.type !== "string") return;
    if (evt.type === "final") {
      final = evt.payload;
      onEvent(evt);
    } else if (evt.type === "error") {
      throw new Error(evt.detail);
    } else {
      onEvent(evt);
    }
  };
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const { frames, rest } = extractSseFrames(buffer);
      buffer = rest;
      for (const frame of frames) handle(frame);
    }
    // Flush a trailing complete frame (no final blank line before EOF).
    const { frames } = extractSseFrames(`${buffer}\n\n`);
    for (const frame of frames) handle(frame);
  } finally {
    try {
      reader.releaseLock();
    } catch {
      /* reader already closed by an abort */
    }
  }
  if (!final) {
    throw new ChatStreamUnavailableError("stream ended without a final event");
  }
  return final;
}

export const api = {
  // --- Health & system ---
  // v1.2.14-2 (PWA hotfix): on static hosts with no engine URL these
  // resolve to synthetic offline responses WITHOUT a network call — the
  // same-origin probes were guaranteed 404s (phantom Smart Troubleshooting
  // issues). See engineAttached() above.
  health: () =>
    engineAttached()
      ? jsonFetch<HealthResponse>("/api/v1/health")
      : Promise.resolve(UNATTACHED_HEALTH),
  ready: () =>
    engineAttached()
      ? jsonFetch<{ status: string; providers: Record<string, boolean> }>("/api/v1/health/ready")
      : Promise.resolve({ status: "offline", providers: {} as Record<string, boolean> }),
  // Empty version string → useEngineVersion falls back to the web build's
  // own version constant (the hook coalesces on falsy, not just nullish).
  version: () =>
    engineAttached()
      ? jsonFetch<{ version: string; name: string }>("/api/v1/version")
      : Promise.resolve({ version: "", name: "CorpusMind (web)" }),
  providers: () =>
    engineAttached()
      ? jsonFetch<ProvidersResponse>("/api/v1/providers")
      : Promise.resolve(UNATTACHED_PROVIDERS),
  listModels: (provider: string) =>
    jsonFetch<{ provider: string; models: string[] }>(`/api/v1/providers/${provider}/models`),

  // --- Projects & corpora ---
  listProjects: () => jsonFetch<Project[]>("/api/v1/projects"),
  createProject: (name: string, language = "en", description = "") =>
    jsonFetch<Project>("/api/v1/projects", {
      method: "POST",
      body: JSON.stringify({ name, language, description }),
    }),
  getProject: (pid: string) => jsonFetch<Project>(`/api/v1/projects/${pid}`),
  deleteProject: (pid: string) =>
    jsonFetch<{ deleted: string }>(`/api/v1/projects/${pid}`, { method: "DELETE" }),

  listCorpora: (pid: string) => jsonFetch<Corpus[]>(`/api/v1/projects/${pid}/corpora`),
  // v1.2.0: optional learner facets (l1, proficiency CEFR A1–C2) at creation.
  createCorpus: (pid: string, name: string, language = "en", genre = "mixed",
                 l1 = "", proficiency = "") =>
    jsonFetch<Corpus>(`/api/v1/projects/${pid}/corpora`, {
      method: "POST",
      body: JSON.stringify({ name, language, genre,
        ...(l1 ? { l1 } : {}), ...(proficiency ? { proficiency } : {}) }),
    }),
  getCorpus: (cid: string) => jsonFetch<Corpus>(`/api/v1/corpora/${cid}`),
  deleteCorpus: (cid: string) =>
    jsonFetch<{ deleted: string }>(`/api/v1/corpora/${cid}`, { method: "DELETE" }),

  listDocuments: (cid: string) => jsonFetch<Document[]>(`/api/v1/corpora/${cid}/documents`),
  // v0.1.17: delete a single document from a corpus
  deleteDocument: (cid: string, did: string) =>
    jsonFetch<{ deleted: string; filename: string; remaining_documents: number }>(
      `/api/v1/corpora/${cid}/documents/${did}`, { method: "DELETE" }
    ),
  // v0.1.17: recompile (re-run NLP pipeline) on all documents in a corpus
  recompileCorpus: (cid: string) =>
    jsonFetch<{ recompiled: number; total_documents: number; token_count: number; type_count: number; success: boolean; degraded?: boolean; failed: Array<{ document_id: string; filename: string; error: string }> }>(
      `/api/v1/corpora/${cid}/recompile`, { method: "POST" }
    ),
  // v0.1.19: update document metadata (genre, register, year, etc.)
  updateDocumentMeta: (cid: string, did: string, meta: Record<string, unknown>) =>
    jsonFetch<{ ok: boolean; document_id: string; meta: Record<string, unknown> }>(
      `/api/v1/corpora/${cid}/documents/${did}/meta`, { method: "PATCH", body: JSON.stringify({ meta }) }
    ),
  // v1.0.7: bulk metadata — apply genre/register/year to ALL documents at once
  updateAllDocumentsMeta: (cid: string, meta: Record<string, unknown>) =>
    jsonFetch<{ ok: boolean; updated: number; meta: Record<string, unknown> }>(
      `/api/v1/corpora/${cid}/documents/meta`, { method: "PATCH", body: JSON.stringify({ meta }) }
    ),

  // ------------------------------------------------------------------ //
  // v2.0.13-rc1: metadata schema / coverage / audit / import / export.
  // Reads are student-allowlisted; every WRITE stays teacher-only.
  // ------------------------------------------------------------------ //
  getMetadataSchema: (pid: string) =>
    jsonFetch<MetadataSchema>(`/api/v1/projects/${pid}/metadata/schema`),
  updateMetadataSchema: (pid: string, schema: { version: number; fields: MetadataSchemaField[] }) =>
    jsonFetch<{ ok: boolean; project_id: string; schema: MetadataSchema }>(
      `/api/v1/projects/${pid}/metadata/schema`,
      { method: "PUT", body: JSON.stringify(schema) }
    ),
  getMetadataCoverage: (cid: string) =>
    jsonFetch<MetadataCoverage>(`/api/v1/corpora/${cid}/metadata/coverage`),
  getMetadataAudit: (cid: string, limit = 100) =>
    jsonFetch<MetadataAudit>(`/api/v1/corpora/${cid}/metadata/audit?limit=${limit}`),
  // Import wizard: dry_run defaults to true engine-side; the UI always
  // previews first and applies explicitly with dry_run=false.
  importMetadata: (
    cid: string,
    file: File,
    opts?: { matchKey?: "filename" | "basename" | "stem"; dryRun?: boolean; encoding?: string }
  ) => {
    const fd = new FormData();
    fd.append("file", file);
    if (opts?.matchKey) fd.append("match_key", opts.matchKey);
    fd.append("dry_run", String(opts?.dryRun ?? true));
    if (opts?.encoding) fd.append("encoding", opts.encoding);
    return jsonFetch<MetadataImportReport>(`/api/v1/corpora/${cid}/documents/import-metadata`, {
      method: "POST",
      body: fd,
    });
  },
  exportMetadataUrl: (cid: string, fmt: "xlsx" | "csv" | "json" = "xlsx") =>
    `/api/v1/corpora/${cid}/export/metadata.${fmt}`,
  exportSubcorpusMembershipUrl: (cid: string) =>
    `/api/v1/corpora/${cid}/export/subcorpus-membership.xlsx`,
  // v0.1.19: subcorpus management
  listSubcorpora: (cid: string) =>
    jsonFetch<Subcorpus[]>(`/api/v1/corpora/${cid}/subcorpora`),
  createSubcorpus: (cid: string, name: string, filterCriteria: Record<string, unknown>, description: string = "") =>
    jsonFetch<Subcorpus>(`/api/v1/corpora/${cid}/subcorpora`, {
      method: "POST",
      body: JSON.stringify({ name, description, filter_criteria: filterCriteria }),
    }),
  deleteSubcorpus: (cid: string, sid: string) =>
    jsonFetch<{ deleted: string }>(`/api/v1/corpora/${cid}/subcorpora/${sid}`, { method: "DELETE" }),
  uploadDocuments: (cid: string, files: File[], language?: string) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    if (language) fd.append("language", language);
    // Use smartFetch (Tauri plugin-http inside Tauri, native fetch in browser)
    // so file uploads bypass CORS/PNA restrictions inside the desktop webview.
    // NOTE: Do NOT set Content-Type — the browser sets it automatically with
    // the correct multipart boundary for FormData.
    return smartFetch(`/api/v1/corpora/${cid}/documents`, { method: "POST", body: fd }).then(async (r) => {
      if (!r.ok) throw new Error(await r.text());
      return (await r.json()) as Document[];
    });
  },

  // --- Analysis ---
  concordance: (cid: string, query: string, level: ConcordanceLevel = "word",
                window = 5, limit = 100, offset = 0, case_sensitive = false,
                random_sample?: number | null, sample_seed?: number | null,
                regex = false, sort?: ConcordanceSortSpec[] | null,
                normalize_arabic = false) =>
    jsonFetch<ConcordanceResult>(`/api/v1/corpora/${cid}/concordance`, {
      method: "POST",
      body: JSON.stringify({
        query, level, window, limit, offset, case_sensitive,
        ...(regex ? { regex: true } : {}),
        ...(sort && sort.length ? { sort } : {}),
        ...(random_sample ? { random_sample, sample_seed } : {}),
        ...(normalize_arabic ? { normalize_arabic: true } : {}),
        // v2.0.13-rc1: the global subcorpus scope selector (AnalysisView) applies
        // to every analysis unless a panel explicitly scoped the request.
        ...(getSubcorpusScope(cid) ? { subcorpus_id: getSubcorpusScope(cid) } : {}),
      }),
    }),

  // --- v1.2.13-1: CQL-lite concordance (engine: engine/stats/cql.py) ---
  // Same response shape as `concordance` (ConcordanceResult) so the existing
  // KWIC table renders the lines; `query.mode === "cql"` in the payload
  // marks the echo metadata. Invalid queries reject with the engine's
  // position-annotated 422 detail ("Invalid CQL query: …"); budget
  // overruns 422 with an actionable message; deadline overruns 504.
  // v1.2.13-2: accepts an AbortSignal (react-query passes one so Cancel
  // works) and a client deadline (60 s > the engine's 20 s matcher
  // deadline, mirroring the Arabic Tools pattern).
  concordanceCql: (
    cid: string,
    req: {
      query: string;
      window?: number;
      limit?: number;
      offset?: number;
      subcorpus_id?: string | null;
      random_sample?: number | null;
      sample_seed?: number | null;
      sort?: ConcordanceSortSpec[] | null;
      normalize?: boolean | null;
      normalize_arabic?: boolean;
      zwnj?: "keep" | "space" | "strip";
      cqp_compat?: boolean;
    },
    signal?: AbortSignal,
  ) =>
    jsonFetch<ConcordanceResult>(`/api/v1/corpora/${cid}/concordance/cql`, {
      method: "POST",
      body: JSON.stringify({
        query: req.query,
        window: req.window,
        limit: req.limit,
        offset: req.offset,
        ...(req.subcorpus_id ? { subcorpus_id: req.subcorpus_id } : {}),
        ...(req.random_sample ? { random_sample: req.random_sample, ...(req.sample_seed != null ? { sample_seed: req.sample_seed } : {}) } : {}),
        ...(req.sort && req.sort.length ? { sort: req.sort } : {}),
        ...(req.normalize ? { normalize: true } : {}),
        ...(req.normalize_arabic ? { normalize_arabic: true } : {}),
        ...(req.zwnj ? { zwnj: req.zwnj } : {}),
        ...(req.cqp_compat ? { cqp_compat: true } : {}),
      }),
      signal,
    }, CQL_TIMEOUT_MS),

  // --- v1.2.13-2: server-side CQL export (all 5 formats; the engine
  // re-runs the query under the matcher guards and streams the file, so
  // the export covers the FULL match set, not the on-screen page). ---
  exportConcordanceCql: (
    cid: string,
    req: {
      query: string;
      window?: number;
      limit?: number;
      subcorpus_id?: string | null;
      normalize?: boolean | null;
      normalize_arabic?: boolean;
      zwnj?: "keep" | "space" | "strip";
      cqp_compat?: boolean;
    },
    fmt: ExportFormat = "xlsx",
  ) =>
    smartFetch(`/api/v1/corpora/${cid}/export/concordance/cql?fmt=${fmt}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        query: req.query,
        window: req.window,
        limit: req.limit,
        ...(req.subcorpus_id ? { subcorpus_id: req.subcorpus_id } : {}),
        ...(req.normalize ? { normalize: true } : {}),
        ...(req.normalize_arabic ? { normalize_arabic: true } : {}),
        ...(req.zwnj ? { zwnj: req.zwnj } : {}),
        ...(req.cqp_compat ? { cqp_compat: true } : {}),
      }),
    }).then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}: ${r.statusText}`);
      return r.blob();
    }),

  // --- v1.2.0: Vector KWIC (Anthony 2025) ---
  vectorKwic: (
    cid: string,
    req: {
      query: string;
      node?: string | null;
      level?: "word" | "lemma" | "pos";
      regex?: boolean;
      case_sensitive?: boolean;
      window?: number;
      top_k?: number;
      min_similarity?: number;
      normalize_arabic?: boolean;
      model?: string | null;
      subcorpus_id?: string | null;
    },
  ) =>
    jsonFetch<VectorKwicResponse>(`/api/v1/corpora/${cid}/concordance/vector`, {
      method: "POST",
      body: JSON.stringify(req),
    }),

  frequency: (cid: string, unit: ConcordanceLevel = "word",
              min_freq = 1, limit = 1000, include_punct = false,
              stopword_list_id?: string | null, normalize_arabic = false) =>
    jsonFetch<FrequencyResult>(`/api/v1/corpora/${cid}/frequency`, {
      method: "POST",
      body: JSON.stringify({ unit, min_freq, limit, include_punct,
        ...(stopword_list_id ? { stopword_list_id } : {}),
        ...(normalize_arabic ? { normalize_arabic: true } : {}),
        ...(getSubcorpusScope(cid) ? { subcorpus_id: getSubcorpusScope(cid) } : {}) }),
    }),

  collocations: (cid: string, node: string, level: "word" | "lemma" = "word",
                 window = 5, min_freq = 3, measures?: string[], limit = 100,
                 opts?: { span_left?: number | null; span_right?: number | null;
                          pos_include?: string[] | null; pos_exclude?: string[] | null;
                          stopword_list_id?: string | null; normalize_arabic?: boolean }) =>
    jsonFetch<CollocationResult>(`/api/v1/corpora/${cid}/collocations`, {
      method: "POST",
      body: JSON.stringify({
        node, level, window, min_freq, measures, limit,
        ...(opts?.span_left != null ? { span_left: opts.span_left } : {}),
        ...(opts?.span_right != null ? { span_right: opts.span_right } : {}),
        ...(opts?.pos_include?.length ? { pos_include: opts.pos_include } : {}),
        ...(opts?.pos_exclude?.length ? { pos_exclude: opts.pos_exclude } : {}),
        ...(opts?.stopword_list_id ? { stopword_list_id: opts.stopword_list_id } : {}),
        ...(opts?.normalize_arabic ? { normalize_arabic: true } : {}),
        ...(getSubcorpusScope(cid) ? { subcorpus_id: getSubcorpusScope(cid) } : {}),
      }),
    }),

  // Collocation network — NetworkX-backed graph for the Sigma.js view.
  // Both endpoints echo the query params and carry ALL association measures
  // per edge, so the frontend can re-weight without a refetch.
  collocationNetwork: (cid: string, req: CollocationNetworkRequest) =>
    jsonFetch<CollocationNetworkResult>(`/api/v1/corpora/${cid}/collocations/network`, {
      method: "POST",
      body: JSON.stringify(req),
    }),

  collocationNetworkExpand: (cid: string, req: CollocationNetworkRequest) =>
    jsonFetch<CollocationNetworkResult>(`/api/v1/corpora/${cid}/collocations/network/expand`, {
      method: "POST",
      body: JSON.stringify(req),
    }),

  keyness: (cid: string, reference_corpus_id: string, min_freq = 5, limit = 100,
            stopword_list_id?: string | null, normalize_arabic = false,
            reference_subcorpus_id?: string | null) =>
    jsonFetch<KeynessResult>(`/api/v1/corpora/${cid}/keyness`, {
      method: "POST",
      body: JSON.stringify({ reference_corpus_id, min_freq, limit,
        ...(stopword_list_id ? { stopword_list_id } : {}),
        ...(normalize_arabic ? { normalize_arabic: true } : {}),
        ...(getSubcorpusScope(cid) ? { subcorpus_id: getSubcorpusScope(cid) } : {}),
        // v2.0.14 (rc-review E3): the reference side can be scoped to a
        // subcorpus too — the service resolves it or 404s, never silently
        // ignores it.
        ...(reference_subcorpus_id ? { reference_subcorpus_id } : {}) }),
    }),

  dispersion: (cid: string, term: string, level: "word" | "lemma" = "word") =>
    jsonFetch<DispersionResult>(`/api/v1/corpora/${cid}/dispersion`, {
      method: "POST",
      body: JSON.stringify({ term, level,
        ...(getSubcorpusScope(cid) ? { subcorpus_id: getSubcorpusScope(cid) } : {}) }),
    }),

  // --- v1.0.1: word lists, document stats, readability, group pivot ---
  stopwordLists: {
    list: () =>
      jsonFetch<{ items: StopwordList[] }>("/api/v1/stopword-lists", { method: "GET" }),
    create: (name: string, language: string, words: string[]) =>
      jsonFetch<StopwordList>("/api/v1/stopword-lists", {
        method: "POST",
        body: JSON.stringify({ name, language, words }),
      }),
    remove: (id: string) =>
      jsonFetch<{ deleted: string }>(`/api/v1/stopword-lists/${id}`, { method: "DELETE" }),
  },

  documentStats: (cid: string) =>
    jsonFetch<{ items: DocumentStatsRow[] }>(`/api/v1/corpora/${cid}/documents/stats`, {
      method: "GET",
    }),

  readability: (cid: string) =>
    jsonFetch<ReadabilityPanel>(`/api/v1/corpora/${cid}/readability`, { method: "GET" }),

  groupFrequency: (cid: string, meta_field: string, unit = "word",
                   min_freq = 1, limit = 200) =>
    jsonFetch<GroupFrequencyResult>(`/api/v1/corpora/${cid}/groups/frequency`, {
      method: "POST",
      body: JSON.stringify({ meta_field, unit, min_freq, limit }),
    }),

  // --- Phase 2 analysis ---
  ngrams: (cid: string, n = 2, min_freq = 5, min_range = 1, limit = 200) =>
    jsonFetch<NGramResult>(`/api/v1/corpora/${cid}/ngrams`, {
      method: "POST",
      body: JSON.stringify({ n, min_freq, min_range, limit }),
    }),

  posAnalysis: (cid: string, n = 2, min_freq = 2, limit = 100, tagset = "upos") =>
    jsonFetch<POSAnalysisResult>(`/api/v1/corpora/${cid}/pos-analysis`, {
      method: "POST",
      body: JSON.stringify({ n, min_freq, limit, tagset }),
    }),
  // v1.2.0 (Issue 4): USAS top-level semantic distribution (experimental)
  semanticAnalysis: (cid: string, limit = 100) =>
    jsonFetch<SemanticAnalysisResult>(`/api/v1/corpora/${cid}/semantic-analysis`, {
      method: "POST",
      body: JSON.stringify({ limit }),
    }),
  // v1.2.0 (Issue 4): persist the user's per-corpus tagset choice
  setCorpusTagset: (cid: string, tagset: string) =>
    jsonFetch<{ ok: boolean; corpus_id: string; tagset: string }>(`/api/v1/corpora/${cid}/tagset`, {
      method: "PATCH",
      body: JSON.stringify({ tagset }),
    }),

  grammar: (cid: string, patterns?: string[], limit = 50) =>
    jsonFetch<GrammarResult>(`/api/v1/corpora/${cid}/grammar`, {
      method: "POST",
      body: JSON.stringify({ patterns, limit }),
    }),

  dependencies: (cid: string, relation = "nsubj", limit = 100) =>
    jsonFetch<DependencyResult>(`/api/v1/corpora/${cid}/dependencies`, {
      method: "POST",
      body: JSON.stringify({ relation, limit }),
    }),

  // v1.2.7 (§2): UD v2 syntax upgrade
  udProfile: (cid: string) =>
    jsonFetch<UDProfileResult>(`/api/v1/corpora/${cid}/ud-profile`, { method: "POST" }),

  valency: (cid: string, lemma: string) =>
    jsonFetch<ValencyResult>(`/api/v1/corpora/${cid}/valency`, {
      method: "POST",
      body: JSON.stringify({ lemma }),
    }),

  sentences: (cid: string, limit = 30, offset = 0) =>
    jsonFetch<SentenceListResult>(
      `/api/v1/corpora/${cid}/sentences?limit=${limit}&offset=${offset}`,
    ),

  sentenceTree: (cid: string, doc: string, sent: number) =>
    jsonFetch<SentenceTreeResult>(`/api/v1/corpora/${cid}/sentence-tree`, {
      method: "POST",
      body: JSON.stringify({ doc, sent }),
    }),

  // v1.2.8 (review #2): KWIC-style concordance over dependency hits.
  depConcordance: (
    cid: string,
    req: {
      node_query?: string;
      level?: "word" | "lemma";
      regex?: boolean;
      case_sensitive?: boolean;
      relation?: string | null;
      pos?: string | null;
      window?: number;
      limit?: number;
    },
  ) =>
    jsonFetch<DepConcordanceResult>(`/api/v1/corpora/${cid}/dep-concordance`, {
      method: "POST",
      body: JSON.stringify(req),
    }),

  // v1.2.8 (review #1): persuasion-index resource status.
  persuasionHealth: () =>
    jsonFetch<PersuasionHealth>("/api/v1/discourse/persuasion/health"),

  // --------------------------------------------------------------------- //
  // v1.2.9 Student Mode — classroom server control plane (teacher side).
  // These are called from the Settings card; every route is teacher-gated
  // server-side, so in a student client they'd 403 (and the UI hides them).
  // --------------------------------------------------------------------- //
  // v1.2.14-2 (PWA hotfix): unattached builds report classroom mode off
  // without a network call (the chip hides itself on phase === "off").
  serverModeStatus: () =>
    engineAttached()
      ? jsonFetch<ServerModeStatus>(`/api/v1/server-mode/status`)
      : Promise.resolve(SERVER_MODE_OFF),
  serverModeEnable: (req: ServerModeEnableRequest) =>
    jsonFetch<ServerModeStatus>(`/api/v1/server-mode/enable`, {
      method: "POST",
      body: JSON.stringify(req),
    }),
  serverModeDisable: () =>
    jsonFetch<ServerModeStatus>(`/api/v1/server-mode/disable`, { method: "POST" }),
  serverModeUpdateConfig: (req: {
    student_model?: string;
    num_parallel?: number;
    max_students?: number | null;
    audit_enabled?: boolean;
  }) =>
    jsonFetch<ServerModeStatus>(`/api/v1/server-mode/config`, {
      method: "POST",
      body: JSON.stringify(req),
    }),
  serverModeCapacity: (model?: string) =>
    jsonFetch<ServerModeCapacity>(
      `/api/v1/server-mode/capacity${model ? `?model=${encodeURIComponent(model)}` : ""}`,
    ),
  serverModeAudit: (limit = 200) =>
    jsonFetch<ServerModeAudit>(`/api/v1/server-mode/audit?limit=${limit}`),
  // v1.2.10: fresh Ollama LAN-exposure probe (drops the 60 s cache) for the
  // warning banner's "Check again" button.
  serverModeRecheckOllama: () =>
    jsonFetch<{ exposed: boolean; source: "env" | "probe" | null; addr: string | null }>(
      `/api/v1/server-mode/recheck-ollama`,
      { method: "POST" },
    ),

  discourse: (cid: string, taxonomy = "hyland2005", compareCorpusId?: string | null) =>
    jsonFetch<DiscourseResult>(`/api/v1/corpora/${cid}/discourse`, {
      method: "POST",
      body: JSON.stringify({ taxonomy, compare_corpus_id: compareCorpusId || null }),
    }),

  discourseTaxonomies: (cid: string) =>
    jsonFetch<{ taxonomies: DiscourseTaxonomyInfo[] }>(
      `/api/v1/corpora/${cid}/discourse/taxonomies`,
    ),

  vocabProfile: (cid: string, rare_threshold = 1, limit = 100) =>
    jsonFetch<VocabProfileResult>(`/api/v1/corpora/${cid}/vocab-profile`, {
      method: "POST",
      body: JSON.stringify({ rare_threshold, limit }),
    }),

  sentiment: (cid: string) =>
    jsonFetch<SentimentResult>(`/api/v1/corpora/${cid}/sentiment`, { method: "POST" }),

  metaphorCandidates: (cid: string, limit = 50) =>
    jsonFetch<MetaphorResult>(`/api/v1/corpora/${cid}/metaphor-candidates`, {
      method: "POST",
      body: JSON.stringify({ limit }),
    }),

  // --- Phase 3 Arabic (8.21) ---
  // v1.2.11 (Arabic Tools hang fix): every Arabic Tools call carries a
  // client deadline (45s > the engine's 30s per-route deadline, so the
  // server's more specific 504 hint normally wins) and accepts an
  // AbortSignal so the panel's Cancel button can interrupt the fetch.
  arabicAnalyze: (text: string, dialect = "msa", tagset: "calima" | "upos" = "calima", signal?: AbortSignal) =>
    jsonFetch<ArabicAnalysisResult>(`/api/v1/arabic/analyze`, {
      method: "POST",
      body: JSON.stringify({ text, dialect, tagset }),
      signal,
    }, ARABIC_TIMEOUT_MS),

  arabicRoots: (text: string, signal?: AbortSignal) =>
    jsonFetch<{ roots: ArabicRootRow[] }>(`/api/v1/arabic/roots`, {
      method: "POST",
      body: JSON.stringify({ text }),
      signal,
    }, ARABIC_TIMEOUT_MS),

  arabicClitics: (text: string, signal?: AbortSignal) =>
    jsonFetch<{ segments: Array<{ surface: string; stem: string; pos: string }> }>(`/api/v1/arabic/clitics`, {
      method: "POST",
      body: JSON.stringify({ text }),
      signal,
    }, ARABIC_TIMEOUT_MS),

  arabicBuckwalter: (text: string, signal?: AbortSignal) =>
    jsonFetch<{ buckwalter: string; original: string }>(`/api/v1/arabic/buckwalter`, {
      method: "POST",
      body: JSON.stringify({ text }),
      signal,
    }, ARABIC_TIMEOUT_MS),

  arabicDediacritize: (text: string, signal?: AbortSignal) =>
    jsonFetch<{ dediacritized: string; original: string }>(`/api/v1/arabic/dediacritize`, {
      method: "POST",
      body: JSON.stringify({ text }),
      signal,
    }, ARABIC_TIMEOUT_MS),

  arabicNormalize: (text: string, signal?: AbortSignal) =>
    jsonFetch<{ normalized: string; original: string }>(`/api/v1/arabic/normalize`, {
      method: "POST",
      body: JSON.stringify({ text }),
      signal,
    }, ARABIC_TIMEOUT_MS),

  arabicDialect: (text: string, signal?: AbortSignal) =>
    jsonFetch<{ dialect_distribution: Record<string, number> }>(`/api/v1/arabic/dialect`, {
      method: "POST",
      body: JSON.stringify({ text }),
      signal,
    }, ARABIC_TIMEOUT_MS),

  arabicRegister: (text: string, signal?: AbortSignal) =>
    jsonFetch<{ register_distribution: Record<string, number> }>(`/api/v1/arabic/register`, {
      method: "POST",
      body: JSON.stringify({ text }),
      signal,
    }, ARABIC_TIMEOUT_MS),

  arabicBackends: (signal?: AbortSignal) =>
    jsonFetch<{ backends: ArabicBackendInfo[] }>(`/api/v1/arabic/backends`, { signal }, ARABIC_TIMEOUT_MS),

  // --- v1.2.11 follow-up: in-app Arabic data pack installer ---
  // The installer is a background job on the engine (start / status / cancel).
  // Status is polled by the UI (1s interval) while a job runs; all calls use
  // the ordinary engine deadline since they never block the engine itself.
  // force=true (v1.2.12) is the Re-install/repair path: re-download every
  // package and replace what is on disk even when the pack counts as
  // installed (partial/corrupted data dir after an app reinstall).
  arabicDataInstall: (includeDialectId = true, includeDialects = true, force = false) =>
    jsonFetch<ArabicDataInstallStatus>(`/api/v1/arabic/data/install`, {
      method: "POST",
      body: JSON.stringify({ include_dialect_id: includeDialectId, include_dialects: includeDialects, force }),
    }, ARABIC_TIMEOUT_MS),

  arabicDataInstallStatus: (signal?: AbortSignal) =>
    jsonFetch<ArabicDataInstallStatus>(`/api/v1/arabic/data/install/status`, { signal }),

  arabicDataInstallCancel: () =>
    jsonFetch<ArabicDataInstallStatus>(`/api/v1/arabic/data/install/cancel`, { method: "POST" }, ARABIC_TIMEOUT_MS),

  // --- r4: corpus-driven bulk analysis (Arabic Tools reads 'Your Corpus') ---
  // Start by corpus: the engine loads the corpus's stored cleaned text
  // server-side and runs the chunked bulk job (409 when one is running).
  // Status is polled ONLY while busy (refetchInterval pattern shared with
  // the data-pack installer). The result is the aggregated JSON report.
  arabicBulkStartCorpus: (corpusId: string) =>
    jsonFetch<ArabicBulkStatus>(`/api/v1/arabic/analyze/job`, {
      method: "POST",
      body: JSON.stringify({ corpus_id: corpusId }),
    }, ARABIC_TIMEOUT_MS),

  arabicBulkStatus: (signal?: AbortSignal) =>
    jsonFetch<ArabicBulkStatus>(`/api/v1/arabic/analyze/job/status`, { signal }),

  arabicBulkCancel: () =>
    jsonFetch<ArabicBulkStatus>(`/api/v1/arabic/analyze/job/cancel`, { method: "POST" }, ARABIC_TIMEOUT_MS),

  arabicBulkResult: (signal?: AbortSignal) =>
    jsonFetch<ArabicBulkResult>(`/api/v1/arabic/analyze/job/result`, { signal }),

  /** Full aggregated report as a file blob (up to 10k entries per table). */
  arabicBulkResultFile: async (): Promise<Blob> => {
    const r = await smartFetch(`/api/v1/arabic/analyze/job/result`);
    if (!r.ok) {
      const body = await r.text();
      throw new Error(`HTTP ${r.status}: ${body}`);
    }
    return await r.blob();
  },

  // --- Phase 3 polish — bilingual (8.22) ---
  bilingualAlign: (ar_corpus_id: string, en_corpus_id: string) =>
    jsonFetch<AlignmentResult>(`/api/v1/bilingual/align`, {
      method: "POST",
      body: JSON.stringify({ ar_corpus_id, en_corpus_id }),
    }),

  parallelConcordance: (ar_corpus_id: string, en_corpus_id: string, query: string,
                        level = "lemma", window = 5, limit = 50) =>
    jsonFetch<ParallelConcordanceResult>(`/api/v1/bilingual/parallel-concordance`, {
      method: "POST",
      body: JSON.stringify({ ar_corpus_id, en_corpus_id, query, level, window, limit }),
    }),

  translate: (word: string, direction = "ar-en") =>
    jsonFetch<TranslationResult>(`/api/v1/bilingual/translate`, {
      method: "POST",
      body: JSON.stringify({ word, direction }),
    }),

  // --- Phase 4 Vision (9.1–9.10) ---
  createImageSet: (cid: string, name: string, description = "") =>
    jsonFetch<ImageSet>(`/api/v1/corpora/${cid}/image-sets`, {
      method: "POST",
      body: JSON.stringify({ name, description }),
    }),

  // v1.0.9 — edit an image set's name / provenance description.
  updateImageSet: (isetId: string, body: { name?: string; description?: string }) =>
    jsonFetch<ImageSet>(`/api/v1/image-sets/${isetId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),

  listImageSets: (cid: string) =>
    jsonFetch<ImageSet[]>(`/api/v1/corpora/${cid}/image-sets`),

  uploadImages: (isetId: string, files: File[], caption?: string, ocrLanguage?: string) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    if (caption) fd.append("captions", caption);
    if (ocrLanguage) fd.append("ocr_language", ocrLanguage);
    return smartFetch(`/api/v1/image-sets/${isetId}/images`, {
      method: "POST",
      body: fd,
    }).then(async (r) => {
      if (!r.ok) throw new Error(await r.text());
      const data = await r.json();
      // v1.1.0: per-file isolation — {uploaded, failed}. Older engines
      // return a bare array; normalise both shapes for the callers.
      if (Array.isArray(data)) return { uploaded: data as ImageRecord[], failed: [] as UploadFailure[] };
      return data as UploadImagesResult;
    });
  },

  listImages: (isetId: string) =>
    jsonFetch<ImageRecord[]>(`/api/v1/image-sets/${isetId}/images`),

  // v1.0.9 — paginated listing; the total rides in X-Total-Count (exposed
  // via CORS for browser mode). Uses raw fetch so the header is readable.
  listImagesPaged: async (isetId: string, limit: number, offset: number): Promise<{ items: ImageRecord[]; total: number }> => {
    const r = await smartFetch(`/api/v1/image-sets/${isetId}/images?limit=${limit}&offset=${offset}`);
    if (!r.ok) throw new Error(await r.text());
    const items = (await r.json()) as ImageRecord[];
    const total = parseInt(r.headers.get("X-Total-Count") ?? "", 10);
    return { items, total: Number.isNaN(total) ? items.length : total };
  },

  getImageAnalysis: (imgId: string) =>
    jsonFetch<ImageAnalysis>(`/api/v1/images/${imgId}/analysis`),

  getVisualGrammar: (imgId: string) =>
    jsonFetch<VisualGrammarResult>(`/api/v1/images/${imgId}/visual-grammar`, { method: "POST" }),

  alignImageText: (imgId: string, text: string, mode?: "heuristic" | "llm", model?: string) =>
    jsonFetch<AlignmentResult>(`/api/v1/images/${imgId}/align${mode ? `?mode=${mode}${model ? `&model=${model}` : ""}` : ""}`, {
      method: "POST",
      body: JSON.stringify({ text }),
    }),

  // --- Phase 4 batch view (build step 7) ---
  // Issue 16 fix: /images/{id}/describe previously had NO frontend wrapper
  // and zero call sites — the batch view's "Vision-LM descriptions" column
  // could never be populated. This wrapper backs the new per-image Describe action.
  describeImage: (imgId: string, model?: string) =>
    jsonFetch<{ image_id: string; description: string; model: string; provider: string; cached: boolean }>(
      `/api/v1/images/${imgId}/describe`,
      {
        method: "POST",
        body: JSON.stringify(model ? { model } : {}),
      },
    ),

  // Issue 19 fix: fetch a downscaled thumbnail as an object URL (uses the
  // authenticated smartFetch path so it works in PWA + Tauri + auth mode).
  fetchImageThumbnailUrl: async (imgId: string): Promise<string> => {
    const blob = await rawFetchBlob(`/api/v1/images/${imgId}/thumbnail`);
    return URL.createObjectURL(blob);
  },

  getBatchAnalysis: (isetId: string) =>
    jsonFetch<BatchAnalysisResult>(`/api/v1/image-sets/${isetId}/batch-analysis`),

  // --- v1.2.0 Lens round: batch runner, deletion, export, frameworks ---
  runBatch: (isetId: string, body: { action: string; cda_framework?: string; provider?: string; model?: string | null; refresh?: boolean; limit?: number }) =>
    jsonFetch<{ status: string; action: string; total: number; done: number; errors: any[] }>(
      `/api/v1/image-sets/${isetId}/run-batch`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  getBatchStatus: (isetId: string) =>
    jsonFetch<{ status: string; action: string; total: number; done: number; running: boolean; errors: any[] }>(
      `/api/v1/image-sets/${isetId}/run-batch/status`,
    ),

  cancelBatch: (isetId: string) =>
    jsonFetch<{ cancelling: boolean }>(`/api/v1/image-sets/${isetId}/run-batch/cancel`, { method: "POST" }),

  deleteImage: (imgId: string) =>
    jsonFetch<{ deleted: boolean; image_id: string }>(`/api/v1/images/${imgId}`, { method: "DELETE" }),

  deleteImageSet: (isetId: string) =>
    jsonFetch<{ deleted: boolean; image_set_id: string; images_removed: number }>(
      `/api/v1/image-sets/${isetId}`,
      { method: "DELETE" },
    ),

  exportImageSet: (isetId: string, fmt: "xlsx" | "csv" | "tsv" | "txt" | "json" = "xlsx") =>
    smartFetch(`/api/v1/image-sets/${isetId}/export?format=${fmt}`).then((r) => r.blob()),

  // --- v1.0.9 Lens round: image-corpus metadata + OCR corpus tools ---

  // Edit an image's caption and/or researcher metadata (non-destructive
  // merge; the engine refuses to overwrite the machine-extracted exif/xmp).
  updateImageMeta: (imgId: string, body: { caption?: string; meta?: Record<string, string> }) =>
    jsonFetch<ImageRecord>(`/api/v1/images/${imgId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),

  // "Tag all images" — apply the same metadata to every image in the set.
  bulkImageMeta: (isetId: string, meta: Record<string, string>) =>
    jsonFetch<{ updated: number; applied: string[] }>(`/api/v1/image-sets/${isetId}/images-bulk-meta`, {
      method: "POST",
      body: JSON.stringify({ meta }),
    }),

  // Set-level corpus statistics (formats, orientations, coverage, genres…).
  imageSetStats: (isetId: string) =>
    jsonFetch<ImageSetStats>(`/api/v1/image-sets/${isetId}/stats`),

  // Concordance-style search over the set's OCR text + captions.
  ocrSearch: (isetId: string, q: string, regex = false) =>
    jsonFetch<OcrSearchResult>(`/api/v1/image-sets/${isetId}/ocr-search?q=${encodeURIComponent(q)}&regex=${regex}`),

  // Frequency list over OCR text with the engine's shared EN/AR stopwords.
  ocrFrequency: (isetId: string, opts: { stopwords?: boolean; minLen?: number; limit?: number } = {}) => {
    const p = new URLSearchParams({
      stopwords: String(opts.stopwords ?? true),
      min_len: String(opts.minLen ?? 2),
      limit: String(opts.limit ?? 100),
    });
    return jsonFetch<OcrFrequencyResult>(`/api/v1/image-sets/${isetId}/ocr-frequency?${p.toString()}`);
  },

  // Set-vs-set keyword comparison (log-likelihood ranked).
  ocrKeyness: (isetId: string, otherIsetId: string, opts: { stopwords?: boolean; minFreq?: number } = {}) => {
    const p = new URLSearchParams({
      other_iset_id: otherIsetId,
      stopwords: String(opts.stopwords ?? true),
      min_freq: String(opts.minFreq ?? 2),
    });
    return jsonFetch<OcrKeynessResult>(`/api/v1/image-sets/${isetId}/ocr-keyness?${p.toString()}`);
  },

  // Download the set's OCR text AS a corpus (txt with <doc> markers, or json).
  exportOcrCorpus: (isetId: string, fmt: "txt" | "json" = "txt") =>
    smartFetch(`/api/v1/image-sets/${isetId}/ocr-corpus?format=${fmt}`).then((r) => r.blob()),

  // --- v1.1.0: five-dimension visual annotation framework ---

  // The annotation taxonomy (EN + AR labels) — schema-driven tag pickers.
  getAnnotationSchema: (isetId: string) =>
    jsonFetch<AnnotationSchema>(`/api/v1/image-sets/${isetId}/annotation-schema`),

  // Save one image's tags + dimension annotations. dimensions is a REPLACE
  // payload; omit it (undefined) to update tags only.
  saveImageAnnotations: (imgId: string, body: { tags?: string[]; dimensions?: Record<string, { values: string[]; note: string }> }) =>
    jsonFetch<ImageAnnotations>(`/api/v1/images/${imgId}/annotations`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  // Bulk-apply dimensions/tags to every image in the set.
  bulkAnnotations: (isetId: string, body: { dimensions?: Record<string, { values: string[]; note?: string }>; tags?: string[]; tag_mode?: "add" | "replace" }) =>
    jsonFetch<{ updated: number; dimensions_applied: string[] }>(
      `/api/v1/image-sets/${isetId}/annotations-bulk`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  // All annotations in the set, in reading order (audit / export view).
  listAnnotations: (isetId: string) =>
    jsonFetch<{
      image_set_id: string; name: string; image_count: number; reading_order: string;
      annotations: Array<{ position: number; image_id: string; filename: string; tags: string[]; dimensions: Record<string, ImageAnnotationBlock> }>;
    }>(`/api/v1/image-sets/${isetId}/annotations`),

  // 1. Frequency profile per dimension (the visual word-list).
  visualStats: (isetId: string) =>
    jsonFetch<VisualStatsResult>(`/api/v1/image-sets/${isetId}/visual-stats`),

  // 2. Diversity battery per dimension (TTR/Guiraud/MATTR/STTR).
  visualProfile: (isetId: string) =>
    jsonFetch<VisualProfileResult>(`/api/v1/image-sets/${isetId}/visual-profile`),

  // 3. Sequence n-grams over a dimension's value stream.
  visualNgrams: (isetId: string, dim: string, opts: { n?: number; includeGaps?: boolean; limit?: number } = {}) => {
    const p = new URLSearchParams({
      dim,
      n: String(opts.n ?? 3),
      limit: String(opts.limit ?? 50),
    });
    if (opts.includeGaps) p.set("include_gaps", "true");
    return jsonFetch<VisualNgramsResult>(`/api/v1/image-sets/${isetId}/visual-ngrams?${p.toString()}`);
  },

  // 4. Co-occurrence association between two dimensions (MI/t-score/Dice/logDice/LL/ΔP).
  visualCollocations: (isetId: string, dimA: string, dimB: string, opts: { minFreq?: number; limit?: number; sort?: "log_dice" | "mi" | "t_score" | "dice" | "ll" | "delta_p" } = {}) => {
    const p = new URLSearchParams({
      dim_a: dimA,
      dim_b: dimB,
      min_freq: String(opts.minFreq ?? 2),
      limit: String(opts.limit ?? 50),
      sort: opts.sort ?? "log_dice",
    });
    return jsonFetch<VisualCollocationsResult>(`/api/v1/image-sets/${isetId}/visual-collocations?${p.toString()}`);
  },

  // 5. Set-vs-set keyness over a dimension's categories (full §12 battery).
  visualKeyness: (isetId: string, otherIsetId: string, dim: string, opts: { limit?: number } = {}) => {
    const p = new URLSearchParams({
      other_iset_id: otherIsetId,
      dim,
      limit: String(opts.limit ?? 60),
    });
    return jsonFetch<VisualKeynessResult>(`/api/v1/image-sets/${isetId}/visual-keyness?${p.toString()}`);
  },

  // 6. Dispersion across the reading order (Juilland's D / DP / DP-norm).
  visualDispersion: (isetId: string, dim: string, opts: { bins?: number; includeGaps?: boolean } = {}) => {
    const p = new URLSearchParams({
      dim,
      bins: String(opts.bins ?? 10),
    });
    if (opts.includeGaps) p.set("include_gaps", "true");
    return jsonFetch<VisualDispersionResult>(`/api/v1/image-sets/${isetId}/visual-dispersion?${p.toString()}`);
  },

  // 7. Visual KWIC — sequence concordance for one category.
  visualKwic: (isetId: string, dim: string, category: string, opts: { context?: number; limit?: number } = {}) => {
    const p = new URLSearchParams({
      dim,
      category,
      context: String(opts.context ?? 2),
      limit: String(opts.limit ?? 50),
    });
    return jsonFetch<VisualKwicResult>(`/api/v1/image-sets/${isetId}/visual-kwic?${p.toString()}`);
  },

  // Re-run the base heuristic analysis (OCR/colours/composition) for one image.
  reanalyseImage: (imgId: string, ocrLanguage?: string) =>
    jsonFetch<{ image_id: string; reanalysed: boolean; ocr_language: string; ocr_engine: string; ocr_word_count: number; ocr_text: string }>(
      `/api/v1/images/${imgId}/reanalyse`,
      { method: "POST", body: JSON.stringify(ocrLanguage ? { ocr_language: ocrLanguage } : {}) },
    ),

  // r11: the catalogue now also serves research-grounding metadata
  // (description / core_concepts / references) from the framework YAMLs.
  listFrameworks: () =>
    jsonFetch<{ frameworks: Array<{ key: string; name: string; full_name: string; version: string; family: string; description?: string; core_concepts?: string[]; references?: string[]; categories: Array<{ id: string; label: string; description: string }> }> }>(
      "/api/v1/frameworks",
    ),

  // Run one discourse lens route with mode/model params (v1.2.0: the
  // existing per-route wrappers below predate LLM mode and take no options).
  runDiscourseLens: (
    imgId: string,
    route: string,
    opts: { mode?: "heuristic" | "llm"; model?: string | null; provider?: string; cdaFramework?: string } = {},
  ) => {
    const params = new URLSearchParams({ mode: opts.mode ?? "heuristic" });
    if (opts.model) params.set("model", opts.model);
    if (opts.provider) params.set("provider", opts.provider);
    return jsonFetch<DiscourseResult>(`/api/v1/images/${imgId}/${route}?${params.toString()}`, {
      method: "POST",
      ...(route === "cda" ? { body: JSON.stringify({ framework: opts.cdaFramework ?? "fairclough" }) } : {}),
    });
  },

  // --- Phase 5 multimodal discourse (9.11–9.18) ---
  socialSemiotic: (imgId: string) =>
    jsonFetch<DiscourseResult>(`/api/v1/images/${imgId}/social-semiotic`, { method: "POST" }),

  cda: (imgId: string, framework = "fairclough") =>
    jsonFetch<DiscourseResult>(`/api/v1/images/${imgId}/cda`, {
      method: "POST",
      body: JSON.stringify({ framework }),
    }),

  persuasion: (imgId: string) =>
    jsonFetch<DiscourseResult>(`/api/v1/images/${imgId}/persuasion`, { method: "POST" }),

  framing: (imgId: string) =>
    jsonFetch<DiscourseResult>(`/api/v1/images/${imgId}/framing`, { method: "POST" }),

  narrative: (imgId: string) =>
    jsonFetch<DiscourseResult>(`/api/v1/images/${imgId}/narrative`, { method: "POST" }),

  visualMetaphor: (imgId: string) =>
    jsonFetch<DiscourseResult>(`/api/v1/images/${imgId}/visual-metaphor`, { method: "POST" }),

  emotion: (imgId: string) =>
    jsonFetch<DiscourseResult>(`/api/v1/images/${imgId}/emotion`, { method: "POST" }),

  cultural: (imgId: string) =>
    jsonFetch<DiscourseResult>(`/api/v1/images/${imgId}/cultural`, { method: "POST" }),

  facialAnalysis: (imgId: string) =>
    jsonFetch<{ image_id: string; face_count: number; model: string; consent_verified: boolean; ethics_notice: string; faces: any[] }>(`/api/v1/images/${imgId}/facial-analysis`, { method: "POST" }),

  facialAnalysisStatus: () =>
    jsonFetch<{ enabled: boolean; env_override?: boolean; notice: string }>(`/api/v1/facial-analysis/status`),

  // v1.0.9 — persist the §18 opt-in decision (Settings → Ethics toggle).
  setFacialAnalysisEnabled: (enabled: boolean) =>
    jsonFetch<{ enabled: boolean }>(`/api/v1/facial-analysis/enabled`, {
      method: "POST",
      body: JSON.stringify({ enabled }),
    }),

  cdaFrameworks: () =>
    jsonFetch<{ frameworks: Record<string, string> }>(`/api/v1/cda-frameworks`),

  // --- Phase 6 research workflow (8.23) + collaboration (10.2) ---
  savedSearches: {
    list: (pid: string) =>
      jsonFetch<any[]>(`/api/v1/projects/${pid}/saved-searches`),
    create: (pid: string, name: string, query: string, searchType = "concordance",
             corpusId?: string, parameters?: Record<string, unknown>) =>
      jsonFetch<any>(`/api/v1/projects/${pid}/saved-searches`, {
        method: "POST",
        body: JSON.stringify({ name, query, search_type: searchType, corpus_id: corpusId, parameters }),
      }),
    delete: (sid: string) =>
      jsonFetch<{ deleted: string }>(`/api/v1/saved-searches/${sid}`, { method: "DELETE" }),
  },
  bookmarks: {
    list: (pid: string) =>
      jsonFetch<any[]>(`/api/v1/projects/${pid}/bookmarks`),
    create: (pid: string, corpusId: string, refType: string, refId: string,
             label = "", note = "") =>
      jsonFetch<any>(`/api/v1/projects/${pid}/bookmarks`, {
        method: "POST",
        body: JSON.stringify({ corpus_id: corpusId, reference_type: refType, reference_id: refId, label, note }),
      }),
    delete: (bid: string) =>
      jsonFetch<{ deleted: string }>(`/api/v1/bookmarks/${bid}`, { method: "DELETE" }),
  },
  favorites: {
    list: (pid: string) =>
      jsonFetch<any[]>(`/api/v1/projects/${pid}/favorites`),
    create: (pid: string, itemType: string, itemId: string) =>
      jsonFetch<any>(`/api/v1/projects/${pid}/favorites`, {
        method: "POST",
        body: JSON.stringify({ item_type: itemType, item_id: itemId }),
      }),
    delete: (fid: string) =>
      jsonFetch<{ deleted: string }>(`/api/v1/favorites/${fid}`, { method: "DELETE" }),
  },
  sharing: {
    share: (pid: string, visibility = "private") =>
      jsonFetch<any>(`/api/v1/projects/${pid}/share`, {
        method: "POST",
        body: JSON.stringify({ visibility }),
      }),
    get: (pid: string) =>
      jsonFetch<any>(`/api/v1/projects/${pid}/share`),
    unshare: (pid: string) =>
      jsonFetch<{ unshared: string }>(`/api/v1/projects/${pid}/share`, { method: "DELETE" }),
    sync: (pid: string, eventType = "push", summary = "") =>
      jsonFetch<any>(`/api/v1/projects/${pid}/sync`, {
        method: "POST",
        body: JSON.stringify({ event_type: eventType, summary }),
      }),
    syncEvents: (pid: string) =>
      jsonFetch<any[]>(`/api/v1/projects/${pid}/sync-events`),
  },
  encryptionStatus: () =>
    jsonFetch<{ enabled: boolean; method: string; notice: string; key_present: boolean }>(`/api/v1/encryption/status`),

  // --- Export ---
  // Multi-format export: xlsx, csv, tsv, txt, json. The old .xlsx-only
  // endpoints are kept for backwards compatibility but the frontend now
  // uses these format-parameterized versions.
  exportConcordance: (cid: string, query: string, fmt: ExportFormat = "xlsx", level = "word", window = 5, limit = 1000) =>
    smartFetch(`/api/v1/corpora/${cid}/export/concordance?fmt=${fmt}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query, level, window, limit }),
    }).then((r) => r.blob()),

  // v2.0.8 (A4): the export now carries the panel's filters so the file
  // matches the screen (min_freq, stopwords, normalization, punct).
  exportFrequency: (cid: string, unit = "word", fmt: ExportFormat = "xlsx", limit = 1000,
                    min_freq = 1, include_punct = false,
                    stopword_list_id?: string | null, normalize_arabic = false) =>
    smartFetch(`/api/v1/corpora/${cid}/export/frequency?fmt=${fmt}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ unit, limit, min_freq, include_punct, normalize_arabic,
        ...(stopword_list_id ? { stopword_list_id } : {}) }),
    }).then((r) => r.blob()),

  exportCollocations: (cid: string, node: string, fmt: ExportFormat = "xlsx", level = "word", window = 5, min_freq = 3, normalize_arabic = false) =>
    smartFetch(`/api/v1/corpora/${cid}/export/collocations?fmt=${fmt}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ node, level, window, min_freq, ...(normalize_arabic ? { normalize_arabic: true } : {}) }),
    }).then((r) => r.blob()),

  exportKeyness: (cid: string, reference_corpus_id: string, fmt: ExportFormat = "xlsx", normalize_arabic = false) =>
    smartFetch(`/api/v1/corpora/${cid}/export/keyness?fmt=${fmt}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reference_corpus_id, ...(normalize_arabic ? { normalize_arabic: true } : {}) }),
    }).then((r) => r.blob()),

  // Collocation network diagram export (SVG vector + PNG raster)
  exportCollocationNetworkSvg: (cid: string, node: string, level = "word", window = 5, min_freq = 3, normalize_arabic = false) =>
    smartFetch(`/api/v1/corpora/${cid}/export/collocations.network.svg`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ node, level, window, min_freq, ...(normalize_arabic ? { normalize_arabic: true } : {}) }),
    }).then((r) => r.blob()),

  exportCollocationNetworkPng: (cid: string, node: string, level = "word", window = 5, min_freq = 3, normalize_arabic = false) =>
    smartFetch(`/api/v1/corpora/${cid}/export/collocations.network.png`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ node, level, window, min_freq, ...(normalize_arabic ? { normalize_arabic: true } : {}) }),
    }).then((r) => r.blob()),

  // Backwards-compatible xlsx-only shortcuts (delegate to the multi-format versions)
  exportConcordanceXlsx: (cid: string, query: string, level = "word", window = 5, limit = 1000) =>
    api.exportConcordance(cid, query, "xlsx", level, window, limit),
  exportFrequencyXlsx: (cid: string, unit = "word", limit = 1000) =>
    api.exportFrequency(cid, unit, "xlsx", limit),
  exportCollocationsXlsx: (cid: string, node: string, level = "word", window = 5, min_freq = 3) =>
    api.exportCollocations(cid, node, "xlsx", level, window, min_freq),
  exportKeynessXlsx: (cid: string, reference_corpus_id: string) =>
    api.exportKeyness(cid, reference_corpus_id, "xlsx"),

  exportMethodsPdf: (cid: string) =>
    smartFetch(`/api/v1/corpora/${cid}/methods.pdf`).then((r) => r.blob()),

  // --- AI ---
  listTools: () => jsonFetch<ToolsResponse>("/api/v1/ai/tools"),
  // v1.2.14 (P2.1): accept an optional AbortSignal so callers can wire a
  // Cancel button. Default to AI_CHAT_TIMEOUT_MS (450s, comfortably above
  // the engine's 420s overall deadline so the server's 504/recovery
  // surfaces first).
  chat: (req: ChatRequest, signal?: AbortSignal) =>
    jsonFetch<ChatTurnResponse>("/api/v1/ai/chat", {
      method: "POST",
      body: JSON.stringify(req),
      signal,
    }, AI_CHAT_TIMEOUT_MS),
  listConversations: () => jsonFetch<Array<Record<string, unknown>>>("/api/v1/ai/conversations"),
  getConversation: (cid: string) => jsonFetch<Record<string, unknown>>(`/api/v1/ai/conversations/${cid}`),
  // v0.1.16 Issue 2: pre-fabricated + dynamic query suggestions
  // v1.0.9: shell param — "lens" serves the vision-oriented catalogue first.
  getQuerySuggestions: (language: string = "en", corpusId: string | null = null, shell: "main" | "lens" = "main") =>
    jsonFetch<QuerySuggestionsResponse>(`/api/v1/ai/query-suggestions?language=${encodeURIComponent(language)}${corpusId ? `&corpus_id=${encodeURIComponent(corpusId)}` : ""}&shell=${shell}`),
  getDynamicSuggestions: (req: { provider: string; model: string | null; corpus_id: string | null; language: string; recent_analysis?: Record<string, unknown> }) =>
    jsonFetch<QuerySuggestionsResponse>("/api/v1/ai/query-suggestions/dynamic", {
      method: "POST",
      body: JSON.stringify(req),
    }),

  // --- Smart Troubleshooting ---
  troubleshootStatus: () =>
    jsonFetch<{ available: boolean; model: string; source: string }>("/api/v1/troubleshoot/status"),
  interpretError: (req: InterpretErrorRequest) =>
    jsonFetch<InterpretErrorResponse>("/api/v1/troubleshoot/interpret", {
      method: "POST",
      body: JSON.stringify(req),
    }),
  setGeminiKey: (apiKey: string, acknowledgeDataLeavesDevice: boolean) =>
    jsonFetch<{ ok: boolean; available: boolean; source: string }>("/api/v1/troubleshoot/gemini-key", {
      method: "POST",
      body: JSON.stringify({ api_key: apiKey, acknowledge_data_leaves_device: acknowledgeDataLeavesDevice }),
    }),
  clearGeminiKey: () =>
    jsonFetch<{ ok: boolean; available: boolean; source: string }>("/api/v1/troubleshoot/gemini-key", {
      method: "DELETE",
    }),

  // --- Cloud AI provider config (opt-in) ---
  getCloudConfig: () =>
    jsonFetch<{ configured: boolean; provider: string; model: string; source: string; hard_disabled: boolean }>("/api/v1/ai/cloud-config"),
  setCloudConfig: (req: { provider: "anthropic" | "openai" | "gemini" | "custom"; api_key: string; model?: string; base_url?: string; acknowledge_data_leaves_device: boolean }) =>
    jsonFetch<{ configured: boolean; provider: string; model: string }>("/api/v1/ai/cloud-config", {
      method: "POST",
      body: JSON.stringify(req),
    }),
  clearCloudConfig: () =>
    jsonFetch<{ configured: boolean }>("/api/v1/ai/cloud-config", {
      method: "DELETE",
    }),

  // --- LM Studio runtime config (v1.2.14-8, r8) ---
  // The engine is the single source of truth for the LM Studio base URL;
  // it persists the override and the chips read /providers from it.
  getLMStudioConfig: () =>
    jsonFetch<{ base_url: string; has_api_key: boolean; source: string }>("/api/v1/ai/lmstudio-config"),
  setLMStudioConfig: (req: { base_url: string; api_key?: string }) =>
    jsonFetch<{ configured: boolean; base_url: string }>("/api/v1/ai/lmstudio-config", {
      method: "POST",
      body: JSON.stringify(req),
    }),
  clearLMStudioConfig: () =>
    jsonFetch<{ configured: boolean; base_url: string }>("/api/v1/ai/lmstudio-config", {
      method: "DELETE",
    }),

  // --- Engine public settings (v1.2.14-8) ---
  // Subset of engine Settings safe for the UI (no secrets) — e.g. the
  // configured LM Studio base URL shown on the provider cards.
  publicSettings: () =>
    jsonFetch<{
      cloud_provider: string;
      cloud_disabled_hard: boolean;
      ollama_base_url: string;
      lmstudio_base_url: string;
      data_dir: string;
      gemini_available: boolean;
      gemini_model: string;
      sentiment_lexicon_dir: string;
    }>("/api/v1/settings"),

  // --- Ollama model catalogue + pull ---
  // v1.2.0: source=curated (built-in, task-filtered) | huggingface (live GGUF
  // search — only meaningful when a query is typed, the Lens pattern).
  ollamaCatalogue: (source: "curated" | "huggingface" = "curated",
                    query = "", task: "any" | "text" | "embedding" = "any") =>
    jsonFetch<OllamaCatalogueResponse>(
      `/api/v1/ollama/catalogue?source=${encodeURIComponent(source)}&query=${encodeURIComponent(query)}&task=${encodeURIComponent(task)}`,
    ),
  ollamaPull: (model: string) =>
    jsonFetch<{ ok: boolean; model: string; message: string }>("/api/v1/ollama/pull", {
      method: "POST",
      body: JSON.stringify({ model }),
    }),
  ollamaImport: (modelName: string, filePath: string) =>
    jsonFetch<{ ok: boolean; model: string; message: string }>("/api/v1/ollama/import", {
      method: "POST",
      body: JSON.stringify({ model_name: modelName, file_path: filePath }),
    }),
  ollamaPullStatus: (model: string) =>
    jsonFetch<OllamaPullStatus>(`/api/v1/ollama/pull/status?model=${encodeURIComponent(model)}`),

  // --- v1.2.4: model management (delete) + embedding warm-up ---
  ollamaDeleteModel: (model: string) =>
    jsonFetch<{ ok: boolean; model: string; message: string }>("/api/v1/ollama/models", {
      method: "DELETE",
      body: JSON.stringify({ model }),
    }),
  ollamaWarmup: (model: string) =>
    jsonFetch<{ ok: boolean; model: string; already_running: boolean; message: string }>(
      "/api/v1/ollama/warmup",
      { method: "POST", body: JSON.stringify({ model }) },
    ),
  ollamaWarmupStatus: (model: string) =>
    jsonFetch<OllamaWarmupStatus>(`/api/v1/ollama/warmup/status?model=${encodeURIComponent(model)}`),

  // --- v1.2.0: Learner Research ---
  learnerCaf: (cid: string, group_by: "none" | "l1" | "proficiency" = "none",
               subcorpus_id?: string | null) =>
    jsonFetch<LearnerCafResponse>(`/api/v1/corpora/${cid}/learner/caf`, {
      method: "POST",
      body: JSON.stringify({ group_by, ...(subcorpus_id ? { subcorpus_id } : {}) }),
    }),
  learnerErrors: (cid: string, language?: string, rule_ids?: string[], limit = 200) =>
    jsonFetch<LearnerErrorsResponse>(`/api/v1/corpora/${cid}/learner/errors`, {
      method: "POST",
      body: JSON.stringify({
        ...(language ? { language } : {}),
        ...(rule_ids && rule_ids.length ? { rule_ids } : {}),
        limit,
      }),
    }),
  learnerCia: (cid: string, req: {
    reference_corpus_id?: string | null;
    reference_list?: string | null;
    compare_corpus_id?: string | null;
    min_freq?: number;
    limit?: number;
  }) =>
    jsonFetch<LearnerCiaResponse>(`/api/v1/corpora/${cid}/learner/cia`, {
      method: "POST",
      body: JSON.stringify(req),
    }),
  learnerCafText: (text: string, language: "en" | "ar" = "en", corpus_id?: string | null) =>
    jsonFetch<LearnerCafTextResponse>(`/api/v1/learner/caf-text`, {
      method: "POST",
      body: JSON.stringify({ text, language, ...(corpus_id ? { corpus_id } : {}) }),
    }),

  // --- Research-grade features ---
  prepublicationCheck: (cid: string) =>
    jsonFetch<PreCheckResponse>(`/api/v1/research/precheck/${cid}`),
  aiDisclosure: (pid: string) =>
    jsonFetch<AIDisclosureResponse>(`/api/v1/research/ai-disclosure/${pid}`),
  verifyTurn: (turnId: number, verified: "accepted" | "rejected" | "edited", notes: string = "") =>
    jsonFetch<{ ok: boolean; turn_id: number; verified: string }>(`/api/v1/research/verify-turn/${turnId}`, {
      method: "POST",
      body: JSON.stringify({ verified, notes }),
    }),
  exportFrequencyList: (cid: string, unit: string = "word", minFreq: number = 1, limit: number = 10000) =>
    smartFetch(`/api/v1/research/frequency-list/export/${cid}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ unit, min_freq: minFreq, limit }),
    }).then((r) => r.blob()),
  importFrequencyList: (content: string) =>
    jsonFetch<{ items: Array<{ word: string; freq: number }>; total_tokens: number; total_types: number }>(
      "/api/v1/research/frequency-list/import",
      { method: "POST", body: JSON.stringify({ content }) },
    ),
  compareConcordance: (targetCid: string, refCid: string, query: string, level: string = "word", window: number = 5, limit: number = 20) =>
    jsonFetch<CompareConcordanceResponse>("/api/v1/research/compare-concordance", {
      method: "POST",
      body: JSON.stringify({
        target_corpus_id: targetCid,
        reference_corpus_id: refCid,
        query, level, window, limit,
      }),
    }),
  listBundledReferences: () =>
    jsonFetch<{ references: Array<{ name: string; desc: string; size: string; available: boolean }> }>("/api/v1/research/bundled-references"),
  getBundledReference: (name: string) =>
    jsonFetch<{ name: string; items: Array<{ word: string; freq: number }>; total_tokens: number; total_types: number }>(`/api/v1/research/bundled-references/${name}`),

  // --- v0.1.16 reference-corpus subsystem (Issue 1) ---
  // Real download + verify + install + keyness-with-reference endpoints.
  // Replaces the fake "Bundled → Load" flow that only created an empty corpus row.
  listReferenceCorpora: () =>
    jsonFetch<{ references: Array<ReferenceCorpusEntry> }>("/api/v1/reference-corpora"),
  getReferenceStatus: (name: string) =>
    jsonFetch<ReferenceCorpusStatus>(`/api/v1/reference-corpora/${name}/status`),
  downloadReferenceCorpus: (name: string) =>
    jsonFetch<{ name: string; status: string; installed: boolean; message: string }>(`/api/v1/reference-corpora/${name}/download`, {
      method: "POST",
    }),
  // v0.1.20: download + ingest full reference corpus (BNC Baby, BAWE, Leipzig)
  downloadFullReferenceCorpus: (name: string) =>
    jsonFetch<{ name: string; status: string; corpus_id: string; document_count: number; total_files: number; message: string }>(`/api/v1/reference-corpora/${name}/download-full`, {
      method: "POST",
    }),
  // Task 3: Poll full-corpus download status (BNC Baby, BAWE, Leipzig)
  // v1.2.0: the engine reports REAL byte-level progress (0-100) now.
  getFullReferenceStatus: (name: string) =>
    jsonFetch<{ name: string; status: string; message: string; progress?: number; corpus_id: string | null; document_count: number }>(`/api/v1/reference-corpora/${name}/download-full/status`),
  // v1.2.0: cancel an in-flight full-corpus download (separate endpoint from
  // the frequency-list cancel — the full-corpus job is a different pipeline).
  cancelFullReferenceDownload: (name: string) =>
    jsonFetch<{ name: string; cancel_requested: boolean }>(`/api/v1/reference-corpora/${name}/download-full/cancel`, {
      method: "POST",
    }),
  // v1.2.0 offline import: install a full reference corpus from an archive
  // the user downloaded manually (e.g. when the OTA gateway 504s). Multipart
  // upload, same transport as uploadDocuments (Tauri plugin-http inside the
  // desktop webview, native fetch in the browser).
  importFullReferenceArchive: (name: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    // Do NOT set Content-Type — the runtime sets the multipart boundary.
    return smartFetch(`/api/v1/reference-corpora/${name}/import-archive`, { method: "POST", body: fd }).then(async (r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}: ${await r.text()}`);
      return (await r.json()) as { name: string; status: string; job_id: string; message: string };
    });
  },
  cancelReferenceDownload: (name: string) =>
    jsonFetch<{ name: string; cancel_requested: boolean }>(`/api/v1/reference-corpora/${name}/cancel`, {
      method: "POST",
    }),
  deleteReferenceCorpus: (name: string) =>
    jsonFetch<{ name: string; deleted: boolean }>(`/api/v1/reference-corpora/${name}`, {
      method: "DELETE",
    }),
  keynessWithReference: (cid: string, refName: string, minFreq: number = 5, limit: number = 500) =>
    jsonFetch<KeynessWithReferenceResponse>(`/api/v1/corpora/${cid}/keyness-with-reference/${refName}`, {
      method: "POST",
      body: JSON.stringify({ reference_name: refName, min_freq: minFreq, limit }),
    }),

  // --- Open-access academic corpus download (API-key-based) ---
  oaSources: () =>
    jsonFetch<{ sources: OASource[] }>("/api/v1/open-access/sources"),
  oaSetKey: (source: string, apiKey: string) =>
    jsonFetch<{ ok: boolean; source: string; has_key: boolean }>("/api/v1/open-access/api-key", {
      method: "POST",
      body: JSON.stringify({ source, api_key: apiKey }),
    }),
  oaDeleteKey: (source: string) =>
    jsonFetch<{ ok: boolean; source: string; has_key: boolean }>(`/api/v1/open-access/api-key/${source}`, {
      method: "DELETE",
    }),
  oaSearch: (source: string, query: string, limit: number = 20, language?: string) =>
    jsonFetch<OASearchResponse>("/api/v1/open-access/search", {
      method: "POST",
      body: JSON.stringify({ source, query, limit, language }),
    }),
  oaDownload: (source: string, itemId: string, title: string = "") =>
    jsonFetch<OADownloadResponse>("/api/v1/open-access/download", {
      method: "POST",
      body: JSON.stringify({ source, item_id: itemId, title }),
    }),

  // --- Corpus Cleaning ---
  cleanCorpus: (cid: string, options: CleaningOptions) =>
    jsonFetch<CleaningResponse>(`/api/v1/corpora/${cid}/clean`, {
      method: "POST",
      body: JSON.stringify(options),
    }),

  // --- Corpus Hub (search + download open-access corpora) ---
  hubCatalogue: () =>
    jsonFetch<HubCatalogue>("/api/v1/hub/catalogue"),
  hubSearch: (q: string, language: string, hub: string = "all", limit: number = 20) =>
    jsonFetch<HubSearchResponse>(
      `/api/v1/hub/search?q=${encodeURIComponent(q)}&language=${language}&hub=${hub}&limit=${limit}`,
    ),
  hubDownloadUrl: (hub: string, corpusId: string, title: string, extra: Record<string, unknown>) =>
    `${getEngineBase()}/api/v1/hub/download?hub=${encodeURIComponent(hub)}&corpus_id=${encodeURIComponent(corpusId)}&title=${encodeURIComponent(title)}&extra=${encodeURIComponent(JSON.stringify(extra))}`,
  // Task 5: Proper hub download via smartFetch (uses Tauri HTTP plugin in desktop)
  hubDownload: async (hub: string, corpusId: string, title: string, extra: Record<string, unknown>): Promise<Blob> => {
    const path = `/api/v1/hub/download?hub=${encodeURIComponent(hub)}&corpus_id=${encodeURIComponent(corpusId)}&title=${encodeURIComponent(title)}&extra=${encodeURIComponent(JSON.stringify(extra))}`;
    const r = await smartFetch(path);
    if (!r.ok) throw new Error(`HTTP ${r.status}: ${await r.text()}`);
    return await r.blob();
  },
};

// ----------------------------------------------------------------------- //
// Export types
// ----------------------------------------------------------------------- //

export type ExportFormat = "xlsx" | "csv" | "tsv" | "txt" | "json";

// ----------------------------------------------------------------------- //
// Ollama model catalogue + pull types
// ----------------------------------------------------------------------- //

export interface OllamaModel {
  name: string;
  size: string;
  size_bytes?: number;
  params: string;
  ram: string;
  description: string;
  languages: string[];
  recommended: boolean;
  /** v1.2.0: task tag driving the Settings filter chips. */
  task?: "text" | "embedding" | string;
  embedding?: boolean;
  /** v1.2.0: machine-aware rule-of-thumb fit badge (curated rows too). */
  fit?: "gpu" | "cpu" | "tight" | "too-big" | "unknown" | string;
  fit_note?: string;
  /** v1.2.12: upstream page for manual download (e.g. the Ollama library
   * tag page). Optional — in-app Download pulls by name regardless. */
  url?: string;
}

// ----------------------------------------------------------------------- //
// v1.2.0 — HF catalogue, Vector KWIC, Learner Research types
// ----------------------------------------------------------------------- //

export interface HfQuantVariant {
  quant: string;
  filename: string;
  size_bytes: number;
  size: string;
  pull_name: string;
  fit: string;
  fit_note: string;
}

export interface HfModel {
  repo: string;
  model: string;
  author: string;
  downloads: number;
  likes: number;
  pipeline_tag: string;
  task: "text" | "embedding" | string;
  last_modified: string;
  quant_variants: HfQuantVariant[];
  default_pull: string;
  best_size: string;
  rule_of_thumb: boolean;
}

export interface MachineInfo {
  ram_total: number;
  ram_available: number;
  vram_total: number;
  vram_available: number;
  gpu_name: string;
  ram_total_human: string;
  ram_available_human: string;
  vram_total_human: string;
  source: string;
}

export interface OllamaCatalogueResponse {
  models: (OllamaModel | HfModel)[];
  source: "curated" | "huggingface" | string;
  task?: string;
  query?: string;
  machine?: MachineInfo;
  note?: string;
  cached?: boolean;
}

export interface VectorKwicLine {
  line_id: string;
  document_id: string;
  document_filename: string;
  sentence_idx: number;
  token_idx: number;
  left: string;
  node: string;
  right: string;
  pos: string;
  lemma: string;
  similarity: number;
}

export interface VectorKwicResponse {
  lines: VectorKwicLine[];
  total: number;
  scanned: number;
  mode: "keyword" | "semantic" | string;
  model: string;
  query: Record<string, unknown>;
  note: string;
  // v1.2.8 (review #4): per-phase latency profile (milliseconds).
  timing?: {
    candidates_ms?: number;
    embed_ms?: number;
    search_ms?: number;
    total_ms?: number;
    similarity_backend?: string;
    candidates_cached?: number;
    candidates_embedded?: number;
  };
}

// v1.2.8 (review #2): KWIC-style concordance over dependency hits.
export interface DepConcordanceRow {
  evidence_id: string;
  document_filename: string;
  doc: string;
  sentence_idx: number;
  token_idx: number;
  left: string;
  node: string;
  node_pos: string;
  node_lemma: string;
  relation: string;
  head: string;
  head_pos: string;
  right: string;
}

export interface DepConcordanceResult {
  rows: DepConcordanceRow[];
  total: number;
  node_query: string;
  relation: string | null;
  pos: string | null;
  citation: string;
}

// v1.2.8 (review #1): persuasion-index resource status (doctor payload).
export interface PersuasionHealthResource {
  available: boolean;
  configured_by?: string | null;
  detail?: string | null;
  features?: string[];
  license_note?: string | null;
  path?: string | null;
  source_url?: string | null;
  version?: unknown;
}

export interface PersuasionHealth {
  installed: boolean;
  version: string | null;
  install_hint: string | null;
  resources_required: boolean;
  policy: string;
  complete: boolean;
  missing: string[];
  resources: Record<string, PersuasionHealthResource>;
  citation: string;
  // v1.2.9: per-resource install guidance (license-restricted resources
  // can never be bundled — the panel teaches the user how to enable them).
  resources_dir?: string;
  install_hints?: Record<
    string,
    {
      env_var: string;
      engine_setting: string;
      filename: string;
      folder: string;
      source_url: string;
      license_note: string;
      resolvable: boolean;
      resolved_from: string;
      env_value: string | null;
    }
  >;
}

// ----------------------------------------------------------------------- //
// v1.2.9 Student Mode — classroom server (teacher-side types)
// ----------------------------------------------------------------------- //

export interface ServerModeStatus {
  enabled: boolean;
  // v1.2.10: phased classroom start — off | starting | live | failed.
  // "failed" stays sticky (with caddy_error) until the next enable/disable
  // so the UI can always show WHY a start did not come up.
  phase: "off" | "starting" | "live" | "failed";
  mode: "secure" | "simple";
  https_port: number;
  http_port: number;
  caddy_running: boolean;
  caddy_binary_found: boolean;
  caddy_version: string | null;
  caddy_error: string;
  web_dist_bundled: boolean;
  lan_ips: string[];
  urls: { app: string; server: string; root_ca?: string };
  student_model: string;
  num_parallel: number;
  students_active: number;
  // v1.2.9 seat limit + audit surfaces.
  max_students: number | null;
  students_max: number | null;
  students_cap_source: "manual" | "auto" | "auto-fallback" | "unknown";
  students_joined_total: number;
  chats_total: number;
  audit_enabled: boolean;
  audit_dir: string;
  ollama_queue_depth: number | null;
  ollama_running_models: number | null;
  // v1.2.10 (5a): loopback-vs-LAN Ollama exposure, probed per status poll.
  ollama_exposure?: {
    exposed: boolean;
    source: "env" | "probe" | null;
    addr: string | null;
  };
  config_path: string;
  // Present only while the classroom is enabled (teacher-only endpoint).
  student_token?: string;
  teacher_token?: string;
}

export interface ServerModeEnableRequest {
  mode: "secure" | "simple";
  https_port?: number | null;
  http_port?: number | null;
  student_model?: string | null;
  num_parallel?: number | null;
  rotate?: boolean;
  max_students?: number | null;
  audit_enabled?: boolean;
}

/** One anonymous audit line (see engine app/classroom_audit.py). */
export interface ServerModeAuditEntry {
  ts: string;
  event:
    | "classroom_started"
    | "classroom_stopped"
    | "classroom_start_failed"
    | "student_join"
    | "api_request"
    | "chat"
    | "chat_error"
    | "denied";
  alias?: string;
  role?: string;
  method?: string;
  path?: string;
  status?: number;
  dur_ms?: number;
  question?: string;
  response?: string;
  model?: string;
  elapsed_ms?: number;
  grounded?: boolean;
  turn_id?: number;
  error?: string;
  reason?: string;
  students_active?: number;
  students_joined_total?: number;
  chats_total?: number;
  [k: string]: unknown;
}

export interface ServerModeAudit {
  enabled: boolean;
  audit_enabled: boolean;
  dir: string;
  file: string | null;
  students_active: number;
  students_max: number | null;
  students_cap_source: string;
  students_joined_total: number;
  chats_total: number;
  summary: {
    events_total: number;
    by_event: Record<string, number>;
    students_seen: number;
    chats: number;
    chat_errors: number;
  };
  entries: ServerModeAuditEntry[];
}

export interface ServerModeCapacity {
  students_max: number | null;
  note: string;
  machine: {
    ram_total: number;
    ram_available: number;
    vram_total: number;
    vram_available: number;
    gpu_name: string;
    source: string;
  };
  model: string | null;
  model_size_bytes: number;
}

export interface CafIndices {
  documents: number;
  tokens: number;
  sentences: number;
  ttr: number;
  sttr: number;
  mattr: number;
  mtld: number;
  hd_d: number;
  guiraud: number;
  mean_sentence_length: number;
  sentence_length_stdev: number;
  mean_clause_length: number | null;
  clauses_per_sentence: number | null;
  mean_word_length: number;
  root_type_ratio: number | null;
  error_free_sentence_ratio: number | null;
  error_candidates_per_100: number | null;
  spelling_candidate_rate: number | null;
  sentence_length_histogram: Record<string, number>;
  notes: string[];
}

export interface LearnerCafGroup {
  name: string;
  documents: number;
  tokens: number;
  caf: CafIndices;
}

export interface LearnerCafResponse {
  corpus: { id: string; name: string; language: string; l1: string; proficiency: string };
  group_by: string;
  groups: LearnerCafGroup[];
  overall: LearnerCafGroup;
  formulas: Record<string, string>;
  citations: string[];
}

export interface LearnerErrorCandidate {
  rule_id: string;
  language: string;
  rule_label: string;
  word: string;
  sentence: string;
  line_ref: string;
  document_id: string;
  sentence_idx: number;
  token_idx: number;
  reason: string;
}

export interface LearnerErrorsResponse {
  corpus: { id: string; language: string };
  language: string;
  candidates: LearnerErrorCandidate[];
  counts: Record<string, number>;
  total_tokens: number;
  pipeline: string;
  verified_count: number;
  notes: string[];
}

export interface LearnerCiaResponse {
  target: { corpus: LearnerCafResponse["corpus"]; caf: CafIndices };
  reference?: { corpus: Record<string, unknown>; caf: CafIndices } | null;
  compare?: { corpus: Record<string, unknown>; caf: CafIndices } | null;
  keyness?: KeynessResult | null;
  deltas: Record<string, Record<string, number | null>>;
  warnings: string[];
  citations: string[];
}

export interface LearnerCafTextResponse {
  text_caf: CafIndices;
  corpus_caf?: CafIndices | null;
  deltas?: Record<string, number | null> | null;
  notes: string[];
}

export interface OllamaPullStatus {
  model: string;
  status: "starting" | "pulling" | "success" | "error" | "not_started" | string;
  completed: number;
  total: number;
  error: string | null;
}

// v1.2.4 — warm an embedding model (load it into Ollama's memory)
export interface OllamaWarmupStatus {
  model: string;
  status: "warming" | "warm" | "error" | "not_started" | string;
  seconds: number;
  error: string | null;
  auto?: boolean;
}

// ----------------------------------------------------------------------- //
// Smart Troubleshooting types
// ----------------------------------------------------------------------- //

export interface InterpretErrorRequest {
  error_message: string;
  error_code?: string | number | null;
  endpoint?: string | null;
  context?: string | null;
  stack_trace?: string | null;
}

export interface InterpretErrorResponse {
  available: boolean;
  severity: "info" | "warning" | "error" | string;
  plain_language: string;
  likely_cause: string;
  suggested_fix: string;
  should_report: boolean;
  raw_error: string;
  model: string;
}

// ----------------------------------------------------------------------- //
// Corpus Cleaning types
// ----------------------------------------------------------------------- //

export interface CleaningOptions {
  collapse_whitespace?: boolean;
  strip_leading_trailing?: boolean;
  remove_empty_lines?: boolean;
  remove_urls?: boolean;
  remove_email_addresses?: boolean;
  remove_html_entities?: boolean;
  lowercase?: boolean;
  remove_punctuation?: boolean;
  remove_numbers?: boolean;
  remove_extra_symbols?: boolean;
  remove_stopwords?: boolean;
  min_token_length?: number;
  normalize_arabic?: boolean;
  strip_arabic_diacritics?: boolean;
  remove_arabic_tatweel?: boolean;
  /** v2.0.8: documented ZWNJ convention (unreachable from the API before). */
  strip_zwnj?: boolean;
  /** v2.0.8: strip invisible bidi controls (LRM/RLM/embeddings) from Word/RTF. */
  strip_direction_marks?: boolean;
}

export interface CleaningResponse {
  corpus_id: string;
  documents_cleaned: number;
  old_token_count: number;
  new_token_count: number;
  old_type_count: number;
  new_type_count: number;
  new_version_id: string | null;
  options_applied: Record<string, boolean | number>;
}

// ----------------------------------------------------------------------- //
// Corpus Hub types
// ----------------------------------------------------------------------- //

export interface HubInfo {
  id: string;
  name: string;
  description: string;
  requires_key: boolean;
  languages: string[];
}

export interface HubFeaturedItem {
  hub: string;
  id: string;
  title: string;
  language: string;
  size: string;
  license: string;
}

export interface HubCatalogue {
  hubs: HubInfo[];
  featured: HubFeaturedItem[];
}

export interface HubSearchResult {
  hub: string;
  id: string;
  title: string;
  description: string;
  language: string;
  size: string;
  license: string;
  download_url: string | null;
  download_format: string;
  extra: Record<string, unknown>;
}

export interface HubSearchResponse {
  query: string;
  language: string;
  hub: string;
  total: number;
  results: HubSearchResult[];
}

/** Helper: trigger a browser download for a Blob. */
/**
 * Download a blob to disk. Inside Tauri, uses the native OS save-file dialog
 * (via the save_file_to_disk Rust command) for a proper file-save experience.
 * In browser mode, falls back to the standard <a download> approach.
 *
 * Issue 5 fix:
 *   1. Replaced the JSON-array-of-numbers transfer (which inflated payload
 *      size several-fold and was slow for large exports) with a direct
 *      Uint8Array — Tauri 2 supports raw byte arrays over IPC without
 *      the Array.from() conversion.
 *   2. Returns a structured result so callers can surface user-visible
 *      success/error feedback instead of just console.error.
 */
export type DownloadResult =
  | { ok: true; path: string; message: string }
  | { ok: false; path: string | null; message: string; cancelled: boolean };

export async function downloadBlob(blob: Blob, filename: string): Promise<DownloadResult> {
  if (isTauriRuntime()) {
    // Inside Tauri: use native save dialog
    try {
      const invoke = await getInvoke();
      const arrayBuffer = await blob.arrayBuffer();
      // Issue 5 fix: pass the Uint8Array directly. Tauri 2's IPC supports
      // raw byte arrays — the previous Array.from(new Uint8Array(...))
      // converted every byte to a JS number, inflating the payload ~4x and
      // making large exports (≥10k concordance rows) appear to hang.
      const data = new Uint8Array(arrayBuffer);
      const result = await invoke<string>("save_file_to_disk", { filename, data });
      const parsed = JSON.parse(result) as { ok: boolean; path: string | null; message: string };
      if (parsed.ok) {
        return { ok: true, path: parsed.path!, message: parsed.message };
      }
      // Distinguish "user cancelled" (path is null) from real write failures
      const cancelled = parsed.path === null;
      return { ok: false, path: parsed.path, message: parsed.message, cancelled };
    } catch (e: any) {
      // Native save threw — fall back to browser download but report the error
      console.error("Native save failed, falling back to browser download:", e);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      return { ok: false, path: null, message: `Native save failed (fell back to browser): ${e?.message || String(e)}`, cancelled: false };
    }
  } else {
    // Browser mode: standard download
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    return { ok: true, path: filename, message: `Downloaded ${filename}` };
  }
}

/**
 * Issue 5 helper: wraps the common export pattern (fetch blob from API →
 * save to disk → show user-visible feedback) with proper error handling.
 *
 * Usage:
 *   const result = await exportWithFeedback(
 *     () => api.exportConcordance(cid, query, fmt, level, window, 1000),
 *     `concordance_${query}.${fmt}`,
 *     setExportStatus,  // (msg: string, kind: "success"|"error"|"info") => void
 *   );
 *
 * - Catches both backend errors (engine offline, 500, 422) and save-dialog
 *   errors (user cancelled, disk full, permissions) and routes them into
 *   the same visible-feedback path.
 * - Returns the structured DownloadResult so the caller can do additional
 *   handling if needed.
 */
export async function exportWithFeedback(
  fetchBlob: () => Promise<Blob>,
  filename: string,
  setStatus: (msg: string, kind: "success" | "error" | "info") => void,
): Promise<DownloadResult> {
  setStatus(`Exporting ${filename}…`, "info");
  let blob: Blob;
  try {
    blob = await fetchBlob();
  } catch (e: any) {
    // Backend error: engine offline, 500, 422 (e.g. Issue 1's "no ingested
    // version"), or network failure. Surface the specific message.
    const msg = e?.message || String(e);
    setStatus(`✗ Export failed: ${msg}`, "error");
    return { ok: false, path: null, message: msg, cancelled: false };
  }
  let result: DownloadResult;
  try {
    result = await downloadBlob(blob, filename);
  } catch (e: any) {
    const msg = e?.message || String(e);
    setStatus(`✗ Save failed: ${msg}`, "error");
    return { ok: false, path: null, message: msg, cancelled: false };
  }
  if (result.ok) {
    setStatus(`✓ Saved to ${result.path}`, "success");
  } else if (result.cancelled) {
    // User cancelled the save dialog — not an error, just clear the status.
    setStatus("", "info");
  } else {
    setStatus(`✗ ${result.message}`, "error");
  }
  return result;
}

// ----------------------------------------------------------------------- //
// Research-grade feature types
// ----------------------------------------------------------------------- //

export interface PreCheckResult {
  id: string;
  label: string;
  status: "pass" | "warn" | "fail";
  detail: string;
}

export interface PreCheckResponse {
  corpus_id: string;
  corpus_name: string;
  overall: "pass" | "warn" | "fail";
  checks: PreCheckResult[];
  timestamp: string;
}

export interface AIDisclosureResponse {
  project_id: string;
  project_name: string;
  ai_used: boolean;
  providers: string[];
  models: string[];
  frameworks: string[];
  total_ai_turns: number;
  grounded_turns: number;
  ungrounded_turns: number;
  verified_accepted: number;
  verified_rejected: number;
  unverified: number;
  tools_called: string[];
  disclosure_text: string;
}

export interface CompareConcordanceSide {
  corpus_id: string;
  total: number;
  lines: Array<{
    line_id: string;
    document: string;
    left: string;
    node: string;
    right: string;
    pos: string;
    lemma: string;
  }>;
}

export interface CompareConcordanceResponse {
  query: string;
  target: CompareConcordanceSide;
  reference: CompareConcordanceSide;
}

// ----------------------------------------------------------------------- //
// Open-access academic corpus types
// ----------------------------------------------------------------------- //

export interface OASource {
  id: string;
  name: string;
  description: string;
  registration_url: string | null;
  registration_note: string;
  has_key: boolean;
  needs_key: boolean;
}

export interface OASearchResult {
  id: string;
  title: string;
  authors: string[];
  year: number | string | null;
  has_full_text: boolean;
  source: string;
  download_url: string | null;
  size?: string;
  files?: Array<{ name: string; size: number }>;
}

export interface OASearchResponse {
  results: OASearchResult[];
  total: number;
  error?: string;
}

export interface OADownloadResponse {
  type: "text" | "url";
  filename?: string;
  content?: string;
  url?: string;
  size?: number;
  title?: string;
}

// ─── v0.1.16 reference-corpus subsystem (Issue 1) ────────────────────
export interface ReferenceCorpusEntry {
  name: string;
  display_name: string;
  language: "en" | "ar";
  description: string;
  format: "tsv_freq" | "csv_freq" | "json_freq" | "full_corpus";
  size_hint: string;
  license: string;
  citation: string;
  genre: string;
  min_corpus_tokens: number;
  tags: string[];
  available: boolean;
  installed: boolean;
  downloadable: boolean;
  // present when installed:
  installed_at?: string;
  size_bytes?: number;
  sha256?: string;
  catalogue_version?: string;
}

export interface ReferenceDownloadProgress {
  name: string;
  status: "pending" | "downloading" | "verifying" | "installed" | "failed" | "cancelled";
  downloaded_bytes: number;
  total_bytes: number;
  percent: number;
  error: string;
  retries: number;
}

export interface ReferenceCorpusStatus {
  name: string;
  display_name: string;
  installed: boolean;
  progress: ReferenceDownloadProgress | null;
  installed_at?: string;
  size_bytes?: number;
}

export interface KeynessWithReferenceResponse {
  target_corpus_id: string;
  reference_name: string;
  reference_corpus_id: string;
  measures: string[];
  positive_keywords: Array<Record<string, unknown>>;
  negative_keywords: Array<Record<string, unknown>>;
  N1: number;
  N2: number;
}

// ─── v0.1.19 Subcorpus ──────────────────────────────────────────────
export interface Subcorpus {
  id: string;
  corpus_id: string;
  name: string;
  description: string;
  filter_criteria: Record<string, unknown>;
  created_at: string;
}

// ─── v0.1.16 AI query suggestions (Issue 2) ──────────────────────────
export interface QuerySuggestion {
  id: string;
  category: string;
  label: string;
  query: string;
  requires_corpus: boolean;
  requires_reference: boolean;
  available: boolean;
  unavailable_reason?: string;
  description?: string;
  source: "prefabricated" | "dynamic";
  rationale?: string;
}

export interface QuerySuggestionsResponse {
  suggestions: QuerySuggestion[];
  has_corpus: boolean;
  ref_available: boolean;
  dynamic_count?: number;
  provider_requested?: string;
  model_used?: string;
}
