/**
 * Friendly "what was read" labels for assistant tool calls (v2.0.14-rc3).
 *
 * The rc3 review: the user must see WHAT the assistant read — e.g.
 * "Dispersion of 'dragon'" — not a raw tool-call count. The engine entries
 * carry a human `reads` string when they know one; otherwise the label is
 * derived from the tool name + its term-ish argument.
 */
type ToolCall = Record<string, unknown>;

function termOf(args: Record<string, unknown>): string | null {
  for (const key of ["term", "query", "node", "word", "meta_field"]) {
    const v = args[key];
    if (typeof v === "string" && v.trim()) return v.trim();
  }
  return null;
}

const ARABIC_RE = /[\u0600-\u06FF]/;

function q(term: string | null): string {
  return term ? (ARABIC_RE.test(term) ? term : `'${term}'`) : "";
}

function fallbackLabel(name: string, args: Record<string, unknown>): string {
  const t = termOf(args);
  switch (name) {
    case "read_panel_results":
    case "results_on_screen":
      return args.feature ? `Results on screen (${String(args.feature)})` : "Results on screen";
    case "get_dispersion": return `Dispersion of ${q(t)}`.trim();
    case "search_concordance": return `Concordance sample of ${q(t)}`.trim();
    case "compute_collocations": return `Collocations of ${q(t)}`.trim();
    case "get_frequency": return "Frequency list";
    case "get_ngrams": return `N-grams ${q(t)}`.trim();
    case "compute_keyness": return "Keyness comparison";
    case "get_corpus_overview": return "Corpus overview";
    case "get_metadata_distribution": return `Metadata distribution of ${q(t)}`.trim();
    case "group_frequency": return `Grouped frequency by ${q(t)}`.trim();
    case "get_document_stats": return "Document statistics";
    case "semantic_analysis": return "Semantic (USAS) analysis";
    case "get_readability": return "Readability metrics";
    case "learner_caf": return "Learner CAF indices";
    case "learner_errors": return "Learner error candidates";
    case "vocab_profile": return "Vocabulary profile";
    case "sentiment": return "Sentiment summary";
    case "discourse_analysis": return "Discourse categories";
    default: return name;
  }
}

/** The label for one tool call: engine-provided `reads` wins. */
export function describeToolCall(tc: ToolCall): string {
  const reads = tc.reads;
  if (typeof reads === "string" && reads.trim()) return reads.trim();
  const name = String((tc as { name?: unknown }).name ?? "tool");
  const args = ((tc as { args?: unknown }).args ?? {}) as Record<string, unknown>;
  return fallbackLabel(name, args);
}

/** The "Read: …" line for an assistant message. */
export function describeReads(toolCalls: ToolCall[] | undefined | null): string[] {
  if (!Array.isArray(toolCalls) || toolCalls.length === 0) return [];
  return toolCalls.map(describeToolCall);
}
