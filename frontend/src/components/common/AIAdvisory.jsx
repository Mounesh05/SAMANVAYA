import React from 'react';
import { Link2, ShieldAlert, CircleSlash } from 'lucide-react';

/** The advisory mark: a single knot on a thread. AI output always wears it. */
function AdvisoryKnot() {
  return (
    <svg viewBox="0 0 20 20" width="18" height="18" fill="none" aria-hidden="true">
      <path d="M1 10h5.5M13.5 10H19" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      <circle cx="10" cy="10" r="3.5" stroke="currentColor" strokeWidth="1.5" />
      <circle cx="10" cy="10" r="1.25" fill="currentColor" />
    </svg>
  );
}

/**
 * Frame for every AI-generated response. It says it is advice, how well it is grounded, and where it came from.
 * - grounding: number of verified sources (renders "Grounded in N sources"), 0 renders a "verify first" warning,
 *   null/undefined renders nothing (the caller explains grounding itself).
 * - state: 'ready' | 'unavailable'. Unavailable dims the frame; the caller's children explain why and what still works.
 * - source: short provenance line, e.g. "Ollama · 09:51".
 * - label: accessible region name when it must differ from the visible title.
 * The frame adds no disclaimer text of its own: callers own their wording.
 */
export function AIAdvisory({
  title = 'AI advisory',
  label = null,
  grounding,
  groundingLabel,
  state = 'ready',
  source = null,
  actions = null,
  footnote = null,
  children,
  className = '',
  style,
}) {
  return (
    <section className={`ai-advisory ai-advisory-${state} ${className}`} style={style} aria-label={label || title}>
      <header className="ai-advisory-head">
        <span className="ai-advisory-mark"><AdvisoryKnot /></span>
        <h3 className="ai-advisory-title">{title}</h3>
        <span className="ai-tag">AI advisory</span>
        <span className="ai-advisory-meta">
          {state === 'unavailable' ? (
            <span className="ai-grounding ai-grounding-off"><CircleSlash size={13} aria-hidden="true" />Unavailable</span>
          ) : grounding > 0 ? (
            <span className="ai-grounding ai-grounding-ok">
              <Link2 size={13} aria-hidden="true" />{groundingLabel || `Grounded in ${grounding} ${grounding === 1 ? 'source' : 'sources'}`}
            </span>
          ) : grounding === 0 ? (
            <span className="ai-grounding ai-grounding-warn"><ShieldAlert size={13} aria-hidden="true" />Not grounded: verify first</span>
          ) : null}
          {source && <span className="ai-source">{source}</span>}
        </span>
      </header>
      {/* The caveat is read before the advice, not after it. */}
      {footnote && <p className="ai-advisory-note">{footnote}</p>}
      <div className="ai-advisory-body">{children}</div>
      {actions && (
        <footer className="ai-advisory-foot">
          <div className="ai-advisory-actions">{actions}</div>
        </footer>
      )}
    </section>
  );
}

/** A source an AI claim points to: file:line, a CI run, a finding. Links when an href exists. */
export function AICitation({ href, children }) {
  return href
    ? <a className="ai-cite" href={href} target={href.startsWith('http') ? '_blank' : undefined} rel="noreferrer">{children}</a>
    : <code className="ai-cite">{children}</code>;
}
