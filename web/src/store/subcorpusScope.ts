/**
 * subcorpusScope.ts — v2.0.13-rc1 (rc-review fix: "No analysis screen lets you
 * apply a subcorpus").
 *
 * One per-corpus scope selection shared by every analysis panel. The API
 * layer (lib/api.ts) injects the scope into every analysis request that
 * supports subcorpus_id, so ONE selector drives frequency, concordance,
 * collocations, keyness (target side), dispersion, n-grams and the group
 * pivot without each panel growing its own control. Selection is per corpus
 * and resets to "whole corpus" when the corpus changes.
 */
import { create } from "zustand";

interface SubcorpusScopeState {
  /** corpus id -> subcorpus id ("" = whole corpus). */
  byCorpus: Record<string, string>;
  setScope: (cid: string, subcorpusId: string) => void;
  clearScope: (cid: string) => void;
}

export const useSubcorpusScope = create<SubcorpusScopeState>((set) => ({
  byCorpus: {},
  setScope: (cid, subcorpusId) =>
    set((s) => ({ byCorpus: { ...s.byCorpus, [cid]: subcorpusId } })),
  clearScope: (cid) =>
    set((s) => {
      const next = { ...s.byCorpus };
      delete next[cid];
      return { byCorpus: next };
    }),
}));

/** The active scope for a corpus ("" when the whole corpus is selected). */
export function getSubcorpusScope(cid: string | null | undefined): string {
  if (!cid) return "";
  return useSubcorpusScope.getState().byCorpus[cid] ?? "";
}
