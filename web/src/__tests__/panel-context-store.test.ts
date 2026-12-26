import { beforeEach, describe, expect, it } from "vitest";

import { useApp } from "@/store/app";

/**
 * v2.0.11 hotfix — the analysis panels' transient context and the legacy
 * node/settings must behave as TRANSIENT state:
 * - a publish REPLACES the whole context (never merges panels);
 * - a corpus change drops the context AND the node/settings (a stale
 *   on-screen word must never describe the new corpus);
 * - none of the three survives a reload (never persisted to localStorage).
 */

const reset = () => {
  useApp.setState({
    activeProjectId: "p1",
    activeCorpusId: "c1",
    analysisNode: null,
    analysisParams: null,
    panelContext: null,
  });
};

describe("panel context store (v2.0.11 hotfix)", () => {
  beforeEach(() => {
    localStorage.clear();
    reset();
  });

  it("replaces — never merges — the whole context on publish", () => {
    useApp.getState().setPanelContext({
      feature: "dispersion",
      corpusId: "c1",
      params: { term: "الحكومة" },
    });
    // a different panel publishes → the old context is gone entirely
    useApp.getState().setPanelContext({
      feature: "grammar",
      corpusId: "c1",
      params: { patterns: ["passive_voice"] },
    });
    const pc = useApp.getState().panelContext;
    expect(pc).toEqual({
      feature: "grammar",
      corpusId: "c1",
      params: { patterns: ["passive_voice"] },
    });
  });

  it("clears context AND node/settings on corpus change", () => {
    useApp.setState({
      analysisNode: "الحكومة",
      analysisParams: { level: "lemma", window: 5 },
    });
    useApp.getState().setPanelContext({
      feature: "collocations",
      corpusId: "c1",
      params: { node: "الحكومة", level: "lemma" },
    });
    useApp.getState().setActiveCorpus("c2");
    const s = useApp.getState();
    expect(s.activeCorpusId).toBe("c2");
    expect(s.panelContext).toBeNull();
    expect(s.analysisNode).toBeNull();
    expect(s.analysisParams).toBeNull();
  });

  it("clears context AND node/settings on project change too", () => {
    useApp.setState({
      analysisNode: "policy",
      analysisParams: { window: 3 },
    });
    useApp.getState().setPanelContext({
      feature: "frequency",
      corpusId: "c1",
      params: { unit: "word" },
    });
    useApp.getState().setActiveProject("p2");
    const s = useApp.getState();
    expect(s.panelContext).toBeNull();
    expect(s.analysisNode).toBeNull();
    expect(s.analysisParams).toBeNull();
    expect(s.activeCorpusId).toBeNull();
  });

  it("never persists panelContext, analysisNode or analysisParams", async () => {
    useApp.setState({
      analysisNode: "الحكومة",
      analysisParams: { level: "lemma" },
    });
    useApp.getState().setPanelContext({
      feature: "dispersion",
      corpusId: "c1",
      params: { term: "الحكومة" },
    });
    // force the persist middleware to flush
    await new Promise((r) => setTimeout(r, 20));
    const raw = localStorage.getItem("corpusmind-app") ?? "{}";
    const persisted = JSON.parse(raw).state as Record<string, unknown>;
    expect("panelContext" in persisted).toBe(false);
    expect("analysisNode" in persisted).toBe(false);
    expect("analysisParams" in persisted).toBe(false);
    expect(persisted["activeCorpusId"]).toBe("c1");
  });

  it("collocation publishes keep the legacy B8 fields in step", () => {
    useApp.getState().setAnalysisContext("policy", { level: "word", window: 3 });
    const s = useApp.getState();
    expect(s.analysisNode).toBe("policy");
    expect(s.panelContext).toMatchObject({
      feature: "collocations",
      corpusId: "c1",
    });
    expect(s.panelContext?.params).toMatchObject({ node: "policy", level: "word" });
  });
});
