/**
 * Closure W1 / AL2-UI-01..17: the Algorithm Intelligence report in every result state.
 *
 * Each block renders the shipped components (the report, the run page behind its
 * role guard, the workspace, the Code Quality pages) with the API mocked at the
 * adapter. Assertions check what a user sees: names, labels, the absence of
 * invented comparisons, winners or metrics, and no raw JSON.
 */
import React from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { AnalysisReport } from '../pages/algorithm-intelligence/AnalysisReport';
import { AlgorithmRunPage } from '../pages/algorithm-intelligence/RepositoryAnalysis';
import { AlgorithmIntelligencePage } from '../pages/algorithm-intelligence/AlgorithmIntelligencePage';
import { PRAlgorithmIntelligencePanel } from '../pages/code-quality/PRAlgorithmIntelligencePanel';
import { DiscoveredFunctions } from '../pages/code-quality/DiscoveredFunctions';
import { CodeQualityPage } from '../pages/code-quality/CodeQualityPage';
import { RoleGuard } from '../auth/RoleGuard';
import { Sidebar } from '../components/layout/Sidebar';
import { algorithmsApi } from '../api/algorithms.api';
import { codeQualityApi } from '../api/codeQuality.api';
import { projectsApi } from '../api/projects.api';
import { useAuthStore } from '../store/useAuthStore';
import { useThemeStore } from '../store/useThemeStore';
import { permissionsFor } from './utils/roleUser';

vi.mock('../api/algorithms.api', () => ({ algorithmsApi: {
  getPRIntelligence: vi.fn(), getRun: vi.fn(), getExplanation: vi.fn(), explainPRFunction: vi.fn(),
  retryPRAdvisory: vi.fn(), retryBenchmarkAdvisory: vi.fn(), getFunctionCompatibility: vi.fn(),
  getHistory: vi.fn(), getAvailability: vi.fn(), getContracts: vi.fn(), getRequirementSources: vi.fn(),
} }));
vi.mock('../api/codeQuality.api', () => ({ codeQualityApi: {
  getRun: vi.fn(), getHistory: vi.fn(), getDiscoveredFunctions: vi.fn(), getRepositoryFiles: vi.fn(),
  startAnalysis: vi.fn(), getBranches: vi.fn(), getPullRequests: vi.fn(),
} }));
vi.mock('../api/projects.api', () => ({ projectsApi: { list: vi.fn() } }));
vi.mock('../api/github.api', () => ({ githubApi: { getProjectConfig: vi.fn() } }));

const user = role => ({ employee_id: 'E2', name: 'Reviewer', role, org_id: 'O1', is_admin: false, permissions: permissionsFor(role) });
let client;
function mount(node, path = '/') {
  client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}>{node}</MemoryRouter></QueryClientProvider>);
}
const report = (run, props = {}) => mount(<AnalysisReport run={run} {...props} />);
const open = name => fireEvent.click(screen.getByRole('button', { name }));
const page = () => document.body.textContent;
beforeEach(() => {
  vi.resetAllMocks();
  useAuthStore.setState({ user: user('DEVELOPER') });
});
afterEach(() => { cleanup(); client?.clear(); useAuthStore.setState({ user: null }); });

const fn = (name, extra = {}) => ({ function_id: name, qualified_name: name, path: 'app/' + name + '.py', language: 'python', line: 3, end_line: 9, ...extra });
const row = (name, extra = {}) => ({ current: fn(name, { detected_patterns: [{ kind: 'fifo_graph_traversal' }] }), mode: 'A', status: 'analyzed',
  static_status: 'analyzed', comparison_status: 'not_applicable',
  complexity: { status: 'estimated', confidence: 'medium', time_complexity: 'O(V + E)', space_complexity: 'O(V)', limitations: ['Static bound, not a measurement.'] },
  evidence_refs: ['ref-' + name], ...extra });
const run = (functions, extra = {}) => ({ run_id: 'PRI1', project_id: 'P1', repository: 'acme/taskflow', pr_number: 4, status: 'completed',
  head_sha: 'headheadhead00', base_sha: 'basebasebase00', functions, ...extra });

const timing = median => ({ status: 'AVAILABLE', count: 5, median, minimum: median, maximum: median, variability_ratio: 0 });
const candidate = (name, eligibility, correctness, median) => ({ candidate: name, task_eligibility: eligibility, correctness,
  missing_required_dataset_ids: [], constraint_evaluations: [],
  datasets: [{ dataset_id: 'graph', eligibility, correctness, timing: timing(median), memory: { status: 'UNAVAILABLE' }, evidence_reference: 'case:' + name }] });
const decision = (candidates, comparison, extra = {}) => ({ engine_version: '1', policy_id: 'project', policy_version: '1', revision_number: 1, revision_id: 'rev-1',
  task_suitability: { status: extra.task || 'ELIGIBILITY_ONLY', eligible_candidates: candidates.filter(c => c.task_eligibility === 'ELIGIBLE').map(c => c.candidate) },
  candidates, dataset_comparisons: [{ dataset_id: 'graph', winner: null, reason: 'Recorded by the deterministic engine', ...comparison }],
  unknown_requirements: [], missing_evidence: [], unverified_requirements: [], limitations: [], ...extra });
const measured = (results, dec) => ({ run_id: 'ALG1', project_id: 'P1', results, decision: dec });
const cases = (name, correct, seconds) => ({ candidate: name, cases: [{ case_id: 'graph', correct, timings_seconds: [seconds, seconds] }] });

// ---------------------------------------------------------------------------------------------- UI-01
it('UI-01 a single new function shows one standalone card with no comparison vocabulary', async () => {
  report(run([row('bfs_dependencies')]));
  expect(screen.getByRole('heading', { name: 'bfs_dependencies' })).toBeInTheDocument();
  expect(screen.getByText('Standalone')).toBeInTheDocument();
  open('Complexity');
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  for (const label of ['Overview', 'Complexity', 'Benchmarks', 'Validation & constraints', 'Evidence']) {
    open(label);
    expect(page()).not.toMatch(/Previous|\bA\/B\b|winner|speed-?up|faster|slower/i);
  }
});

// ---------------------------------------------------------------------------------------------- UI-02
it('UI-02 a genuine base/head replacement names both revisions and keeps the validated comparison in scope', async () => {
  algorithmsApi.getRun.mockResolvedValue(measured([cases('previous', true, 0.2), cases('current', true, 0.1)],
    decision([candidate('previous', 'ELIGIBLE', 'PASSED', 0.2), candidate('current', 'ELIGIBLE', 'PASSED', 0.1)],
      { status: 'ELIGIBLE_WINNER', winner: 'current' }, { task: 'ELIGIBLE_WINNER' })));
  report(run([row('bfs_dependencies', { mode: 'B', previous: fn('bfs_dependencies'), benchmark_run_id: 'ALG1', comparison_status: 'completed',
    static_previous: { status: 'analyzed', patterns: ['visited_set_tracking'], complexity: { status: 'estimated', time_complexity: 'O(n m)', space_complexity: 'O(n)' } } })]));
  expect(screen.getByText('acme/taskflow · PR #4')).toBeInTheDocument();
  expect(screen.getByText('Revision comparison')).toBeInTheDocument();
  expect(screen.getByText('Revisions: Base basebasebase → Head headheadhead')).toBeInTheDocument();
  open('Complexity');
  const table = screen.getByRole('table');
  expect(within(table).getByRole('columnheader', { name: 'Base basebasebase' })).toBeInTheDocument();
  expect(within(table).getByRole('columnheader', { name: 'Head headheadhead' })).toBeInTheDocument();
  expect(within(table).getByText('O(n m)')).toBeInTheDocument();
  open('Validation & constraints');
  expect(await screen.findByText(/graph: ELIGIBLE_WINNER · Dataset winner: current/)).toBeInTheDocument();
  expect(algorithmsApi.getRun).toHaveBeenCalledWith('ALG1');
});

// ---------------------------------------------------------------------------------------------- UI-03
it('UI-03 same-revision alternatives use their real names and declare no winner before eligibility', async () => {
  algorithmsApi.getRun.mockResolvedValue(measured([cases('merge_sort', null, 0.3), cases('heap_sort', null, 0.2)],
    decision([candidate('merge_sort', 'UNVERIFIED', 'UNVERIFIED', 0.3), candidate('heap_sort', 'UNVERIFIED', 'UNVERIFIED', 0.2)],
      { status: 'INSUFFICIENT_EVIDENCE' }, { task: 'INSUFFICIENT_EVIDENCE' })));
  report(run([row('heap_sort', { mode: 'C', previous: fn('merge_sort'), benchmark_run_id: 'ALG1', comparison_status: 'inconclusive',
    static_previous: { status: 'analyzed', complexity: { status: 'estimated', time_complexity: 'O(n log n)', space_complexity: 'O(n)' } } })]));
  expect(screen.getByText('Same-revision alternatives')).toBeInTheDocument();
  open('Complexity');
  const table = screen.getByRole('table');
  expect(within(table).getByRole('columnheader', { name: 'merge_sort' })).toBeInTheDocument();
  expect(within(table).getByRole('columnheader', { name: 'heap_sort' })).toBeInTheDocument();
  open('Validation & constraints');
  expect(await screen.findByText(/Dataset winner: Not established/)).toBeInTheDocument();
  expect(screen.getByText('Eligible for all required datasets: None verified')).toBeInTheDocument();
  for (const label of ['Overview', 'Complexity', 'Benchmarks', 'Validation & constraints']) {
    open(label);
    await waitFor(() => expect(page()).not.toMatch(/\bPrevious\b|\bCurrent\b|Revisions:/));
  }
});

// ---------------------------------------------------------------------------------------------- UI-04
it('UI-04 two unrelated algorithms are independent cards without a competitor table', async () => {
  report(run([row('bfs_dependencies'), row('parse_config', { current: fn('parse_config', { detected_patterns: [{ kind: 'linear_scan' }] }),
    complexity: { status: 'estimated', confidence: 'high', time_complexity: 'O(n)', space_complexity: 'O(1)' } })]));
  const choice = screen.getByLabelText('Function');
  expect(within(choice).getAllByRole('option').map(o => o.textContent)).toEqual(['bfs_dependencies · app/bfs_dependencies.py', 'parse_config · app/parse_config.py']);
  expect(screen.getByRole('heading', { name: 'bfs_dependencies' })).toBeInTheDocument();
  expect(page()).not.toMatch(/parse_config ·? ?(vs|versus)|linear scan/i);
  fireEvent.change(choice, { target: { value: 'parse_config' } });
  expect(screen.getByRole('heading', { name: 'parse_config' })).toBeInTheDocument();
  expect(screen.getByText('O(n) / O(1)')).toBeInTheDocument();
  open('Complexity');
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
  expect(page()).not.toMatch(/winner|Previous|Same-revision/i);
});

// ---------------------------------------------------------------------------------------------- UI-05
it('UI-05 no recognised pattern and unresolved costs are stated as unknown, with no invented metric', async () => {
  report(run([row('mystery', { current: fn('mystery'), complexity: { status: 'unknown', confidence: 'none', time_complexity: null, space_complexity: null,
    time_complexity_reason: 'loop bound depends on runtime data', unknown_reasons: ['loop bound depends on runtime data'] } })]));
  expect(screen.getByText('Unclassified computational pattern')).toBeInTheDocument();
  expect(screen.getByText('Unknown / Unknown')).toBeInTheDocument();
  open('Complexity');
  expect(screen.getByText('No time bound established: loop bound depends on runtime data')).toBeInTheDocument();
  open('Benchmarks');
  expect(screen.getByText('No measured workload was recorded.')).toBeInTheDocument();
  expect(page()).not.toMatch(/\d+(\.\d+)?\s*(s|ms|seconds|bytes)\b|O\(/);
  expect(algorithmsApi.getRun).not.toHaveBeenCalled();
});

// ---------------------------------------------------------------------------------------------- UI-06
it('UI-06 a missing approved contract keeps static and AI findings and blocks the benchmark with a review action', async () => {
  const onReview = vi.fn();
  report(run([row('schedule', { benchmark_status: 'blocked', benchmark_reason: 'Approved functional contract missing' })], {
    report_status: 'complete', algorithm_advisory: { status: 'completed', model: 'local', completed_at: '2026-11-20',
      advisory: { summary: 'Static findings only; no measurement was possible.', suggestions: [], limitations: [] } } }), { onReview });
  expect(screen.getByText('O(V + E) / O(V)')).toBeInTheDocument();
  expect(screen.getByText('blocked')).toBeInTheDocument();
  expect(screen.getByText('Approved functional contract missing')).toBeInTheDocument();
  open('Review requirements');
  expect(onReview).toHaveBeenCalledTimes(1);
  open('Benchmarks');
  expect(screen.getByText('Approved functional contract missing')).toBeInTheDocument();
  open('AI');
  expect(screen.getByText('Static findings only; no measurement was possible.')).toBeInTheDocument();
  expect(screen.getByText('local · 2026-11-20')).toBeInTheDocument();
  expect(algorithmsApi.getRun).not.toHaveBeenCalled();
});

// ---------------------------------------------------------------------------------------------- UI-07
it('UI-07 an unavailable model leaves static results intact, marks the report incomplete and offers an AI-only retry', async () => {
  const refresh = vi.fn();
  algorithmsApi.retryPRAdvisory.mockResolvedValue({ status: 'queued' });
  report(run([row('bfs_dependencies')], { report_status: 'incomplete',
    algorithm_advisory: { status: 'failed', error: 'Model unavailable', attempt: 1 } }), { refresh });
  expect(screen.getByText('O(V + E) / O(V)')).toBeInTheDocument();
  open('AI');
  expect(screen.getByText('Report: incomplete · AI: failed')).toBeInTheDocument();
  expect(screen.getByText('Model unavailable')).toBeInTheDocument();
  open('Retry AI only');
  await waitFor(() => expect(algorithmsApi.retryPRAdvisory).toHaveBeenCalledWith('PRI1'));
  await waitFor(() => expect(refresh).toHaveBeenCalled());
  open('Overview');
  expect(screen.getByText('O(V + E) / O(V)')).toBeInTheDocument();
});

it('UI-07 the retry is withheld after three attempts and for historical reports', async () => {
  report(run([row('bfs_dependencies')], { report_status: 'incomplete', algorithm_advisory: { status: 'failed', error: 'Model unavailable', attempt: 3 } }));
  open('AI');
  expect(screen.queryByRole('button', { name: 'Retry AI only' })).not.toBeInTheDocument();
  cleanup();
  report(run([row('bfs_dependencies')], { historical_only: true, report_status: 'incomplete', algorithm_advisory: { status: 'failed', attempt: 1 } }));
  open('AI');
  expect(screen.queryByRole('button', { name: 'Retry AI only' })).not.toBeInTheDocument();
});

// ---------------------------------------------------------------------------------------------- UI-08
it('UI-08 a fast candidate with wrong output is ineligible and is never the speed winner', async () => {
  algorithmsApi.getRun.mockResolvedValue(measured([cases('fast_sort', false, 0.01), cases('safe_sort', true, 0.4)],
    decision([candidate('fast_sort', 'INELIGIBLE', 'FAILED', 0.01), candidate('safe_sort', 'ELIGIBLE', 'PASSED', 0.4)],
      { status: 'ELIGIBILITY_ONLY' })));
  report(run([row('safe_sort', { mode: 'C', previous: fn('fast_sort'), benchmark_run_id: 'ALG1', comparison_status: 'completed' })]));
  open('Benchmarks');
  const table = await screen.findByRole('table');
  const fast = within(table).getByText('fast_sort').closest('tr');
  expect(within(fast).getByText('Failed')).toBeInTheDocument();
  open('Validation & constraints');
  expect(await screen.findByText('fast_sort: INELIGIBLE')).toBeInTheDocument();
  expect(screen.getByText(/graph: ELIGIBILITY_ONLY · Dataset winner: Not established/)).toBeInTheDocument();
  expect(screen.getByText('Eligible for all required datasets: safe_sort')).toBeInTheDocument();
  expect(page()).not.toMatch(/winner: fast_sort|fast_sort (wins|is faster)/i);
});

// ---------------------------------------------------------------------------------------------- UI-09
it('UI-09 truncated source retrieval carries a coverage warning and no full-coverage claim', async () => {
  report(run([row('bfs_dependencies')], { analysis_truncated: true }));
  expect(screen.getByRole('status')).toHaveTextContent('Partial source coverage. Some functions or files were omitted.');
  expect(page()).not.toMatch(/all functions|full coverage|complete coverage/i);
});

it('UI-09 the PR list states partial coverage for the same run', async () => {
  algorithmsApi.getPRIntelligence.mockResolvedValue({ analyses: [run([row('bfs_dependencies')], { input_truncated: true })] });
  mount(<PRAlgorithmIntelligencePanel prId="PR1" />);
  expect(await screen.findByText('Analysis is partial; these findings do not cover every PR change.')).toBeInTheDocument();
});

// ---------------------------------------------------------------------------------------------- UI-10
function runRoute(path) {
  return mount(<Routes>
    <Route path="/algorithm-intelligence/:kind/:runId" element={<RoleGuard page="algorithmIntelligence"><AlgorithmRunPage /></RoleGuard>} />
    <Route path="*" element={<p>Home dashboard</p>} />
  </Routes>, path);
}
const discovery = { run_id: 'CQ1', repository_id: 'P1', status: 'completed', commit_sha: 'abcdefabcdef99',
  function_discovery: { functions: [fn('tokenize', { repository_id: 'P1', structure: { static_cost: { status: 'estimated', time_complexity: 'O(n)', space_complexity: 'O(n)' } } })] } };

it('UI-10 a Code Quality discovery links to its authorised Algorithm Intelligence report with only the recorded data', async () => {
  codeQualityApi.getDiscoveredFunctions.mockResolvedValue({ status: 'available', functions: [{ ...fn('tokenize'), repository_id: 'P1', task_status: 'INFERRED',
    task_hypotheses: [], evidence: [], uncertainty: [] }], returned: 1, total: 1 });
  mount(<DiscoveredFunctions runId="CQ1" />);
  expect(await screen.findByRole('link', { name: /Open behavioral validation in Algorithm Intelligence/ }))
    .toHaveAttribute('href', '/algorithm-intelligence/discovery/CQ1?project=P1');
  cleanup();
  codeQualityApi.getRun.mockResolvedValue(discovery);
  runRoute('/algorithm-intelligence/discovery/CQ1?project=P1');
  expect(await screen.findByRole('heading', { name: 'tokenize' })).toBeInTheDocument();
  expect(screen.getByText('O(n) / O(n)')).toBeInTheDocument();
  open('Benchmarks');
  expect(screen.getByText('No measured workload was recorded.')).toBeInTheDocument();
  expect(algorithmsApi.getRun).not.toHaveBeenCalled();
});

it('UI-10 the same deep link sends a role without engineering access to its own dashboard', async () => {
  useAuthStore.setState({ user: user('HR') });
  codeQualityApi.getRun.mockResolvedValue(discovery);
  runRoute('/algorithm-intelligence/discovery/CQ1?project=P1');
  expect(await screen.findByText('Home dashboard')).toBeInTheDocument();
  expect(codeQualityApi.getRun).not.toHaveBeenCalled();
  expect(page()).not.toMatch(/tokenize/);
});

// ---------------------------------------------------------------------------------------------- UI-11
it('UI-11 no supported source gives an empty reason and no invented function', async () => {
  report(run([], { status: 'unsupported', reason: 'No supported source files in this change' }));
  expect(screen.getByText('No supported function evidence was recorded.')).toBeInTheDocument();
  expect(screen.getByText('No supported source files in this change')).toBeInTheDocument();
  expect(screen.queryByLabelText('Function')).not.toBeInTheDocument();
  expect(screen.queryByRole('heading', { level: 4 })).not.toBeInTheDocument();
  open('Complexity');
  expect(page()).not.toMatch(/O\(|Unknown \//);
});

// ---------------------------------------------------------------------------------------------- UI-12
it('UI-12 missing or incompatible measurements give a neutral verdict and no comparison delta', async () => {
  const missing = { ...candidate('current', 'UNVERIFIED', 'PASSED', null) };
  missing.datasets[0].timing = { status: 'UNAVAILABLE', count: 0 };
  algorithmsApi.getRun.mockResolvedValue(measured([cases('previous', true, 0.2), { candidate: 'current', cases: [{ case_id: 'graph', correct: true }] }],
    decision([candidate('previous', 'ELIGIBLE', 'PASSED', 0.2), missing], { status: 'INCOMPARABLE_IMPLEMENTATIONS', reason: 'Different runtimes' },
      { task: 'INSUFFICIENT_EVIDENCE', missing_evidence: [{ candidate: 'current', dataset_id: 'graph', measurement: 'timing', status: 'UNAVAILABLE' }] })));
  report(run([row('bfs_dependencies', { mode: 'B', previous: fn('bfs_dependencies'), benchmark_run_id: 'ALG1', comparison_status: 'inconclusive' })]));
  open('Benchmarks');
  const table = await screen.findByRole('table');
  expect(within(within(table).getAllByText('current')[0].closest('tr')).getByText('Unavailable')).toBeInTheDocument();
  open('Validation & constraints');
  expect(await screen.findByText(/graph: INCOMPARABLE_IMPLEMENTATIONS · Dataset winner: Not established/)).toBeInTheDocument();
  expect(screen.getByText(/current \/ graph: timing UNAVAILABLE/)).toBeInTheDocument();
  expect(page()).not.toMatch(/delta|speed-?up|faster|slower|% (better|worse)/i);
});

// ---------------------------------------------------------------------------------------------- UI-13
it('UI-13 a foreign or missing run shows the same refusal and nothing about the run', async () => {
  const texts = [];
  for (const answer of [() => Promise.reject(new Error('Not found')),
    () => Promise.resolve({ analyses: [{ ...run([row('secret_fn')]), project_id: 'FOREIGN', repository: 'other/private' }] }),
    () => Promise.resolve({ analyses: [] })]) {
    algorithmsApi.getPRIntelligence.mockImplementation(answer);
    runRoute('/algorithm-intelligence/pr/PRI1?project=P1');
    expect(await screen.findByRole('alert')).toHaveTextContent('Report unavailable for this project.');
    expect(page()).not.toMatch(/other\/private|secret_fn|FOREIGN|Not found/);
    texts.push(screen.getByRole('alert').textContent);
    cleanup();
  }
  expect(new Set(texts).size).toBe(1);
});

it('UI-13 a refused benchmark request shows no cached measurement', async () => {
  algorithmsApi.getRun.mockRejectedValue(new Error('Not found'));
  report(run([row('bfs_dependencies', { benchmark_run_id: 'ALG9' })]));
  const key = ['algorithms', 'run', 'ALG9', JSON.stringify(['E2', 'O1']), 'P1'];
  client.setQueryData(key, { ...measured([cases('current', true, 0.1)], null), run_id: 'ALG9' });
  open('Benchmarks');
  await waitFor(() => expect(client.getQueryState(key).status).toBe('error'));
  expect(client.getQueryData(key)).toBeTruthy(); // the cached success is still held, yet not shown
  expect(await screen.findByText('Benchmark evidence could not be loaded.')).toBeInTheDocument();
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
});

// ---------------------------------------------------------------------------------------------- UI-15
it('UI-15 the Code Quality page keeps its findings and offers Algorithm Intelligence as a link only', async () => {
  useAuthStore.setState({ user: user('QA') });
  projectsApi.list.mockResolvedValue([{ id: 'P1', name: 'TaskFlow' }]);
  codeQualityApi.getHistory.mockResolvedValue([]);
  mount(<Routes><Route path="/code-quality" element={<CodeQualityPage />} />
    <Route path="/algorithm-intelligence" element={<p>Algorithm workspace route</p>} /></Routes>, '/code-quality');
  const card = (await screen.findByText(/Function analysis, complexity, benchmarks and requirements are available in a separate workspace/)).parentElement;
  expect(within(card).getAllByRole('button').map(b => b.textContent)).toEqual(['Open Algorithm Intelligence']);
  expect(screen.queryByLabelText('Algorithm analysis report')).not.toBeInTheDocument();
  expect(screen.queryByText(/PR algorithm checks|Pull request analyses|Benchmark history|Requirement/)).not.toBeInTheDocument();
  expect(algorithmsApi.getPRIntelligence).not.toHaveBeenCalled();
  open('Open Algorithm Intelligence');
  expect(await screen.findByText('Algorithm workspace route')).toBeInTheDocument();
});

it('UI-15 Code Quality function discovery has no nested algorithm panel or algorithm request', async () => {
  codeQualityApi.getDiscoveredFunctions.mockResolvedValue({ status: 'available', functions: [{ ...fn('tokenize'), repository_id: 'P1', task_status: 'INFERRED',
    task_hypotheses: [], evidence: [], uncertainty: [] }], returned: 1, total: 1 });
  mount(<DiscoveredFunctions runId="CQ1" />);
  expect(await screen.findByRole('heading', { name: /tokenize/ })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Load behavioral compatibility history' })).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Behavioral compatibility results')).not.toBeInTheDocument();
  expect(Object.values(algorithmsApi).every(call => call.mock.calls.length === 0)).toBe(true);
});

it('UI-15 behavioural validation history moved to the report, loads on request and stays project scoped', async () => {
  algorithmsApi.getFunctionCompatibility.mockResolvedValue({ history: [{ run_id: 'BC1', status: 'COMPATIBLE_WITHIN_TESTED_CONTRACT',
    behavioral_compatibility: { status: 'COMPATIBLE_WITHIN_TESTED_CONTRACT', previous: { name: 'a' }, current: { name: 'b' }, checks: [] } }] });
  report(run([row('tokenize')]));
  open('Validation & constraints');
  expect(algorithmsApi.getFunctionCompatibility).not.toHaveBeenCalled();
  open('Load behavioral compatibility history');
  expect(await screen.findByText('Run BC1 · COMPATIBLE WITHIN TESTED CONTRACT')).toBeInTheDocument();
  expect(algorithmsApi.getFunctionCompatibility).toHaveBeenCalledWith('P1', 'tokenize');
});

// ---------------------------------------------------------------------------------------------- UI-16
it('UI-16 Algorithm Intelligence is its own navigation item and route, separate from Code Quality', async () => {
  useThemeStore.setState({ sidebarCollapsed: false });
  useAuthStore.setState({ user: user('QA') });
  mount(<Sidebar />);
  const links = [...screen.getByRole('navigation').querySelectorAll('a')].map(a => [a.textContent.trim(), a.getAttribute('href')]);
  expect(links).toContainEqual(['Algorithm Intelligence', '/algorithm-intelligence']);
  expect(links).toContainEqual(['Code Quality', '/code-quality']);
});

it('UI-16 a refreshed workspace URL restores the section and project, and history is scoped to it', async () => {
  useAuthStore.setState({ user: user('LEAD') });
  projectsApi.list.mockResolvedValue([{ id: 'P1', name: 'TaskFlow' }, { id: 'P2', name: 'Billing' }]);
  algorithmsApi.getHistory.mockResolvedValue({ history: [{ run_id: 'ALG1', status: 'completed' }] });
  mount(<AlgorithmIntelligencePage />, '/algorithm-intelligence?section=History&project=P1');
  expect(await screen.findByText('ALG1')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'History' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByLabelText('Project')).toHaveValue('P1');
  expect(algorithmsApi.getHistory).toHaveBeenCalledWith('P1', 30);
  expect(algorithmsApi.getHistory).not.toHaveBeenCalledWith('P2', expect.anything());
});

function Where() {
  const location = useLocation();
  const navigate = useNavigate();
  return <><output aria-label="Location">{location.pathname + location.search}</output><button onClick={() => navigate(-1)}>Back</button></>;
}

it('UI-16 choosing a section and project is recorded in the URL and Back returns to the previous view', async () => {
  useAuthStore.setState({ user: user('LEAD') });
  projectsApi.list.mockResolvedValue([{ id: 'P1', name: 'TaskFlow' }, { id: 'P2', name: 'Billing' }]);
  algorithmsApi.getPRIntelligence.mockResolvedValue({ analyses: [] });
  algorithmsApi.getHistory.mockImplementation(id => Promise.resolve({ history: [{ run_id: 'ALG-' + id, status: 'completed' }] }));
  mount(<><AlgorithmIntelligencePage /><Where /></>, '/algorithm-intelligence');
  await screen.findByRole('option', { name: 'TaskFlow' });
  open('History');
  expect(screen.getByLabelText('Location')).toHaveTextContent('/algorithm-intelligence?section=History');
  fireEvent.change(screen.getByLabelText('Project'), { target: { value: 'P2' } });
  expect(await screen.findByText('ALG-P2')).toBeInTheDocument();
  expect(screen.getByLabelText('Location')).toHaveTextContent('/algorithm-intelligence?section=History&project=P2');
  open('Back');
  expect(await screen.findByText('Select a project to continue.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'History' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.queryByText('ALG-P2')).not.toBeInTheDocument();
  open('Back');
  expect(await screen.findByText(/No automatic PR analyses/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Analyses' })).toHaveAttribute('aria-pressed', 'true');
});

it('UI-16 a section and a project chosen in quick succession are both kept', async () => {
  useAuthStore.setState({ user: user('LEAD') });
  projectsApi.list.mockResolvedValue([{ id: 'P1', name: 'TaskFlow' }]);
  algorithmsApi.getPRIntelligence.mockResolvedValue({ analyses: [] });
  algorithmsApi.getHistory.mockResolvedValue({ history: [{ run_id: 'ALG-P1', status: 'completed' }] });
  mount(<><AlgorithmIntelligencePage /><Where /></>, '/algorithm-intelligence');
  await screen.findByRole('option', { name: 'TaskFlow' });
  act(() => { // both events land before React re-renders, as with a fast user
    screen.getByRole('button', { name: 'History' }).click();
    const select = screen.getByLabelText('Project');
    select.value = 'P1';
    select.dispatchEvent(new Event('change', { bubbles: true }));
  });
  expect(await screen.findByText('ALG-P1')).toBeInTheDocument();
  expect(screen.getByLabelText('Location')).toHaveTextContent('/algorithm-intelligence?section=History&project=P1');
});

it('UI-16 the analyses view for one project renders its source and PR panels without a key collision', async () => {
  useAuthStore.setState({ user: user('LEAD') });
  projectsApi.list.mockResolvedValue([{ id: 'P1', name: 'TaskFlow' }]);
  algorithmsApi.getPRIntelligence.mockResolvedValue({ analyses: [] });
  const errors = vi.spyOn(console, 'error').mockImplementation(() => {});
  try {
    mount(<AlgorithmIntelligencePage />, '/algorithm-intelligence?section=Analyses&project=P1');
    expect(await screen.findByText('Analyze source')).toBeInTheDocument();
    expect(await screen.findByText(/No automatic PR analyses/)).toBeInTheDocument();
    expect(errors.mock.calls.flat().join(' ')).not.toMatch(/same key/);
  } finally {
    errors.mockRestore();
  }
});

// ---------------------------------------------------------------------------------------------- UI-17
it('UI-17 a fully populated report is a concise overview with expandable evidence and no raw JSON', async () => {
  const long = 'x'.repeat(5000);
  const dec = decision([{ ...candidate('current', 'ELIGIBLE', 'PASSED', 0.1), constraint_evaluations: [{ constraint_id: 'MAX_LATENCY', status: 'SATISFIED',
    classification: 'REQUIRED', dataset_id: 'graph', source_reference: 'req:1', observed: 0.1, threshold: 0.5, note: long }] }],
  { status: 'ELIGIBILITY_ONLY' }, { policy_snapshot: { id: 'project', constraints: [{ type: 'MAX_LATENCY', value: 0.5 }] }, identities: { evidence: 'fp' },
    policy_fingerprint: 'policy-fp', provenance: { engine: 'deterministic' } });
  algorithmsApi.getRun.mockResolvedValue(measured([cases('current', true, 0.1)], dec));
  const summary = 'The traversal visits each edge once.';
  report(run([row('bfs_dependencies', { benchmark_run_id: 'ALG1', contract_id: 'contract-1', compatibility: 'COMPATIBLE_WITHIN_TESTED_CONTRACT',
    requirement_proposal: { status: 'proposed' }, static: { test_expectations: [{ path: 'tests/test_bfs.py', line: 4 }] } })],
  { report_status: 'complete', limitations: ['Tested workloads only'], algorithm_advisory: { status: 'completed', model: 'local',
    advisory: { summary, limitations: ['Hypothesis only'], suggestions: [{ type: 'EXPLANATION', why: 'Edges are visited once', action: 'Keep the visited set', evidence_refs: ['ref-1'] }] } } }));
  const overview = screen.getByRole('heading', { name: 'bfs_dependencies' }).parentElement;
  expect(within(overview).getAllByRole('definition')).toHaveLength(5);
  expect(overview.textContent.length).toBeLessThan(400);
  expect(page()).not.toContain(summary); // the AI narrative is not repeated in the overview
  for (const label of ['Overview', 'Complexity', 'Benchmarks', 'Validation & constraints', 'AI', 'Evidence']) {
    open(label);
    if (label === 'Validation & constraints') await screen.findByText(/Deterministic decision/);
    if (label === 'Benchmarks') await screen.findByRole('table');
    expect(document.querySelectorAll('pre')).toHaveLength(0);
    expect(page()).not.toMatch(/[{[]\s*"[a-z_]+"\s*:/);
    expect(page()).not.toContain(long);
    document.querySelectorAll('details').forEach(d => expect(d.open).toBe(false));
  }
  open('AI');
  expect(screen.getAllByText(summary)).toHaveLength(1);
  open('Validation & constraints');
  await screen.findByText(/Deterministic decision/);
  expect(screen.getByText('Constraint evidence').closest('details').textContent).toContain('x'.repeat(300) + '…');
});

it('UI-17 separators render as middle dots, not question marks', async () => {
  algorithmsApi.getPRIntelligence.mockResolvedValue({ analyses: [run([row('bfs_dependencies')], { historical_only: true })] });
  mount(<PRAlgorithmIntelligencePanel compact />);
  expect(await screen.findByText('acme/taskflow · PR #4 · Completed · Historical')).toBeInTheDocument();
  expect(page()).not.toMatch(/ \? /);
});
