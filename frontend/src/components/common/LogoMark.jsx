import React from 'react';

/** Samanvaya "S": two halves meeting at the centre. Sits on the blue brand tile. */
export function LogoMark({ size = 20 }) {
  return (
    <svg viewBox="0 0 32 32" width={size} height={size} fill="none" strokeWidth="4" aria-hidden="true">
      <path d="M24 8.5H12.25a3.75 3.75 0 0 0 0 7.5H16" stroke="#fff" />
      <path d="M16 16h3.75a3.75 3.75 0 0 1 0 7.5H8" stroke="#bfdbfe" />
    </svg>
  );
}
