/**
 * FloatingAssistant (v1.2.0, Issue 7b) — in-window AI chat available from
 * every analysis tool.
 *
 * - A floating action button (bottom-right) opens a chat drawer that
 *   persists across view switches (mounted once in App, next to the
 *   CommandPalette) so conversations survive navigation.
 * - Reuses the same grounded engine endpoint as the full Assistant view
 *   (api.chat): tool calls, evidence, grounded badge, model from the
 *   app store.
 * - Context-aware: sends a short "the user is viewing X" context string
 *   with every turn so the user can ask "what does this mean?" about the
 *   screen they're on.
 * - Suggested queries: prefabricated + dynamic (corpus-stats-derived)
 *   suggestions rendered as clickable chips.
 */
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { api, chatStream, ChatStreamUnavailableError, isTauriRuntime, type ChatTurnResponse, type QuerySuggestion } from "@/lib/api";
import { useApp } from "@/store/app";
import { useUI } from "@/store/ui";
import { t } from "@/lib/i18n";
import { describeReads } from "@/lib/toolLabels";

/** Human label per sidebar nav id (falls back to the raw id).
 * v1.2.0: nav ids use hyphens ("corpus-target", "learner-caf") while i18n
 * keys use underscores ("nav_corpus_target", "nav_learner_caf") — the old
 * lookup built non-existent keys and fell back to the raw id, so the
 * context line and the AI grounding context showed "corpus-target" verbatim. */
function navLabel(nav: string, lang: "en" | "ar"): string {
  const key = `nav_${nav.replace(/-/g, "_")}` as Parameters<typeof t>[1];
  const label = t(lang, key);
  return label && label !== key ? label : nav;
}

interface Msg {
  role: "user" | "assistant";
  content: string;
  grounded?: boolean;
  toolCalls?: number;
  /** v2.0.14-rc3: WHAT the assistant read ("Dispersion of 'dragon'"). */
  reads?: string[];
  error?: boolean;
}

export function FloatingAssistant() {
  const open = useUI((s) => s.floatingAssistantOpen);
  const setOpen = useUI((s) => s.setFloatingAssistantOpen);
  const activeNav = useUI((s) => s.activeNav);
  const lang = useUI((s) => s.lang);
  const activeCorpusId = useApp((s) => s.activeCorpusId);
  // v2.0.8 (B8): provider/model shared with the full AssistantView; the
  // analysis panel's current node + settings ride along (B4 numbers match).
  const provider = useApp((s) => s.assistantProvider);
  const modelByProvider = useApp((s) => s.assistantModelByProvider);
  const analysisNode = useApp((s) => s.analysisNode);
  const analysisParams = useApp((s) => s.analysisParams);
  // v2.0.10 (Part 3): the panels' transient context for tool-argument fill.
  const panelContext = useApp((s) => s.panelContext);
  const storeOllamaModel = useApp((s) => s.selectedOllamaModel);
  const model =
    modelByProvider[provider] ?? (provider === "ollama" ? storeOllamaModel : undefined);
  // v1.2.14-2 (PWA): student-client mode routes chat to the classroom
  // server, not the local engine — the offline gate below must not touch it.
  const studentClient = useUI((s) => s.studentClient);

  const [messages, setMessages] = useState<Msg[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [pending, setPending] = useState(false);
  const threadRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  // v1.2.14 (P2.2): AbortController ref for the in-flight chat turn.
  // When the user clicks Cancel we abort the fetch immediately instead
  // of waiting for the 200s client deadline to fire. Mirrors the v1.2.11
  // Arabic Tools cancel pattern.
  const abortRef = useRef<AbortController | null>(null);
  // v2.0.14-rc6: progressive-streaming state (status line + answer draft).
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
    setPending(false);
    setStream(null);
  };

  const suggestions = useQuery({
    queryKey: ["ai-suggestions", lang, activeCorpusId],
    queryFn: () => api.getQuerySuggestions(lang, activeCorpusId),
    enabled: open,
  });

  // v1.2.14-2 (PWA): local-AI availability gate (see AssistantView). Browser
  // mode only; engine re-probed every 10s while it is down so the composer
  // returns on its own once the engine comes back. isFetched keeps the gate
  // from flashing during the initial load; student-client mode is exempt.
  const isTauri = isTauriRuntime();
  const health = useQuery({
    queryKey: ["health"],
    queryFn: api.health,
    retry: 1,
    enabled: !isTauri,
    refetchInterval: (query) => (query.state.status === "error" ? 10_000 : false),
  });
  const pwaEngineOffline = !isTauri && !studentClient && health.isFetched && health.data?.status !== "ok";

  const dynamicSuggestions = useQuery({
    queryKey: ["ai-dynamic-suggestions", lang, activeCorpusId, model],
    queryFn: () =>
      api.getDynamicSuggestions({
        provider,
        model: model ?? null,
        corpus_id: activeCorpusId,
        language: lang,
      }),
    enabled: open && !!activeCorpusId,
  });

  useEffect(() => {
    if (threadRef.current) threadRef.current.scrollTop = threadRef.current.scrollHeight;
  }, [messages, pending, open]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && open) setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, setOpen]);

  const send = async (text: string) => {
    const msg = text.trim();
    // v1.2.14-2 (PWA): engine unreachable in browser mode → no AI model can
    // run (everything is proxied by the engine); keep the turn local.
    if (!msg || pending || pwaEngineOffline) return;
    setInput("");
    setMessages((m) => [...m, { role: "user", content: msg }]);
    setPending(true);
    // v1.2.14 (P2.2): create a fresh AbortController for this turn.
    abortRef.current = new AbortController();
    const signal = abortRef.current.signal;
    try {
      const context = `${lang === "ar" ? "المستخدم يعرض حاليًا" : "The user is currently viewing the"} "${navLabel(activeNav, lang)}" ${lang === "ar" ? "شاشة التحليل." : "analysis screen."}`;
      const req = {
        message: msg,
        provider,
        model: model ?? undefined,
        conversation_id: conversationId,
        corpus_id: activeCorpusId,
        context,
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
      // v2.0.14-rc6: stream the turn when the engine supports it — stages,
      // tool names and the answer text as it decodes. Plain JSON fallback
      // ONLY when the engine predates /chat/stream.
      const resp: ChatTurnResponse = await chatStream(req, (e) => {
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
      setConversationId(resp.conversation_id);
      setMessages((m) => [
        ...m,
        {
          role: "assistant",
          content: resp.content,
          grounded: resp.grounded,
          toolCalls: resp.tool_calls?.length ?? 0,
          reads: describeReads(resp.tool_calls),
        },
      ]);
    } catch (e) {
      // v1.2.14 (P2.2): don't show an error toast on user-initiated cancel.
      if ((e as Error).name === "AbortError" || signal.aborted) {
        setMessages((m) => [...m, { role: "assistant", content: t(lang, "ai_cancelled"), error: false }]);
      } else {
        setMessages((m) => [...m, { role: "assistant", content: (e as Error).message, error: true }]);
      }
    } finally {
      abortRef.current = null;
      setPending(false);
      setStream(null);
      inputRef.current?.focus();
    }
  };

  // Hide entirely on the full Assistant view (it already IS the assistant).
  // NOTE: must come AFTER all hooks (rules of hooks) — activeNav only
  // affects rendering, and every query above is already gated on `open`.
  if (activeNav === "assistant") return null;

  const chips: QuerySuggestion[] = [
    ...(suggestions.data?.suggestions ?? []),
    ...(dynamicSuggestions.data?.suggestions ?? []),
  ]
    .filter((s) => s.available !== false)
    .slice(0, 8);

  return (
    <>
      {/* Floating action button */}
      <button
        className={`ai-fab ${open ? "open" : ""}`}
        onClick={() => setOpen(!open)}
        title={t(lang, "ai_fab_label")}
        aria-label={t(lang, "ai_fab_label")}
        aria-expanded={open}
      >
        {open ? "\u2715" : "\u2726"}
      </button>

      {/* Drawer */}
      {open && (
        <div className="ai-drawer" role="dialog" aria-label={t(lang, "ai_drawer_title")}>
          <div className="ai-drawer-header">
            <strong>{t(lang, "ai_drawer_title")}</strong>
            <span className="ai-drawer-model">{`${provider}${model ? ` · ${model}` : " · auto"}`}</span>
            <button
              className="ai-drawer-close"
              onClick={() => setOpen(false)}
              aria-label={t(lang, "ai_close")}
            >
              {"\u2715"}
            </button>
          </div>

          <div className="ai-drawer-context">
            {t(lang, "ai_context_viewing")}: <strong>{navLabel(activeNav, lang)}</strong>
            {activeCorpusId ? ` · ${t(lang, "ai_corpus_attached")}` : ` · ${t(lang, "ai_no_corpus")}`}
            {/* v2.0.14-rc3: the assistant sees the numbers on screen. */}
            {panelContext?.results && (
              <>{" · "}{t(lang, "ai_results_on_screen")}: <strong>{panelContext.feature}</strong></>
            )}
          </div>

          <div className="ai-drawer-thread" ref={threadRef}>
            {messages.length === 0 && (
              <div className="ai-drawer-empty">{t(lang, "ai_drawer_empty")}</div>
            )}
            {messages.map((m, i) => (
              <article key={i} className={`ai-drawer-msg ai-role-${m.role} ${m.error ? "error" : ""}`}>
                <div className="ai-drawer-msg-head">
                  <strong>{m.role === "user" ? t(lang, "ai_you") : t(lang, "ai_assistant")}</strong>
                  {m.role === "assistant" && !m.error && (
                    <span className={m.grounded ? "ai-badge grounded" : "ai-badge ungrounded"}>
                      {m.grounded ? t(lang, "ai_grounded") : t(lang, "ai_ungrounded")}
                    </span>
                  )}
                </div>
                <div className="ai-drawer-msg-body">{m.content}</div>
                {m.role === "assistant" && m.reads && m.reads.length > 0 && (
                  <div className="ai-reads">{m.reads.join(" · ")}</div>
                )}
              </article>
            ))}
            {pending && (
              <div className="ai-drawer-thinking">
                {stream ? (
                  // v2.0.14-rc6: live status + the answer draft as it decodes.
                  <>
                    <div className="ai-stream-status">
                      {stream.tool
                        ? `${t(lang, "ai_stream_running")} — ${stream.tool}`
                        : stream.stage === "planning"
                          ? t(lang, "ai_stream_planning")
                          : t(lang, "ai_stream_writing")}
                    </div>
                    {stream.draft && (
                      <div className="ai-stream-drawer-draft">
                        {stream.draft}
                        <span className="ai-stream-caret" aria-hidden="true">▍</span>
                      </div>
                    )}
                  </>
                ) : (
                  t(lang, "ai_thinking")
                )}
                {/* v1.2.14 (P2.2): Cancel button — aborts the in-flight
                    chat turn immediately. Mirrors the v1.2.11 Arabic
                    Tools cancel pattern. */}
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

          {chips.length > 0 && !pwaEngineOffline && (
            <div className="ai-drawer-chips">
              {chips.map((s) => (
                <button
                  key={s.id}
                  className="ai-chip"
                  onClick={() => void send(s.query)}
                  title={s.description || s.query}
                >
                  {s.label}
                </button>
              ))}
            </div>
          )}

          {/* v1.2.14-2 (PWA): engine unreachable in browser mode → deactivate
              the composer + suggestion chips (no AI model can run without
              the engine proxy) and say why. History stays visible. */}
          {pwaEngineOffline ? (
            <div className="pwa-ai-notice compact" role="note" aria-live="polite">
              <div className="pwa-ai-notice-content">
                <strong>{t(lang, "pwa_ai_title")}</strong>
                <p>{t(lang, "pwa_ai_body")}</p>
              </div>
            </div>
          ) : (
          <div className="ai-drawer-composer">
            <textarea
              ref={inputRef}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void send(input);
                }
              }}
              placeholder={t(lang, "ai_input_placeholder")}
              rows={2}
            />
            <button
              className="btn-small ai-send"
              onClick={() => void send(input)}
              disabled={!input.trim() || pending}
            >
              {t(lang, "ai_send")}
            </button>
          </div>
          )}
        </div>
      )}
    </>
  );
}
