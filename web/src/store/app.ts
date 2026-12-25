/**
 * Active corpus / project state. Persists to localStorage so a refresh
 * doesn't lose your place.
 */
import { create } from "zustand";
import { persist } from "zustand/middleware";

type AssistantProvider = "ollama" | "lmstudio" | "cloud";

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
  setAssistantProvider: (p: AssistantProvider) => void;
  setAssistantModelForProvider: (p: AssistantProvider, model: string) => void;
  setAnalysisContext: (node: string | null, params: Record<string, unknown> | null) => void;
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
      setAssistantProvider: (assistantProvider) => set({ assistantProvider }),
      setAssistantModelForProvider: (p, model) =>
        set((s) => ({ assistantModelByProvider: { ...s.assistantModelByProvider, [p]: model } })),
      setAnalysisContext: (analysisNode, analysisParams) => set({ analysisNode, analysisParams }),
      setActiveProject: (activeProjectId) => set({ activeProjectId, activeCorpusId: null }),
      setActiveCorpus: (activeCorpusId) => set({ activeCorpusId }),
      setReferenceCorpus: (referenceCorpusId) => set({ referenceCorpusId }),
      setSelectedReferenceName: (selectedReferenceName) => set({ selectedReferenceName }),
      setSelectedOllamaModel: (selectedOllamaModel) => set({ selectedOllamaModel }),
    }),
    { name: "corpusmind-app" },
  ),
);
