import React from 'react';
import { AlertTriangle, RotateCcw } from 'lucide-react';
import { Button } from './Button';

/**
 * A failure the user can act on: what broke, what is kept, what to do.
 * `kept` tells them their work or other data is still safe.
 */
export function ErrorState({
  title = "Couldn't load this",
  message = 'The server did not respond as expected.',
  kept = null,
  onRetry = null,
  retryLabel = 'Try again',
  minHeight = '240px',
}) {
  return (
    <div className="state-wrap" style={{ minHeight }}>
      <div role="alert" className="state-panel state-error">
        <AlertTriangle size={18} strokeWidth={2} className="state-error-icon" aria-hidden="true" />
        <div className="state-body">
          <h4 className="state-title">{title}</h4>
          <p className="state-text">{message}</p>
          {kept && <p className="state-kept">{kept}</p>}
          {onRetry && (
            <div className="state-actions">
              <Button variant="secondary" size="sm" leftIcon={<RotateCcw size={14} />} onClick={onRetry}>
                {retryLabel}
              </Button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
