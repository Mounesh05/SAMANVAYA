import React from 'react';

const STATE_WORDS = { verified: 'verified', pending: 'pending', failed: 'failed', skipped: 'not applicable' };

/**
 * One thread knotted at each evidence gate (commit, tests, QA, DevOps, deploy...).
 * steps: [{ label, state: 'verified' | 'pending' | 'failed' | 'skipped', detail? }]
 * Filled knot = verified, hollow = pending, cut madder diamond = failed, faint = skipped.
 * The segment after a gate is solid only once that gate is verified.
 * State is always in words for assistive tech and in the tooltip; never colour alone.
 */
export function EvidenceThread({ steps = [], showLabels = false, label = 'Evidence', className = '' }) {
  if (!steps.length) return null;
  const summary = steps.map((s) => `${s.label}: ${STATE_WORDS[s.state] || s.state}`).join(', ');
  return (
    <ol className={`thread ${showLabels ? 'thread-labelled' : ''} ${className}`} aria-label={`${label}. ${summary}`}>
      {steps.map((step, i) => (
        <li key={step.label} className={`thread-step thread-${step.state}`} title={`${step.label}: ${STATE_WORDS[step.state] || step.state}${step.detail ? ` · ${step.detail}` : ''}`}>
          <span className="thread-knot" aria-hidden="true" />
          {i < steps.length - 1 && <span className="thread-seg" aria-hidden="true" />}
          {showLabels && <span className="thread-label" aria-hidden="true">{step.label}</span>}
        </li>
      ))}
    </ol>
  );
}
