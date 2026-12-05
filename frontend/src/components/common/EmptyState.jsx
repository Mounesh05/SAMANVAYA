import React from 'react';
import { Button } from './Button';

/** Three unwoven threads: nothing has been tied in yet. */
function EmptyThreads() {
  return (
    <svg className="state-threads" viewBox="0 0 96 40" width="96" height="40" fill="none" aria-hidden="true">
      {[8, 20, 32].map((y) => (
        <g key={y}>
          <path d={`M4 ${y}H92`} stroke="currentColor" strokeWidth="1.25" strokeDasharray="3 4" />
          <circle cx={y === 20 ? 48 : y === 8 ? 28 : 68} cy={y} r="3.25" fill="var(--bg-card-solid)" stroke="currentColor" strokeWidth="1.25" />
        </g>
      ))}
    </svg>
  );
}

export function EmptyState({
  title = 'Nothing here yet',
  description = 'Items will appear here once they exist.',
  icon = null,
  actionLabel = null,
  onAction = null,
}) {
  return (
    <div className="state-empty">
      {icon ? <div className="state-empty-icon">{icon}</div> : <EmptyThreads />}
      <h4 className="state-title">{title}</h4>
      <p className="state-text">{description}</p>
      {actionLabel && onAction && (
        <div className="state-actions">
          <Button variant="primary" size="sm" onClick={onAction}>
            {actionLabel}
          </Button>
        </div>
      )}
    </div>
  );
}
