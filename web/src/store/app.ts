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
}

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
      // v2.0.10 (Part 3): a corpus change invalidates every panel context —
      // the numbers on screen belong to the previous corpus.
      setActiveProject: (activeProjectId) =>
        set({ activeProjectId, activeCorpusId: null, panelContext: null }),
      setActiveCorpus: (activeCorpusId) => set({ activeCorpusId, panelContext: null }),
      setReferenceCorpus: (referenceCorpusId) => set({ referenceCorpusId }),
      setSelectedReferenceName: (selectedReferenceName) => set({ selectedReferenceName }),
      setSelectedOllamaModel: (selectedOllamaModel) => set({ selectedOllamaModel }),
    }),
    {
      name: "corpusmind-app",
      // v2.0.10 (Part 3): the panel context is transient by design — it
      // must not survive a reload, let alone describe a stale corpus.
      partialize: (state) => {
        const { panelContext: _drop, ...rest } = state;
        return rest as AppState;
      },
    },
  ),
);
