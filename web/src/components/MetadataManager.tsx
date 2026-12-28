/**
 * MetadataManager.tsx — v2.0.13-rc1 (Workstream D-UI).
 *
 * D-UI1 Metadata manager panel: schema field table (key, type, values,
 * required, coverage %), add-field form; delete is deliberately DISABLED —
 * keys are immutable once data exists (the engine answers 409 if a document
 * still carries the key), so the UI never offers rename/remove.
 * D-UI2 Import wizard: file → dry_run=true preview → per-row report →
 * "Apply N updates" (dry_run=false). Unmatched filenames render verbatim
 * (dir="auto" so Arabic filenames stay RTL-safe).
 * D-UI3 Input affordances: <datalist> suggestions from the coverage report's
 * value_counts_top (Sketch-Engine-style value consistency).
 * D-UI4 Coverage panel: compact per-field bars; "(uncategorised)" counts are
 * clickable and bubble up so the caller can filter the document table.
 *
 * All styling follows the repo convention: inline styles over CSS variables,
 * i18n via lib/i18n, API calls via lib/api.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  api,
  type MetadataCoverage,
  type MetadataImportReport,
  type MetadataSchema,
  type MetadataSchemaField,
} from "@/lib/api";
import { t, type Lang } from "@/lib/i18n";

const FIELD_TYPES: MetadataSchemaField["type"][] = [
  "string", "text", "integer", "date", "language", "enum",
];

const cardStyle: React.CSSProperties = {
  marginBottom: "var(--space-2)", padding: "var(--space-3)",
  background: "var(--bg-subtle)", borderRadius: "var(--radius-sm)",
  border: "1px solid var(--border)", fontSize: "13px",
};
const inputStyle: React.CSSProperties = { fontSize: "13px" };

export function pctColor(pct: number): string {
  // Coverage colour semantics (S1): green ≥ 80, amber ≥ 40, red below.
  if (pct >= 80) return "var(--success, #2e7d32)";
  if (pct >= 40) return "var(--warning, #b26a00)";
  return "var(--danger, #c62828)";
}

// --------------------------------------------------------------------------- //
// D-UI4: coverage bars
// --------------------------------------------------------------------------- //

export function CoveragePanel({
  lang,
  coverage,
  onFilterMissing,
}: {
  lang: Lang;
  coverage: MetadataCoverage;
  onFilterMissing?: (field: string | null) => void;
}) {
  const [selected, setSelected] = useState<string | null>(null);
  const fieldEntries = useMemo(
    () => Object.entries(coverage.fields).sort(([a], [b]) => a.localeCompare(b)),
    [coverage],
  );
  return (
    <div style={cardStyle} data-testid="metadata-coverage-panel">
      <strong>{t(lang, "meta_coverage_h")}</strong>{" "}
      <span style={{ color: "var(--text-muted)" }}>
        ({coverage.total_documents} {coverage.total_documents === 1 ? "document" : "documents"})
      </span>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: "var(--space-2)", marginTop: "var(--space-2)" }}>
        {fieldEntries.map(([key, entry]) => (
          <div key={key} style={{ minWidth: 0 }}>
            <div style={{ display: "flex", justifyContent: "space-between", gap: "4px" }}>
              <span dir="ltr" style={{ fontWeight: 500 }}>{entry.label_en || key}</span>
              <span style={{ color: pctColor(entry.pct), fontWeight: 600 }}>{entry.pct}%</span>
            </div>
            <div
              role="progressbar"
              aria-label={`${key} coverage ${entry.pct}%`}
              aria-valuenow={entry.pct}
              aria-valuemin={0}
              aria-valuemax={100}
              style={{ height: "6px", background: "var(--border)", borderRadius: "3px", overflow: "hidden" }}
            >
              <div style={{ width: `${entry.pct}%`, height: "100%", background: pctColor(entry.pct) }} />
            </div>
            <div style={{ fontSize: "11px", color: "var(--text-muted)" }}>
              {entry.filled}/{entry.total}
              {entry.missing > 0 && onFilterMissing && !entry.values_hidden && (
                <>
                  {" · "}
                  <button
                    onClick={() => {
                      const next = selected === key ? null : key;
                      setSelected(next);
                      onFilterMissing(next);
                    }}
                    style={{
                      background: selected === key ? "var(--border)" : "none",
                      border: "none", color: "var(--danger)", cursor: "pointer",
                      fontSize: "11px", padding: 0, textDecoration: "underline",
                    }}
                    title={t(lang, "meta_filter_uncategorised")}
                  >
                    {entry.missing} {t(lang, "meta_uncategorised")}
                  </button>
                </>
              )}
            </div>
            {selected === key && (entry.value_counts_top || []).length > 0 && (
              <datalist id={`cm-meta-values-${key}`}>
                {(entry.value_counts_top || []).map((v) => (
                  <option key={v.value} value={v.value}>{`${v.value} (${v.count})`}</option>
                ))}
              </datalist>
            )}
          </div>
        ))}
      </div>
      {coverage.custom_fields.length > 0 && (
        <div style={{ marginTop: "var(--space-2)", fontSize: "12px", color: "var(--text-muted)" }}>
          {t(lang, "meta_coverage_custom")}:{" "}
          {coverage.custom_fields.map((c) => `${c.key} (${c.documents})`).join(", ")}
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- //
// D-UI2: import wizard
// --------------------------------------------------------------------------- //

export function ImportWizard({
  lang,
  corpusId,
}: {
  lang: Lang;
  corpusId: string;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [matchKey, setMatchKey] = useState<"filename" | "basename" | "stem">("filename");
  const [report, setReport] = useState<MetadataImportReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [applied, setApplied] = useState<number | null>(null);
  const [error, setError] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);

  const run = useCallback(async (dryRun: boolean) => {
    if (!file) return;
    setBusy(true);
    setError("");
    try {
      const r = await api.importMetadata(corpusId, file, { matchKey, dryRun });
      setReport(r);
      if (!dryRun) setApplied(r.updated);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [corpusId, file, matchKey]);

  return (
    <div style={cardStyle} data-testid="metadata-import-wizard">
      <strong>{t(lang, "meta_import_title")}</strong>
      <div style={{ display: "flex", gap: "var(--space-2)", alignItems: "center", flexWrap: "wrap", marginTop: "var(--space-2)" }}>
        <input
          ref={fileRef}
          type="file"
          accept=".csv,.tsv,.xlsx,.json"
          onChange={(e) => { setFile(e.target.files?.[0] ?? null); setReport(null); setApplied(null); }}
          style={inputStyle}
          aria-label={t(lang, "meta_import_pick")}
        />
        <label style={{ fontSize: "12px" }}>
          {t(lang, "meta_import_match_key")}:{" "}
          <select value={matchKey} onChange={(e) => setMatchKey(e.target.value as typeof matchKey)} style={inputStyle}>
            <option value="filename">filename</option>
            <option value="basename">basename</option>
            <option value="stem">stem</option>
          </select>
        </label>
        <button className="btn-small" onClick={() => run(true)} disabled={!file || busy}>
          {t(lang, "meta_import_dry_run")}
        </button>
        {report && report.matched > 0 && (
          <button
            className="btn-small btn-primary"
            data-testid="metadata-import-apply"
            onClick={() => run(false)}
            disabled={busy}
          >
            {t(lang, "meta_import_apply").replace("{n}", String(report.matched))}
          </button>
        )}
      </div>
      {error && <div className="uploader-status error" role="alert" style={{ marginTop: "var(--space-2)" }}>{error}</div>}
      {applied !== null && (
        <div className="uploader-status success" role="status" style={{ marginTop: "var(--space-2)" }}>
          {t(lang, "meta_import_applied").replace("{n}", String(applied))}
        </div>
      )}
      {report && (
        <ImportReport lang={lang} report={report} />
      )}
    </div>
  );
}

export function ImportReport({
  lang,
  report,
}: {
  lang: Lang;
  report: MetadataImportReport;
}) {
  return (
    <div data-testid="metadata-import-report" style={{ marginTop: "var(--space-2)" }}>
      <strong style={{ fontSize: "12px" }}>{t(lang, "meta_import_report_h")}</strong>
      <div style={{ display: "flex", gap: "var(--space-3)", flexWrap: "wrap", fontSize: "12px", margin: "4px 0" }}>
        <span>{t(lang, "meta_import_rows")}: <strong>{report.rows_total}</strong></span>
        <span>{t(lang, "meta_import_matched")}: <strong>{report.matched}</strong></span>
        <span>{t(lang, "meta_import_updated")}: <strong>{report.updated}</strong></span>
        <span>{t(lang, "meta_import_skipped")}: <strong>{report.skipped}</strong></span>
        <span>{t(lang, "meta_import_unmatched")}: <strong>{report.unmatched}</strong></span>
        {report.errors.length > 0 && (
          <span style={{ color: "var(--danger)" }}>{t(lang, "meta_import_errors")}: <strong>{report.errors.length}</strong></span>
        )}
        {report.schema_warnings.length > 0 && (
          <span style={{ color: "var(--warning, #b26a00)" }}>{t(lang, "meta_import_warnings")}: <strong>{report.schema_warnings.length}</strong></span>
        )}
      </div>
      {report.errors.length > 0 && (
        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "12px" }} data-testid="metadata-import-errors">
          <thead>
            <tr style={{ textAlign: "left", borderBottom: "1px solid var(--border)" }}>
              <th style={{ padding: "4px" }}>#</th>
              <th style={{ padding: "4px" }}>filename</th>
              <th style={{ padding: "4px" }}>field</th>
              <th style={{ padding: "4px" }}>message</th>
            </tr>
          </thead>
          <tbody>
            {report.errors.slice(0, 20).map((e, i) => (
              <tr key={`${e.row}-${e.field}-${i}`} style={{ borderBottom: "1px solid var(--border)" }}>
                <td style={{ padding: "4px" }}>{e.row}</td>
                {/* dir="auto" keeps Arabic filenames RTL-safe */}
                <td style={{ padding: "4px" }} dir="auto">{e.filename}</td>
                <td style={{ padding: "4px" }} dir="ltr">{e.field}</td>
                <td style={{ padding: "4px" }} dir="auto">{e.message}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {report.schema_warnings.length > 0 && (
        <div style={{ fontSize: "12px", color: "var(--warning, #b26a00)", marginTop: "4px" }}>
          {report.schema_warnings.slice(0, 10).map((w, i) => (
            <div key={i} dir="auto">
              {`row ${w.row} · ${w.field}: ${w.message}`}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- //
// D-UI1: schema field table + add-field form
// --------------------------------------------------------------------------- //

export function SchemaForm({
  lang,
  projectId,
  schema,
  coverage,
  onSaved,
}: {
  lang: Lang;
  projectId: string;
  schema: MetadataSchema;
  coverage: MetadataCoverage | null;
  onSaved: (s: MetadataSchema) => void;
}) {
  const [newKey, setNewKey] = useState("");
  const [newLabelEn, setNewLabelEn] = useState("");
  const [newLabelAr, setNewLabelAr] = useState("");
  const [newType, setNewType] = useState<MetadataSchemaField["type"]>("string");
  const [newValues, setNewValues] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  const addField = async () => {
    const key = newKey.trim().toLowerCase();
    setError("");
    if (!/^[a-z][a-z0-9_]*$/.test(key)) {
      setError(t(lang, "meta_schema_add_key"));
      return;
    }
    if (schema.fields.some((f) => f.key === key)) {
      setError(`${key}: duplicate`);
      return;
    }
    const field: MetadataSchemaField = {
      key,
      label_en: newLabelEn.trim() || undefined,
      label_ar: newLabelAr.trim() || undefined,
      type: newType,
      required: false,
      personal_data: false,
      values: newType === "enum"
        ? newValues.split(",").map((v) => v.trim()).filter(Boolean)
        : undefined,
    };
    if (newType === "enum" && (!field.values || field.values.length === 0)) {
      setError(t(lang, "meta_schema_add_values"));
      return;
    }
    setSaving(true);
    try {
      const r = await api.updateMetadataSchema(
        projectId,
        { version: schema.version, fields: [...schema.fields, field] },
      );
      onSaved(r.schema);
      setNewKey(""); setNewLabelEn(""); setNewLabelAr(""); setNewValues("");
      setSaved(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div data-testid="metadata-schema-form">
      <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "12px" }}>
        <thead>
          <tr style={{ textAlign: "left", borderBottom: "1px solid var(--border)" }}>
            <th style={{ padding: "4px 6px" }}>{t(lang, "meta_schema_key")}</th>
            <th style={{ padding: "4px 6px" }}>{t(lang, "meta_schema_type")}</th>
            <th style={{ padding: "4px 6px" }}>{t(lang, "meta_schema_values")}</th>
            <th style={{ padding: "4px 6px" }}>{t(lang, "meta_schema_required")}</th>
            <th style={{ padding: "4px 6px" }}>{t(lang, "meta_schema_coverage")}</th>
            <th style={{ padding: "4px 6px" }}>{" "}</th>
          </tr>
        </thead>
        <tbody>
          {schema.fields.map((f) => {
            const entry = coverage?.fields[f.key];
            return (
              <tr key={f.key} style={{ borderBottom: "1px solid var(--border)" }}>
                <td style={{ padding: "4px 6px" }} dir="ltr">
                  {f.key}
                  {f.label_ar ? <span dir="rtl" style={{ color: "var(--text-muted)" }}> · {f.label_ar}</span> : null}
                </td>
                <td style={{ padding: "4px 6px" }} dir="ltr">{f.type}</td>
                <td style={{ padding: "4px 6px" }} dir="ltr">
                  {(f.values || []).join(", ") || "—"}
                </td>
                <td style={{ padding: "4px 6px" }}>{f.required ? "✓" : ""}</td>
                <td style={{ padding: "4px 6px" }}>
                  {entry ? (
                    <span style={{ color: pctColor(entry.pct) }}>{entry.pct}%</span>
                  ) : (
                    "—"
                  )}
                </td>
                {/* Delete is DISABLED on purpose (D-UI1): the engine 409s when
                    documents carry the key — the UI never offers removal. */}
                <td style={{ padding: "4px 6px" }}>
                  <button
                    disabled
                    title={t(lang, "meta_schema_delete_disabled")}
                    aria-disabled="true"
                    style={{ opacity: 0.4, cursor: "not-allowed" }}
                    data-testid={`metadata-schema-delete-${f.key}`}
                  >
                    ✕
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <div style={{ marginTop: "var(--space-2)", display: "grid", gridTemplateColumns: "1.2fr 1fr 1fr auto", gap: "var(--space-2)" }}>
        <input placeholder={t(lang, "meta_schema_add_key")} value={newKey} onChange={(e) => setNewKey(e.target.value)} style={inputStyle} data-testid="metadata-add-key" />
        <input placeholder={t(lang, "meta_schema_add_label_en")} value={newLabelEn} onChange={(e) => setNewLabelEn(e.target.value)} style={inputStyle} />
        <input placeholder={t(lang, "meta_schema_add_label_ar")} value={newLabelAr} onChange={(e) => setNewLabelAr(e.target.value)} style={inputStyle} dir="rtl" />
        <select value={newType} onChange={(e) => setNewType(e.target.value as MetadataSchemaField["type"])} style={inputStyle} data-testid="metadata-add-type">
          {FIELD_TYPES.map((ft) => <option key={ft} value={ft}>{ft}</option>)}
        </select>
        {newType === "enum" && (
          <input
            placeholder={t(lang, "meta_schema_add_values")}
            value={newValues}
            onChange={(e) => setNewValues(e.target.value)}
            style={{ ...inputStyle, gridColumn: "1 / -1" }}
            data-testid="metadata-add-values"
          />
        )}
        <button className="btn-small btn-primary" onClick={addField} disabled={saving || !newKey.trim()} style={{ gridColumn: newType === "enum" ? "1 / -1" : "auto" }} data-testid="metadata-add-submit">
          {t(lang, "meta_schema_add")}
        </button>
      </div>
      {error && <div className="uploader-status error" role="alert" style={{ marginTop: "var(--space-2)" }}>{error}</div>}
      {saved && !error && (
        <div className="uploader-status success" role="status" style={{ marginTop: "var(--space-2)" }}>
          {t(lang, "meta_schema_saved")}
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------- //
// The whole manager (schema + coverage + import + export links)
// --------------------------------------------------------------------------- //

export default function MetadataManager({
  lang,
  projectId,
  corpusId,
  onFilterMissing,
}: {
  lang: Lang;
  projectId: string | null;
  corpusId: string;
  onFilterMissing?: (field: string | null) => void;
}) {
  const [schema, setSchema] = useState<MetadataSchema | null>(null);
  const [coverage, setCoverage] = useState<MetadataCoverage | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    const run = async () => {
      setError("");
      try {
        const cov = await api.getMetadataCoverage(corpusId);
        if (cancelled) return;
        setCoverage(cov);
        if (projectId) {
          const sch = await api.getMetadataSchema(projectId);
          if (cancelled) return;
          setSchema(sch);
        }
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      }
    };
    void run();
    return () => { cancelled = true; };
  }, [corpusId, projectId]);

  return (
    <div data-testid="metadata-manager">
      <strong>{t(lang, "meta_manager_title")}</strong>
      {error && <div className="uploader-status error" role="alert" style={{ marginTop: "var(--space-2)" }}>{error}</div>}
      {coverage && (
        <div style={{ marginTop: "var(--space-2)" }}>
          <CoveragePanel lang={lang} coverage={coverage} onFilterMissing={onFilterMissing} />
        </div>
      )}
      {schema && coverage && (
        <div style={cardStyle}>
          <strong>{t(lang, "meta_schema_h")}</strong>
          <div style={{ marginTop: "var(--space-2)" }}>
            <SchemaForm
              lang={lang}
              projectId={projectId ?? ""}
              schema={schema}
              coverage={coverage}
              onSaved={(s) => setSchema(s)}
            />
          </div>
        </div>
      )}
      <ImportWizard lang={lang} corpusId={corpusId} />
      <div style={cardStyle}>
        <strong>{t(lang, "meta_export_h")}</strong>
        <div style={{ display: "flex", gap: "var(--space-2)", marginTop: "var(--space-2)", flexWrap: "wrap" }}>
          <a className="btn-small" href={api.exportMetadataUrl(corpusId, "xlsx")} data-testid="metadata-export-sheet">
            {t(lang, "meta_export_sheet")}
          </a>
          <a className="btn-small" href={api.exportSubcorpusMembershipUrl(corpusId)}>
            {t(lang, "meta_export_membership")}
          </a>
        </div>
      </div>
    </div>
  );
}
