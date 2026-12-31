/**
 * App shell -- top bar + sidebar + main content + status bar.
 *
 * The old ribbon + top-tab system has been replaced with a cleaner
 * left sidebar for navigation. The top bar holds the brand, active
 * corpus indicator, theme toggle, RTL toggle, and command palette button.
 */
import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api, waitForEngine } from "@/lib/api";
import { t } from "@/lib/i18n";
import { useDownloadProgress } from "@/store/downloadProgress";
import { Sidebar } from "@/components/Sidebar";
import { CommandPalette } from "@/components/CommandPalette";
import { FloatingAssistant } from "@/components/FloatingAssistant";
import { ThemeToggle } from "@/components/ThemeToggle";
import { OnboardingModal } from "@/components/OnboardingModal";
import { TroubleshootingBar } from "@/components/TroubleshootingBar";
import { ClassroomStatusChip } from "@/components/ClassroomStatusChip";
import { HomeView } from "@/views/HomeView";
import { AboutView } from "@/views/AboutView";
import { AssistantView } from "@/views/AssistantView";
import { CorpusSelectionView } from "@/views/CorpusSelectionView";
import { ConcordancerView } from "@/views/ConcordancerView";
import { AnalysisView } from "@/views/AnalysisView";
import { ArabicView } from "@/views/ArabicView";
import { SettingsView } from "@/views/SettingsView";
import { LearnerResearchView } from "@/views/LearnerResearchView";
import { MethodsReportView } from "@/views/MethodsReportView";
import { UserGuideView } from "@/views/UserGuideView";
import { applyHtmlAttrs, useUI } from "@/store/ui";
import { useApp } from "@/store/app";
import { useEngineVersionDisplay } from "@/hooks/useEngineVersion";
import { StudentConnectView } from "@/views/StudentConnectView";
import { getStudentServer } from "@/lib/api";

export default function App() {
  const activeNav = useUI((s) => s.activeNav);
  const theme = useUI((s) => s.theme);
  const lang = useUI((s) => s.lang);
  const dir = useUI((s) => s.dir);
  const toggleLang = useUI((s) => s.toggleLang);
  const setCommandPaletteOpen = useUI((s) => s.setCommandPaletteOpen);
  const onboardingComplete = useUI((s) => s.onboardingComplete);
  const setOnboardingOpen = useUI((s) => s.setOnboardingOpen);
  const activeCorpusId = useApp((s) => s.activeCorpusId);
  const versionDisplay = useEngineVersionDisplay();
  // v1.2.9 Student Mode (classroom client).
  const studentClient = useUI((s) => s.studentClient);
  const studentConnected = useUI((s) => s.studentConnected);

  // Derive the student-client flag from the URL/localStorage session on
  // every mount (never persisted in the store — see ui.ts).
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const inStudentMode =
      params.get("mode") === "student" ||
      (!!getStudentServer() && params.get("mode") !== "teacher");
    useUI.getState().setStudentClient(inStudentMode);
    // A saved session (from a previous QR visit or a reload) reconnects
    // automatically; a fresh ?mode=student without a server URL shows the
    // connect form.
    useUI.getState().setStudentConnected(inStudentMode && !!getStudentServer());
  }, []);

  // Issue 1 (v1.2.0): fetch the ACTIVE CORPUS NAME so the top-bar pill can
  // show "{corpus name} · Corpus ready" instead of a bare "Corpus ready".
  const [activeCorpusName, setActiveCorpusName] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    if (!activeCorpusId) {
      setActiveCorpusName(null);
      return;
    }
    api.getCorpus(activeCorpusId)
      .then((c) => { if (!cancelled) setActiveCorpusName(c.name); })
      .catch(() => { if (!cancelled) setActiveCorpusName(null); });
    return () => { cancelled = true; };
  }, [activeCorpusId]);

  useEffect(() => {
    applyHtmlAttrs();
  }, [theme, dir, lang]);

  useEffect(() => {
    if (!onboardingComplete) {
      setOnboardingOpen(true);
    }
  }, [onboardingComplete, setOnboardingOpen]);

  // Task 1: Wait for the engine to be ready BEFORE validating the persisted
  // corpus ID. Previously, the frontend fired api.getCorpus() immediately on
  // mount, before the engine was accepting connections — causing a "UNKNOWN"
  // error and clearing the persisted corpus ID even though it still existed.
  const clearActiveCorpus = useApp((s) => s.setActiveCorpus);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      // Wait for engine to be ready (up to 60 seconds). The first launch
      // after an install can be slow on Windows (Defender scans the whole
      // PyInstaller sidecar tree), so a 15s budget used to give up and show
      // the "engine offline" state even though the engine was still booting.
      const ready = await waitForEngine(120);
      if (cancelled || !ready) return;
      // Now safe to validate the persisted corpus ID
      if (activeCorpusId) {
        api.getCorpus(activeCorpusId).catch(() => {
          if (!cancelled) clearActiveCorpus(null);
        });
      }
    })();
    return () => { cancelled = true; };
  }, []); // Run only once on mount

  // v1.2.9 Student Mode: while in student mode, only the connect gate (and
  // after connecting, the scoped student app) is shown. The onboarding
  // modal and floating assistant belong to the teacher's desktop flow.
  if (studentClient && !studentConnected) {
    return <StudentConnectView />;
  }

  return (
    <div className="app-shell">
      <a href="#main-content" className="skip-link">Skip to main content</a>

      <header className="app-topbar" role="banner">
        <div className="app-brand">
          <img
            src="/icon-32.png"
            alt="CorpusMind"
            width="28"
            height="28"
            className="app-brand-icon"
          />
          <span className="app-name">CorpusMind</span>
        </div>
        {activeCorpusId && (
          <div
            className="app-active-corpus"
            title={activeCorpusName ? `${activeCorpusName} - ${t(lang, "status_corpus_ready")}` : t(lang, "status_corpus_ready")}
          >
            <span className="dot" />
            {activeCorpusName ? (
              <span className="app-active-corpus-name">{activeCorpusName}</span>
            ) : null}
            {" "}
            {t(lang, "status_corpus_ready")}
          </div>
        )}
        <div className="app-topbar-actions">
          <button
            className="topbar-btn lang-btn"
            onClick={toggleLang}
            title={lang === "en" ? "التبديل إلى العربية" : "Switch to English"}
            aria-label="Switch language"
          >
            {lang === "en" ? "ع" : "EN"}
          </button>
          <button
            className="topbar-btn"
            onClick={() => setCommandPaletteOpen(true)}
            title="Command Palette (Ctrl/Cmd+K)"
            aria-label="Open command palette"
          >
            {"\u2318"}
          </button>
          <ThemeToggle />
        </div>
      </header>

      {/* Sidebar + main content */}
      <div className="app-body">
        <Sidebar />
        <main className="app-main" id="main-content" role="main">
          {activeNav === "home" && <HomeView />}
          {activeNav === "methods-report" && <MethodsReportView />}
          {activeNav === "corpus-target" && <CorpusSelectionView mode="target" />}
          {activeNav === "corpus-reference" && <CorpusSelectionView mode="reference" />}
          {activeNav === "concordance" && <ConcordancerView />}
          {activeNav === "frequency" && <AnalysisView />}
          {activeNav === "collocation" && <AnalysisView />}
          {activeNav === "keyness" && <AnalysisView />}
          {activeNav === "dispersion" && <AnalysisView />}
          {activeNav === "ngrams" && <AnalysisView />}
          {activeNav === "pos" && <AnalysisView />}
          {activeNav === "grammar" && <AnalysisView />}
          {activeNav === "dependency" && <AnalysisView />}
          {activeNav === "discourse" && <AnalysisView />}
          {activeNav === "vocab" && <AnalysisView />}
          {activeNav === "sentiment" && <AnalysisView />}
          {activeNav === "metaphor" && <AnalysisView />}
          {/* v2.0.14: corpus-level metrics promoted to first-class nav targets
              (previously reachable only from the analysis tool-card strip). */}
          {activeNav === "documents" && <AnalysisView />}
          {activeNav === "readability" && <AnalysisView />}
          {activeNav === "compare-groups" && <AnalysisView />}
          {/* v1.2.0: Vector KWIC (semantic re-ranking, bge-m3) reuses the
              AnalysisView shell with its own tab. */}
          {activeNav === "vector-kwic" && <AnalysisView />}
          {/* v1.2.0: Learner Research — CAF Report, CIA Compare, Error Patterns. */}
          {activeNav === "learner-caf" && <LearnerResearchView mode="caf" />}
          {activeNav === "learner-compare" && <LearnerResearchView mode="compare" />}
          {activeNav === "learner-errors" && <LearnerResearchView mode="errors" />}
          {activeNav === "arabic" && <ArabicView />}
          {activeNav === "assistant" && <AssistantView />}
          {activeNav === "settings" && <SettingsView />}
          {activeNav === "userguide" && <UserGuideView />}
          {activeNav === "about" && <AboutView />}
        </main>
      </div>

      {/* Status bar */}
      <footer className="app-statusbar" role="contentinfo">
        <DownloadProgressBar />
        <QueryStatusIndicator />
        <span className="status-sep">|</span>
        <span>CorpusMind {versionDisplay}</span>
        <span className="status-sep">|</span>
        <span>AGPL-3.0</span>
        <span className="status-sep">|</span>
        {studentClient ? (
          <>
            <span>{t(lang, "student_status_mode")}</span>
            <span className="status-sep">|</span>
            {/* AGPL-3.0 §13: prominent source offer for network users. */}
            <a
              href="https://github.com/waleedmandour/CorpusMind"
              target="_blank"
              rel="noreferrer"
            >
              {t(lang, "student_source_link")}
            </a>
          </>
        ) : (
          <span>Press Ctrl/Cmd+K for commands</span>
        )}
        <span className="status-sep">|</span>
        <span>{studentClient ? getStudentServer() || t(lang, "student_status_mode") : "Local Desktop App"}</span>
        <div className="statusbar-spacer" />
        {/* v1.2.10: live classroom phase in the task bar (starting/live/failed). */}
        <ClassroomStatusChip />
        <TroubleshootingBar />
      </footer>

      {!studentClient && <FloatingAssistant />}
      <CommandPalette />
      {!studentClient && <OnboardingModal />}
    </div>
  );
}

/** Shows the current React Query status (loading / idle / error) in the status bar. */
function QueryStatusIndicator() {
  const qc = useQueryClient();
  const queries = qc.getQueryCache().getAll();
  // v1.2.12 (rc7): "active request" means a fetch in flight — fetchStatus
  // "fetching". status "pending" also covers enabled-gated queries that
  // have never run (idle), which pinned the spinner at "N processing..."
  // permanently (same TanStack-Query-v5 bug class as ArabicView).
  const fetching = queries.filter((q) => q.state.fetchStatus === "fetching");
  const errors = queries.filter((q) => q.state.status === "error");

  if (errors.length > 0) {
    return (
      <span className="status-error" title={`${errors.length} error(s)`}>
        {"\u26A0"} {errors.length} error{errors.length === 1 ? "" : "s"}
      </span>
    );
  }
  if (fetching.length > 0) {
    return (
      <span className="status-loading" title={`${fetching.length} active request(s)`}>
        <span className="status-spinner" /> {fetching.length} processing...
      </span>
    );
  }
  return <span className="status-idle">Ready</span>;
}

/** Shows a download progress bar in the status bar when a reference corpus is being downloaded. */
function DownloadProgressBar() {
  const { activeDownload, clearDownloadProgress } = useDownloadProgress();
  if (!activeDownload) return null;

  const isDone = activeDownload.status === "installed" || activeDownload.status === "failed";
  const color = activeDownload.status === "failed" ? "var(--danger)"
    : activeDownload.status === "installed" ? "var(--success)"
    : "var(--brand-500)";

  return (
    <div style={{
      display: "flex", alignItems: "center", gap: "6px",
      padding: "0 8px", fontSize: "12px", color: "var(--text-muted)",
    }}>
      <span style={{ fontWeight: 600, color }}>{activeDownload.status === "installed" ? "✓" : activeDownload.status === "failed" ? "✗" : "⏳"}</span>
      <span>{activeDownload.displayName}</span>
      {!isDone && (
        <div style={{
          width: "80px", height: "6px",
          background: "var(--bg-subtle)", borderRadius: "3px", overflow: "hidden",
        }}>
          <div style={{
            width: `${activeDownload.progress}%`, height: "100%",
            background: color, transition: "width 0.3s ease",
          }} />
        </div>
      )}
      <span style={{ fontSize: "11px" }}>{activeDownload.message}</span>
      {isDone && (
        <button
          onClick={clearDownloadProgress}
          style={{ background: "none", border: "none", color: "var(--text-subtle)", cursor: "pointer", fontSize: "12px" }}
          title="Dismiss"
        >✕</button>
      )}
    </div>
  );
}
