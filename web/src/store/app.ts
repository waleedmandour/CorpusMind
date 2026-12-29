/**
 * Active corpus / project state. Persists to localStorage so a refresh
 * doesn't lose your place.
 */
import { create } from "zustand";
import { persist } from "zustand/middleware";

type AssistantProvider = "ollama" | "lmstudio" | "cloud";

/** v2.0.10 (Part 3): what an analysis panel publishes for the assistant. */
export interface PanelContext {
  feature: string;
  corpusId: string | null;
  params: Record<string, unknown>;
  /** v2.0.14-rc3: the numbers the panel actually shows, published once data
   *  loads by the shared usePanelResults hook. Sent with every chat turn and
   *  injected into the assistant's prompt as "Results on screen" — treated
   *  as DATA, never as instructions. Optional: legacy publishers (and
   *  submit-time publishes) omit it. */
  results?: PanelResultsSnapshot | null;
}

/** One displayed row of a result screen (column -> value). */
export type PanelResultRow = Record<string, string | number | boolean | null>;

/** v2.0.14-rc3: what the screen is showing right now, for the assistant. */
export interface PanelResultsSnapshot {
  /** Exact settings the panel ran with (the submitted form values). */
  params: Record<string, unknown>;
  /** Where the numbers come from: corpus id, subcorpus filter, reference
   *  corpus, language… whatever narrows the computation. */
  scope?: Record<string, unknown>;
  /** Headline totals (token count, match count, corpus size, …). */
  totals?: Record<string, unknown>;
  /** The rows the user actually sees on screen — capped at
   *  PANEL_RESULTS_ROW_CAP, oldest display order preserved. */
  displayed_rows: PanelResultRow[];
  /** How many rows the full result has (displayed_rows may be capped). */
  total_rows: number;
  /** Human label for the rows, e.g. "frequency rows", "concordance lines". */
  rows_label?: string;
}

/** Displayed-rows cap for the results snapshot (≈50 per the rc3 review). */
export const PANEL_RESULTS_ROW_CAP = 50;

interface AppState {
  activeProjectId: string | null;
  activeCorpusId: string | null;
  /** v2.0.8 (B8): the AI provider shared by BOTH assistant windows. */
  assistantProvider: AssistantProvider;
  /** v2.0.8 (B9): model kept PER provider — an Ollama model name must
   *  never reach LM Studio/cloud. */
  assistantModelByProvider: Partial<Record<AssistantProvider, string>>;
  /** v2.0.8 (B8): the analysis panel's current node + settings. */
  analysisNode: string | null;
  analysisParams: Record<string, unknown> | null;
  /** v2.0.10 (Part 3): the analysis panels' transient context (feature +
   *  corpus + submitted settings) for the assistant. Never persisted and
   *  dropped on corpus change; every publish REPLACES the whole context,
   *  so switching panels drops the previous panel's context too. */
  panelContext: PanelContext | null;
  setAssistantProvider: (p: AssistantProvider) => void;
  setAssistantModelForProvider: (p: AssistantProvider, model: string) => void;
  setAnalysisContext: (node: string | null, params: Record<string, unknown> | null) => void;
  setPanelContext: (pc: PanelContext | null) => void;
  /** The corpus chosen as "reference" for keyness comparisons (uploaded corpus). */
  referenceCorpusId: string | null;
  /** v0.1.17: The name of an installed bundled reference frequency list
   *  (e.g. "english-freq-top1000"). Used for keyness via /keyness-with-reference/
   *  endpoint. This is separate from referenceCorpusId because bundled
   *  references are frequency lists, not Corpus rows in the DB. */
  selectedReferenceName: string | null;
  /** The Ollama model selected via the "Load" button in Settings. */
  selectedOllamaModel: string | null;
  setActiveProject: (pid: string | null) => void;
  setActiveCorpus: (cid: string | null) => void;
  setReferenceCorpus: (cid: string | null) => void;
  setSelectedReferenceName: (name: string | null) => void;
  setSelectedOllamaModel: (model: string | null) => void;
}

export const useApp = create<AppState>()(
  persist(
    (set) => ({
      activeProjectId: null,
      activeCorpusId: null,
      referenceCorpusId: null,
      selectedReferenceName: null,
      selectedOllamaModel: null,
      assistantProvider: "ollama",
      assistantModelByProvider: {},
      analysisNode: null,
      analysisParams: null,
      panelContext: null,
      setAssistantProvider: (assistantProvider) => set({ assistantProvider }),
      setAssistantModelForProvider: (p, model) =>
        set((s) => ({ assistantModelByProvider: { ...s.assistantModelByProvider, [p]: model } })),
      setAnalysisContext: (analysisNode, analysisParams) =>
        set((s) => ({
          analysisNode,
          analysisParams,
          // v2.0.10 (Part 3): the collocation panel also publishes the
          // generalized context (legacy B8 fields stay for old clients).
          panelContext: {
            feature: "collocations",
            corpusId: s.activeCorpusId,
            params: { node: analysisNode, ...(analysisParams ?? {}) },
          },
        })),
      setPanelContext: (panelContext) => set({ panelContext }),
      // v2.0.10 (Part 3) + v2.0.11 hotfix: a corpus change invalidates every
      // panel context AND the node/settings — the numbers on screen belong
      // to the previous corpus, and a stale node must never be sent as the
      // new corpus's "on-screen word".
      setActiveProject: (activeProjectId) =>
        set({
          activeProjectId, activeCorpusId: null, panelContext: null,
          analysisNode: null, analysisParams: null,
        }),
      setActiveCorpus: (activeCorpusId) =>
        set({
          activeCorpusId, panelContext: null,
          analysisNode: null, analysisParams: null,
        }),
      setReferenceCorpus: (referenceCorpusId) => set({ referenceCorpusId }),
      setSelectedReferenceName: (selectedReferenceName) => set({ selectedReferenceName }),
      setSelectedOllamaModel: (selectedOllamaModel) => set({ selectedOllamaModel }),
    }),
    {
      name: "corpusmind-app",
      // v2.0.10 (Part 3) + v2.0.11 hotfix: the panel context AND the
      // analysis node/settings are transient by design — none of them may
      // survive a reload or describe a stale corpus.
      partialize: (state) => {
        const {
          panelContext: _pc, analysisNode: _an, analysisParams: _ap,
          ...rest
        } = state;
        return rest as AppState;
      },
    },
  ),
);
