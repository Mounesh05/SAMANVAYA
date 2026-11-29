import React from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { CodeQualityPage } from '../pages/code-quality/CodeQualityPage';
import { RunDetailPage } from '../pages/code-quality/RunDetailPage';
import { codeQualityApi } from '../api/codeQuality.api';
import { projectsApi } from '../api/projects.api';
import { githubApi } from '../api/github.api';
import { algorithmsApi } from '../api/algorithms.api';
import { useAuthStore } from '../store/useAuthStore';
import { PERMISSIONS } from '../auth/permissions';

vi.mock('../api/codeQuality.api', () => ({
  codeQualityApi: {
    startAnalysis: vi.fn(),
    getRun: vi.fn(),
    getRunFindings: vi.fn(),
    getDiscoveredFunctions: vi.fn(),
    getHistory: vi.fn(),
    getBranches: vi.fn(),
    getRepositoryFiles: vi.fn(),
    getPullRequests: vi.fn(),
  },
}));
vi.mock('../api/projects.api', () => ({ projectsApi: { list: vi.fn() } }));
vi.mock('../api/github.api', () => ({ githubApi: { getProjectConfig: vi.fn() } }));
vi.mock('../api/algorithms.api', () => ({
  algorithmsApi: {
    getPRIntelligence: vi.fn(),
    getAvailability: vi.fn(),
    getCompatibilityRuns: vi.fn(),
    getRelationships: vi.fn(),
    getRequirementSources: vi.fn(),
    getContracts: vi.fn(),
    getHistory: vi.fn(),
  },
}));

let client;
function show() {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/code-quality/runs/fixture']}><Routes>
    <Route path="/code-quality/runs/:runId" element={<RunDetailPage />} />
  </Routes></MemoryRouter></QueryClientProvider>);
}
function showHistoryPage() {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/code-quality']}><Routes>
    <Route path="/code-quality" element={<CodeQualityPage />} />
    <Route path="/code-quality/runs/:runId" element={<RunDetailPage />} />
  </Routes></MemoryRouter></QueryClientProvider>);
}
beforeEach(() => {
  vi.resetAllMocks();
  useAuthStore.setState({
    user: {
      employee_id: 'QA-1',
      org_id: 'ORG-A',
      role: 'QA',
      permissions: [PERMISSIONS.VIEW_CODE_QUALITY, PERMISSIONS.TRIGGER_CODE_ANALYSIS],
    },
  });
  codeQualityApi.getRunFindings.mockResolvedValue({ findings: [], total: 0 });
  codeQualityApi.getDiscoveredFunctions.mockResolvedValue({ status: 'available', functions: [], total: 0 });
  codeQualityApi.getHistory.mockResolvedValue({ repository_id: 'PRJ-1', history: [], count: 0 });
  projectsApi.list.mockResolvedValue([{ id: 'PRJ-1', name: 'Service Repo' }]);
  githubApi.getProjectConfig.mockResolvedValue({
    repository_owner: 'acme',
    repository_name: 'service',
    default_branch: 'main',
  });
  codeQualityApi.getBranches.mockResolvedValue({
    default_branch: 'main',
    branches: [{ name: 'main' }, { name: 'release/v2' }],
    branches_available: true,
  });
  codeQualityApi.getRepositoryFiles.mockResolvedValue({
    repository_id: 'PRJ-1',
    ref: 'main',
    commit_sha: 'a'.repeat(40),
    files: ['backend/app.py', 'frontend/App.tsx'],
    directories: ['backend', 'frontend'],
    total_supported_files: 2,
    max_files_per_run: 100,
  });
  codeQualityApi.getPullRequests.mockResolvedValue({
    pull_requests: [
      { number: 17, title: 'Fix quality scope', state: 'open', base_ref: 'main', head_ref: 'feat/scope' },
    ],
  });
  algorithmsApi.getPRIntelligence.mockResolvedValue({ analyses: [] });
  algorithmsApi.getAvailability.mockResolvedValue({ available: false });
  algorithmsApi.getCompatibilityRuns.mockResolvedValue({ runs: [] });
  algorithmsApi.getRelationships.mockResolvedValue({ relationships: [] });
  algorithmsApi.getRequirementSources.mockResolvedValue({ sources: [] });
  algorithmsApi.getContracts.mockResolvedValue({ contracts: [] });
  algorithmsApi.getHistory.mockResolvedValue({ history: [] });
});
afterEach(() => { cleanup(); client?.clear(); });

it('limits a numeric comparison to the scope both partial revisions measured', async () => {
  codeQualityApi.getRun.mockResolvedValue({
    run_id: 'fixture', status: 'completed', kind: 'pr_quality_comparison', quality_analysis_status: 'partial',
    quality_score: 95, quality_comparison: { delta: 0, base_status: 'partial', head_status: 'partial' },
  });
  show();
  expect(await screen.findByText('Quality score change: 0')).toBeInTheDocument();
  expect(screen.getByText(/only the tools and metrics measured on both revisions/)).toBeInTheDocument();
});

it('shows imported tests and advisory results with their workflow attempt', async () => {
  codeQualityApi.getRun.mockResolvedValue({
    run_id: 'fixture', status: 'completed', quality_analysis_status: 'available', quality_score: 95,
    testing: { total_tests: 3, passed_tests: 2, failed_tests: 0, skipped_tests: 1,
      test_count_provenance: { scope: 'required_published_ci_suites', workflow_run_id: 45, run_attempt: 2 } },
    dependency_advisory_provenance: { workflow_run_id: 45, run_attempt: 2 },
    dependency_advisories: [],
  });
  show();
  fireEvent.click(await screen.findByRole('tab', { name: /evidence/i }));
  expect(screen.getByText(/Published CI suites: 3 tests, 2 passed, 0 failed, 1 skipped. Workflow run 45, attempt 2/))
    .toBeInTheDocument();
  expect(screen.getByText(/Imported dependency advisories: 0 for the pinned manifests. Workflow run 45, attempt 2/))
    .toBeInTheDocument();
});

it('does not present discovery-only snapshots as clean quality analysis', async () => {
  codeQualityApi.getRun.mockResolvedValue({ run_id: 'fixture', status: 'completed', analysis_level: 'purpose_discovery', language: 'python' });
  show();
  expect(await screen.findByText('Discovery finished · quality not run')).toBeInTheDocument();
  // Phase 1: a discovery-only run is not a quality report: no score cards, tabs or AI.
  expect(screen.getByText(/Quality and risk were not measured/)).toBeInTheDocument();
  expect(screen.queryByRole('tab', { name: 'Overview' })).not.toBeInTheDocument();
  expect(screen.queryByText(/Quality score/)).not.toBeInTheDocument();
  expect(screen.queryByText(/0 issues|passes all quality/)).not.toBeInTheDocument();
});

it('shows partial tools and unavailable coverage with recorded findings', async () => {
  codeQualityApi.getRun.mockResolvedValue({
    run_id: 'fixture', status: 'completed', quality_analysis_status: 'partial',
    tools_executed: ['ruff'], tools_skipped: ['bandit', 'dependency-advisories-offline'],
    quality_unavailable_reason: 'Bandit unavailable',
    execution_provenance: { method: 'quality-snapshot-v1' },
  });
  codeQualityApi.getRunFindings.mockResolvedValue({ total: 1, findings: [{ file_path: 'module.py', line_number: 4, message: 'Unused binding', severity: 'low' }] });
  show();
  expect(await screen.findByText('Partially analyzed')).toBeInTheDocument();
  expect(await screen.findByText(/Unused binding/)).toBeInTheDocument();  // Overview: highest-priority findings
  fireEvent.click(screen.getByRole('tab', { name: 'Evidence' }));
  expect(screen.getByText('Bandit unavailable')).toBeInTheDocument();
  expect(screen.getByText('Test coverage: Not measured')).toBeInTheDocument();
  expect(screen.getByText(/coverage report for this revision/)).toBeInTheDocument();
  expect(screen.getByText(/cannot reach advisory databases/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Findings' }));
  expect(await screen.findByText('Unused binding')).toBeInTheDocument();
  expect(screen.getByText('module.py')).toBeInTheDocument();
  expect(screen.getByText('Showing 1–1 of 1')).toBeInTheDocument();
});

it('does not replace retrieval failures with zero findings', async () => {
  codeQualityApi.getRun.mockResolvedValue({ run_id: 'fixture', status: 'completed', tools_executed: ['ruff'] });
  codeQualityApi.getRunFindings.mockRejectedValue(new Error('Evidence unavailable'));
  show();
  expect(await screen.findByText('Evidence unavailable')).toBeInTheDocument();
  expect(screen.getByText('Retrieval failed')).toBeInTheDocument();
  expect(screen.queryByText(/No findings recorded/)).not.toBeInTheDocument();
});

it('preserves a measured zero score as distinct from unavailable', async () => {
  codeQualityApi.getRun.mockResolvedValue({ run_id: 'fixture', status: 'completed',
    quality_analysis_status: 'available', file_scope: 'repository', tools_executed: ['ruff'],
    quality_score: 0, quality_grade: 'F', risk_score: 0, testing: { coverage_percentage: 0 } });
  show();
  await screen.findByText('Completed');
  expect(screen.getByText('Quality score').parentElement).toHaveTextContent(/^Quality score0/);
  expect(screen.queryByText('Quality score unavailable')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Evidence' }));
  expect(screen.getByText('Source scope: Whole revision')).toBeInTheDocument();
  expect(screen.getByText('Tools executed: ruff')).toBeInTheDocument();
  expect(screen.getByText('Test coverage: 0%')).toBeInTheDocument();
});

it('shows the coverage source, actual counting units and rounded aggregate', async () => {
  codeQualityApi.getRun.mockResolvedValue({ run_id: 'fixture', status: 'completed', file_scope: 'repository',
    testing: { coverage_percentage: 100 * 107 / 292, coverage_provenance: {
      scope: 'repository', aggregation_method: 'count_weighted', components: [
        { artifact_id: 1, test_suite: 'Backend', measurement_unit: 'executable_statements', covered_count: 78, measured_count: 87 },
        { artifact_id: 2, test_suite: 'Frontend', measurement_unit: 'executable_lines', covered_count: 29, measured_count: 205 },
      ],
    } } });
  show();
  await screen.findByText('Completed');
  fireEvent.click(screen.getByRole('tab', { name: 'Evidence' }));
  expect(screen.getByText('Test coverage: 36.64% (whole repository)')).toBeInTheDocument();
  const breakdown = screen.getByRole('list', { name: 'Coverage breakdown' });
  expect(breakdown).toHaveTextContent('Backend: 78/87 executable statements');
  expect(breakdown).toHaveTextContent('Frontend: 29/205 executable lines');
});

it('defaults to whole-repository analysis with branch selector and supports selected-files and PR comparison modes', async () => {
  codeQualityApi.startAnalysis.mockResolvedValue({});
  showHistoryPage();

  await screen.findByRole('option', { name: 'Service Repo' });
  fireEvent.click(screen.getByRole('button', { name: 'Start analysis' }));
  const repoTab = screen.getByRole('tab', { name: /Whole repository/i });
  expect(repoTab).toHaveAttribute('aria-selected', 'true');
  fireEvent.change(screen.getByLabelText(/Analysis project/), { target: { value: 'PRJ-1' } });
  expect(await screen.findByText(/acme\/service/)).toBeInTheDocument();

  // Select a non-default branch without PR or filenames
  await screen.findByRole('option', { name: 'release/v2' });
  fireEvent.change(screen.getByLabelText('Branch'), { target: { value: 'release/v2' } });
  fireEvent.click(screen.getByRole('button', { name: 'Run analysis' }));
  await waitFor(() => expect(codeQualityApi.startAnalysis).toHaveBeenCalledWith(expect.objectContaining({
    repository_id: 'PRJ-1',
    file_scope: 'repository',
    repository_ref: 'release/v2',
    changed_files: [],
    pr_number: null,
  })));

  // Reopen modal and test Selected files browser (directory & file selection, no PR)
  fireEvent.click(await screen.findByRole('button', { name: 'Start analysis' }));
  fireEvent.click(screen.getByRole('tab', { name: /Selected files/i }));
  expect(await screen.findByText('backend/app.py')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'backend/' }));
  fireEvent.click(screen.getByRole('button', { name: 'Run analysis' }));
  await waitFor(() => expect(codeQualityApi.startAnalysis).toHaveBeenLastCalledWith(expect.objectContaining({
    repository_id: 'PRJ-1',
    file_scope: 'selected_files',
    changed_files: ['backend/'],
    pr_number: null,
  })));

  // Reopen modal and test PR comparison mode without manually entering filenames
  fireEvent.click(await screen.findByRole('button', { name: 'Start analysis' }));
  fireEvent.click(screen.getByRole('tab', { name: /PR comparison/i }));
  fireEvent.change(await screen.findByLabelText('Pull request'), { target: { value: '17' } });
  fireEvent.click(screen.getByRole('button', { name: 'Run analysis' }));
  await waitFor(() => expect(codeQualityApi.startAnalysis).toHaveBeenLastCalledWith(expect.objectContaining({
    repository_id: 'PRJ-1',
    file_scope: 'pr_comparison',
    pr_number: 17,
    changed_files: [],
  })));
});

it('shows PR comparison scope for active/failed runs, legacy scopes, measurement gaps, and PR fetch errors', async () => {
  codeQualityApi.getHistory.mockResolvedValue({
    repository_id: 'PRJ-1',
    history: [
      {
        run_id: 'RUN-PENDING-PR',
        status: 'pending',
        file_scope: 'pr_comparison',
        changed_files: [],
        pr_number: 17,
        language: 'unknown',
        created_at: '2026-11-27T10:00:00Z',
      },
      {
        run_id: 'RUN-LEGACY-GAPS',
        status: 'completed',
        quality_analysis_status: 'partial',
        changed_files: ['a.py'],
        source_selection_count: 1,
        files_analyzed: 1,
        language: 'python',
        quality_score: 88,
        quality_grade: 'B',
        risk_score: 15,
        risk_level: 'low',
        created_at: '2026-11-27T09:00:00Z',
      },
    ],
    count: 2,
  });
  codeQualityApi.getPullRequests.mockRejectedValue(new Error('GitHub PR list unavailable'));
  codeQualityApi.startAnalysis.mockResolvedValue({});
  showHistoryPage();

  expect(await screen.findByText('RUN-PENDING-PR')).toBeInTheDocument();
  expect(screen.getByText('PR comparison')).toBeInTheDocument();
  expect(screen.getByText('Selected files')).toBeInTheDocument();
  expect(screen.getByText('Analyzed with measurement gaps')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'Start analysis' }));
  fireEvent.click(screen.getByRole('tab', { name: /PR comparison/i }));
  const prError = await screen.findByText(/Could not load pull requests \(GitHub PR list unavailable\)/);
  expect(prError).toHaveAttribute('role', 'alert');
  fireEvent.change(screen.getByLabelText(/Pull request number/), { target: { value: '42' } });
  fireEvent.click(screen.getByRole('button', { name: 'Run analysis' }));
  await waitFor(() => expect(codeQualityApi.startAnalysis).toHaveBeenCalledWith(expect.objectContaining({
    repository_id: 'PRJ-1',
    file_scope: 'pr_comparison',
    pr_number: 42,
    changed_files: [],
  })));
});

it('resets purpose_discovery when switching to PR comparison and toggles bare directory chips cleanly', async () => {
  codeQualityApi.startAnalysis.mockResolvedValue({});
  showHistoryPage();

  await screen.findByRole('option', { name: 'Service Repo' });
  fireEvent.click(screen.getByRole('button', { name: 'Start analysis' }));
  await screen.findByText(/acme\/service/);

  // Typing a bare directory name ("backend") and clicking the "backend/" chip should toggle it off cleanly
  fireEvent.click(screen.getByRole('tab', { name: /Selected files/i }));
  expect(await screen.findByText('backend/app.py')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText(/Changed files/), { target: { value: 'backend' } });
  const backendChip = screen.getByRole('button', { name: 'backend/' });
  expect(backendChip).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(backendChip);
  expect(screen.getByLabelText(/Changed files/)).toHaveValue('');
  expect(backendChip).toHaveAttribute('aria-pressed', 'false');

  // Selecting Function discovery then switching to PR comparison resets analysis_level to standard
  fireEvent.change(screen.getByLabelText('Analysis level'), { target: { value: 'purpose_discovery' } });
  fireEvent.click(screen.getByRole('tab', { name: /PR comparison/i }));
  fireEvent.change(await screen.findByLabelText('Pull request'), { target: { value: '17' } });
  fireEvent.click(screen.getByRole('button', { name: 'Run analysis' }));
  await waitFor(() => expect(codeQualityApi.startAnalysis).toHaveBeenCalledWith(expect.objectContaining({
    repository_id: 'PRJ-1',
    file_scope: 'pr_comparison',
    analysis_level: 'standard',
    pr_number: 17,
  })));
});
