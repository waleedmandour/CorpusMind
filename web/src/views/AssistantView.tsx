/**
 * AssistantView - grounded chat (11).
 *
 * The most important UI contract in the whole product: every answer is either
 *   - grounded (has tool_calls / evidence) → rendered with green checkmark + citations
 *   - ungrounded (no tool was invoked)    → rendered with a visible "UNGROUND" badge
 *
 * Citations are clickable: clicking a `concordance_line` evidence reference
 * scrolls to / opens the concordancer view filtered to that line.
 */
import { useState, useEffect, useRef } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import clsx from "clsx";

import { api, chatStream, ChatStreamUnavailableError, isTauriRuntime, type ChatTurnResponse, type EvidenceItem, type MCQ, type QuerySuggestion } from "@/lib/api";
import { useApp } from "@/store/app";
import { useUI } from "@/store/ui";
import { t } from "@/lib/i18n";
import { describeReads } from "@/lib/toolLabels";

interface Message {
  role: "user" | "assistant";
  content: string;
  grounded?: boolean;
  tool_calls?: Array<Record<string, unknown>>;
  evidence?: EvidenceItem[];
  elapsed_ms?: number;
  turn_id?: number;
  verified?: "accepted" | "rejected" | "edited" | null;
  studentInterpretation?: string;
  confidence?: number;
  confidence_reasoning?: string;
  needs_validation?: boolean;
  mcqs?: MCQ[];
  mcqsAnswered?: boolean;
}

export function AssistantView() {
  const cid = useApp((s) => s.activeCorpusId);
  const storeModel = useApp((s) => s.selectedOllamaModel);
  const setActiveNav = useUI((s) => s.setActiveNav);
  // v2.0.8 (B9): provider + PER-PROVIDER model live in the shared store —
  // storeModel (the Settings Ollama pick) only applies to the Ollama
  // provider; an Ollama model name must never reach LM Studio/cloud.
  const assistantProvider = useApp((s) => s.assistantProvider);
  const setAssistantProvider = useApp((s) => s.setAssistantProvider);
  const modelByProvider = useApp((s) => s.assistantModelByProvider);
  const setAssistantModelForProvider = useApp((s) => s.setAssistantModelForProvider);
  const analysisNode = useApp((s) => s.analysisNode);
  const analysisParams = useApp((s) => s.analysisParams);
  // v2.0.10 (Part 3): the panels' transient context for tool-argument fill.
  const panelContext = useApp((s) => s.panelContext);
  const studentMode = useUI((s) => s.studentMode);
  // v1.2.9 Student Mode (classroom client): the engine forces the teacher's
  // classroom model for every student chat, so the provider/model pickers
  // would lie — hide them entirely here.
  const studentClient = useUI((s) => s.studentClient);
  const lang = useUI((s) => s.lang);

  // v1.2.14-2 (PWA): local-AI availability gate. In browser/PWA mode every
  // AI model (Ollama, LM Studio, opt-in cloud) is reached THROUGH the
  // engine — a web page can never talk to those runtimes directly. When the
  // engine is unreachable the composer is replaced by an honest notice
  // instead of letting every turn die in a network error. Never applies to
  // the desktop shell (isTauri: sidecar engine) or student-client mode
  // (the classroom server owns the AI path there).
  const isTauri = isTauriRuntime();
  const health = useQuery({
    queryKey: ["health"],
    queryFn: api.health,
    retry: 1,
    enabled: !isTauri,
    // While the engine is down, re-probe every 10s so the composer returns
    // on its own once the engine comes back; stop polling once it answers.
    refetchInterval: (query) => (query.state.status === "error" ? 10_000 : false),
  });
  const pwaEngineOffline = !isTauri && !studentClient && health.isFetched && health.data?.status !== "ok";
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const provider = assistantProvider;
  const setProvider = (p: "ollama" | "lmstudio" | "cloud") => setAssistantProvider(p);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [showStudentInput, setShowStudentInput] = useState<number | null>(null);

  // v2.0.8 (B9): the model of the SELECTED provider only.
  const selectedModel = modelByProvider[provider] ?? (provider === "ollama" ? (storeModel ?? "") : "");
  const setSelectedModel = (m: string) => setAssistantModelForProvider(provider, m);
  const [studentText, setStudentText] = useState("");

  const tools = useQuery({ queryKey: ["tools"], queryFn: api.listTools });
  const providers = useQuery({ queryKey: ["providers"], queryFn: api.providers });

  // v2.0.8 (B9): list models for the CURRENT provider — LM Studio included,
  // so every installed or imported model is selectable there too.
  const providerModels = useQuery({
    queryKey: ["provider-models", provider],
    queryFn: () => api.listModels(provider),
    enabled: provider === "ollama" || provider === "lmstudio",
    refetchInterval: 10_000,
  });

  // Auto-select the first available model when none is selected
  useEffect(() => {
    if ((provider === "ollama" || provider === "lmstudio") && !selectedModel
        && providerModels.data && providerModels.data.models.length > 0) {
      setSelectedModel(providerModels.data.models[0]);
    }
  }, [provider, selectedModel, providerModels.data]); // eslint-disable-line react-hooks/exhaustive-deps

  // v2.0.8 (B9): a stored model that is no longer installed (deleted,
  // un-imported) is cleared so Auto takes over instead of a 404.
  useEffect(() => {
    if (selectedModel && providerModels.data) {
      const installed = providerModels.data.models;
      if (installed.length > 0 && !installed.includes(selectedModel)) {
        setAssistantModelForProvider(provider, "");
      }
    }
  }, [provider, selectedModel, providerModels.data]); // eslint-disable-line react-hooks/exhaustive-deps

  // v1.2.14 (P2.2): AbortController ref for the in-flight chat turn.
  // Mirrors the FloatingAssistant pattern; used by the Cancel button.
  const abortRef = useRef<AbortController | null>(null);
  // v2.0.14-rc6: progressive-streaming state — the status line (stage/tool)
  // and the answer draft as it decodes. Null when the turn is not streaming
  // (pre-rc6 engine fallback) so the plain "Thinking…" indicator shows.
  const [stream, setStream] = useState<{
    stage: string | null;
    tool: string | null;
    draft: string;
  } | null>(null);
  const cancel = () => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    // Reset the mutation state so the "Thinking…" indicator clears.
    chat.reset();
  };

  const chat = useMutation({
    mutationFn: (text: string) => {
      // v1.2.14 (P2.2): fresh AbortController per turn.
      abortRef.current = new AbortController();
      const signal = abortRef.current.signal;
      const req = {
        message: text,
        provider,
        model: selectedModel || null,
        conversation_id: conversationId,
        corpus_id: cid,
        // v2.0.8 (B8): the current analysis node + panel settings.
        node: analysisNode ?? undefined,
        analysis_params: analysisParams ?? undefined,
        panel_context: panelContext
          ? {
              feature: panelContext.feature,
              corpus_id: panelContext.corpusId,
              params: panelContext.params,
              // v2.0.14-rc3: the numbers actually on screen (shared
              // usePanelResults hook) — injected as "Results on screen" data.
              results: panelContext.results ?? undefined,
            }
          : undefined,
      };
      // v2.0.14-rc6: stream the turn — stages, tool names and the answer
      // text as it decodes ("show the words", like other LM platforms).
      // Falls back to the plain JSON turn ONLY when the engine predates
      // the /chat/stream route; a mid-stream failure must not re-send the
      // turn (the user message is already persisted).
      return chatStream(req, (e) => {
        if (e.type === "stream_start") {
          setStream((s) => ({ stage: s?.stage ?? "writing", tool: null, draft: "" }));
        } else if (e.type === "stage") {
          setStream((s) => ({ stage: e.stage, tool: s?.tool ?? null, draft: s?.draft ?? "" }));
        } else if (e.type === "tool") {
          setStream((s) => ({ stage: s?.stage ?? null, tool: e.name, draft: s?.draft ?? "" }));
        } else if (e.type === "delta") {
          setStream((s) => ({
            stage: s?.stage ?? "writing",
            tool: s?.tool ?? null,
            draft: (s?.draft ?? "") + e.text,
          }));
        }
      }, signal).catch((err) => {
        if (err instanceof ChatStreamUnavailableError && !signal.aborted) {
          return api.chat(req, signal);
        }
        throw err;
      });
    },
    onSuccess: (turn: ChatTurnResponse) => {
      setConversationId(turn.conversation_id);
      setStream(null);
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: turn.content,
          // Issue 5 fix: carry the persisted turn id so Accept/Reject/Edit
          // can render and api.verifyTurn becomes reachable.
          turn_id: turn.turn_id ?? undefined,
          grounded: turn.grounded,
          tool_calls: turn.tool_calls,
          evidence: turn.evidence,
          elapsed_ms: turn.elapsed_ms,
          confidence: turn.confidence,
          confidence_reasoning: turn.confidence_reasoning,
          needs_validation: turn.needs_validation,
          mcqs: turn.mcqs,
          mcqsAnswered: false,
        },
      ]);
    },
    onError: (err: Error) => {
      setStream(null);
      // v1.2.14 (P2.2): don't show an error toast on user-initiated cancel.
      if (err.name === "AbortError") {
        setMessages((prev) => [
          ...prev,
          { role: "assistant", content: t(lang, "ai_cancelled"), grounded: false },
        ]);
      } else {
        setMessages((prev) => [
          ...prev,
          { role: "assistant", content: `[error] ${err.message}`, grounded: false },
        ]);
      }
    },
    onSettled: () => {
      abortRef.current = null;
      setStream(null);
    },
  });

  const send = () => {
    const text = input.trim();
    // v1.2.14-2 (PWA): no engine → no AI model to run; keep the turn local
    // instead of emitting a doomed request.
    if (!text || chat.isPending || pwaEngineOffline) return;
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    setInput("");
    chat.mutate(text);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  };

  const providerHealthy = providers.data?.providers.find((p) => p.name === provider)?.healthy ?? false;
  const corpusHint = cid ? "Active corpus loaded" : "No active corpus. Set one in Your Corpus.";

  const verifyInterpretation = async (msgIndex: number, verified: "accepted" | "rejected" | "edited") => {
    const msg = messages[msgIndex];
    if (!msg.turn_id) return;
    try {
      await api.verifyTurn(msg.turn_id, verified);
      setMessages((prev) => prev.map((m, i) =>
        i === msgIndex ? { ...m, verified } : m
      ));
    } catch (e) {
      // Issue 5 fix: a failed verification must NOT mark the turn as
      // verified — leave it unverified so the buttons remain available
      // and the user can retry.
      console.error("verifyTurn failed", e);
    }
  };

  const [editIndex, setEditIndex] = useState<number | null>(null);
  const [editText, setEditText] = useState("");

  const startEdit = (idx: number) => {
    setEditIndex(idx);
    setEditText(messages[idx]?.content || "");
  };

  const submitEdit = async () => {
    if (editIndex === null) return;
    await verifyInterpretation(editIndex, "edited");
    setMessages((prev) => prev.map((m, i) =>
      i === editIndex ? { ...m, content: editText } : m
    ));
    setEditIndex(null);
    setEditText("");
  };

  // Issue 2c: replace the hardcoded `prompts` array with a live query to
  // the /api/v1/ai/query-suggestions endpoint. The suggestions are now
  // corpus-aware (the endpoint marks keyness suggestions as unavailable
  // when no reference corpus is installed) and include both pre-fabricated
  // templates and LLM-generated dynamic suggestions.
  //
  // The suggestions are also PERSISTENT — they remain visible throughout
  // the conversation, not just at first load. The user can toggle the
  // panel with the "Suggestions" button in the sidebar.
  const [showSuggestions, setShowSuggestions] = useState(true);
  const suggestions = useQuery({
    queryKey: ["query-suggestions", cid, provider, selectedModel],
    queryFn: () => api.getQuerySuggestions("en", cid, "main"),
    enabled: true,
    staleTime: 60_000, // don't refetch on every render
  });

  // Regenerate dynamic suggestions (calls the /dynamic endpoint which
  // uses the LLM to produce corpus-aware follow-ups).
  const regenerateDynamic = useMutation({
    mutationFn: () => api.getDynamicSuggestions({
      provider,
      model: selectedModel || null,
      corpus_id: cid,
      language: "en",
    }),
    onSuccess: () => {
      suggestions.refetch();
    },
  });

  const allSuggestions: QuerySuggestion[] = suggestions.data?.suggestions ?? [];
  const prefabricated = allSuggestions.filter(s => s.source === "prefabricated");
  const dynamic = allSuggestions.filter(s => s.source === "dynamic");

  return (
    <div className="assistant">
      <aside className="assistant-sidebar">
        {!studentClient && (
        <>
        <h3>Model Provider</h3>
        <select value={provider} onChange={(e) => { setProvider(e.target.value as typeof provider); }}>
          <option value="ollama">Ollama (local)</option>
          <option value="lmstudio">LM Studio (local)</option>
          <option value="cloud">Cloud (opt-in)</option>
        </select>
        <div className={clsx("provider-status", { ok: providerHealthy, bad: !providerHealthy })}>
          {providerHealthy ? "Connected" : "Offline"}
        </div>

        {(provider === "ollama" || provider === "lmstudio") && providerModels.data
          && providerModels.data.models.length > 0 && (
          <>
            <h3>Loaded Model</h3>
            <select
              value={selectedModel}
              onChange={(e) => setSelectedModel(e.target.value)}
              className="model-select"
            >
              <option value="">Auto (default)</option>
              {providerModels.data.models.map((m) => (
                <option key={m} value={m}>{m}</option>
              ))}
            </select>
            {selectedModel && (
              <div className="model-loaded-badge">
                {"\u2713"} {selectedModel}
              </div>
            )}
          </>
        )}
        {provider === "ollama" && providerModels.data?.models.length === 0 && (
          <p className="hint">No models installed. Go to Settings to download one.</p>
        )}
        {provider === "lmstudio" && providerModels.data?.models.length === 0 && (
          <p className="hint">No models found in LM Studio. Load one in LM Studio first.</p>
        )}
        </>
        )}
        {studentClient && (
          <p className="hint">{t(lang, "sm_classroom_model_note")}</p>
        )}

        <div className="corpus-hint">{corpusHint}</div>

        <h3>Grounded Tools</h3>
        <ul className="tool-list">
          {tools.data?.tools.map((t) => (
            <li key={t.name}>
              <code>{t.name}</code>
              <p>{t.description}</p>
            </li>
          ))}
        </ul>

        <div className="grounding-notice">
          <strong>Grounding policy.</strong> Every empirical claim the Assistant
          makes must come from a tool call. Answers with no tool calls are
          rendered with a visible <em>UNGROUND</em> badge.
        </div>

        {/* Issue 2c: persistent suggestions panel in the sidebar.
            Previously the prompts only appeared in the empty-state block
            and vanished after the first message. Now they're always
            available here, plus a collapsible strip above the composer. */}
        <h3>
          Suggested questions
          <button
            className="btn-small"
            style={{ marginLeft: "var(--space-2)", fontSize: "11px", padding: "1px 6px" }}
            onClick={() => setShowSuggestions(!showSuggestions)}
          >
            {showSuggestions ? "Hide" : "Show"}
          </button>
        </h3>
        {showSuggestions && (
          <>
            {prefabricated.length > 0 && (
              <ul className="prompt-list" style={{ listStyle: "none", padding: 0 }}>
                {prefabricated.slice(0, 6).map((s) => (
                  <li key={s.id}>
                    <button
                      className="prompt-suggest"
                      onClick={() => setInput(s.query)}
                      disabled={!s.available}
                      title={s.unavailable_reason || s.description || ""}
                    >
                      {s.label}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {dynamic.length > 0 && (
              <>
                <h4 style={{ fontSize: "12px", marginTop: "var(--space-2)", color: "var(--text-muted)" }}>
                  Dynamic ({dynamic.length})
                  <button
                    className="btn-small"
                    style={{ marginLeft: "var(--space-1)", fontSize: "11px", padding: "1px 4px" }}
                    onClick={() => regenerateDynamic.mutate()}
                    disabled={regenerateDynamic.isPending || !providerHealthy || !cid}
                    title="Regenerate LLM-powered suggestions based on your corpus"
                  >
                    {regenerateDynamic.isPending ? "…" : "↻"}
                  </button>
                </h4>
                <ul className="prompt-list" style={{ listStyle: "none", padding: 0 }}>
                  {dynamic.map((s) => (
                    <li key={s.id}>
                      <button
                        className="prompt-suggest"
                        onClick={() => setInput(s.query)}
                        title={s.rationale || ""}
                      >
                        {s.label}
                      </button>
                    </li>
                  ))}
                </ul>
              </>
            )}
            {dynamic.length === 0 && cid && providerHealthy && (
              <p className="hint" style={{ fontSize: "12px" }}>
                No dynamic suggestions yet. Click ↻ to generate LLM-powered
                follow-ups based on your corpus.
              </p>
            )}
            {!cid && <p className="hint" style={{ fontSize: "12px" }}>Set an active corpus to enable dynamic suggestions.</p>}
            {!providerHealthy && <p className="hint" style={{ fontSize: "12px" }}>Start Ollama or LM Studio for dynamic suggestions.</p>}
          </>
        )}
      </aside>

      <section className="assistant-main">
        <div className="assistant-thread">
          {messages.length === 0 && (
            <div className="empty-state">
              <h2>CorpusMind AI Assistant</h2>
              <p>Try one of the suggested questions in the sidebar, or ask your own below.</p>
              {!cid && <p className="hint">Set an active corpus first (Your Corpus).</p>}
              {!providerHealthy && <p className="hint">Start Ollama or LM Studio to enable grounded answers.</p>}
            </div>
          )}

          {messages.map((m, i) => (
            <article key={i} className={clsx("msg", `msg-${m.role}`)}>
              <header>
                <span className="msg-role">{m.role === "user" ? "You" : "Assistant"}</span>
                {m.role === "assistant" && (
                  <span className={clsx("grounded-badge", { grounded: m.grounded, unground: !m.grounded })}>
                    {m.grounded ? "✓ grounded" : "⚠ unground"}
                  </span>
                )}
                {m.elapsed_ms != null && <span className="msg-meta">{m.elapsed_ms} ms</span>}
                {m.verified && (
                  <span className={clsx("verify-badge", m.verified)}>
                    {m.verified === "accepted" ? "✓ verified" : m.verified === "rejected" ? "✗ rejected" : "✎ edited"}
                  </span>
                )}
              </header>

              {/* Student mode: hide AI content until student writes their own interpretation */}
              {m.role === "assistant" && studentMode && !m.studentInterpretation && (
                <div className="student-mode-notice">
                  <p>{"\u2139"} Student mode is ON. Write your own interpretation first, then reveal the AI's answer for comparison.</p>
                  <textarea
                    value={showStudentInput === i ? studentText : ""}
                    onChange={(e) => { setShowStudentInput(i); setStudentText(e.target.value); }}
                    placeholder="Write your own interpretation of the results..."
                    className="student-interpretation-input"
                    rows={3}
                  />
                  {showStudentInput === i && studentText.trim() && (
                    <button
                      className="btn-small"
                      onClick={() => {
                        setMessages((prev) => prev.map((msg, idx) =>
                          idx === i ? { ...msg, studentInterpretation: studentText.trim() } : msg
                        ));
                        setStudentText("");
                        setShowStudentInput(null);
                      }}
                    >
                      Reveal AI answer
                    </button>
                  )}
                </div>
              )}

              {/* Show student's interpretation (if student mode + they wrote one) */}
              {m.role === "assistant" && m.studentInterpretation && (
                <div className="student-interpretation-display">
                  <strong>Your interpretation:</strong>
                  <p>{m.studentInterpretation}</p>
                </div>
              )}

              {/* Show AI content (always in normal mode, after student writes in student mode) */}
              {m.role === "assistant" && (!studentMode || m.studentInterpretation) && (
                <>
                  {/* Confidence display */}
                  {m.confidence != null && m.confidence < 1.0 && (
                    <div className="confidence-display">
                      <div className="confidence-bar">
                        <div
                          className={`confidence-fill ${m.confidence >= 0.7 ? "high" : m.confidence >= 0.4 ? "medium" : "low"}`}
                          style={{ width: `${m.confidence * 100}%` }}
                        />
                      </div>
                      <span className="confidence-label">
                        Confidence: {(m.confidence * 100).toFixed(0)}%
                      </span>
                      {m.confidence_reasoning && (
                        <span className="confidence-reasoning">- {m.confidence_reasoning}</span>
                      )}
                    </div>
                  )}

                  {/* MCQ validation (when confidence is low) */}
                  {m.needs_validation && m.mcqs && m.mcqs.length > 0 && !m.mcqsAnswered && (
                    <MCQValidation
                      mcqs={m.mcqs}
                      onComplete={() => {
                        setMessages((prev) => prev.map((msg, idx) =>
                          idx === i ? { ...msg, mcqsAnswered: true } : msg
                        ));
                      }}
                    />
                  )}

                  {/* Show content only if no validation needed, or MCQs answered, or high confidence */}
                  {(!m.needs_validation || m.mcqsAnswered || (m.confidence != null && m.confidence >= 0.7)) && (
                    <>
                    <div className="msg-content">{m.content}</div>
                  {m.evidence && m.evidence.length > 0 && (
                    <div className="evidence-list">
                      <strong>Evidence cited:</strong>
                      <ul>
                        {m.evidence.map((ev, j) => (
                          <li key={j} className={clsx("evidence-item", ev.kind)}>
                            <span className="evidence-kind">{ev.kind}</span>
                            <code className="evidence-ref" title={ev.snippet}>{ev.ref}</code>
                            {ev.kind === "concordance_line" && (
                              <button
                                className="evidence-link"
                                onClick={() => setActiveNav("concordance")}
                                title="Open concordancer"
                              >→ open</button>
                            )}
                            {/* v2.0.13-rc1 (D-UI5): metadata/coverage evidence
                                renders a small table from its JSON snippet;
                                the grounded-badge semantics are untouched. */}
                            {(ev.kind === "metadata" || ev.kind === "coverage") && (
                              <EvidenceMiniTable snippet={ev.snippet} />
                            )}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {m.tool_calls && m.tool_calls.length > 0 && (
                    <details className="tool-calls">
                      <summary>{m.tool_calls.length} tool call(s)</summary>
                      {/* v2.0.14-rc3: show WHAT was read ("Dispersion of 'dragon'"),
                          not just how many tools ran. */}
                      <div className="ai-reads">{describeReads(m.tool_calls).join(" · ")}</div>
                      <pre>{JSON.stringify(m.tool_calls, null, 2)}</pre>
                    </details>
                  )}

                  {/* Verify This Interpretation buttons (human-in-the-loop) */}
                  {!m.verified && m.turn_id && (
                    <>
                    <div className="verify-buttons">
                      <span className="verify-label">Verify this interpretation:</span>
                      <button className="btn-small verify-accept" onClick={() => verifyInterpretation(i, "accepted")}>{"\u2713"} Accept</button>
                      <button className="btn-small verify-reject" onClick={() => verifyInterpretation(i, "rejected")}>{"\u2717"} Reject</button>
                      <button className="btn-small verify-edit" onClick={() => startEdit(i)}>{"\u270E"} Edit</button>
                    </div>
                    {editIndex === i && (
                      <div style={{ marginTop: "var(--space-2)" }}>
                        <textarea
                          value={editText}
                          onChange={(e) => setEditText(e.target.value)}
                          rows={4}
                          style={{ width: "100%", fontSize: "14px", padding: "var(--space-2)", borderRadius: "var(--radius-sm)", border: "1px solid var(--border)" }}
                        />
                        <div style={{ display: "flex", gap: "var(--space-2)", marginTop: "var(--space-1)" }}>
                          <button className="btn-primary btn-small" onClick={submitEdit}>Save Edit</button>
                          <button className="btn-small" onClick={() => { setEditIndex(null); setEditText(""); }}>Cancel</button>
                        </div>
                      </div>
                    )}
                    </>
                  )}
                </>
              )}
              </>

              )}

              {m.role === "user" && (
                <div className="msg-content">{m.content}</div>
              )}
            </article>
          ))}

          {chat.isPending && (
            <div className="msg msg-assistant pending">
              {stream ? (
                // v2.0.14-rc6: progressive streaming — live status line +
                // the answer draft as it decodes (caret marks the write
                // position). The final verified turn replaces this bubble.
                <>
                  <div className="ai-stream-status">
                    {stream.tool
                      ? `${t(lang, "ai_stream_running")} — ${stream.tool}`
                      : stream.stage === "planning"
                        ? t(lang, "ai_stream_planning")
                        : t(lang, "ai_stream_writing")}
                  </div>
                  {stream.draft && (
                    <div className="msg-content ai-stream-draft">
                      {stream.draft}
                      <span className="ai-stream-caret" aria-hidden="true">▍</span>
                    </div>
                  )}
                </>
              ) : (
                t(lang, "ai_thinking")
              )}
              {/* v1.2.14 (P2.2): Cancel button — aborts the in-flight chat
                  turn immediately. Mirrors the FloatingAssistant pattern. */}
              {" "}
              <button
                className="ai-cancel-btn"
                onClick={cancel}
                aria-label={t(lang, "ai_cancel")}
              >
                {t(lang, "ai_cancel")}
              </button>
            </div>
          )}
        </div>

        {/* v1.2.10 (classroom consent): students must know the teacher sees
            their chat — the audit log stores full question + answer text. */}
        {studentClient && (
          <div className="student-consent-notice" role="note">
            {t(lang, "sm_consent_notice")}
          </div>
        )}

        {/* v1.2.14-2 (PWA): engine unreachable in browser mode → deactivate
            the composer (no AI model can run without the engine proxy) and
            say why. Message history stays visible; the panel re-probes in
            the background and the composer returns automatically. */}
        {pwaEngineOffline ? (
          <div className="pwa-ai-notice compact" role="note" aria-live="polite">
            <div className="pwa-ai-notice-content">
              <strong>{t(lang, "pwa_ai_title")}</strong>
              <p>{t(lang, "pwa_ai_body")}</p>
              <p>{t(lang, "pwa_ai_fix")}</p>
              <div className="engine-offline-cmd">
                <code>cd engine && source .venv/bin/activate && corpusmind-engine</code>
              </div>
            </div>
          </div>
        ) : (
        <div className="composer">
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="Ask the Assistant about your corpus… (Enter to send, Shift+Enter for newline)"
            rows={2}
          />
          <button onClick={send} disabled={!input.trim() || chat.isPending}>
            Send
          </button>
        </div>
        )}
      </section>
    </div>
  );
}


/**
 * v2.0.13-rc1 (D-UI5): a small table renderer for metadata/coverage evidence
 * snippets. Parses the (bounded) JSON snippet and renders up to 8 rows of the
 * first list-valued entry; non-JSON snippets render as plain text. Purely
 * presentational — it never affects the grounded badge.
 */
export function EvidenceMiniTable({ snippet }: { snippet: string }) {
  const parsed = (() => {
    try {
      return JSON.parse(snippet) as Record<string, unknown>;
    } catch {
      return null;
    }
  })();
  if (!parsed || typeof parsed !== "object") {
    return null;
  }
  const listKey = ["values", "groups", "documents", "fields", "subcorpora"].find(
    (k) => Array.isArray(parsed[k]) && (parsed[k] as unknown[]).length > 0,
  );
  const rows = listKey ? (parsed[listKey] as Array<Record<string, unknown>>).slice(0, 8) : [];
  if (rows.length === 0 || typeof rows[0] !== "object") return null;
  const cols = Array.from(new Set(rows.flatMap((r) => Object.keys(r)))).slice(0, 5);
  return (
    <table
      className="evidence-mini-table"
      data-testid="evidence-mini-table"
      style={{ fontSize: "12px", borderCollapse: "collapse", marginTop: "4px", width: "100%" }}
    >
      <thead>
        <tr>
          {cols.map((c) => (
            <th key={c} style={{ textAlign: "left", padding: "2px 6px", borderBottom: "1px solid var(--border)" }}>{c}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i}>
            {cols.map((c) => (
              <td key={c} dir="auto" style={{ padding: "2px 6px", borderBottom: "1px solid var(--border)" }}>
                {String(r[c] ?? "")}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}


function MCQValidation({ mcqs, onComplete }: { mcqs: MCQ[]; onComplete: () => void }) {
  const [answers, setAnswers] = useState<Record<number, number>>({});
  const [submitted, setSubmitted] = useState(false);

  const allAnswered = mcqs.every((_, i) => answers[i] !== undefined);
  const allCorrect = mcqs.every((mcq, i) => answers[i] === mcq.correct_answer);

  const handleSubmit = () => {
    setSubmitted(true);
  };

  const handleReveal = () => {
    onComplete();
  };

  return (
    <div className="mcq-container">
      <p className="mcq-title">
        {"\u26A0"} This interpretation has low confidence. Answer these
        questions to verify the key claims before revealing the AI&apos;s answer.
      </p>
      {mcqs.map((mcq, i) => (
        <div key={i} style={{ marginBottom: "var(--space-2)" }}>
          <div className="mcq-question">{i + 1}. {mcq.question}</div>
          <div className="mcq-options">
            {mcq.options.map((opt, j) => {
              const isSelected = answers[i] === j;
              const showResult = submitted;
              const isCorrect = j === mcq.correct_answer;
              const isUserAnswer = isSelected && !isCorrect;
              return (
                <button
                  key={j}
                  className={`mcq-option ${showResult && isCorrect ? "correct" : ""} ${showResult && isUserAnswer ? "incorrect" : ""}`}
                  onClick={() => !submitted && setAnswers({ ...answers, [i]: j })}
                  disabled={submitted}
                >
                  {String.fromCharCode(65 + j)}. {opt}
                </button>
              );
            })}
          </div>
          {submitted && (
            <div className="mcq-explanation">
              {answers[i] === mcq.correct_answer ? "✓ " : "✗ "}
              {mcq.explanation}
            </div>
          )}
        </div>
      ))}
      {!submitted && (
        <button
          className="mcq-reveal-btn"
          onClick={handleSubmit}
          disabled={!allAnswered}
        >
          Submit answers
        </button>
      )}
      {submitted && (
        <button className="mcq-reveal-btn" onClick={handleReveal}>
          {allCorrect ? "✓ All correct - reveal AI answer" : "Reveal AI answer anyway"}
        </button>
      )}
    </div>
  );
}
