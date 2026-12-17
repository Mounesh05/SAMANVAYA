import React from 'react';
import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { DecisionResults } from '../pages/code-quality/DecisionResults';

it('shows why a case failed instead of a row of unavailable timings', () => {
  const unavailable = { status: 'UNAVAILABLE', count: 0 };
  const decision = { task_suitability: { status: 'NO_ELIGIBLE_IMPLEMENTATION', eligible_candidates: [] },
    candidates: [{ candidate: 'linear_search', task_eligibility: 'INELIGIBLE', correctness: 'FAIL', missing_required_dataset_ids: [],
      constraint_evaluations: [], datasets: [{ dataset_id: 'match', eligibility: 'INELIGIBLE', correctness: 'FAIL',
        timing: unavailable, memory: { status: 'UNAVAILABLE' }, evidence_reference: 'ALG-1/results/linear_search/datasets/match' }] }],
    dataset_comparisons: [], unknown_requirements: [], missing_evidence: [], limitations: [] };
  const results = [{ candidate: 'linear_search', cases: [{ case_id: 'match', error: "AttributeError: 'dict' object has no attribute 'title'", timing_error: 'Timing not reached' }] }];
  render(<DecisionResults decision={decision} results={results} />);
  expect(screen.getByText("Failure: AttributeError: 'dict' object has no attribute 'title'")).toBeInTheDocument();
  expect(screen.getByText(/Timing not measured \(Timing not reached\)/)).toBeInTheDocument();
  expect(screen.queryByText(/median unavailable/)).not.toBeInTheDocument();
});
