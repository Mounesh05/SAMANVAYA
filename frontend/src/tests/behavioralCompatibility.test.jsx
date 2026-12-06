import React from 'react';
import { afterEach, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { BehavioralCompatibilitySection } from '../pages/code-quality/BehavioralCompatibilitySection';

afterEach(cleanup);

it.each(['INCOMPATIBLE', 'UNVERIFIED', 'CONTRACT_MISSING'])('blocks replacement claims for %s', status => {
  render(<BehavioralCompatibilitySection report={{ status, previous: { name: 'before', language: 'python' }, current: { name: 'after', language: 'typescript' }, phase1_eligible: false,
    checks: [{ candidate: 'after', dataset_id: 'required-path', status: status === 'INCOMPATIBLE' ? 'FAIL' : 'UNVERIFIED', evidence_reference: 'run/results/after/required-path' }],
    unverified_behavior: ['Required validation missing.'] }} />);
  expect(screen.getByRole('heading', { name: `Behavioral compatibility: ${status}` })).toBeInTheDocument();
  expect(screen.getByText(/Blocked; no verified replacement or superiority claim/)).toBeInTheDocument();
  expect(screen.getByText(/run\/results\/after\/required-path/)).toBeInTheDocument();
});

it('limits compatibility claims to tested scope', () => {
  render(<BehavioralCompatibilitySection report={{ status: 'COMPATIBLE_WITHIN_TESTED_CONTRACT', phase1_eligible: true,
    limitations: ['Finite approved validation scope only; no universal equivalence.'] }} />);
  expect(screen.getByText(/measurement prerequisites still apply/)).toBeInTheDocument();
  expect(screen.getByText(/no universal equivalence/)).toBeInTheDocument();
});
