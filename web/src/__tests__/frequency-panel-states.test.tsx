/**
 * frequency-panel-states.test.tsx — v2.0.8 defect A1 (field report).
 *
 * compute_frequency() in the engine returns lexical_diversity={} for every
 * unit other than "word" (lemma/pos/root/pattern) — the battery needs the
 * word-level token stream. The FrequencyPanel treated {} as present (an
 * empty object is truthy) and called div.sttr.toFixed(4) on undefined, so
 * switching Unit crashed the whole Analysis view.
 *
 * Pinned here:
 *  1. a lemma result with lexical_diversity={} renders the table and NEVER
 *     renders the diversity metrics (no crash, no "NaN"/"undefined");
 *  2. a word result WITH the diversity battery still shows STTR/MATTR/MTLD;
 *  3. loading state while the frequency query is in flight;
 *  4. error state when the engine call fails (with a retry button);
 *  5. empty state when no rows matched (word unit);
 *  6. root/pattern with no rows says Arabic morphology analysis is needed.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, act, cleanup, waitFor, fireEvent } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

// sigma (the graph library behind CollocationNetwork) touches WebGL at
// import time, which jsdom has no notion of — stub the component like the
// other AnalysisView regression tests do.
vi.mock("@/components/CollocationNetwork", () => ({ CollocationNetwork: () => null }));

import { AnalysisView } from "@/views/AnalysisView";
import { queryClientDefaults } from "@/lib/queryClient";
import { useApp } from "@/store/app";

const makeClient = () => new QueryClient({ defaultOptions: queryClientDefaults });
const okJson = (b: unknown, status = 200) =>
  new Response(JSON.stringify(b), { status, headers: { "Content-Type": "application/json" } });

let fetchCalls: string[] = [];
let frequencyResponse: () => Response | Promise<Response> = () => okJson({});

beforeEach(() => {
  cleanup();
  fetchCalls = [];
  useApp.setState({ activeCorpusId: "c1", activeProjectId: "p1" });
  (globalThis as { fetch: unknown }).fetch = vi.fn((url: string) => {
    const u = String(url);
    fetchCalls.push(u);
    if (u.includes("/frequency")) return Promise.resolve(frequencyResponse());
    if (u.includes("/stopword")) return Promise.resolve(okJson({ items: [] }));
    if (u.includes("/corpora/c1")) return Promise.resolve(okJson({ id: "c1", name: "Corpus One", project_id: "p1" }));
    return Promise.resolve(okJson({}));
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const sleep = (ms: number) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });

function freqResult(unit: string, rows: unknown[], diversity: Record<string, number> = {}) {
  return okJson({
    unit,
    total_tokens: 1200,
    total_types: rows.length,
    rows,
    sttr: diversity.sttr ?? 0,
    lexical_diversity: diversity,
  });
}

async function renderFrequencyPanel() {
  render(<QueryClientProvider client={makeClient()}><AnalysisView /></QueryClientProvider>);
  await sleep(250); // frequency is the default tab
}

describe("A1 FrequencyPanel: lexical_diversity={} no longer crashes (switch Unit never throws)", () => {
  it("lemma result (lexical_diversity={}) renders the table, hides diversity metrics", async () => {
    frequencyResponse = () => freqResult("lemma", [
      { item: "government", freq: 40, per_million: 33333.33, percent: 3.33, range: 2, range_percent: 100 },
    ]);
    await renderFrequencyPanel();
    const meta = await waitFor(() => {
      const el = document.querySelector(".result-meta");
      expect(el).not.toBeNull();
      return el!;
    });
    expect(meta.textContent).toContain("1,200");
    expect(meta.textContent).not.toContain("STTR");
    expect(meta.textContent).not.toContain("NaN");
    expect(meta.textContent).not.toContain("undefined");
    expect(document.querySelector("table")).not.toBeNull();
    expect(document.querySelector("table")!.textContent).toContain("government");
  });

  it("word result with the full battery still shows STTR/MATTR/MTLD/Guiraud", async () => {
    frequencyResponse = () => freqResult("word", [
      { item: "the", freq: 200, per_million: 166666.67, percent: 16.67, range: 2, range_percent: 100 },
    ], { ttr: 0.5, sttr: 0.71, mattr: 0.68, mtld: 65.4, guiraud: 8.12 });
    await renderFrequencyPanel();
    const meta = await waitFor(() => {
      const el = document.querySelector(".result-meta");
      expect(el).not.toBeNull();
      return el!;
    });
    expect(meta.textContent).toContain("STTR");
    expect(meta.textContent).toContain("0.7100");
    expect(meta.textContent).toContain("MTLD");
  });

  it("shows a loading state while the frequency query is in flight", async () => {
    let resolveFreq: ((value: Response | PromiseLike<Response>) => void) | null = null;
    frequencyResponse = () => new Promise<Response>((res) => { resolveFreq = res; });
    render(<QueryClientProvider client={makeClient()}><AnalysisView /></QueryClientProvider>);
    await sleep(120);
    expect(document.querySelector(".panel-loading")).not.toBeNull();
    act(() => { resolveFreq!(freqResult("word", [])); });
    await sleep(120);
    expect(document.querySelector(".panel-loading")).toBeNull();
  });

  it("shows an error state with a retry button when the engine call fails", async () => {
    frequencyResponse = () => new Response(JSON.stringify({ detail: "boom" }), { status: 500 });
    render(<QueryClientProvider client={makeClient()}><AnalysisView /></QueryClientProvider>);
    // retry: 1 with react-query's default exponential retryDelay (~1s) —
    // wait long enough for the second attempt to fail too.
    await sleep(1700);
    const err = document.querySelector(".panel-error");
    expect(err).not.toBeNull();
    const retry = err!.querySelector("button");
    expect(retry).not.toBeNull();
    const callsBefore = fetchCalls.filter((u) => u.includes("/frequency")).length;
    await act(async () => { fireEvent.click(retry!); await new Promise((r) => setTimeout(r, 80)); });
    const callsAfter = fetchCalls.filter((u) => u.includes("/frequency")).length;
    expect(callsAfter).toBeGreaterThan(callsBefore);
  });

  it("empty word list shows the no-data empty state", async () => {
    frequencyResponse = () => freqResult("word", []);
    await renderFrequencyPanel();
    await waitFor(() => {
      expect(document.querySelector(".empty-state")).not.toBeNull();
    });
    expect(document.querySelector(".empty-state")!.textContent).not.toContain("morphology");
  });

  it("root unit with no rows says Arabic morphology analysis is needed", async () => {
    frequencyResponse = () => freqResult("root", []);
    await renderFrequencyPanel();
    // The unit is panel state, not payload state — switch the Unit dropdown
    // to Root (Arabic) the way a user would, then wait for the refetch.
    const unitSelect = document.querySelector(".toolbar select")!;
    await act(async () => {
      fireEvent.change(unitSelect, { target: { value: "root" } });
      await new Promise((r) => setTimeout(r, 200));
    });
    await waitFor(() => {
      expect(document.querySelector(".empty-state")).not.toBeNull();
    });
    const empty = document.querySelector(".empty-state")!;
    expect(empty.textContent.toLowerCase()).toContain("morphology");
    expect(empty.textContent).toContain("Arabic");
  });
});

describe("A4 FrequencyPanel: export matches the screen; stopword menu honesty", () => {
  it("export request carries the screen's min_freq, stopwords and normalization", async () => {
    (globalThis as { fetch: unknown }).fetch = vi.fn((url: string, init?: RequestInit) => {
      const u = String(url);
      fetchCalls.push(`${u} ${init?.method ?? "GET"} ${init?.body ?? ""}`);
      if (u.includes("/frequency") && init?.method === "POST") return Promise.resolve(frequencyResponse());
      if (u.includes("/export")) return Promise.resolve(new Response("csv", { status: 200 }));
      if (u.includes("/stopword")) return Promise.resolve(okJson({ items: [{ id: "sw1", name: "My list" }] }));
      if (u.includes("/corpora/c1")) return Promise.resolve(okJson({ id: "c1", name: "Corpus One", project_id: "p1" }));
      return Promise.resolve(okJson({}));
    });
    frequencyResponse = () => freqResult("word", [
      { item: "sat", freq: 2, per_million: 1, percent: 1, range: 1, range_percent: 100 },
    ]);
    await renderFrequencyPanel();
    // set min freq to 2 and pick the stopword list the way a user would
    const minFreqInput = Array.from(document.querySelectorAll(".toolbar input[type=number]"))[0] as HTMLInputElement;
    await act(async () => { fireEvent.change(minFreqInput, { target: { value: "2" } }); await new Promise((r) => setTimeout(r, 80)); });
    const stopwordSelect = Array.from(document.querySelectorAll(".toolbar select"))[1] as HTMLSelectElement;
    await act(async () => { fireEvent.change(stopwordSelect, { target: { value: "sw1" } }); await new Promise((r) => setTimeout(r, 80)); });
    // open the Export dropdown and pick csv
    const trigger = document.querySelector(".export-trigger") as HTMLButtonElement;
    await act(async () => { fireEvent.click(trigger); await new Promise((r) => setTimeout(r, 50)); });
    const csvItem = document.querySelector(".export-menu-item") as HTMLButtonElement;
    await act(async () => { fireEvent.click(csvItem); await new Promise((r) => setTimeout(r, 150)); });
    const exportCall = fetchCalls.find((c) => c.includes("/export/frequency"));
    expect(exportCall).toBeDefined();
    const body = JSON.parse(exportCall!.split("POST ")[1]);
    expect(body.min_freq).toBe(2);
    expect(body.stopword_list_id).toBe("sw1");
    // the normalization toggle state rides along too
    expect(body).toHaveProperty("normalize_arabic", false);
  });

  it("stopword menu is disabled with a hint for POS/root/pattern units", async () => {
    await renderFrequencyPanel();
    const stopwordSelect = Array.from(document.querySelectorAll(".toolbar select"))[1] as HTMLSelectElement;
    expect(stopwordSelect.disabled).toBe(false);
    const unitSelect = document.querySelector(".toolbar select") as HTMLSelectElement;
    await act(async () => {
      fireEvent.change(unitSelect, { target: { value: "pos" } });
      await new Promise((r) => setTimeout(r, 150));
    });
    const sw = Array.from(document.querySelectorAll(".toolbar select"))[1] as HTMLSelectElement;
    expect(sw.disabled).toBe(true);
    // the hint says stopword filtering does not apply to this unit
    const toolbar = document.querySelector(".toolbar")!;
    expect(toolbar.textContent).toContain("word and lemma");
  });
});
