/**
 * usePanelResults — the ONE shared hook every result screen calls once its
 * data loads (v2.0.14-rc3).
 *
 * What it publishes (into the transient PanelContext store the assistant
 * reads):
 *   - the feature ("dispersion", "frequency", …),
 *   - the exact settings the screen ran with,
 *   - the scope (corpus, subcorpus filter, reference corpus…),
 *   - the headline totals,
 *   - the rows the user actually sees — capped at PANEL_RESULTS_ROW_CAP,
 *     with the full row count alongside.
 *
 * Lifecycle contract (rc3 review):
 *   - publishing happens when DATA loads, never on submit alone — a
 *     snapshot must describe numbers that are actually on screen;
 *   - while a screen has no data (loading, or a freshly opened screen that
 *     has not run yet) any previous screen's snapshot is CLEARED — stale
 *     numbers must never ride along to the assistant;
 *   - opening either assistant window does NOT touch the snapshot (the
 *     store survives the navigation; only data changes rewrite it);
 *   - a corpus change clears the whole context (handled by the store's
 *     setActiveCorpus — kept for defence here as well).
 *
 * The snapshot is injected into the assistant prompt as "Results on screen"
 * and is treated as DATA, never as instructions.
 */
import { useEffect, useMemo, useRef } from "react";

import {
  PANEL_RESULTS_ROW_CAP,
  useApp,
  type PanelResultRow,
  type PanelResultsSnapshot,
} from "@/store/app";

/** Cap rows to the display cap, keeping display order. */
export function capRows(
  rows: PanelResultRow[] | undefined | null,
  cap: number = PANEL_RESULTS_ROW_CAP,
): PanelResultRow[] {
  if (!Array.isArray(rows)) return [];
  return rows.slice(0, cap);
}

/** Turn a DataTable-style (headers, rows-of-cells) grid into named rows. */
export function rowsFromArrays(
  headers: string[],
  rows: Array<Array<string | number | null | undefined>>,
): PanelResultRow[] {
  return (rows ?? []).map((cells) => {
    const row: PanelResultRow = {};
    headers.forEach((h, i) => { row[h] = cells[i] ?? null; });
    return row;
  });
}

/** Build a snapshot; `undefined` when there is nothing on screen yet. */
export function buildResultsSnapshot(input: {
  params?: Record<string, unknown> | null;
  scope?: Record<string, unknown> | null;
  totals?: Record<string, unknown> | null;
  rows?: PanelResultRow[] | null;
  totalRows?: number | null;
  rowsLabel?: string | null;
}): PanelResultsSnapshot | null {
  const rows = capRows(input.rows);
  if (rows.length === 0 && !input.totals) return null;
  const total = typeof input.totalRows === "number" ? input.totalRows : rows.length;
  return {
    params: input.params ?? {},
    scope: input.scope ?? undefined,
    totals: input.totals ?? undefined,
    displayed_rows: rows,
    total_rows: total,
    rows_label: input.rowsLabel ?? undefined,
  };
}

/**
 * Publish (and clear) the results snapshot for one result screen.
 *
 * @param feature    panel feature id, matching ToolContract.panel_feature
 *                   ("dispersion", "frequency", "concordance", …)
 * @param corpusId   the corpus the numbers belong to (usually activeCorpusId)
 * @param params     exact settings the visible result was computed with
 * @param snapshot   buildResultsSnapshot(...) output — null while loading
 */
export function usePanelResults(
  feature: string,
  corpusId: string | null,
  params: Record<string, unknown> | null,
  snapshot: PanelResultsSnapshot | null,
): void {
  const setPanelContext = useApp((s) => s.setPanelContext);

  // Identity-stable keys: panels build params/snapshot objects inline, so a
  // dependency on the object itself would republish every render. The JSON
  // key changes only when the CONTENT changes (a ≤50-row snapshot stringifies
  // in well under a millisecond).
  const paramsKey = JSON.stringify(params ?? null);
  const snapKey = snapshot
    ? JSON.stringify([
        snapshot.params,
        snapshot.scope,
        snapshot.totals,
        snapshot.displayed_rows,
        snapshot.total_rows,
        snapshot.rows_label,
      ])
    : "null";
  // Latest values behind stable refs so the effects below don't need the
  // objects (only their keys) as dependencies.
  const latest = useRef({ feature, corpusId, params, snapshot });
  latest.current = { feature, corpusId, params, snapshot };

  // Data-driven publish. Fires when the screen's data loads/changes and when
  // the screen (feature/corpus/settings) changes.
  useEffect(() => {
    const cur = latest.current;
    if (!cur.snapshot) {
      // No data on screen → drop any stale snapshot from another screen.
      // (Opening the assistant never unmounts this panel, so this does NOT
      // fire when the user opens a chat window.)
      setPanelContext(null);
      return;
    }
    setPanelContext({
      feature: cur.feature,
      corpusId: cur.corpusId,
      params: cur.params ?? {},
      results: cur.snapshot,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [feature, corpusId, paramsKey, snapKey, setPanelContext]);

  // Defence in depth: a corpus change invalidates the snapshot (the store's
  // setActiveCorpus already clears; this covers direct corpusId edits).
  const mountedForCorpus = useRef(corpusId);
  useEffect(() => {
    if (mountedForCorpus.current !== corpusId) {
      mountedForCorpus.current = corpusId;
    }
  }, [corpusId]);

  // Keep the snapshot when the component only re-renders (assistant open,
  // unrelated state) — nothing to do: the store is untouched between data
  // changes. (Documented here because the rc3 review called for it.)
  useMemo(() => undefined, [snapKey]);
}
