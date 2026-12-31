/**
 * CorpusSelectionView — unified view for managing both the user's study
 * corpus (target) and the reference corpus (for keyness comparison).
 *
 * Redesigned (v0.1.8) based on corpus linguistics UI/UX research:
 *   - Corpus dashboard with live stats (tokens, types, sentences, docs)
 *   - Pipeline status badges (Pending → Ingesting → Ready)
 *   - Expanded file format support (.txt, .xml, .docx, .pdf, .html, .csv, .tsv, .md)
 *   - Native file picker + drag-drop
 *   - Reference corpus: download, upload, and bundled frequency lists
 *   - Clear step-by-step workflow for corpus linguists
 *
 * Groups:
 *   Your Corpus:
 *     - Project selector
 *     - Corpus list with stats dashboard
 *     - File upload (native picker + drag-drop)
 *     - Document list with metadata
 *     - Clean corpus (16 options)
 *
 *   Reference Corpus:
 *     - Download (search open-access corpora)
 *     - Upload (file picker for reference files)
 *     - Bundled (pre-built frequency lists: English wordfreq, AmE06, etc.)
 */
import { useState, useRef, useEffect } from "react";
import { useTroubleshoot } from "@/store/troubleshooting";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";

import { ConfirmDialog } from "@/components/ConfirmDialog";
import MetadataManager from "@/components/MetadataManager";
import { TagsetSelector } from "@/components/TagsetSelector";
import { useDownloadProgress } from "@/store/downloadProgress";
import {
  api,
  downloadBlob,
  isTauriRuntime,
  nativePickCorpusFiles,
  nativePickCorpusFolder,
  nativeUploadCorpusFilesDetailed,
  nativeConvertCorpusFiles,
  CORPUS_UPLOAD_PROGRESS_EVENT,
  type HubSearchResult,
  type CleaningOptions,
  type CorpusUploadProgress,
} from "@/lib/api";
import { useApp } from "@/store/app";
import { useUI } from "@/store/ui";
import { t } from "@/lib/i18n";

type CorpusMode = "target" | "reference";

// v2.0.3: aligned with what the engine actually parses (ingestion/parsing.py
// SUPPORTED_FORMATS + the new .rtf parser). .tsv/.json/.log/.srt/.vert/.vrt
// were advertised here but NEVER parseable by the engine — selecting them
// only produced a confusing HTTP 400 ("Unsupported file format") at upload
// time, so they are no longer offered.
const SUPPORTED_FORMATS = ".txt,.md,.docx,.pdf,.html,.htm,.xml,.csv,.rtf";
const FORMAT_LABELS = ".txt · .md · .docx · .pdf · .html · .xml · .csv · .rtf";

export function CorpusSelectionView({ mode }: { mode: CorpusMode }) {
  const isReference = mode === "reference";

  return (
    <div className="corpus-selection-view">
      <div className="corpus-selection-header">
        <h1>{isReference ? "Reference Corpus" : "Your Corpus"}</h1>
        <p className="corpus-selection-subtitle">
          {isReference
            ? "Choose or download a reference corpus for keyness comparison."
            : "Upload your study texts and manage your corpora."}
        </p>
      </div>

      {!isReference && <ProjectSelector />}

      <div className="corpus-selection-grid">
        <CorpusListPanel mode={mode} />
        <CorpusActionsPanel mode={mode} />
      </div>
    </div>
  );
}


// ─── Project Selector ─────────────────────────────────────────────
// v1.0.9: exported so the Lens shell's Image Corpora view can reuse the
// exact same project management without touching the main app's workflow.

export function ProjectSelector() {
  const qc = useQueryClient();
  const activeProjectId = useApp((s) => s.activeProjectId);
  const setActiveProject = useApp((s) => s.setActiveProject);
  const [showNew, setShowNew] = useState(false);
  const [name, setName] = useState("");
  const [language, setLanguage] = useState("en");

  const projects = useQuery({ queryKey: ["projects"], queryFn: api.listProjects });
  // Issue 18 fix: wire the previously-unused api.deleteProject to the UI.
  const [confirmDeleteProject, setConfirmDeleteProject] = useState<{ msg: string; onConfirm: () => void } | null>(null);
  const deleteProject = useMutation({
    mutationFn: (pid: string) => api.deleteProject(pid),
    onSuccess: (_res, pid) => {
      if (activeProjectId === pid) {
        setActiveProject(null);
      }
      qc.invalidateQueries({ queryKey: ["projects"] });
    },
  });

  const createProject = useMutation({
    mutationFn: () => api.createProject(name, language),
    onSuccess: (p) => {
      setActiveProject(p.id);
      qc.invalidateQueries({ queryKey: ["projects"] });
      setShowNew(false);
      setName("");
    },
  });

  return (
    <div className="project-selector">
      <label className="project-selector-label">
        Active Project:
        <select
          value={activeProjectId ?? ""}
          onChange={(e) => setActiveProject(e.target.value || null)}
          className="project-selector-select"
        >
          <option value="">- Select a project -</option>
          {projects.data?.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name} ({p.language}) - {p.corpus_count} corpora
            </option>
          ))}
        </select>
      </label>
      {activeProjectId && (
        <button
          className="btn-small"
          title="Delete the active project and all of its corpora - cannot be undone"
          onClick={() => {
            const p = projects.data?.find((x) => x.id === activeProjectId);
            setConfirmDeleteProject({
              // v1.2.14-7 (r7): translated destructive-action message.
              msg: t(useUI.getState().lang, "cs_del_project")
                .replace("{n}", p?.name ?? activeProjectId),
              onConfirm: () => deleteProject.mutate(activeProjectId),
            });
          }}
          disabled={deleteProject.isPending}
        >
          Delete
        </button>
      )}
      {!showNew ? (
        <button className="btn-small" onClick={() => setShowNew(true)}>+ New Project</button>
      ) : (
        <div className="project-new-form">
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Project name"
            className="project-name-input"
          />
          <select value={language} onChange={(e) => setLanguage(e.target.value)}>
            <option value="en">English</option>
            <option value="ar">Arabic</option>
            <option value="fr">French</option>
            <option value="de">German</option>
            <option value="es">Spanish</option>
            <option value="zh">Chinese</option>
            <option value="ur">Urdu</option>
            <option value="hi">Hindi</option>
            <option value="fa">Farsi (Persian)</option>
          </select>
          <button
            className="btn-primary"
            disabled={!name.trim() || createProject.isPending}
            onClick={() => createProject.mutate()}
          >
            {createProject.isPending ? "Creating..." : "Create"}
          </button>
          <button className="btn-small" onClick={() => setShowNew(false)}>Cancel</button>
        </div>
      )}
      <ConfirmDialog
        state={confirmDeleteProject}
        onClose={() => setConfirmDeleteProject(null)}
      />
    </div>
  );
}


// ─── Corpus List Panel (with stats dashboard) ─────────────────────

function CorpusListPanel({ mode }: { mode: CorpusMode }) {
  const qc = useQueryClient();
  const isReference = mode === "reference";
  const lang = useUI((s) => s.lang);
  // v1.2.9 Student Mode: read-only corpus list — no create/delete affordances
  // (the engine's student allowlist denies them anyway; this mirrors it).
  const studentClient = useUI((s) => s.studentClient);
  const activeCorpusId = useApp((s) => isReference ? s.referenceCorpusId : s.activeCorpusId);
  const setActive = useApp((s) => isReference ? s.setReferenceCorpus : s.setActiveCorpus);
  const activeProjectId = useApp((s) => s.activeProjectId);

  const corpora = useQuery({
    queryKey: ["corpora", activeProjectId],
    queryFn: () => activeProjectId ? api.listCorpora(activeProjectId) : Promise.resolve([]),
    enabled: !!activeProjectId,
  });
  // Issue 18 fix: wire the previously-unused api.deleteCorpus to the UI.
  const [confirmDelete, setConfirmDelete] = useState<{ msg: string; onConfirm: () => void } | null>(null);
  const deleteCorpus = useMutation({
    mutationFn: (cid: string) => api.deleteCorpus(cid),
    onSuccess: (_res, cid) => {
      if (activeCorpusId === cid) {
        setActive("");
      }
      qc.invalidateQueries({ queryKey: ["corpora", activeProjectId] });
      qc.invalidateQueries({ queryKey: ["projects"] });
    },
  });


  return (
    <section className="corpus-panel">
      <header className="corpus-panel-header">
        <h2>{isReference ? "Reference Corpora" : "Your Corpora"}</h2>
        {activeProjectId && !studentClient && (
          <NewCorpusDialog
            onCreate={(name, lang, genre, l1, proficiency) => {
              // v1.2.0: optional learner facets (L1 + CEFR proficiency) passed
              // through to the engine (Corpus.l1 / Corpus.proficiency).
              api.createCorpus(activeProjectId, name, lang, genre, l1, proficiency)
                .then(() => {
                  qc.invalidateQueries({ queryKey: ["corpora"] });
                })
                .catch((e) => {
                  // Issue 21 fix: creation failures were silent — the dialog
                  // had already closed and the user got no feedback.
                  alert(`Could not create corpus: ${e?.message || String(e)}`);
                });
            }}
          />
        )}
      </header>

      {!activeProjectId && !isReference && (
        <div className="corpus-empty">
          Create or select a project above to start managing corpora.
        </div>
      )}

      <ul className="corpus-list">
        {corpora.data?.map((c) => (
          <li
            key={c.id}
            className={clsx("corpus-list-item", { active: c.id === activeCorpusId })}
            onClick={() => setActive(c.id)}
          >
            <div className="corpus-item-name">{c.name}</div>
            <div className="corpus-item-meta">
              <span className="corpus-meta-lang">{c.language.toUpperCase()}</span>
              {" · "}
              <span>{c.stats?.document_count ?? 0} docs</span>
              {" · "}
              <span>{(c.stats?.token_count ?? 0).toLocaleString()} tokens</span>
              {/* v1.2.12: warn in the list itself — this corpus carries no POS/lemma. */}
              {c.tagging_degraded && <span className="corpus-item-genre" title="Tagged without the NLP model — POS/lemma missing. Recompile after the model is available.">⚠ POS missing</span>}
              {c.genre && c.genre !== "mixed" && <span className="corpus-item-genre">{c.genre}</span>}
            </div>
            {c.id === activeCorpusId && (
              <span className="corpus-active-badge">
                {isReference ? "Reference" : "Active"}
              </span>
            )}
            {/* Issue 18 fix: corpora could never be deleted from the UI —
                api.deleteCorpus existed but had zero call sites.
                v1.2.1: the bare ✕ glyph read as "close/unload" and looked
                unprofessional next to the Active/Reference badge — replaced
                with an explicit, labelled Delete button (same confirm flow,
                same action, localised via the shared `delete` key).
                v1.2.9: hidden from student clients entirely. */}
            {c.id === activeCorpusId && !studentClient && (
              <button
                className="corpus-delete-btn"
              title={isReference
                ? "Delete this reference corpus - cannot be undone"
                : "Delete this corpus (and all its documents) - cannot be undone"}
              aria-label={`Delete corpus ${c.name}`}
              onClick={(e) => {
                e.stopPropagation();
                setConfirmDelete({
                  // v1.2.14-7 (r7): translated destructive-action message.
                  msg: t(lang, "cs_del_corpus").replace("{n}", c.name),
                  onConfirm: () => deleteCorpus.mutate(c.id),
                });
              }}
              disabled={deleteCorpus.isPending}
            >
              {t(lang, "delete")}
            </button>
            )}
          </li>
        ))}
        {corpora.data?.length === 0 && activeProjectId && (
          <li className="corpus-empty">{studentClient ? "No corpora yet — ask your teacher to add one." : "No corpora yet. Click \"+ New\" to create one."}</li>
        )}
      </ul>

      {/* Issue 18: delete-corpus confirmation */}
      <ConfirmDialog state={confirmDelete} onClose={() => setConfirmDelete(null)} />

      {/* Stats Dashboard — shown when a corpus is selected */}
      {activeCorpusId && (
        <CorpusStatsDashboard cid={activeCorpusId} />
      )}
    </section>
  );
}


// ─── Corpus Stats Dashboard (Sketch Engine-inspired) ──────────────

function CorpusStatsDashboard({ cid }: { cid: string }) {
  const lang = useUI((s) => s.lang);
  const corpus = useQuery({
    queryKey: ["corpus", cid],
    queryFn: () => api.getCorpus(cid),
    refetchInterval: 3_000, // refresh stats while ingesting
  });

  if (!corpus.data) return null;

  const stats = corpus.data.stats ?? {};
  const tokens = (stats.token_count as number) ?? 0;
  const types = (stats.type_count as number) ?? 0;
  const sentences = (stats.sentence_count as number) ?? 0;
  const docs = (stats.document_count as number) ?? 0;
  const ttr = tokens > 0 ? (types / tokens * 100).toFixed(1) : "0.0";

  return (
    <div className="corpus-stats-dashboard">
      <h3 className="dashboard-title">{t(lang, "corpus_stats")}</h3>
      <div className="stats-grid">
        <div className="stat-tile">
          <span className="stat-value">{tokens.toLocaleString()}</span>
          <span className="stat-label">{t(lang, "corpus_tokens")}</span>
        </div>
        <div className="stat-tile">
          <span className="stat-value">{types.toLocaleString()}</span>
          <span className="stat-label">{t(lang, "corpus_types")}</span>
        </div>
        <div className="stat-tile">
          <span className="stat-value">{ttr}%</span>
          <span className="stat-label">{t(lang, "corpus_ttr")}</span>
        </div>
        <div className="stat-tile">
          <span className="stat-value">{sentences.toLocaleString()}</span>
          <span className="stat-label">{t(lang, "corpus_sentences")}</span>
        </div>
        <div className="stat-tile">
          <span className="stat-value">{docs}</span>
          <span className="stat-label">{t(lang, "corpus_documents_count")}</span>
        </div>
        <div className="stat-tile">
          <span className="stat-value">{corpus.data.language.toUpperCase()}</span>
          <span className="stat-label">{t(lang, "corpus_language_label")}</span>
        </div>
      </div>
      {tokens === 0 && (
        <div className="dashboard-hint">
          {t(lang, "corpus_no_tokens_hint")}
        </div>
      )}
    </div>
  );
}


// ─── Corpus Actions Panel ─────────────────────────────────────────

function CorpusActionsPanel({ mode }: { mode: CorpusMode }) {
  const lang = useUI((s) => s.lang);
  const isReference = mode === "reference";
  const activeCorpusId = useApp((s) => isReference ? s.referenceCorpusId : s.activeCorpusId);
  // v1.2.9 Student Mode: students get the read-only document list only.
  const studentClient = useUI((s) => s.studentClient);

  return (
    <section className="corpus-panel">
      <header className="corpus-panel-header">
        <h2>{isReference
          ? t(lang, "corpus_add_reference")
          : studentClient
          ? t(lang, "corpus_documents_count")
          : t(lang, "corpus_upload_manage")}
        </h2>
      </header>

      {isReference ? (
        studentClient ? (
          <div className="corpus-empty">
            The teacher manages the reference corpora in Student Mode.
          </div>
        ) : (
          <ReferenceCorpusOptions />
        )
      ) : (
        activeCorpusId ? (
          <>
            {/* v1.0.7: the Tagset card moves BEFORE the file list / uploader —
                corpus-construction norm: pick the annotation scheme first,
                then upload/tag/parse against it. */}
            {!studentClient && <TagsetSelector cid={activeCorpusId} />}
            {!studentClient && <DocumentUploader cid={activeCorpusId} />}
            <DocumentList cid={activeCorpusId} />
            {!studentClient && <CleanCorpusButton cid={activeCorpusId} />}
          </>
        ) : (
          <div className="corpus-empty">
            Select or create a corpus on the left, then upload your texts here.
          </div>
        )
      )}
    </section>
  );
}


// ─── Clean Corpus Button + Modal ──────────────────────────────────

function CleanCorpusButton({ cid }: { cid: string }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [opts, setOpts] = useState<CleaningOptions>({
    collapse_whitespace: true,
    strip_leading_trailing: true,
    remove_empty_lines: false,
    remove_urls: false,
    remove_email_addresses: false,
    remove_html_entities: false,
    lowercase: false,
    remove_punctuation: false,
    remove_numbers: false,
    remove_extra_symbols: false,
    remove_stopwords: false,
    min_token_length: 0,
    normalize_arabic: false,
    strip_arabic_diacritics: false,
    remove_arabic_tatweel: false,
    strip_zwnj: false,
    strip_direction_marks: false,
  });

  const [cleanStatus, setCleanStatus] = useState("");

  const clean = useMutation({
    mutationFn: () => api.cleanCorpus(cid, opts),
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ["corpora"] });
      qc.invalidateQueries({ queryKey: ["documents", cid] });
      qc.invalidateQueries({ queryKey: ["corpus", cid] });
      setOpen(false);
      const delta = data.new_token_count - data.old_token_count;
      setCleanStatus(
        `Corpus cleaned. Documents: ${data.documents_cleaned}, ` +
        `Tokens: ${data.old_token_count.toLocaleString()} -> ${data.new_token_count.toLocaleString()} (${delta >= 0 ? "+" : ""}${delta.toLocaleString()}), ` +
        `Types: ${data.old_type_count.toLocaleString()} -> ${data.new_type_count.toLocaleString()}`
      );
      setTimeout(() => setCleanStatus(""), 8000);
    },
    onError: (e: Error) => {
      setCleanStatus(`Cleaning failed: ${e.message}`);
    },
  });

  const toggle = (key: keyof CleaningOptions, value: boolean | number) =>
    setOpts((o) => ({ ...o, [key]: value }));

  return (
    <>
      <div className="document-list-section">
        <button className="btn-small clean-btn" onClick={() => setOpen(true)}>
          {"\u2727"} Clean Corpus
        </button>
        {cleanStatus && (
          <div className={clsx("uploader-status", cleanStatus.includes("failed") ? "error" : "success")} style={{ marginTop: "var(--space-2)" }}>
            {cleanStatus}
          </div>
        )}
      </div>
      {open && (
        <div className="modal-backdrop" onClick={() => setOpen(false)}>
          <div className="modal clean-modal" onClick={(e) => e.stopPropagation()}>
            <h3>Clean Corpus</h3>
            <p className="clean-warning">
              Warning: This re-cleans every document and re-runs the NLP pipeline.
              This cannot be undone.
            </p>
            <div className="clean-options">
              <div className="clean-group">
                <div className="clean-group-label">Structure</div>
                <label><input type="checkbox" checked={opts.collapse_whitespace ?? false} onChange={(e) => toggle("collapse_whitespace", e.target.checked)} /> Collapse whitespace</label>
                <label><input type="checkbox" checked={opts.strip_leading_trailing ?? false} onChange={(e) => toggle("strip_leading_trailing", e.target.checked)} /> Strip leading/trailing</label>
                <label><input type="checkbox" checked={opts.remove_empty_lines ?? false} onChange={(e) => toggle("remove_empty_lines", e.target.checked)} /> Remove empty lines</label>
                <label><input type="checkbox" checked={opts.remove_urls ?? false} onChange={(e) => toggle("remove_urls", e.target.checked)} /> Remove URLs</label>
                <label><input type="checkbox" checked={opts.remove_email_addresses ?? false} onChange={(e) => toggle("remove_email_addresses", e.target.checked)} /> Remove emails</label>
                <label><input type="checkbox" checked={opts.remove_html_entities ?? false} onChange={(e) => toggle("remove_html_entities", e.target.checked)} /> Remove HTML entities</label>
              </div>
              <div className="clean-group">
                <div className="clean-group-label">Case &amp; Punctuation</div>
                <label><input type="checkbox" checked={opts.lowercase ?? false} onChange={(e) => toggle("lowercase", e.target.checked)} /> Lowercase</label>
                <label><input type="checkbox" checked={opts.remove_punctuation ?? false} onChange={(e) => toggle("remove_punctuation", e.target.checked)} /> Remove punctuation</label>
                <label><input type="checkbox" checked={opts.remove_numbers ?? false} onChange={(e) => toggle("remove_numbers", e.target.checked)} /> Remove numbers</label>
                <label><input type="checkbox" checked={opts.remove_extra_symbols ?? false} onChange={(e) => toggle("remove_extra_symbols", e.target.checked)} /> Remove emoji</label>
              </div>
              <div className="clean-group">
                <div className="clean-group-label">Linguistic</div>
                <label><input type="checkbox" checked={opts.remove_stopwords ?? false} onChange={(e) => toggle("remove_stopwords", e.target.checked)} /> Remove stopwords</label>
                <label>Min token length: <input type="number" min={0} max={20} value={opts.min_token_length ?? 0} onChange={(e) => toggle("min_token_length", parseInt(e.target.value, 10) || 0)} style={{ inlineSize: "60px", marginInlineStart: "8px" }} /></label>
              </div>
              <div className="clean-group">
                <div className="clean-group-label">Invisible characters</div>
                <label><input type="checkbox" checked={opts.strip_direction_marks ?? false} onChange={(e) => toggle("strip_direction_marks", e.target.checked)} /> Strip direction marks (LRM/RLM, from Word/RTF)</label>
                <label><input type="checkbox" checked={opts.strip_zwnj ?? false} onChange={(e) => toggle("strip_zwnj", e.target.checked)} /> Strip ZWNJ (joins Persian/Urdu words)</label>
              </div>
              <div className="clean-group">
                <div className="clean-group-label">Arabic (only applied to Arabic corpora)</div>
                <label><input type="checkbox" checked={opts.normalize_arabic ?? false} onChange={(e) => toggle("normalize_arabic", e.target.checked)} /> Normalize alef/teh marbuta variants</label>
                <label><input type="checkbox" checked={opts.strip_arabic_diacritics ?? false} onChange={(e) => toggle("strip_arabic_diacritics", e.target.checked)} /> Strip diacritics (tashkeel)</label>
                <label><input type="checkbox" checked={opts.remove_arabic_tatweel ?? false} onChange={(e) => toggle("remove_arabic_tatweel", e.target.checked)} /> Remove tatweel (kashida)</label>
              </div>
            </div>
            <div className="modal-actions">
              <button onClick={() => setOpen(false)} disabled={clean.isPending}>Cancel</button>
              <button className="primary danger" disabled={clean.isPending} onClick={() => clean.mutate()}>
                {clean.isPending ? "Cleaning..." : "Clean Corpus"}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}


// ─── Reference Corpus Options (tabs: Download / Upload / Bundled) ─

function ReferenceCorpusOptions() {
  const [tab, setTab] = useState<"download" | "upload" | "bundled">("download");

  return (
    <div className="reference-options">
      <div className="reference-tabs">
        <button className={clsx("reference-tab", { active: tab === "download" })} onClick={() => setTab("download")}>Download</button>
        <button className={clsx("reference-tab", { active: tab === "upload" })} onClick={() => setTab("upload")}>Upload</button>
        <button className={clsx("reference-tab", { active: tab === "bundled" })} onClick={() => setTab("bundled")}>Bundled</button>
      </div>
      {tab === "download" && <ReferenceDownload />}
      {tab === "upload" && <ReferenceUpload />}
      {tab === "bundled" && <BundledReferences />}
    </div>
  );
}


function ReferenceDownload() {
  const activeProjectId = useApp((s) => s.activeProjectId);
  const setActive = useApp((s) => s.setReferenceCorpus);
  const qc = useQueryClient();
  const [query, setQuery] = useState("");
  const [language, setLanguage] = useState<string>("en");
  const [searchParams, setSearchParams] = useState<{ q: string; lang: string } | null>(null);
  const [downloadStatus, setDownloadStatus] = useState<{ kind: "info" | "success" | "error"; msg: string } | null>(null);
  const [downloadingResult, setDownloadingResult] = useState<HubSearchResult | null>(null);

  const search = useQuery({
    queryKey: ["hub-search", searchParams],
    queryFn: () => searchParams ? api.hubSearch(searchParams.q, searchParams.lang, "all", 20) : Promise.resolve(null),
    enabled: !!searchParams,
  });

  const doSearch = () => {
    if (!query.trim()) return;
    setSearchParams({ q: query.trim(), lang: language });
  };

  // Issue 1 fix: route through smartFetch (which uses the Tauri HTTP plugin
  // inside the desktop app) instead of a raw <a> element, then use
  // downloadBlob (which uses the native save-file dialog inside Tauri).
  // After the save, offer a one-click "Use as reference corpus" action
  // that creates a corpus + uploads/ingests the file via the same path as
  // the Upload tab.
  const handleDownload = async (result: HubSearchResult) => {
    setDownloadingResult(result);
    setDownloadStatus({ kind: "info", msg: `Downloading "${result.title}"…` });
    try {
      // Task 5: Use api.hubDownload (goes through smartFetch/Tauri HTTP plugin)
      const blob = await api.hubDownload(result.hub, result.id, result.title, result.extra);
      const safeTitle = result.title.replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 60) || "reference";
      const filename = `${safeTitle}.txt`;
      await downloadBlob(blob, filename);
      setDownloadStatus({
        kind: "success",
        msg: `Saved "${filename}". Click "Use as reference corpus" to ingest it for keyness.`,
      });
    } catch (e: any) {
      setDownloadStatus({ kind: "error", msg: `Download failed: ${e?.message || String(e)}` });
    } finally {
      setDownloadingResult(null);
    }
  };

  // One-click "Use as reference corpus": download + create corpus + ingest
  const handleUseAsReference = async (result: HubSearchResult) => {
    if (!activeProjectId) {
      setDownloadStatus({ kind: "error", msg: "Please create or select a project first." });
      return;
    }
    setDownloadingResult(result);
    setDownloadStatus({ kind: "info", msg: `Ingesting "${result.title}" as reference corpus…` });
    try {
      // Task 5: Use api.hubDownload (goes through smartFetch/Tauri HTTP plugin)
      const blob = await api.hubDownload(result.hub, result.id, result.title, result.extra);
      const safeTitle = result.title.replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 60) || "reference";
      const filename = `${safeTitle}.txt`;
      const file = new File([blob], filename, { type: "text/plain" });
      // 1. Create the corpus row
      const corpus = await api.createCorpus(activeProjectId, `Reference: ${result.title}`, language, "reference");
      // 2. Upload + ingest through the pipeline
      await api.uploadDocuments(corpus.id, [file], language);
      // 3. Set as active reference
      setActive(corpus.id);
      qc.invalidateQueries({ queryKey: ["corpora"] });
      setDownloadStatus({
        kind: "success",
        msg: `✓ "${result.title}" ingested as reference corpus. Ready for keyness comparison.`,
      });
    } catch (e: any) {
      setDownloadStatus({ kind: "error", msg: `Ingest failed: ${e?.message || String(e)}` });
    } finally {
      setDownloadingResult(null);
    }
  };

  return (
    <div className="reference-download">
      <p className="reference-section-desc">
        Search and download open-access reference corpora from HuggingFace,
        Wikipedia, and OPUS.
      </p>
      <div className="reference-search-bar">
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && doSearch()}
          placeholder="Search corpora (e.g. 'english news', 'arabic corpus'...)"
          className="reference-search-input"
        />
        <select value={language} onChange={(e) => setLanguage(e.target.value)}>
          <option value="en">English</option>
          <option value="ar">Arabic</option>
          <option value="ur">Urdu</option>
          <option value="hi">Hindi</option>
          <option value="fa">Farsi (Persian)</option>
        </select>
        <button className="btn-primary" onClick={doSearch} disabled={!query.trim()}>
          Search
        </button>
      </div>

      {search.isLoading && <div className="corpus-empty">Searching...</div>}
      {search.error && (
        <div className="corpus-empty" style={{ color: "var(--danger)" }}>
          Search failed: {search.error.message}
        </div>
      )}

      {search.data?.results?.map((result) => (
        <div key={`${result.hub}-${result.id}`} className="hub-result" style={{ flexWrap: "wrap", gap: "var(--space-2)" }}>
          <div className="hub-result-info" style={{ flex: 1, minWidth: "200px" }}>
            <strong className="hub-result-title">{result.title}</strong>
            <span className="hub-result-meta">
              {result.hub} · {result.language} · {result.size}
            </span>
          </div>
          <div style={{ display: "flex", gap: "var(--space-2)", alignItems: "center" }}>
            <button
              className="btn-small"
              onClick={() => handleDownload(result)}
              disabled={downloadingResult?.id === result.id}
              title="Save to disk (native save dialog in desktop app)"
            >
              {downloadingResult?.id === result.id ? "…" : "Save"}
            </button>
            <button
              className="btn-small btn-primary"
              onClick={() => handleUseAsReference(result)}
              disabled={downloadingResult?.id === result.id || !activeProjectId}
              title={activeProjectId ? "Download + ingest as a reference corpus with real tokens" : "Select a project first"}
            >
              {downloadingResult?.id === result.id ? "…" : "Use as reference corpus"}
            </button>
          </div>
        </div>
      ))}
      {search.data?.results?.length === 0 && (
        <div className="corpus-empty">No results. Try a different search.</div>
      )}

      {downloadStatus && (
        <div className={clsx("uploader-status", downloadStatus.kind)} style={{ marginTop: "var(--space-2)" }}>
          {downloadStatus.msg}
        </div>
      )}
    </div>
  );
}


// ─── Bundled References (pre-built frequency lists) ───────────────
//
// v0.1.16 Issue 1 fix: previously this component called api.createCorpus()
// which only created an empty metadata row — no documents, no ingestion, no
// tokens. The UI then claimed "Loaded... Ready for keyness" which was false:
// compute_keyness() silently returned an empty result for these fake corpora.
//
// Now this component uses the real /api/v1/reference-corpora endpoints:
//   - GET  /reference-corpora                  → list catalogue + install status
//   - POST /reference-corpora/{name}/download  → download + SHA-256 verify + install
//   - DELETE /reference-corpora/{name}         → remove
//
// The downloaded reference is a frequency list (TSV/CSV/JSON) stored under
// data_dir/reference-corpora/. It is NOT a Corpus row — instead, keyness
// uses the /corpora/{cid}/keyness-with-reference/{ref_name} endpoint which
// loads the frequency list directly without needing a Corpus row.
//
// Old bundled items (BNC Written, COCA Academic) that violated the project's
// licensing policy (docs/ARCHITECTURE.md: "Do NOT bundle BNC or COCA") have
// been removed from the catalogue. Only items with a real, license-cleared
// source URL + SHA-256 are marked available.

function BundledReferences() {
  const qc = useQueryClient();
  const selectedReferenceName = useApp((s) => s.selectedReferenceName);
  const setSelectedReferenceName = useApp((s) => s.setSelectedReferenceName);
  const [statusMsg, setStatusMsg] = useState("");
  const [statusKind, setStatusKind] = useState<"success" | "error" | "info">("info");
  const [downloadingName, setDownloadingName] = useState<string | null>(null);
  // Issue 21 fix: names whose download was cancelled — terminal state for the poll loop.
  const cancelledDownloadsRef = useRef<Set<string>>(new Set());
  // v0.1.19: confirm dialog state (replaces window.confirm)
  const [confirmMsg, setConfirmMsg] = useState<string | null>(null);
  const pendingDeleteRef = useRef<string | null>(null);

  // Fetch the real catalogue from the engine
  const catalogue = useQuery({
    queryKey: ["reference-corpora"],
    queryFn: () => api.listReferenceCorpora(),
    refetchInterval: downloadingName ? 1000 : false, // poll while downloading
  });

  // v0.1.24: Global download progress for the status bar
  const { setDownloadProgress, clearDownloadProgress } = useDownloadProgress();

  const showStatus = (msg: string, kind: "success" | "error" | "info" = "info") => {
    setStatusMsg(msg);
    setStatusKind(kind);
    if (msg) setTimeout(() => setStatusMsg(""), 8000);
  };

  const handleDownload = async (name: string) => {
    setDownloadingName(name);
    // v0.1.20: check if this is a full_corpus reference
    const ref = catalogue.data?.references.find(r => r.name === name);
    if (ref?.format === "full_corpus") {
      showStatus(`Downloading + ingesting ${name} (this may take a few minutes)…`, "info");
      setDownloadProgress({
        name, displayName: ref.display_name, status: "downloading",
        message: "Starting…", progress: 2,
      });
      try {
        // Start the async download job, then poll its status. The engine
        // tries every source URL (mirror first) with retries + resume and
        // reports real byte-level progress (v1.2.0).
        await api.downloadFullReferenceCorpus(name);
        startFullCorpusPolling(name, ref.display_name);
      } catch (e: any) {
        const msg = e?.message || String(e);
        showStatus(`✗ Failed to download ${name}: ${msg}`, "error");
        setDownloadProgress({ name, displayName: ref.display_name, status: "failed", message: msg, progress: 0 });
        useTroubleshoot.getState().captureError({
          message: msg,
          endpoint: `/reference-corpora/${name}/download-full`,
          context: `Reference corpus download: ${ref.display_name}`,
        });
        setDownloadingName(null);
      }
      return;
    }
    // Standard frequency-list download
    showStatus(`Downloading ${name}…`, "info");
    setDownloadProgress({
      name, displayName: ref?.display_name || name, status: "downloading",
      message: "Downloading frequency list…", progress: 50,
    });
    try {
      const result = await api.downloadReferenceCorpus(name);
      if (result.installed) {
        showStatus(`✓ ${result.message}`, "success");
        setDownloadProgress({
          name, displayName: ref?.display_name || name, status: "installed",
          message: result.message, progress: 100,
        });
        qc.invalidateQueries({ queryKey: ["reference-corpora"] });
        setTimeout(() => clearDownloadProgress(), 10000);
      } else {
        showStatus(`✗ ${result.message}`, "error");
        setDownloadProgress({ name, displayName: ref?.display_name || name, status: "failed", message: result.message, progress: 0 });
      }
    } catch (e: any) {
      const msg = e?.message || String(e);
      showStatus(`✗ Failed to download ${name}: ${msg}`, "error");
      setDownloadProgress({ name, displayName: ref?.display_name || name, status: "failed", message: msg, progress: 0 });
    } finally {
      setDownloadingName(null);
    }
  };

  const handleCancel = async (name: string) => {
    try {
      // v1.2.0: full-corpus downloads run a different pipeline — cancel
      // through the dedicated endpoint (falls back to the freq-list one).
      const ref = catalogue.data?.references.find(r => r.name === name);
      if (ref?.format === "full_corpus") {
        await api.cancelFullReferenceDownload(name);
        cancelledDownloadsRef.current.add(name);
        setDownloadingName(null);
        clearDownloadProgress();
      } else {
        await api.cancelReferenceDownload(name);
      }
      showStatus(`Cancelled download of ${name}`, "info");
      qc.invalidateQueries({ queryKey: ["reference-corpora"] });
    } catch (e: any) {
      showStatus(`✗ Cancel failed: ${e?.message || String(e)}`, "error");
    }
  };

  // v1.2.0: offline import — install a full reference corpus from an archive
  // the user downloaded manually in a browser (the guaranteed path when the
  // Oxford Text Archive gateway 504s). Same job + polling as download-full.
  const handleImportArchive = async (name: string, file: File) => {
    const ref = catalogue.data?.references.find(r => r.name === name);
    const displayName = ref?.display_name || name;
    setDownloadingName(name);
    setDownloadProgress({
      name, displayName, status: "extracting",
      message: `Importing ${file.name}…`, progress: 45,
    });
    showStatus(`Importing ${file.name} for ${displayName}…`, "info");
    try {
      await api.importFullReferenceArchive(name, file);
      startFullCorpusPolling(name, displayName);
    } catch (e: any) {
      const msg = e?.message || String(e);
      showStatus(`✗ Import failed: ${msg}`, "error");
      setDownloadProgress({ name, displayName, status: "failed", message: msg, progress: 0 });
      useTroubleshoot.getState().captureError({
        message: msg,
        endpoint: `/reference-corpora/${name}/import-archive`,
        context: `Reference corpus offline import: ${displayName}`,
      });
      setDownloadingName(null);
    }
  };

  // Shared status poller for both download-full and import-archive jobs.
  const startFullCorpusPolling = (name: string, displayName: string) => {
    let pollCount = 0;
    const maxPolls = 360; // 30 minutes at 5s intervals (BAWE ingest is slow)
    const poll = async () => {
      pollCount++;
      if (pollCount > maxPolls) {
        setDownloadProgress({ name, displayName, status: "failed", message: "Timed out", progress: 0 });
        showStatus(`✗ Download timed out for ${name}`, "error");
        useTroubleshoot.getState().captureError({
          message: `Reference corpus install for ${name} timed out after 30 minutes.`,
          code: "NETWORK",
          endpoint: `/reference-corpora/${name}/download-full/status`,
          context: "Reference corpus install polling",
        });
        setDownloadingName(null);
        return;
      }
      try {
        // Issue 21 fix: a user-cancelled download is terminal — stop polling.
        if (cancelledDownloadsRef.current.has(name)) {
          cancelledDownloadsRef.current.delete(name);
          return;
        }
        const status = await api.getFullReferenceStatus(name);
        // v1.2.0: the engine reports REAL byte-level progress during the
        // download phase; fall back to phase-based estimates for older jobs.
        const fallback = status.status === "downloading" ? 25
          : status.status === "extracting" ? 50
          : status.status === "ingesting" ? 75
          : status.status === "installed" ? 100
          : status.status === "failed" ? 0 : 50;
        const progress = typeof status.progress === "number" && status.progress > 0
          ? status.progress
          : fallback;
        setDownloadProgress({
          name, displayName,
          status: status.status as any,
          message: status.message,
          progress,
        });
        if (status.status === "installed") {
          showStatus(`✓ ${status.message}`, "success");
          qc.invalidateQueries({ queryKey: ["reference-corpora"] });
          qc.invalidateQueries({ queryKey: ["corpora"] });
          setDownloadingName(null);
          // Auto-clear progress after 10 seconds
          setTimeout(() => clearDownloadProgress(), 10000);
          return;
        }
        if (status.status === "failed") {
          showStatus(`✗ ${status.message}`, "error");
          // v1.2.0: route the failure into Smart Troubleshooting so the
          // user gets an instant one-line fix suggestion (download errors
          // bypass React Query, so this used to be invisible to it).
          // User-initiated cancellations are not errors.
          if (!/cancel/i.test(status.message)) {
            useTroubleshoot.getState().captureError({
              message: status.message,
              endpoint: `/reference-corpora/${name}/download-full`,
              context: `Reference corpus install: ${displayName}`,
            });
          }
          setDownloadingName(null);
          return;
        }
        // Keep polling
        setTimeout(poll, 5000);
      } catch {
        // If status poll fails, keep trying
        setTimeout(poll, 5000);
      }
    };
    setTimeout(poll, 2000); // Start polling after 2s
  };

  // v1.2.0: hidden file picker for the offline import button.
  const importInputRef = useRef<HTMLInputElement | null>(null);
  const importTargetRef = useRef<string | null>(null);
  const openImportPicker = (name: string) => {
    importTargetRef.current = name;
    if (importInputRef.current) {
      importInputRef.current.value = ""; // allow re-picking the same file
      importInputRef.current.click();
    }
  };
  const onImportPicked = (e: React.ChangeEvent<HTMLInputElement>) => {
    const name = importTargetRef.current;
    const file = e.target.files?.[0];
    if (name && file) void handleImportArchive(name, file);
  };

  const handleDelete = async (name: string) => {
    // v0.1.19: replaced window.confirm() with ConfirmDialog (fixes ACL error)
    pendingDeleteRef.current = name;
    setConfirmMsg(`Delete reference corpus "${name}"? You can re-download it any time.`);
  };

  const confirmDeleteRef = async () => {
    const name = pendingDeleteRef.current;
    if (!name) return;
    try {
      await api.deleteReferenceCorpus(name);
      showStatus(`Deleted ${name}`, "info");
      qc.invalidateQueries({ queryKey: ["reference-corpora"] });
    } catch (e: any) {
      showStatus(`✗ Delete failed: ${e?.message || String(e)}`, "error");
    }
  };

  // Sort: full_corpus references first (BNC Baby, BAWE, Leipzig),
  // then frequency lists, then unavailable (Coming Soon) at the bottom.
  const refs = (catalogue.data?.references ?? []).slice().sort((a, b) => {
    // Installed items go to the very top
    if (a.installed !== b.installed) return a.installed ? -1 : 1;
    // Full corpora before frequency lists
    const aFull = a.format === "full_corpus";
    const bFull = b.format === "full_corpus";
    if (aFull !== bFull) return aFull ? -1 : 1;
    // Available before unavailable
    if (a.downloadable !== b.downloadable) return a.downloadable ? -1 : 1;
    // Alphabetical by display_name as tiebreaker
    return a.display_name.localeCompare(b.display_name);
  });
  const isLoading = catalogue.isLoading;
  const isError = catalogue.isError;

  return (
    <div className="bundled-references">
      <p className="reference-section-desc">
        Bundled reference frequency lists with SHA-256 verification. Downloaded
        files persist across restarts and are stored under the app's data
        directory. Use these for keyness comparison without needing to upload a
        full reference corpus.
      </p>

      {isLoading && <div className="corpus-empty">Loading catalogue…</div>}
      {isError && (
        <div className="corpus-empty" style={{ color: "var(--danger)" }}>
          Failed to load catalogue: {catalogue.error?.message}
        </div>
      )}

      <div className="bundled-list">
        {refs.map((r) => {
          const isDownloading = downloadingName === r.name;
          return (
            <div key={r.name} className={clsx("bundled-item", { installed: r.installed })}>
              <div className="bundled-item-info">
                <strong>{r.display_name}</strong>
                <p>{r.description}</p>
                <span className="bundled-item-size">
                  {r.size_hint}
                  {r.installed && r.size_bytes ? ` · ${(r.size_bytes / 1024).toFixed(1)} KB on disk` : ""}
                  {" · "}
                  {r.license}
                  {" · "}
                  {r.format === "full_corpus"
                    ? <span style={{ color: "var(--brand-400)", fontWeight: 600 }}>Full Corpus</span>
                    : <span style={{ color: "var(--text-subtle)" }}>Frequency List</span>}
                </span>
                {!r.available && (
                  <span className="bundled-item-size" style={{ color: "var(--text-subtle)" }}>
                    Coming in a future release
                  </span>
                )}
              </div>
              <div className="bundled-item-actions" style={{ display: "flex", alignItems: "center", gap: "var(--space-2)" }}>
                {r.installed ? (
                  <>
                    <span className="ollama-ready-text" style={{ color: "var(--success)", fontWeight: 600 }}>
                      {"\u2713"} Installed
                    </span>
                    <button
                      className="btn-small"
                      onClick={() => {
                        setSelectedReferenceName(r.name);
                        showStatus(`✓ "${r.display_name}" selected for keyness analysis.`, "success");
                      }}
                      disabled={selectedReferenceName === r.name}
                      title={selectedReferenceName === r.name ? "Currently selected" : "Use this reference for keyness analysis across the platform"}
                      style={selectedReferenceName === r.name ? { background: "var(--success)" } : {}}
                    >
                      {selectedReferenceName === r.name ? "✓ Selected" : "Select"}
                    </button>
                    <button
                      className="btn-small"
                      onClick={() => handleDelete(r.name)}
                      title="Delete this reference corpus"
                      style={{ background: "var(--danger)" }}
                    >
                      Delete
                    </button>
                  </>
                ) : isDownloading ? (
                  <>
                    <span className="status-spinner" />
                    <span style={{ fontSize: "13px", color: "var(--text-muted)" }}>Downloading…</span>
                    <button
                      className="btn-small"
                      onClick={() => handleCancel(r.name)}
                      title="Cancel download"
                    >
                      Cancel
                    </button>
                  </>
                ) : (
                  <>
                    <button
                      className="btn-small"
                      onClick={() => handleDownload(r.name)}
                      disabled={!r.downloadable || downloadingName !== null}
                    >
                      {r.downloadable
                        ? (r.format === "full_corpus" ? "Download & Ingest" : "Download")
                        : "Coming Soon"}
                    </button>
                    {r.format === "full_corpus" && r.downloadable && (
                      <button
                        className="btn-small"
                        onClick={() => openImportPicker(r.name)}
                        disabled={downloadingName !== null}
                        title="Already downloaded the archive manually? Install it from the file - always works even when the source server is down"
                      >
                        Import archive
                      </button>
                    )}
                  </>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {refs.length === 0 && !isLoading && !isError && (
        <div className="corpus-empty">
          No bundled reference corpora available. Check back in a future release.
        </div>
      )}

      {statusMsg && (
        <div className={clsx("uploader-status", statusKind)} style={{ marginTop: "var(--space-2)" }}>
          {statusMsg}
        </div>
      )}

      {/* v1.2.0: hidden picker for offline archive import (full corpora) */}
      <input
        ref={importInputRef}
        type="file"
        accept=".zip,.gz,.tgz,.tar.gz"
        style={{ display: "none" }}
        onChange={onImportPicked}
        aria-hidden="true"
        tabIndex={-1}
      />

      <ConfirmDialog
        state={confirmMsg ? { msg: confirmMsg, onConfirm: confirmDeleteRef } : null}
        onClose={() => { setConfirmMsg(null); pendingDeleteRef.current = null; }}
      />
    </div>
  );
}


// ─── Document Uploader (native picker + drag-drop) ────────────────

function DocumentUploader({ cid }: { cid: string }) {
  const qc = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const isTauri = isTauriRuntime();
  const [language, setLanguage] = useState<string>("auto");
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [nativePaths, setNativePaths] = useState<string[]>([]);
  const [uploadStatus, setUploadStatus] = useState<string>("");
  // v2.0.3: per-file upload progress from the Rust side (one request per
  // file, so a 200-file / 1.6 GB corpus shows "file 12/200: report.rtf").
  const [progress, setProgress] = useState<CorpusUploadProgress | null>(null);
  // v2.0.3: per-file problems that did NOT abort the upload (skipped empty
  // files, oversize files, individual HTTP failures) shown after success.
  const [uploadIssues, setUploadIssues] = useState<string[]>([]);

  // v2.0.3 (desktop): drag-drop in the webview does not carry usable File
  // objects through FormData safely for large corpora — the Tauri drag-drop
  // event carries REAL file paths, which route through the per-file Rust
  // upload path (memory-bounded, per-file errors, progress events).
  useEffect(() => {
    if (!isTauri) return;
    let unlisten: (() => void) | null = null;
    let cancelled = false;
    (async () => {
      try {
        const { getCurrentWebview } = await import("@tauri-apps/api/webview");
        const stop = await getCurrentWebview().onDragDropEvent((event) => {
          if (event.payload.type === "drop") {
            const paths = event.payload.paths ?? [];
            if (paths.length > 0) {
              // Post-2.0.3 hardening: registration into Rust's recent-picks
              // allowlist happens natively now — a WebviewEvent::DragDrop
              // hook in run() records OS drop paths before any upload command
              // can run. The removed JS-callable registration would have let
              // any webview script add arbitrary paths to the allowlist,
              // defeating F0-1. This listener only updates UI state; the
              // sensitive-path denylist still gates every read.
              setNativePaths(paths);
              setSelectedFiles([]);
              setUploadStatus(`${paths.length} file(s) dropped. Click "Upload & Tag" to ingest.`);
            }
          }
        });
        if (cancelled) stop();
        else unlisten = stop as unknown as () => void;
      } catch {
        // older @tauri-apps/api without onDragDropEvent — HTML5 drop still works
      }
    })();
    return () => {
      cancelled = true;
      unlisten?.();
    };
  }, [isTauri]);

  // Listen to the Rust-side per-file progress while an upload runs.
  useEffect(() => {
    if (!isTauri) return;
    let unlisten: (() => void) | null = null;
    let cancelled = false;
    (async () => {
      try {
        const { listen } = await import("@tauri-apps/api/event");
        const stop = await listen<CorpusUploadProgress>(CORPUS_UPLOAD_PROGRESS_EVENT, (e) => {
          setProgress(e.payload);
        });
        if (cancelled) stop();
        else unlisten = stop as unknown as () => void;
      } catch {
        // events unavailable — the upload still works, just without progress
      }
    })();
    return () => {
      cancelled = true;
      unlisten?.();
    };
  }, [isTauri]);

  const upload = useMutation({
    mutationFn: async () => {
      const lang = language === "auto" ? undefined : language;
      if (isTauri && nativePaths.length > 0) {
        // v2.0.3: per-file Rust upload with progress + isolated errors
        return await nativeUploadCorpusFilesDetailed(cid, nativePaths, lang);
      } else {
        const docs = await api.uploadDocuments(cid, selectedFiles, lang);
        return { docs, uploaded: docs.length, selected: docs.length, errors: [], skipped: [] };
      }
    },
    onSuccess: (detail) => {
      qc.invalidateQueries({ queryKey: ["documents", cid] });
      qc.invalidateQueries({ queryKey: ["corpora"] });
      qc.invalidateQueries({ queryKey: ["corpus", cid] });
      const issues = [...detail.errors, ...detail.skipped];
      setUploadIssues(issues);
      setUploadStatus(
        `✓ ${detail.uploaded} file(s) ingested, cleaned, tagged, and parsed`
        + (detail.selected - detail.uploaded - issues.length > 0
          ? ` (${detail.selected - detail.uploaded} total)`
          : ""),
      );
      setSelectedFiles([]);
      setNativePaths([]);
      setProgress(null);
      setTimeout(() => setUploadStatus(""), 8000);
    },
    onError: (e: Error) => {
      setUploadIssues([]);
      setProgress(null);
      setUploadStatus(`✗ Upload failed: ${e.message}`);
    },
  });

  const openFilePicker = () => {
    // v2.0.3 (desktop): the dropzone opens the NATIVE picker in the desktop
    // app, so every corpus upload goes through the per-file Rust path. In
    // Tauri the HTML <input type="file"> would silently fall into the
    // plugin-http FormData path — the one that produced
    // "RangeError: Invalid array length" on large bodies before the 2.10 fix.
    if (isTauri) {
      browseNative();
      return;
    }
    fileInputRef.current?.click();
  };

  const browseNative = async () => {
    try {
      const result = await nativePickCorpusFiles();
      if (result.ok && result.paths.length > 0) {
        setNativePaths(result.paths);
        setSelectedFiles([]);
        setUploadStatus(`${result.paths.length} file(s) selected. Click "Upload & Tag" to ingest.`);
      }
    } catch (e: any) {
      setUploadStatus(`File picker failed: ${e?.message || String(e)}`);
    }
  };

  // post-2.0.4: "upload all files from folders and subfolders at once" — the
  // native folder picker walks the tree in Rust and returns every supported
  // file (subfolders included), which then flows through the same per-file
  // upload path (progress events, 50 MB cap, per-file errors).
  const browseNativeFolder = async () => {
    try {
      const result = await nativePickCorpusFolder();
      if (result.ok && result.paths.length > 0) {
        setNativePaths(result.paths);
        setSelectedFiles([]);
        setUploadStatus(
          `${result.count} file(s) found in folder (subfolders included). Click "Upload & Tag" to ingest.`,
        );
      } else if (result.message) {
        setUploadStatus(result.message);
      }
    } catch (e: any) {
      setUploadStatus(`Folder picker failed: ${e?.message || String(e)}`);
    }
  };

  const onInputChange = (files: FileList | null) => {
    const arr = Array.from(files ?? []);
    if (arr.length > 0) {
      setSelectedFiles(arr);
      setNativePaths([]);
      setUploadStatus(`${arr.length} file(s) selected. Click "Upload & Tag" to ingest.`);
    }
  };

  // v2.0.3: "Convert to low-size format" — RTF markup is 5-15x the size of
  // its text and single RTF files can exceed the engine's 50 MB per-file
  // ingest cap. Conversion runs locally in the desktop shell (Rust), writes
  // UTF-8 .txt files next to the originals, and re-selects them for upload.
  const rtfPaths = nativePaths.filter((p) => p.toLowerCase().endsWith(".rtf"));
  const [converting, setConverting] = useState(false);
  const doConvert = async () => {
    if (rtfPaths.length === 0 || converting) return;
    setConverting(true);
    try {
      const result = await nativeConvertCorpusFiles(rtfPaths);
      const saved =
        result.bytes_in > 0
          ? ` (${(result.bytes_in / 1024 / 1024).toFixed(1)} MB → ${(result.bytes_out / 1024 / 1024).toFixed(1)} MB)`
          : "";
      const other = nativePaths.filter((p) => !p.toLowerCase().endsWith(".rtf"));
      const nextPaths = [...result.converted_paths, ...other];
      setNativePaths(nextPaths);
      const msgs: string[] = [];
      if (result.converted.length > 0) {
        msgs.push(`✓ Converted ${result.converted.length} RTF file(s) to TXT${saved} — now selected for upload.`);
      }
      for (const s of result.skipped) msgs.push(`Skipped: ${s}`);
      for (const e of result.errors) msgs.push(`Error: ${e}`);
      // v2.0.6: surface encoding diagnostics next to the success message.
      for (const w of result.warnings ?? []) msgs.push(`Warning: ${w}`);
      setUploadStatus(msgs.join(" "));
    } catch (e: any) {
      setUploadStatus(`✗ Conversion failed: ${e?.message || String(e)}`);
    } finally {
      setConverting(false);
    }
  };

  const doUpload = () => {
    if (selectedFiles.length === 0 && nativePaths.length === 0) return;
    upload.mutate();
  };

  const hasFiles = selectedFiles.length > 0 || nativePaths.length > 0;
  const fileCount = Math.max(selectedFiles.length, nativePaths.length);
  const isUploading = upload.isPending;

  return (
    <div className="document-uploader">
      <div className="uploader-header">
        <h3 className="uploader-title">Upload Corpus Files</h3>
        <div className="uploader-lang-select">
          <label className="uploader-lang-label">Language:</label>
          <select value={language} onChange={(e) => setLanguage(e.target.value)} className="uploader-lang-dropdown">
            <option value="auto">Auto-detect</option>
            <option value="en">English</option>
            <option value="ar">Arabic</option>
            <option value="fr">French</option>
            <option value="de">German</option>
            <option value="es">Spanish</option>
            <option value="zh">Chinese</option>
            <option value="ur">Urdu</option>
            <option value="hi">Hindi</option>
            <option value="fa">Farsi (Persian)</option>
          </select>
        </div>
      </div>

      <div
        className="dropzone"
        onClick={openFilePicker}
        onDragOver={(e) => { e.preventDefault(); e.currentTarget.classList.add("drag-over"); }}
        onDragLeave={(e) => e.currentTarget.classList.remove("drag-over")}
        onDrop={(e) => {
          e.preventDefault();
          e.currentTarget.classList.remove("drag-over");
          // v2.0.3 (desktop): real drag-drop arrives via the Tauri
          // onDragDropEvent listener (native paths, robust Rust upload).
          // This HTML5 handler only handles browser mode.
          if (!isTauri) onInputChange(e.dataTransfer.files);
        }}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openFilePicker(); } }}
      >
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept={SUPPORTED_FORMATS}
          onChange={(e) => onInputChange(e.target.files)}
          style={{ position: "absolute", width: 0, height: 0, opacity: 0, pointerEvents: "none" }}
          aria-hidden="true"
        />
        <div className="dropzone-icon">{"\u2191"}</div>
        <div className="dropzone-label">Drop files here or click to upload</div>
        <div className="dropzone-formats">{FORMAT_LABELS}</div>
      </div>

      {isTauri && (
        <button
          className="btn-secondary"
          onClick={() => void browseNativeFolder()}
          disabled={isUploading}
          style={{ marginTop: "var(--space-2)" }}
          title="Pick a folder — every supported file in it and its subfolders is uploaded"
        >
          {"\u25CF"} Browse folder... (subfolders included)
        </button>
      )}

      {isTauri && rtfPaths.length > 0 && (
        <div className="uploader-native-picker" style={{ display: "flex", alignItems: "center", gap: "var(--space-2)" }}>
          <button
            className="btn-secondary uploader-browse-btn"
            onClick={() => void doConvert()}
            disabled={converting || isUploading}
            title="Strip RTF markup into plain UTF-8 .txt files next to the originals. RTF is 5-15x larger than its text, and single RTF files over 50 MB cannot be ingested — converting first shrinks the corpus and avoids the per-file limit. Arabic RTF is converted faithfully (cp1256)."
          >
            {"\u25CF"} {converting ? "Converting..." : `Convert ${rtfPaths.length} RTF file(s) → TXT (recommended)`}
          </button>
        </div>
      )}

      {hasFiles && (
        <div className="uploader-file-list">
          <div className="uploader-file-list-header">
            <strong>{fileCount} file(s) selected</strong>
            <button className="btn-small" onClick={() => { setSelectedFiles([]); setNativePaths([]); }}>Clear</button>
          </div>
          <ul className="uploader-file-items">
            {selectedFiles.slice(0, 10).map((f, i) => (
              <li key={i} className="uploader-file-item">
                <span className="uploader-file-name">{f.name}</span>
                <span className="uploader-file-size">{(f.size / 1024).toFixed(1)} KB</span>
              </li>
            ))}
            {nativePaths.slice(0, 10).map((p, i) => (
              <li key={`np-${i}`} className="uploader-file-item">
                <span className="uploader-file-name">{p.split(/[/\\]/).pop() ?? p}</span>
                <span className="uploader-file-size">native</span>
              </li>
            ))}
            {fileCount > 10 && (
              <li className="uploader-file-item uploader-file-more">
                ...and {fileCount - 10} more
              </li>
            )}
          </ul>
          <div className="uploader-actions">
            <button
              className="btn-primary"
              onClick={doUpload}
              disabled={isUploading}
            >
              {isUploading ? "Uploading & processing..." : "Upload & Tag"}
            </button>
          </div>
          {/* v2.0.3: per-file progress — the engine tags+parses each file
              synchronously, so a large corpus legitimately takes a while. */}
          {isUploading && progress && progress.total > 1 && (
            <div className="uploader-status info" role="status">
              Uploading {Math.min(progress.done + 1, progress.total)}/{progress.total}: {progress.current_file || "…"}
            </div>
          )}
        </div>
      )}

      {uploadStatus && (
        <div className={clsx("uploader-status", upload.isError ? "error" : upload.isSuccess ? "success" : "info")}>
          {uploadStatus}
        </div>
      )}

      {/* v2.0.3: per-file problems that did NOT abort the whole upload */}
      {uploadIssues.length > 0 && (
        <div className="uploader-status error" role="alert" style={{ whiteSpace: "pre-wrap" }}>
          {uploadIssues.join("\n")}
        </div>
      )}

      <div className="uploader-pipeline-info">
        <strong>Auto-pipeline:</strong> Upload → Format detection → Encoding detection →
        Text cleaning (whitespace + BOM + zero-width) → Tokenization →
        POS tagging → Lemmatization → Dependency parsing → Sentence segmentation
      </div>
    </div>
  );
}


// ─── Document List ────────────────────────────────────────────────

function DocumentList({ cid }: { cid: string }) {
  const qc = useQueryClient();
  // v2.0.13-rc1 (D-UI): the manager needs the project (schema) and stays
  // teacher-facing — students keep the read-only list (rule 10).
  const activeProjectId = useApp((s) => s.activeProjectId);
  const studentClient = useUI((s) => s.studentClient);
  const lang = useUI((s) => s.lang);
  const docs = useQuery({
    queryKey: ["documents", cid],
    queryFn: () => api.listDocuments(cid),
    refetchInterval: 3_000,
  });
  // v1.0.7: corpus stats power the compile gate ("compiled successfully before
  // moving on") - token_count === 0 means the pipeline has not produced an
  // annotation yet (or compilation failed outright).
  const corpus = useQuery({
    queryKey: ["corpus", cid],
    queryFn: () => api.getCorpus(cid),
  });
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [recompiling, setRecompiling] = useState(false);
  const [status, setStatus] = useState<{ kind: "success" | "error" | "info"; msg: string } | null>(null);
  // v0.1.19: confirm dialog state (replaces window.confirm)
  const [confirmState, setConfirmState] = useState<{ msg: string; onConfirm: () => void } | null>(null);
  const pendingDelete = useRef<{ did: string; filename: string } | null>(null);
  // v0.1.19: metadata editing state
  const [editingMetaId, setEditingMetaId] = useState<string | null>(null);
  const [metaForm, setMetaForm] = useState<{ genre: string; register: string; year: string }>({ genre: "", register: "", year: "" });
  // v0.1.19: subcorpus state
  const [showSubcorpusForm, setShowSubcorpusForm] = useState(false);
  const [subcorpusForm, setSubcorpusForm] = useState({ name: "", description: "", genre: "", register: "", yearMin: "", yearMax: "" });
  // v1.0.7: bulk (all-files) genre/register tagging + compile gate state
  const [showBulkTag, setShowBulkTag] = useState(false);
  const [bulkForm, setBulkForm] = useState({ genre: "", register: "", year: "" });
  const [bulkTagging, setBulkTagging] = useState(false);
  // v2.0.13-rc1 (D-UI4): metadata manager toggle + the "(uncategorised)"
  // missing-field filter coming from the coverage panel (D-UI4).
  const [showMetaManager, setShowMetaManager] = useState(false);
  const [metaMissingFilter, setMetaMissingFilter] = useState<string | null>(null);
  const [needsRecompile, setNeedsRecompile] = useState(false);
  const [lastCompile, setLastCompile] = useState<{ ok: boolean; msg: string } | null>(null);
  const subcorpora = useQuery({
    queryKey: ["subcorpora", cid],
    queryFn: () => api.listSubcorpora(cid),
  });

  const showStatus = (msg: string, kind: "success" | "error" | "info" = "info") => {
    setStatus({ kind, msg });
    if (msg) setTimeout(() => setStatus(null), 6000);
  };

  const handleDelete = (did: string, filename: string) => {
    // v0.1.19: replaced window.confirm() with ConfirmDialog (fixes ACL error)
    pendingDelete.current = { did, filename };
    setConfirmState({
      msg: `Delete "${filename}"? This removes it from the corpus and recomputes stats.`,
      onConfirm: async () => {
        const pending = pendingDelete.current;
        if (!pending) return;
        setDeletingId(pending.did);
        try {
          const result = await api.deleteDocument(cid, pending.did);
          showStatus(`✓ Deleted "${pending.filename}". ${result.remaining_documents} document(s) remaining.`, "success");
          qc.invalidateQueries({ queryKey: ["documents", cid] });
          qc.invalidateQueries({ queryKey: ["corpora"] });
          qc.invalidateQueries({ queryKey: ["corpus", cid] });
        } catch (e: any) {
          showStatus(`✗ Delete failed: ${e?.message || String(e)}`, "error");
        } finally {
          setDeletingId(null);
          pendingDelete.current = null;
        }
      },
    });
  };

  const handleRecompile = async () => {
    setRecompiling(true);
    setNeedsRecompile(false);
    showStatus("Recompiling corpus (re-running tagger, lemmatizer, parser and compile step)...", "info");
    try {
      const result = await api.recompileCorpus(cid);
      if (result.success && result.degraded) {
        // v1.2.12: the recompile ran, but the NLP model is STILL unavailable —
        // tokens were stored with pos='X'. Tell the user plainly instead of
        // claiming success.
        setLastCompile({
          ok: false,
          msg: `Compiled ${result.recompiled}/${result.total_documents} documents, but the NLP model is still unavailable — tokens have NO POS/lemma. Install or repair the model, then recompile again.`,
        });
        showStatus("✗ Compiled but DEGRADED — the NLP model is still missing; POS/lemma analyses stay empty.", "error");
      } else if (result.success) {
        setLastCompile({
          ok: true,
          msg: `Compiled successfully - ${result.recompiled}/${result.total_documents} documents, ${result.token_count.toLocaleString()} tokens, ${result.type_count.toLocaleString()} types. The corpus is ready for analysis.`,
        });
        showStatus(`✓ Compiled ${result.recompiled}/${result.total_documents} documents. ${result.token_count} tokens, ${result.type_count} types.`, "success");
      } else {
        setLastCompile({
          ok: false,
          msg: `Compilation finished WITH FAILURES - ${result.recompiled}/${result.total_documents} documents recompiled. Fix the failing files and recompile before analysing.`,
        });
        showStatus(`✗ Compile incomplete: only ${result.recompiled}/${result.total_documents} documents recompiled.`, "error");
      }
      qc.invalidateQueries({ queryKey: ["corpora"] });
      qc.invalidateQueries({ queryKey: ["corpus", cid] });
    } catch (e: any) {
      setLastCompile({ ok: false, msg: `Compilation failed: ${e?.message || String(e)}` });
      showStatus(`✗ Recompile failed: ${e?.message || String(e)}`, "error");
    } finally {
      setRecompiling(false);
    }
  };
  // v1.0.7: bulk (all-files) genre/register/year tagging.
  const handleBulkTag = async () => {
    const meta: Record<string, string> = {};
    if (bulkForm.genre.trim()) meta.genre = bulkForm.genre.trim();
    if (bulkForm.register.trim()) meta.register = bulkForm.register.trim();
    if (bulkForm.year.trim()) meta.year = bulkForm.year.trim();
    if (Object.keys(meta).length === 0) {
      showStatus("Enter a genre and/or register to apply to all files.", "error");
      return;
    }
    setBulkTagging(true);
    try {
      const res = await api.updateAllDocumentsMeta(cid, meta);
      showStatus(`✓ Applied ${Object.keys(meta).join(" + ")} to ${res.updated} file(s). Now recompile to apply the tags to the pipeline.`, "success");
      setNeedsRecompile(true);
      setShowBulkTag(false);
      setBulkForm({ genre: "", register: "", year: "" });
      qc.invalidateQueries({ queryKey: ["documents", cid] });
    } catch (e: any) {
      showStatus(`✗ Bulk tagging failed: ${e?.message || String(e)}`, "error");
    } finally {
      setBulkTagging(false);
    }
  };

  // v0.1.19: metadata editing
  const handleEditMeta = (doc: any) => {
    setEditingMetaId(doc.id);
    setMetaForm({
      genre: doc.meta?.genre || "",
      register: doc.meta?.register || "",
      year: doc.meta?.year || "",
    });
  };

  const handleSaveMeta = async (did: string) => {
    try {
      const meta: Record<string, string> = {};
      if (metaForm.genre) meta.genre = metaForm.genre;
      if (metaForm.register) meta.register = metaForm.register;
      if (metaForm.year) meta.year = metaForm.year;
      await api.updateDocumentMeta(cid, did, meta);
      showStatus("✓ Metadata updated.", "success");
      qc.invalidateQueries({ queryKey: ["documents", cid] });
      setEditingMetaId(null);
    } catch (e: any) {
      showStatus(`✗ Failed: ${e?.message || String(e)}`, "error");
    }
  };

  // v0.1.19: subcorpus creation
  const handleCreateSubcorpus = async () => {
    const filter: Record<string, unknown> = {};
    if (subcorpusForm.genre) filter.genre = subcorpusForm.genre;
    if (subcorpusForm.register) filter.register = subcorpusForm.register;
    if (subcorpusForm.yearMin) filter.year_min = parseInt(subcorpusForm.yearMin);
    if (subcorpusForm.yearMax) filter.year_max = parseInt(subcorpusForm.yearMax);
    try {
      await api.createSubcorpus(cid, subcorpusForm.name, filter, subcorpusForm.description);
      showStatus(`✓ Subcorpus "${subcorpusForm.name}" created.`, "success");
      qc.invalidateQueries({ queryKey: ["subcorpora", cid] });
      setShowSubcorpusForm(false);
      setSubcorpusForm({ name: "", description: "", genre: "", register: "", yearMin: "", yearMax: "" });
    } catch (e: any) {
      showStatus(`✗ Failed: ${e?.message || String(e)}`, "error");
    }
  };

  const handleDeleteSubcorpus = async (sid: string, name: string) => {
    setConfirmState({
      msg: `Delete subcorpus "${name}"? This does NOT delete the documents.`,
      onConfirm: async () => {
        try {
          await api.deleteSubcorpus(cid, sid);
          showStatus(`✓ Deleted subcorpus "${name}".`, "info");
          qc.invalidateQueries({ queryKey: ["subcorpora", cid] });
        } catch (e: any) {
          showStatus(`✗ Failed: ${e?.message || String(e)}`, "error");
        }
      },
    });
  };

  const docCount = docs.data?.length ?? 0;
  const compiledTokens = ((corpus.data?.stats as Record<string, number> | undefined)?.token_count as number) ?? 0;
  // v1.0.7 compile gate - three states:
  //   notCompiled : documents exist but the pipeline never produced tokens
  //   staleMeta   : bulk/per-file metadata changed after the last compile
  //   compiled    : token_count > 0 and no pending metadata changes
  const notCompiled = docCount > 0 && compiledTokens === 0 && !lastCompile?.ok;
  const compiled = docCount > 0 && compiledTokens > 0 && !needsRecompile && lastCompile?.ok !== false;
  // v1.2.12: the corpus was tagged by a DEGRADED pipeline (the NLP model was
  // unavailable at ingestion) — every token carries pos='X', so POS-based
  // analyses (KWIC by POS, POS distributions, lemmatized search) return
  // nothing. Surface it persistently until a real (non-degraded) recompile.
  const taggingDegraded = corpus.data?.tagging_degraded === true;

  return (
    <div className="document-list-section">
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "var(--space-2)" }}>
        <h3 className="document-list-title">Documents ({docCount})</h3>
        <div style={{ display: "flex", gap: "var(--space-2)", flexWrap: "wrap" }}>
          {docCount > 0 && (
            <button
              className="btn-small"
              onClick={() => setShowBulkTag(!showBulkTag)}
              title="Apply the same genre / register / year to ALL files at once (corpus-construction workflow)"
            >
              ✎ Tag All Files
            </button>
          )}
          {docCount > 0 && (
            <button
              className="btn-small"
              onClick={() => setShowSubcorpusForm(!showSubcorpusForm)}
              title="Create a subcorpus (saved filter) for register-matched analysis"
            >
              + Subcorpus
            </button>
          )}
          {/* v2.0.13-rc1 (D-UI1/2/4): the metadata manager — schema, coverage,
              import wizard, exports. Teacher-facing (reads are student-safe,
              writes are not offered here at all). */}
          {docCount > 0 && (
            <button
              className={clsx("btn-small", showMetaManager ? "btn-primary" : "")}
              onClick={() => setShowMetaManager(!showMetaManager)}
              title="Schema, coverage, sidecar import and metadata exports"
            >
              # Metadata
            </button>
          )}
          {docCount > 0 && (
            <button
              className={clsx("btn-small", notCompiled || needsRecompile ? "btn-primary" : "")}
              onClick={handleRecompile}
              disabled={recompiling}
              title="Run the full pipeline on all documents: cleaning → tokenization → POS tagging → lemmatization → dependency parsing → compile"
            >
              {recompiling ? "Compiling…" : notCompiled ? "⚙ Compile Corpus" : "↻ Recompile"}
            </button>
          )}
        </div>
      </div>

      {/* v1.2.12: degraded-tagging banner — this corpus has no POS/lemma.
          Kept visible while tagging_degraded is true (a successful real
          recompile clears the flag on the server and refetches). */}
      {docCount > 0 && taggingDegraded && (
        <div role="alert" className="uploader-status error" style={{ marginBottom: "var(--space-2)" }}>
          ⚠ This corpus was tagged WITHOUT the NLP model — tokens have no POS or lemma, so POS-based analyses (KWIC by POS, POS distributions) find nothing. Install or repair the model, then click <strong>↻ Recompile</strong> to re-tag every document.
        </div>
      )}

      {/* v1.0.7: compile gate banner - the corpus must compile successfully
          before the user moves on to analysis. */}
      {docCount > 0 && (notCompiled || needsRecompile || lastCompile) && (
        <div
          role="status"
          className={clsx(
            "uploader-status",
            lastCompile ? (lastCompile.ok ? "success" : "error") : needsRecompile ? "info" : "error",
          )}
          style={{ marginBottom: "var(--space-2)" }}
        >
          {lastCompile ? (
            lastCompile.msg
          ) : notCompiled ? (
            <>⚠ Corpus is not compiled yet - click <strong>⚙ Compile Corpus</strong> to run the annotation pipeline (tokenize → tag → lemmatize → parse) before analysis.</>
          ) : (
            <>ℹ Tags changed - click <strong>↻ Recompile</strong> so the new genre/register classification is applied to the compiled corpus.</>
          )}
        </div>
      )}
      {compiled && !lastCompile && docCount > 0 && (
        <div className="uploader-status success" role="status" style={{ marginBottom: "var(--space-2)" }}>
          ✓ Corpus compiled - {compiledTokens.toLocaleString()} tokens ready for analysis.
        </div>
      )}

      {status && (
        <div className={clsx("uploader-status", status.kind)} style={{ marginBottom: "var(--space-2)" }}>
          {status.msg}
        </div>
      )}

      {/* v2.0.13-rc1 (D-UI1/D-UI2/D-UI4): the metadata manager — schema
          table + add field, coverage bars, sidecar import wizard, exports. */}
      {!studentClient && showMetaManager && docCount > 0 && (
        <MetadataManager
          lang={lang}
          projectId={activeProjectId}
          corpusId={cid}
          onFilterMissing={(field) => setMetaMissingFilter(field)}
        />
      )}

      {/* v1.0.7: bulk (all-files) tagging form */}
      {showBulkTag && docCount > 0 && (
        <div style={{
          marginBottom: "var(--space-2)", padding: "var(--space-3)",
          background: "var(--bg-subtle)", borderRadius: "var(--radius-sm)",
          border: "1px solid var(--border)", fontSize: "13px",
        }}>
          <strong>Tag All Files ({docCount})</strong>
          <p style={{ fontSize: "12px", color: "var(--text-muted)", margin: "4px 0 8px" }}>
            Apply the same metadata to every file in the corpus, then recompile.
            Leave a field empty to keep each file's existing value.
          </p>
          {/* v2.0.13-rc1 (D-UI3, Sketch-Engine-style consistency): previously
              used genre/register values are suggested on input so tagging
              stays consistent — case-sensitive keys, suggested values. */}
          <datalist id="cm-bulk-genre-suggestions">
            {Array.from(new Set(docs.data?.map((d) => String((d.meta || {}).genre ?? "")).filter((v) => v && v !== "undefined"))).map((v) => (
              <option key={v} value={v} />
            ))}
          </datalist>
          <datalist id="cm-bulk-register-suggestions">
            {Array.from(new Set(docs.data?.map((d) => String((d.meta || {}).register ?? "")).filter((v) => v && v !== "undefined"))).map((v) => (
              <option key={v} value={v} />
            ))}
          </datalist>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr auto", gap: "var(--space-2)", marginBottom: "var(--space-2)" }}>
            <input placeholder="Genre (e.g. news)" list="cm-bulk-genre-suggestions" value={bulkForm.genre} onChange={(e) => setBulkForm({ ...bulkForm, genre: e.target.value })} style={{ fontSize: "13px" }} />
            <input placeholder="Register (e.g. academic)" list="cm-bulk-register-suggestions" value={bulkForm.register} onChange={(e) => setBulkForm({ ...bulkForm, register: e.target.value })} style={{ fontSize: "13px" }} />
            <input placeholder="Year (e.g. 2024)" value={bulkForm.year} onChange={(e) => setBulkForm({ ...bulkForm, year: e.target.value })} style={{ fontSize: "13px" }} />
            <button className="btn-small btn-primary" onClick={handleBulkTag} disabled={bulkTagging}>
              {bulkTagging ? "Applying…" : `Apply to all ${docCount}`}
            </button>
          </div>
          <button className="btn-small" onClick={() => setShowBulkTag(false)}>Cancel</button>
        </div>
      )}

      {/* v0.1.19: Subcorpus list */}
      {subcorpora.data && subcorpora.data.length > 0 && (
        <div style={{ marginBottom: "var(--space-2)", display: "flex", gap: "var(--space-2)", flexWrap: "wrap" }}>
          <span style={{ fontSize: "12px", color: "var(--text-muted)", alignSelf: "center" }}>Subcorpora:</span>
          {subcorpora.data.map((sc) => (
            <span key={sc.id} style={{
              display: "inline-flex", alignItems: "center", gap: "4px",
              background: "var(--bg-subtle)", border: "1px solid var(--border)",
              borderRadius: "12px", padding: "2px 8px", fontSize: "12px",
            }}>
              {sc.name}
              <button
                onClick={() => handleDeleteSubcorpus(sc.id, sc.name)}
                style={{ background: "none", border: "none", color: "var(--danger)", cursor: "pointer", fontSize: "12px", padding: "0" }}
                title="Delete subcorpus"
              >✕</button>
            </span>
          ))}
        </div>
      )}

      {/* v0.1.19: Subcorpus creation form */}
      {showSubcorpusForm && (
        <div style={{
          marginBottom: "var(--space-2)", padding: "var(--space-3)",
          background: "var(--bg-subtle)", borderRadius: "var(--radius-sm)",
          border: "1px solid var(--border)", fontSize: "13px",
        }}>
          <strong>Create Subcorpus</strong>
          <p style={{ fontSize: "12px", color: "var(--text-muted)", margin: "4px 0 8px" }}>
            A subcorpus is a saved filter over document metadata. Only documents matching the filter will be included in analyses that use this subcorpus.
          </p>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr 1fr", gap: "var(--space-2)", marginBottom: "var(--space-2)" }}>
            <input placeholder="Name (e.g. News only)" value={subcorpusForm.name} onChange={(e) => setSubcorpusForm({...subcorpusForm, name: e.target.value})} style={{ fontSize: "13px" }} />
            <input placeholder="Genre (e.g. news)" value={subcorpusForm.genre} onChange={(e) => setSubcorpusForm({...subcorpusForm, genre: e.target.value})} style={{ fontSize: "13px" }} />
            <input placeholder="Register (e.g. academic)" value={subcorpusForm.register} onChange={(e) => setSubcorpusForm({...subcorpusForm, register: e.target.value})} style={{ fontSize: "13px" }} />
            <input placeholder="Year range (e.g. 2010-2020)" value={subcorpusForm.yearMin} onChange={(e) => setSubcorpusForm({...subcorpusForm, yearMin: e.target.value})} style={{ fontSize: "13px" }} />
          </div>
          <div style={{ display: "flex", gap: "var(--space-2)" }}>
            <button className="btn-small btn-primary" onClick={handleCreateSubcorpus} disabled={!subcorpusForm.name.trim()}>Create</button>
            <button className="btn-small" onClick={() => setShowSubcorpusForm(false)}>Cancel</button>
          </div>
        </div>
      )}

      {docs.data && docs.data.length > 0 ? (
        <table className="document-table" style={{ width: "100%", borderCollapse: "collapse", fontSize: "13px" }}>
          <thead>
            <tr style={{ textAlign: "left", borderBottom: "1px solid var(--border)" }}>
              <th style={{ padding: "var(--space-2)", fontWeight: 600 }}>Filename</th>
              <th style={{ padding: "var(--space-2)", fontWeight: 600 }}>Format</th>
              <th style={{ padding: "var(--space-2)", fontWeight: 600 }}>Genre</th>
              <th style={{ padding: "var(--space-2)", fontWeight: 600 }}>Register</th>
              <th style={{ padding: "var(--space-2)", fontWeight: 600 }}>Size</th>
              <th style={{ padding: "var(--space-2)", fontWeight: 600 }}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {docs.data
              // v2.0.13-rc1 (D-UI4): clicking an "(uncategorised)" count in the
              // coverage panel filters the table to the documents MISSING that
              // field — the missing-value discipline made navigable.
              .filter((d) => {
                if (!metaMissingFilter) return true;
                const v = (d.meta || {})[metaMissingFilter];
                return v === undefined || v === null || v === "";
              })
              .map((d) => (
              <tr key={d.id} style={{ borderBottom: "1px solid var(--border)" }}>
                <td style={{ padding: "var(--space-2)", fontWeight: 500 }}>{d.filename}</td>
                <td style={{ padding: "var(--space-2)", color: "var(--text-muted)" }}>{d.format}</td>
                {editingMetaId === d.id ? (
                  <>
                    <td style={{ padding: "var(--space-2)" }}>
                      <input value={metaForm.genre} onChange={(e) => setMetaForm({...metaForm, genre: e.target.value})} placeholder="genre" style={{ fontSize: "12px", width: "80px", padding: "2px 4px" }} />
                    </td>
                    <td style={{ padding: "var(--space-2)" }}>
                      <input value={metaForm.register} onChange={(e) => setMetaForm({...metaForm, register: e.target.value})} placeholder="register" style={{ fontSize: "12px", width: "80px", padding: "2px 4px" }} />
                    </td>
                  </>
                ) : (
                  <>
                    <td style={{ padding: "var(--space-2)", color: "var(--text-muted)" }}>{(d.meta as any)?.genre || "-"}</td>
                    <td style={{ padding: "var(--space-2)", color: "var(--text-muted)" }}>{(d.meta as any)?.register || "-"}</td>
                  </>
                )}
                <td style={{ padding: "var(--space-2)", color: "var(--text-muted)" }}>{(d.raw_size_bytes / 1024).toFixed(1)} KB</td>
                <td style={{ padding: "var(--space-2)" }}>
                  <div style={{ display: "flex", gap: "4px" }}>
                    {editingMetaId === d.id ? (
                      <>
                        <button className="btn-small" onClick={() => handleSaveMeta(d.id)} style={{ fontSize: "12px", padding: "2px 6px" }}>Save</button>
                        <button className="btn-small" onClick={() => setEditingMetaId(null)} style={{ fontSize: "12px", padding: "2px 6px" }}>Cancel</button>
                      </>
                    ) : (
                      <>
                        <button className="btn-small" onClick={() => handleEditMeta(d)} style={{ fontSize: "12px", padding: "2px 6px" }} title="Edit metadata (genre, register, year)">✎ Tag</button>
                        <button
                          className="btn-small"
                          onClick={() => handleDelete(d.id, d.filename)}
                          disabled={deletingId === d.id}
                          style={{ background: "var(--danger)", fontSize: "12px", padding: "2px 6px" }}
                          title="Remove this file from the corpus"
                        >
                          {deletingId === d.id ? "…" : "✕"}
                        </button>
                      </>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="corpus-empty">No documents yet. Upload files to start the annotation pipeline.</div>
      )}

      <ConfirmDialog
        state={confirmState}
        onClose={() => { setConfirmState(null); pendingDelete.current = null; }}
      />
    </div>
  );
}


// ─── Reference Upload ─────────────────────────────────────────────

/**
 * v1.0.7: machine-aware size guidance for reference-corpus uploads.
 *
 * Hard limit: the engine rejects any single file above 50 MB (HTTP 413,
 * enforced in POST /corpora/{cid}/documents). Beyond that, the practical
 * budget scales with the machine: spaCy tagging+parsing is CPU-bound
 * (~5-15k tokens/s per core) and the annotation run holds one document
 * in memory at a time, so RAM bounds a comfortable TOTAL corpus size.
 * navigator.deviceMemory (Chromium/WebView2) gives a coarse RAM bucket;
 * fall back to an 8 GB baseline when unavailable.
 */
function referenceSizeGuidance(): { perFileMb: number; memGB: number; cores: number; recTokens: number } {
  const nav = navigator as Navigator & { deviceMemory?: number };
  const memGB = nav.deviceMemory && nav.deviceMemory >= 1 ? Math.min(nav.deviceMemory, 16) : 8;
  const cores = navigator.hardwareConcurrency || 4;
  const recTokens = Math.round(memGB * 250_000); // conservative: 250k tokens per GB of RAM
  return { perFileMb: 50, memGB, cores, recTokens };
}

function ReferenceUpload() {
  const setActive = useApp((s) => s.setReferenceCorpus);
  const activeProjectId = useApp((s) => s.activeProjectId);
  const activeReferenceId = useApp((s) => s.referenceCorpusId);
  const qc = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const isTauri = isTauriRuntime();
  const [showNewCorpus, setShowNewCorpus] = useState(false);
  const [newCorpusName, setNewCorpusName] = useState("");
  const [newCorpusLang, setNewCorpusLang] = useState("en");
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [nativePaths, setNativePaths] = useState<string[]>([]);
  const [statusMsg, setStatusMsg] = useState("");

  const ACCEPT = SUPPORTED_FORMATS;

  const corpora = useQuery({
    queryKey: ["corpora", activeProjectId],
    queryFn: () => activeProjectId ? api.listCorpora(activeProjectId) : Promise.resolve([]),
    enabled: !!activeProjectId,
  });


  const createAndUpload = useMutation({
    mutationFn: async ({ name, lang }: { name: string; lang: string }) => {
      if (!activeProjectId) throw new Error("No active project");
      const corpus = await api.createCorpus(activeProjectId, name, lang);
      let issues: string[] = [];
      if (nativePaths.length > 0) {
        // v2.0.3: per-file Rust upload — surface skipped/failed files
        const detail = await nativeUploadCorpusFilesDetailed(corpus.id, nativePaths, lang);
        issues = [...detail.errors, ...detail.skipped];
      } else if (selectedFiles.length > 0) {
        await api.uploadDocuments(corpus.id, selectedFiles, lang);
      }
      return { corpus, issues };
    },
    onSuccess: ({ corpus, issues }) => {
      setActive(corpus.id);
      qc.invalidateQueries({ queryKey: ["corpora"] });
      setShowNewCorpus(false);
      setNewCorpusName("");
      setSelectedFiles([]);
      setNativePaths([]);
      setStatusMsg(
        `Created "${corpus.name}" and uploaded successfully`
        + (issues.length > 0 ? ` — ${issues.length} file(s) need attention: ${issues.join("; ")}` : ""),
      );
      setTimeout(() => setStatusMsg(""), issues.length > 0 ? 15000 : 5000);
    },
    onError: (e: Error) => setStatusMsg(`Upload failed: ${e.message}`),
  });

  const uploadToSelected = useMutation({
    mutationFn: async ({ cid }: { cid: string }) => {
      if (nativePaths.length > 0) {
        // v2.0.3: per-file Rust upload — surface skipped/failed files
        const detail = await nativeUploadCorpusFilesDetailed(cid, nativePaths);
        return [...detail.errors, ...detail.skipped];
      } else if (selectedFiles.length > 0) {
        await api.uploadDocuments(cid, selectedFiles);
      }
      return [] as string[];
    },
    onSuccess: (issues: string[]) => {
      qc.invalidateQueries({ queryKey: ["corpora"] });
      setSelectedFiles([]);
      setNativePaths([]);
      setStatusMsg(
        "Uploaded successfully"
        + (issues.length > 0 ? ` — ${issues.length} file(s) need attention: ${issues.join("; ")}` : ""),
      );
      setTimeout(() => setStatusMsg(""), issues.length > 0 ? 15000 : 5000);
    },
    onError: (e: Error) => setStatusMsg(`Upload failed: ${e.message}`),
  });

  const onUploadFiles = (files: File[]) => {
    if (files.length === 0) return;
    setSelectedFiles(files);
    setNativePaths([]);
    setStatusMsg(`${files.length} file(s) ready. Click "Upload & Tag" to ingest.`);
  };

  const doUpload = () => {
    if (selectedFiles.length === 0 && nativePaths.length === 0) return;
    if (activeReferenceId) {
      uploadToSelected.mutate({ cid: activeReferenceId });
    } else if (showNewCorpus && newCorpusName.trim() && activeProjectId) {
      createAndUpload.mutate({ name: newCorpusName.trim(), lang: newCorpusLang });
    }
  };

  const browseNative = async () => {
    try {
      const result = await nativePickCorpusFiles();
      if (result.ok && result.paths.length > 0) {
        setNativePaths(result.paths);
        setSelectedFiles([]);
        setStatusMsg(`${result.paths.length} file(s) selected. Click "Upload & Tag" to ingest.`);
      }
    } catch (e: any) {
      setStatusMsg(`File picker failed: ${e?.message || String(e)}`);
    }
  };

  // post-2.0.4: folder picker — same recursive walk as the target-corpus
  // uploader's; every supported file (subfolders included) joins the batch.
  const browseNativeFolder = async () => {
    try {
      const result = await nativePickCorpusFolder();
      if (result.ok && result.paths.length > 0) {
        setNativePaths(result.paths);
        setSelectedFiles([]);
        setStatusMsg(
          `${result.count} file(s) found in folder (subfolders included). Click "Upload & Tag" to ingest.`,
        );
      } else if (result.message) {
        setStatusMsg(result.message);
      }
    } catch (e: any) {
      setStatusMsg(`Folder picker failed: ${e?.message || String(e)}`);
    }
  };

  // v2.0.3: RTF → TXT conversion for reference corpora too (same rationale
  // as the target-corpus uploader: RTF bloat + the 50 MB per-file cap).
  const rtfPaths = nativePaths.filter((p) => p.toLowerCase().endsWith(".rtf"));
  const [converting, setConverting] = useState(false);
  const doConvert = async () => {
    if (rtfPaths.length === 0 || converting) return;
    setConverting(true);
    try {
      const result = await nativeConvertCorpusFiles(rtfPaths);
      const saved =
        result.bytes_in > 0
          ? ` (${(result.bytes_in / 1024 / 1024).toFixed(1)} MB → ${(result.bytes_out / 1024 / 1024).toFixed(1)} MB)`
          : "";
      const other = nativePaths.filter((p) => !p.toLowerCase().endsWith(".rtf"));
      setNativePaths([...result.converted_paths, ...other]);
      const msgs: string[] = [];
      if (result.converted.length > 0) {
        msgs.push(`✓ Converted ${result.converted.length} RTF file(s) to TXT${saved} — now selected for upload.`);
      }
      for (const s of result.skipped) msgs.push(`Skipped: ${s}`);
      for (const e of result.errors) msgs.push(`Error: ${e}`);
      // v2.0.6: surface encoding diagnostics next to the success message.
      for (const w of result.warnings ?? []) msgs.push(`Warning: ${w}`);
      setStatusMsg(msgs.join(" "));
    } catch (e: any) {
      setStatusMsg(`✗ Conversion failed: ${e?.message || String(e)}`);
    } finally {
      setConverting(false);
    }
  };

  const hasFiles = selectedFiles.length > 0 || nativePaths.length > 0;
  const fileCount = Math.max(selectedFiles.length, nativePaths.length);

  return (
    <div className="reference-upload">
      <p className="reference-section-desc">
        Upload your own reference corpus files, or select an existing corpus.
      </p>

      {/* v1.0.7: max-size guidance based on engine limits + machine specs */}
      <div className="reference-upload-section" style={{ fontSize: "12px", color: "var(--text-muted)", border: "1px solid var(--border)", borderRadius: "var(--radius-sm)", padding: "var(--space-2)" }}>
        <strong style={{ color: "var(--text)" }}>Size limits on this machine</strong>
        <div>• Maximum file size: <strong>50 MB per file</strong> (engine-enforced - larger files are rejected).</div>
        {(() => {
          const g = referenceSizeGuidance();
          const recM = (g.recTokens / 1_000_000).toFixed(1);
          const recMB = Math.round((g.recTokens * 6) / 1_000_000); // ~6 bytes/token of plain text
          return (
            <div>
              • Recommended total: <strong>≤ ~{recM}M tokens (≈ {recMB.toLocaleString()} MB of text)</strong> for this
              machine (~{g.memGB} GB RAM, {g.cores} cores). Larger corpora are accepted (up to 50 MB per file)
              but the first tagging/parsing run can take many minutes and keyness comparison slows down.
            </div>
          );
        })()}
      </div>

      <div className="reference-upload-section">
        <strong>Option 1: Use an existing corpus</strong>
        <select
          value={activeReferenceId ?? ""}
          onChange={(e) => setActive(e.target.value || null)}
          className="reference-select"
        >
          <option value="">- Select a corpus -</option>
          {corpora.data?.map((c) => (
            <option key={c.id} value={c.id}>{c.name} ({c.language}) - {c.stats?.document_count ?? 0} docs</option>
          ))}
        </select>
      </div>

      <div className="reference-upload-section">
        <strong>Option 2: Upload reference files</strong>
        {!showNewCorpus ? (
          <>
            {activeReferenceId ? (
              <>
                <div className="dropzone" onClick={() => (isTauri ? browseNative() : fileInputRef.current?.click())} role="button" tabIndex={0}
                  onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); if (isTauri) browseNative(); else fileInputRef.current?.click(); } }}
                  onDragOver={(e) => { e.preventDefault(); e.currentTarget.classList.add("drag-over"); }}
                  onDragLeave={(e) => e.currentTarget.classList.remove("drag-over")}
                  onDrop={(e) => { e.preventDefault(); e.currentTarget.classList.remove("drag-over"); onUploadFiles(Array.from(e.dataTransfer.files)); }}>
                  <input ref={fileInputRef} type="file" multiple accept={ACCEPT}
                    onChange={(e) => { const files = Array.from(e.target.files ?? []); if (files.length > 0) onUploadFiles(files); e.target.value = ""; }}
                    style={{ position: "absolute", width: 0, height: 0, opacity: 0, pointerEvents: "none" }} aria-hidden="true" />
                  <div className="dropzone-icon">{"\u2191"}</div>
                  <div className="dropzone-label">{uploadToSelected.isPending ? "Uploading..." : "Drop reference files here or click to upload"}</div>
                  <div className="dropzone-formats">{FORMAT_LABELS}</div>
                </div>
                {isTauri && (
                  <button className="btn-secondary" onClick={browseNative} style={{ marginTop: "var(--space-2)" }}>
                    {"\u25CF"} Browse files... (native picker)
                  </button>
                )}
                {isTauri && (
                  <button
                    className="btn-secondary"
                    onClick={browseNativeFolder}
                    style={{ marginTop: "var(--space-2)" }}
                    title="Pick a folder — every supported file in it and its subfolders is uploaded"
                  >
                    {"\u25CF"} Browse folder... (subfolders included)
                  </button>
                )}
                {isTauri && rtfPaths.length > 0 && (
                  <button
                    className="btn-secondary"
                    onClick={() => void doConvert()}
                    disabled={converting || uploadToSelected.isPending || createAndUpload.isPending}
                    style={{ marginTop: "var(--space-2)" }}
                    title="Strip RTF markup into plain UTF-8 .txt files next to the originals. RTF is 5-15x larger than its text, and single RTF files over 50 MB cannot be ingested."
                  >
                    {"\u25CF"} {converting ? "Converting..." : `Convert ${rtfPaths.length} RTF file(s) → TXT (recommended)`}
                  </button>
                )}
              </>
            ) : (
              <button className="btn-primary" onClick={() => setShowNewCorpus(true)}>+ Create a new reference corpus</button>
            )}
          </>
        ) : (
          <div className="reference-new-corpus">
            <input type="text" value={newCorpusName} onChange={(e) => setNewCorpusName(e.target.value)}
              placeholder="Reference corpus name" className="reference-name-input" />
            <select value={newCorpusLang} onChange={(e) => setNewCorpusLang(e.target.value)}>
              <option value="en">English</option>
              <option value="ar">Arabic</option>
              <option value="ur">Urdu</option>
              <option value="hi">Hindi</option>
              <option value="fa">Farsi (Persian)</option>
            </select>
            <div className="dropzone" onClick={() => { if (newCorpusName.trim()) { if (isTauri) void browseNative(); else fileInputRef.current?.click(); } }} role="button" tabIndex={0}
              onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); if (newCorpusName.trim()) { if (isTauri) void browseNative(); else fileInputRef.current?.click(); } } }}
              onDragOver={(e) => { e.preventDefault(); e.currentTarget.classList.add("drag-over"); }}
              onDragLeave={(e) => e.currentTarget.classList.remove("drag-over")}
              onDrop={(e) => { e.preventDefault(); e.currentTarget.classList.remove("drag-over"); onUploadFiles(Array.from(e.dataTransfer.files)); }}
              style={{ opacity: newCorpusName.trim() ? 1 : 0.5 }}>
              <input ref={fileInputRef} type="file" multiple accept={ACCEPT}
                onChange={(e) => { const files = Array.from(e.target.files ?? []); if (files.length > 0) onUploadFiles(files); e.target.value = ""; }}
                style={{ position: "absolute", width: 0, height: 0, opacity: 0, pointerEvents: "none" }} aria-hidden="true" />
              <div className="dropzone-icon">{"\u2191"}</div>
              <div className="dropzone-label">{createAndUpload.isPending ? "Creating + uploading..." : "Drop reference files here or click to upload"}</div>
              <div className="dropzone-formats">{FORMAT_LABELS}</div>
            </div>
            {isTauri && (
              <button className="btn-secondary" onClick={browseNative} disabled={!newCorpusName.trim()} style={{ marginTop: "var(--space-2)" }}>
                {"\u25CF"} Browse files... (native picker)
              </button>
            )}
            {isTauri && (
              <button
                className="btn-secondary"
                onClick={browseNativeFolder}
                disabled={!newCorpusName.trim()}
                style={{ marginTop: "var(--space-2)" }}
                title="Pick a folder — every supported file in it and its subfolders is uploaded"
              >
                {"\u25CF"} Browse folder... (subfolders included)
              </button>
            )}
            {isTauri && rtfPaths.length > 0 && (
              <button
                className="btn-secondary"
                onClick={() => void doConvert()}
                disabled={converting || createAndUpload.isPending}
                style={{ marginTop: "var(--space-2)" }}
                title="Strip RTF markup into plain UTF-8 .txt files next to the originals. RTF is 5-15x larger than its text, and single RTF files over 50 MB cannot be ingested."
              >
                {"\u25CF"} {converting ? "Converting..." : `Convert ${rtfPaths.length} RTF file(s) → TXT (recommended)`}
              </button>
            )}
            <button className="btn-small" onClick={() => setShowNewCorpus(false)}>Cancel</button>
          </div>
        )}
      </div>

      {hasFiles && (
        <div className="uploader-file-list">
          <div className="uploader-file-list-header">
            <strong>{fileCount} file(s) selected</strong>
            <button className="btn-small" onClick={() => { setSelectedFiles([]); setNativePaths([]); }}>Clear</button>
          </div>
          <ul className="uploader-file-items">
            {selectedFiles.slice(0, 10).map((f, i) => (
              <li key={i} className="uploader-file-item">
                <span className="uploader-file-name">{f.name}</span>
                <span className="uploader-file-size">{(f.size / 1024).toFixed(1)} KB</span>
              </li>
            ))}
            {nativePaths.slice(0, 10).map((p, i) => (
              <li key={`np-${i}`} className="uploader-file-item">
                <span className="uploader-file-name">{p.split(/[/\\]/).pop() ?? p}</span>
                <span className="uploader-file-size">native</span>
              </li>
            ))}
            {fileCount > 10 && (
              <li className="uploader-file-item uploader-file-more">...and {fileCount - 10} more</li>
            )}
          </ul>
          <div className="uploader-actions">
            <button className="btn-primary" onClick={doUpload} disabled={createAndUpload.isPending || uploadToSelected.isPending}>
              {(createAndUpload.isPending || uploadToSelected.isPending) ? "Uploading..." : "Upload & Tag"}
            </button>
          </div>
        </div>
      )}

      {statusMsg && (
        <div className={clsx("uploader-status", statusMsg.includes("successfully") || statusMsg.includes("ready") ? "success" : statusMsg.includes("failed") ? "error" : "info")}>
          {statusMsg}
        </div>
      )}
    </div>
  );
}


// ─── New Corpus Dialog ────────────────────────────────────────────

function NewCorpusDialog({ onCreate }: { onCreate: (name: string, language: string, genre: string, l1: string, proficiency: string) => void }) {
  const lang = useUI((s) => s.lang);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [language, setLanguage] = useState("en");
  const [genre, setGenre] = useState("mixed");
  // v1.2.0: optional learner facets — blank means "not specified".
  const [l1, setL1] = useState("");
  const [proficiency, setProficiency] = useState("");

  return (
    <>
      <button className="btn-small" onClick={() => setOpen(true)}>+ New</button>
      {open && (
        <div className="modal-backdrop" onClick={() => setOpen(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>Create New Corpus</h3>
            <label>
              Name:
              <input type="text" value={name} onChange={(e) => setName(e.target.value)} placeholder="My Corpus" />
            </label>
            <label>
              Language:
              <select value={language} onChange={(e) => setLanguage(e.target.value)}>
                <option value="en">English</option>
                <option value="ar">Arabic</option>
                <option value="fr">French</option>
                <option value="de">German</option>
                <option value="es">Spanish</option>
                <option value="zh">Chinese</option>
                <option value="ur">Urdu</option>
                <option value="hi">Hindi</option>
                <option value="fa">Farsi (Persian)</option>
              </select>
            </label>
            <label>
              Genre:
              <select value={genre} onChange={(e) => setGenre(e.target.value)}>
                <option value="mixed">Mixed</option>
                <option value="academic">Academic</option>
                <option value="news">News</option>
                <option value="fiction">Fiction</option>
                <option value="spoken">Spoken</option>
                <option value="blog">Blog</option>
                <option value="legal">Legal</option>
                <option value="medical">Medical</option>
              </select>
            </label>
            {/* v1.2.0: compact optional learner-facets row (Learner Research) */}
            <div className="learner-facets-row">
              <label>
                {t(lang, "lr_l1")}:
                <input type="text" value={l1} onChange={(e) => setL1(e.target.value)} placeholder="e.g. Arabic" />
              </label>
              <label>
                {t(lang, "lr_proficiency")}:
                <select value={proficiency} onChange={(e) => setProficiency(e.target.value)}>
                  <option value="">-</option>
                  <option value="A1">A1</option>
                  <option value="A2">A2</option>
                  <option value="B1">B1</option>
                  <option value="B2">B2</option>
                  <option value="C1">C1</option>
                  <option value="C2">C2</option>
                </select>
              </label>
            </div>
            <div className="modal-actions">
              <button onClick={() => setOpen(false)}>Cancel</button>
              <button className="primary" disabled={!name.trim()} onClick={() => {
                onCreate(name, language, genre, l1.trim(), proficiency);
                setOpen(false);
                setName("");
                setL1("");
                setProficiency("");
              }}>Create</button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
