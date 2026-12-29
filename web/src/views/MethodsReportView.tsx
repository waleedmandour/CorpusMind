/**
 * MethodsReportView (v2.0.14-rc4) -- dedicated sidebar surface for the
 * methods-section PDF export (engine/api/export.py, /corpora/{cid}/methods.pdf).
 *
 * History: the export lived only as a "Methods PDF" button inside the
 * Keyness view toolbar, which a field report flagged as effectively
 * invisible. The user asked to promote the option to the sidebar menu for
 * better visibility. This view is that promotion: top-level navigation,
 * a plain-language explanation of what the auto-drafted PDF contains
 * (per the current engine code), and a one-click export for the ACTIVE
 * corpus. The Keyness toolbar button is kept for contextual access.
 *
 * The PDF itself is generated entirely by the engine (reportlab), so this
 * view only needs the corpus id and the engine version for display.
 */
import { useState } from "react";
import { useUI } from "@/store/ui";
import { useApp } from "@/store/app";
import { api, exportWithFeedback } from "@/lib/api";
import { t, type TranslationKey } from "@/lib/i18n";
import { useEngineVersion } from "@/hooks/useEngineVersion";

const SECTIONS: TranslationKey[] = [
  "mr_sec_methods",
  "mr_sec_stats",
  "mr_sec_repro",
  "mr_sec_ai",
  "mr_sec_human",
];

export function MethodsReportView() {
  const lang = useUI((s) => s.lang);
  const cid = useApp((s) => s.activeCorpusId);
  const setActiveNav = useUI((s) => s.setActiveNav);
  const version = useEngineVersion();
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<{ msg: string; kind: "success" | "error" | "info" } | null>(null);

  if (!cid) {
    return (
      <div className="panel-content">
        <div className="empty-state">
          {t(lang, "mr_no_corpus")}
          <div style={{ marginTop: "var(--space-3)" }}>
            <button onClick={() => setActiveNav("corpus-target")}>
              {t(lang, "nav_corpus_target")}
            </button>
          </div>
        </div>
      </div>
    );
  }

  const onExport = async () => {
    setBusy(true);
    try {
      await exportWithFeedback(
        () => api.exportMethodsPdf(cid),
        "methods_section.pdf",
        (msg, kind) => setStatus({ msg, kind }),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="panel-content">
      <h2 style={{ margin: "0 0 var(--space-2) 0" }}>{t(lang, "nav_methods_report")}</h2>
      <p style={{ maxWidth: "70ch", lineHeight: 1.6 }}>{t(lang, "mr_intro")}</p>

      <p style={{ color: "var(--text-muted, #666)", fontSize: "13px" }}>
        {t(lang, "mr_version_note")} <strong>v{version}</strong>
      </p>

      <button onClick={onExport} disabled={busy}>
        {busy ? "…" : t(lang, "mr_export_btn")}
      </button>
      {status && (
        <p
          role="status"
          style={{
            marginTop: "var(--space-2)",
            color: status.kind === "error" ? "var(--danger, #b3261e)" : status.kind === "success" ? "var(--success, #0B6E4F)" : "inherit",
            fontSize: "13px",
          }}
        >
          {status.msg}
        </p>
      )}

      <section style={{ marginTop: "var(--space-4)" }}>
        <h3 style={{ margin: "0 0 var(--space-2) 0" }}>{t(lang, "mr_includes_title")}</h3>
        <ul style={{ margin: 0, paddingLeft: "1.2rem", lineHeight: 1.7 }}>
          {SECTIONS.map((key) => (
            <li key={key}>{t(lang, key)}</li>
          ))}
        </ul>
      </section>

      <p style={{ marginTop: "var(--space-3)", color: "var(--text-muted, #666)", fontSize: "13px" }}>
        {t(lang, "mr_keyness_note")}
      </p>
    </div>
  );
}
