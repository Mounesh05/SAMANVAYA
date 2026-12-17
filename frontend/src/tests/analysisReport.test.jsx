import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { withPermissions } from './utils/roleUser';
import { useAuthStore } from '../store/useAuthStore';
import { AnalysisReport } from '../pages/algorithm-intelligence/AnalysisReport';
import { algorithmsApi } from '../api/algorithms.api';

vi.mock('../api/algorithms.api', () => ({ algorithmsApi: { getRun: vi.fn(), generateDiscoveryAdvisory: vi.fn() } }));
afterEach(() => { cleanup(); useAuthStore.setState({ user: null }); });

const run = { run_id: 'RUN-1', project_id: 'p1', status: 'completed', functions: [{ status: 'analyzed', static_status: 'analyzed',
  current: { function_id: 'f1', qualified_name: 'test_search_no_match', path: 'tests/test_algorithms.py', line: 23, language: 'python',
    calls: [{ target: 'linear_search' }, { target: 'make_tasks' }], detected_patterns: [] },
  complexity: { time_complexity: null, space_complexity: 'O(1)', confidence: 'low',
    unknown_reasons: ["Line 24: cost of external 'app.algorithms.linear_search' is not modelled"] } }] };

it('explains discovery bounds and generates AI recommendations on demand', async () => {
  useAuthStore.setState({ user: withPermissions({ role: 'LEAD', employee_id: 'e', org_id: 'org', permissions: ['USE_ENGINEERING_INTELLIGENCE'] }) });
  algorithmsApi.generateDiscoveryAdvisory.mockResolvedValue({ schema: 'algorithm-advisory-v4', status: 'completed', model: 'm',
    evidence: [{ id: 'function-1', function_id: 'f1' }], advisory: { summary: 'Summary text.', limitations: [],
      suggestions: [{ type: 'TEST_PROPOSAL', evidence_refs: ['function-1'], why: 'Why text.', action: 'Add a test.',
        observation: { field: 'space_bound', value: 'O(1)' } }] } });
  const client = new QueryClient();
  render(<QueryClientProvider client={client}><AnalysisReport run={run} kind="discovery" /></QueryClientProvider>);
  expect(screen.getByText("Not bounded · cost of external 'app.algorithms.linear_search' is not modelled")).toBeInTheDocument();
  expect(screen.getByText('O(1)')).toBeInTheDocument();
  expect(screen.getByText('linear_search, make_tasks')).toBeInTheDocument();
  expect(screen.getByText('Not run · discovery is static only')).toBeInTheDocument();
  const assign = vi.fn();
  vi.stubGlobal('location', { ...window.location, assign });
  fireEvent.click(screen.getByRole('button', { name: 'Benchmark this function' }));
  fireEvent.click(screen.getByRole('button', { name: 'Propose requirement' }));
  expect(assign.mock.calls.map(c => c[0])).toEqual([
    '/algorithm-intelligence?section=Experiments&project=p1&run=RUN-1&function=f1',
    '/algorithm-intelligence?section=Requirements&project=p1&run=RUN-1&function=f1']);
  vi.unstubAllGlobals();
  fireEvent.click(screen.getByRole('button', { name: 'View AI recommendations' }));
  fireEvent.click(screen.getByRole('button', { name: 'Generate AI recommendations' }));
  expect(await screen.findByText('Add a test.')).toBeInTheDocument();
  expect(screen.getByText('test_search_no_match')).toBeInTheDocument();
  expect(algorithmsApi.generateDiscoveryAdvisory).toHaveBeenCalledWith('RUN-1');
});
