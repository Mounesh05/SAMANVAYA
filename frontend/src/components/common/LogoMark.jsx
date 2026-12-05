import React from 'react';

/** Samanvaya "S": two threads, cotton and turmeric, meeting at the centre. Sits on the indigo rail or tile. */
export function LogoMark({ size = 20 }) {
  return (
    <svg viewBox="0 0 32 32" width={size} height={size} fill="none" strokeWidth="3.5" strokeLinecap="round" aria-hidden="true">
      <path d="M23.5 8.5H12.5a3.75 3.75 0 0 0 0 7.5H16" stroke="#fff" />
      <path d="M16 16h3.5a3.75 3.75 0 0 1 0 7.5H8.5" stroke="#d39b17" />
    </svg>
  );
}
