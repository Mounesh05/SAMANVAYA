import React from 'react';

/** A thread drawn across the loom while data loads. */
export function LoadingState({ message = 'Loading…', minHeight = '240px' }) {
  return (
    <div className="state-wrap state-loading" style={{ minHeight }} role="status" aria-live="polite">
      <svg viewBox="0 0 120 12" width="120" height="12" fill="none" aria-hidden="true">
        <path d="M2 6H118" stroke="var(--border-default)" strokeWidth="1.5" />
        <path className="state-loading-thread" d="M2 6H118" stroke="var(--thread)" strokeWidth="1.5" pathLength="100" />
        <circle className="state-loading-knot" cx="2" cy="6" r="3.5" fill="var(--thread)" />
      </svg>
      <span className="state-text">{message}</span>
    </div>
  );
}
