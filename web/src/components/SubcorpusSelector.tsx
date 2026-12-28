/**
 * SubcorpusSelector.tsx — v2.0.13-rc1 (rc-review fix: "No analysis screen lets
 * you apply a subcorpus, and the plan adds no selector").
 *
 * One compact selector in the Analysis toolbar. The chosen scope is stored
 * per corpus (store/subcorpusScope) and injected centrally by lib/api.ts
 * into EVERY analysis request that supports subcorpus_id — frequency,
 * concordance, collocations, keyness (target side), dispersion, n-grams,
 * the group pivot and learner CAF — so one control scopes the whole screen.
 */
import { useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api";
import { t, type Lang } from "@/lib/i18n";
import { useSubcorpusScope } from "@/store/subcorpusScope";

export default function SubcorpusSelector({
  lang,
  corpusId,
}: {
  lang: Lang;
  corpusId: string;
}) {
  const scope = useSubcorpusScope((s) => s.byCorpus[corpusId] ?? "");
  const setScope = useSubcorpusScope((s) => s.setScope);
  const clearScope = useSubcorpusScope((s) => s.clearScope);
  const subcorpora = useQuery({
    queryKey: ["subcorpora", corpusId],
    queryFn: () => api.listSubcorpora(corpusId),
  });

  // Defensive: older mocks/engines may answer with a non-array payload —
  // the selector must never crash the analysis view for a scope list.
  const items = Array.isArray(subcorpora.data) ? subcorpora.data : [];
  return (
    <div
      className="subcorpus-scope"
      data-testid="subcorpus-scope-selector"
      style={{ display: "inline-flex", alignItems: "center", gap: "6px", marginBottom: "var(--space-2)" }}
    >
      <label htmlFor="cm-subcorpus-scope" style={{ fontSize: "12px", color: "var(--text-muted)" }}>
        {t(lang, "sub_scope_label")}
      </label>
      <select
        id="cm-subcorpus-scope"
        value={scope}
        onChange={(e) => {
          const v = e.target.value;
          if (v) setScope(corpusId, v);
          else clearScope(corpusId);
        }}
        style={{ fontSize: "12px", maxWidth: "240px" }}
        aria-label={t(lang, "sub_scope_label")}
      >
        <option value="">{t(lang, "sub_scope_whole")}</option>
        {items.map((sc) => (
          <option key={sc.id} value={sc.id}>
            {sc.name}
          </option>
        ))}
      </select>
      {scope && (
        <span
          data-testid="subcorpus-scope-active"
          style={{
            fontSize: "11px", color: "var(--text-muted)", border: "1px solid var(--border)",
            borderRadius: "10px", padding: "1px 8px",
          }}
        >
          {items.find((s) => s.id === scope)?.name ?? "?"}
        </span>
      )}
    </div>
  );
}
