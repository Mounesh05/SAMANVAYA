import React from 'react';

/** Why a form was not saved. What the person typed stays in the form. */
export function FormError({ error }) {
  if (!error) return null;
  return <p role="alert" style={{ fontSize: '0.875rem', color: 'var(--danger)' }}>{error.message || error}</p>;
}
