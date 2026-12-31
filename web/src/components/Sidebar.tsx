/**
 * Sidebar -- the primary navigation for CorpusMind.
 *
 * Modernized design (2026-07):
 *   - Collapsible to icon-only rail (toggle button in header)
 *   - Active item: left accent bar + filled background + brand-color icon
 *   - Group headers: subtle, with chevron rotation animation
 *   - Smooth width transition when collapsing/expanding
 *   - Active corpus card with language badge
 *   - Footer with license + local-first indicator
 *
 * Groups (v1.2.0):
 *   Overview        — Home
 *   Corpora         — Your Corpus + Reference Corpus
 *   Analysis Tools  — Concordance, Vector KWIC, Frequency, Collocation, Keyness, etc.
 *   Learner Research — CAF Report, CIA Compare, Error Patterns
 *   Arabic          — Arabic Tools
 *   AI              — AI Assistant
 *   System          — Settings, User Guide, About
 *   (The parent-app "Vision Suite" tab was removed in v1.2.0 — the vision
 *    workbench lives in the CorpusMind Lens companion.)
 */
import clsx from "clsx";
import { useUI, type NavTarget } from "@/store/ui";
import { useApp } from "@/store/app";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useEngineVersionDisplay } from "@/hooks/useEngineVersion";
import { t, type TranslationKey } from "@/lib/i18n";

// v1.2.9 Student Mode (classroom client): nav targets hidden from students.
// Everything else is read/analysis surface the engine's student allowlist
// permits anyway — the two layers mirror each other (see app/server_mode.py).
const STUDENT_HIDDEN_NAV: NavTarget[] = ["settings"];

interface NavItem {
  id: NavTarget;
  labelKey: TranslationKey;
  icon: string;
}

interface NavGroup {
  id: string;
  labelKey: TranslationKey;
  items: NavItem[];
}

const NAV_GROUPS: NavGroup[] = [
  {
    id: "overview",
    labelKey: "nav_overview",
    items: [
      { id: "home", labelKey: "nav_home", icon: "\u2302" },
      // v2.0.14-rc4: Method Report promoted out of the Keyness toolbar
      // (field report: nobody found it there). Opens the dedicated
      // MethodsReportView for the active corpus.
      { id: "methods-report", labelKey: "nav_methods_report", icon: "\u2261" },
    ],
  },
  {
    id: "corpora",
    labelKey: "nav_file",
    items: [
      { id: "corpus-target", labelKey: "nav_corpus_target", icon: "\u25A4" },
      { id: "corpus-reference", labelKey: "nav_corpus_reference", icon: "\u25C8" },
    ],
  },
  {
    id: "analyze",
    labelKey: "nav_analyze",
    items: [
      { id: "concordance", labelKey: "nav_concordance", icon: "\u2727" },
      { id: "vector-kwic", labelKey: "nav_vector_kwic", icon: "\u2739" },
      { id: "frequency", labelKey: "nav_frequency", icon: "\u2111" },
      { id: "collocation", labelKey: "nav_collocation", icon: "\u2726" },
      { id: "keyness", labelKey: "nav_keyness", icon: "\u2605" },
      { id: "dispersion", labelKey: "nav_dispersion", icon: "\u2234" },
      { id: "ngrams", labelKey: "nav_ngrams", icon: "\u224B" },
      { id: "pos", labelKey: "nav_pos", icon: "\u2135" },
      { id: "grammar", labelKey: "nav_grammar", icon: "\u2699" },
      { id: "dependency", labelKey: "nav_dependency", icon: "\u2192" },
      { id: "discourse", labelKey: "nav_discourse", icon: "\u201D" },
      { id: "vocab", labelKey: "nav_vocab", icon: "\u4E00" },
      { id: "sentiment", labelKey: "nav_sentiment", icon: "\u263A" },
      { id: "metaphor", labelKey: "nav_metaphor", icon: "\u2248" },
      // v2.0.14: corpus-level metrics promoted to the sidebar (were reachable
      // only from the analysis tool-card strip). Icons match their cards.
      { id: "documents", labelKey: "nav_documents", icon: "\u25A4" },
      { id: "readability", labelKey: "nav_readability", icon: "\u25D0" },
      { id: "compare-groups", labelKey: "nav_compare_groups", icon: "\u21C4" },
    ],
  },
  {
    // v1.2.0: Learner Research — CAF, Contrastive Interlanguage Analysis and
    // rule-based error candidates for learner-corpus work (Granger 1998;
    // CAF volume 2022; Lu 2012; ERRANT-lineage annotation).
    id: "learner",
    labelKey: "nav_learner",
    items: [
      { id: "learner-caf", labelKey: "nav_learner_caf", icon: "\u03A3" },
      { id: "learner-compare", labelKey: "nav_learner_compare", icon: "\u21C4" },
      { id: "learner-errors", labelKey: "nav_learner_errors", icon: "\u2691" },
    ],
  },
  {
    id: "arabic",
    labelKey: "nav_arabic",
    items: [
      { id: "arabic", labelKey: "nav_arabic_tools", icon: "\u0639" },
    ],
  },
  {
    id: "ai",
    labelKey: "nav_ai",
    items: [
      { id: "assistant", labelKey: "nav_assistant", icon: "\u272B" },
    ],
  },
  {
    id: "system",
    labelKey: "nav_system",
    items: [
      { id: "settings", labelKey: "nav_settings", icon: "\u2699" },
      { id: "userguide", labelKey: "nav_userguide", icon: "\u2139" },
      { id: "about", labelKey: "nav_about", icon: "\u24D8" },
    ],
  },
];

export function Sidebar() {
  const activeNav = useUI((s) => s.activeNav);
  const setActiveNav = useUI((s) => s.setActiveNav);
  const lang = useUI((s) => s.lang);
  const expandedGroups = useUI((s) => s.expandedGroups);
  const toggleGroup = useUI((s) => s.toggleGroup);
  const sidebarCollapsed = useUI((s) => s.sidebarCollapsed);
  const toggleSidebar = useUI((s) => s.toggleSidebar);
  const studentClient = useUI((s) => s.studentClient);
  const activeCorpusId = useApp((s) => s.activeCorpusId);
  const versionDisplay = useEngineVersionDisplay();

  // v1.2.1: the Lens shell lives in its own repository now, so the
  // Lens-specific group filtering (LENS_GROUP_IDS) is gone — this sidebar
  // always shows the full main-app navigation.
  // v1.2.9: ...except in the student client, where teacher-only nav is cut.
  const visibleGroups = studentClient
    ? NAV_GROUPS.map((g) => ({
        ...g,
        items: g.items.filter((item) => !STUDENT_HIDDEN_NAV.includes(item.id)),
      })).filter((g) => g.items.length > 0)
    : NAV_GROUPS;

  const activeCorpus = useQuery({
    queryKey: ["corpus", activeCorpusId],
    // v1.2.14-7: a corpus deleted since the last session answers HTTP 404
    // once the engine is up; the App-level validator clears the persisted id
    // in that case. Swallow the 404 here so a stale id never mints an issue
    // card on launch — any other failure still propagates.
    queryFn: () =>
      activeCorpusId
        ? api.getCorpus(activeCorpusId).catch((e) => {
            if (String(e).includes("HTTP 404")) return null;
            throw e;
          })
        : Promise.resolve(null),
    enabled: !!activeCorpusId,
  });

  return (
    <nav
      className={clsx("sidebar", { "sidebar-collapsed": sidebarCollapsed })}
      role="navigation"
      aria-label="Main navigation"
    >
      {/* Logo + collapse toggle */}
      <div className="sidebar-header">
        <div className="sidebar-logo">
          <img
            src="/icon-32.png"
            alt="CorpusMind"
            width="28"
            height="28"
          />
          {!sidebarCollapsed && (
            <div className="sidebar-logo-text-group">
              <span className="sidebar-logo-text">
                CorpusMind
              </span>
              <span className="sidebar-logo-version">{versionDisplay}</span>
            </div>
          )}
        </div>
        <button
          className="sidebar-collapse-btn"
          onClick={toggleSidebar}
          title={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
          aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          {sidebarCollapsed ? "\u25B6" : "\u25C0"}
        </button>
      </div>

      {/* Active corpus card */}
      {activeCorpus.data && !sidebarCollapsed && (
        <div className="sidebar-active-corpus">
          <div className="sidebar-active-corpus-label">Active Corpus</div>
          <div className="sidebar-active-corpus-name">{activeCorpus.data.name}</div>
          <div className="sidebar-active-corpus-meta">
            <span className="sidebar-lang-badge">{activeCorpus.data.language.toUpperCase()}</span>
            {(activeCorpus.data.stats?.token_count ?? 0).toLocaleString()} tokens
          </div>
        </div>
      )}

      {/* Navigation */}
      <div className="sidebar-nav">
        {visibleGroups.map((group) => {
          const isExpanded = expandedGroups[group.id] ?? true;
          const hasActiveItem = group.items.some((item) => item.id === activeNav);

          return (
            <div key={group.id} className="sidebar-group">
              {!sidebarCollapsed && (
                <button
                  className={clsx("sidebar-group-header", { "has-active": hasActiveItem })}
                  onClick={() => toggleGroup(group.id)}
                  aria-expanded={isExpanded}
                >
                  <span className={clsx("sidebar-group-chevron", { expanded: isExpanded })}>
                    {"\u25B8"}
                  </span>
                  <span className="sidebar-group-label">{t(lang, group.labelKey)}</span>
                </button>
              )}
              {(sidebarCollapsed || isExpanded) && (
                <div className="sidebar-group-items">
                  {group.items.map((item) => (
                    <button
                      key={item.id}
                      className={clsx("sidebar-item", { active: activeNav === item.id })}
                      onClick={() => setActiveNav(item.id)}
                      title={t(lang, item.labelKey)}
                      aria-current={activeNav === item.id ? "page" : undefined}
                      aria-label={t(lang, item.labelKey)}
                    >
                      <span className="sidebar-item-icon" aria-hidden>{item.icon}</span>
                      {!sidebarCollapsed && (
                        <span className="sidebar-item-label">{t(lang, item.labelKey)}</span>
                      )}
                    </button>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Footer */}
      {!sidebarCollapsed ? (
        <div className="sidebar-footer">
          <span className="sidebar-footer-text">AGPL-3.0</span>
          <span className="sidebar-footer-dot" />
          <span className="sidebar-footer-text">
            {studentClient ? t(lang, "student_status_mode") : "Local-first"}
          </span>
        </div>
      ) : (
        <div className="sidebar-footer sidebar-footer-collapsed" title="AGPL-3.0 · Local-first">
          <span className="sidebar-footer-dot" />
        </div>
      )}
    </nav>
  );
}
