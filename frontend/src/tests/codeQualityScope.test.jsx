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
  expect(screen.getByText(/Verified evidence for this scope: 0 affected package record/)).toBeInTheDocument();
  // Open by default on the Evidence tab, so the details are visible and copyable.
  expect(screen.getByText('Workflow run 45, attempt 2')).toBeVisible();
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
  expect(screen.queryByText(/Tools executed/)).not.toBeInTheDocument();
  expect(screen.queryByText(/Dependency vulnerabilities/)).not.toBeInTheDocument();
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
  expect(screen.getByText(/Local dependency auditing is disabled/)).toBeInTheDocument();
  expect(screen.getByText(/Dependency vulnerabilities: Not measured for this scope. This is not a zero-vulnerability result./))
    .toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Findings' }));
  expect(await screen.findByText('Unused binding')).toBeInTheDocument();
  expect(screen.getByText('module.py')).toBeInTheDocument();
  expect(screen.getByText('Showing 1–1 of 1')).toBeInTheDocument();
});

it('shows verified package details and skipped Python coverage independently of coverage trust', async () => {
  codeQualityApi.getRun.mockResolvedValue({
    run_id: 'fixture', status: 'completed', language: 'python', detected_languages: ['python', 'typescript'],
    quality_analysis_status: 'partial', tools_skipped: ['coverage', 'dependency-advisories-offline'],
    quality_unavailable_reason: "Tool 'dependency-advisories-offline' not available in isolated worker; 'coverage' not available",
    testing: { coverage_unavailable_reason: 'missing_trust_configuration' },
    dependency_advisory_provenance: { scope: 'partial', workflow_run_id: 45, run_attempt: 1, components: [
      { id: 'py', tool: 'pip-audit', status: 'skipped', reason: 'no_exact_python_pins', manifests: ['requirements.txt'] },
      { id: 'npm', tool: 'npm-audit', status: 'complete', manifests: ['frontend/package-lock.json'] },
    ] },
    dependency_advisories: [{ package: 'vitest', severity: 'critical', direct: true,
      installations: [{ version: '3.2.7' }], advisory_ids: ['GHSA-1'], input_paths: ['frontend/package-lock.json'] }],
  });
  show();
  expect(await screen.findByText('python, typescript')).toBeVisible();
  expect(screen.getByText(/Primary language: python/)).toBeVisible();
  fireEvent.click(screen.getByRole('tab', { name: 'Evidence' }));
  expect(screen.getByText(/Coverage and CI test-report workflow trust/)).toBeVisible();
  expect(screen.getByText(/pip-audit .*audit skipped \(no exact Python pins/)).toBeVisible();
  expect(screen.getByText(/npm-audit .* verified audit complete/)).toBeVisible();
  expect(screen.queryByText(/dependency-advisories-offline/)).toBeNull();
  expect(screen.getByText('vitest 3.2.7')).toBeVisible();
  expect(screen.getByText('GHSA-1').closest('p')).toHaveTextContent('Advisories GHSA-1');
  expect(screen.getByText('GHSA-1').tagName).toBe('CODE');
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

it('opens the report returned by a newly submitted quality analysis', async () => {
  codeQualityApi.startAnalysis.mockResolvedValue({ run_id: 'RUN-new' });
  codeQualityApi.getRun.mockResolvedValue({ run_id: 'RUN-new', repository_id: 'PRJ-1', status: 'pending' });
  showHistoryPage();

  await screen.findByRole('option', { name: 'Service Repo' });
  fireEvent.click(screen.getByRole('button', { name: 'Start analysis' }));
  fireEvent.change(screen.getByLabelText(/Analysis project/), { target: { value: 'PRJ-1' } });
  await screen.findByText(/acme\/service/);
  fireEvent.click(screen.getByRole('button', { name: 'Run analysis' }));

  expect(await screen.findByRole('heading', { name: /Analysis Run: RUN-new/ })).toBeVisible();
  expect(codeQualityApi.getRun).toHaveBeenCalledWith('RUN-new');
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

it('scopes dependency evidence to the selection and never reports unrelated components as scored', async () => {
  codeQualityApi.getRun.mockResolvedValue({
    run_id: 'fixture', status: 'completed', language: 'python', detected_languages: ['python'],
    file_scope: 'selected_files', selected_scope: ['backend/'], files_analyzed: 10,
    changed_files: ['backend/app/main.py', 'backend/tests/test_api.py'],
    quality_analysis_status: 'partial', tools_skipped: ['dependency-advisories-offline', 'coverage'],
    execution_provenance: { method: 'quality-snapshot-v1' },
    report_status: 'partial', report_incomplete_reasons: ['dependency_unmeasured', 'coverage_unmeasured'],
    dependency_scope: { rule: 'nearest-manifest-v1', state: 'unmeasured', ungoverned_count: 0, unsupported_inputs: [],
      excluded_package_records: 3, components: [
        { id: 'py', tool: 'pip-audit', status: 'skipped', reason: 'no_exact_python_pins', manifests: ['backend/requirements.txt'], applicable: true },
        { id: 'npm', tool: 'npm-audit', status: 'complete', manifests: ['frontend/package-lock.json', 'frontend/package.json'], applicable: false },
      ] },
  });
  show();
  expect(await screen.findByText('backend/')).toBeVisible();
  expect(screen.getByText(/dependency vulnerabilities were not measured: .*GitHub Sync page/)).toBeVisible();
  expect(screen.queryByText(/did not run/)).toBeNull();
  fireEvent.click(screen.getByRole('tab', { name: 'Evidence' }));
  expect(screen.getByText(/Not measured for this scope. This is not a zero-vulnerability result/)).toBeVisible();
  expect(screen.getByText(/pip-audit · backend\/requirements.txt · audit skipped \(no exact Python pins/)).toBeVisible();
  expect(screen.getByText(/Not applicable to this scope and not scored: frontend\/package-lock.json/)).toBeVisible();
  expect(screen.queryByText(/vitest/i)).toBeNull();
});

it('translates historical raw skip identifiers and leads the overview with actionable findings', async () => {
  codeQualityApi.getRun.mockResolvedValue({
    run_id: 'fixture', status: 'completed', language: 'python', detected_languages: ['python', 'typescript'],
    file_scope: 'repository', quality_analysis_status: 'partial', tools_executed: ['ruff'],
    tools_skipped: ['coverage', 'dependency-advisories-offline'], report_status: 'partial',
    report_incomplete_reasons: ['static_tools_skipped:coverage,dependency-advisories-offline'],
    dependency_advisory_provenance: { scope: 'partial', components: [] }, dependency_advisories: [],
  });
  codeQualityApi.getRunFindings.mockResolvedValue({ total: 2, actionable_total: 1, contextual_total: 1, findings: [
    { id: 'SRC', severity: 'medium', scope: 'source', file_path: 'ci/upload_junit_results.py', line_number: 61, message: 'XML parse' },
    { id: 'CTX', severity: 'high', scope: 'project_context', file_path: 'frontend/tsconfig.json', message: "Cannot find type definition file for 'vite/client'." },
  ] });
  show();
  expect(await screen.findByText(/verified dependency evidence is available for some applicable components/)).toBeVisible();
  expect(screen.getByText(/^test coverage was not measured: the analyzer does not run tests/)).toBeVisible();
  expect(screen.queryByText(/dependency-advisories-offline/)).toBeNull();
  const top = await screen.findByText(/Contextual diagnostic \(reported high\)/);
  expect(top).toBeVisible();
  expect(screen.getByText('Contextual')).toBeVisible();
});

it('shows only contextual diagnostics without implying clean code', async () => {
  codeQualityApi.getRun.mockResolvedValue({ run_id: 'fixture', status: 'completed', quality_analysis_status: 'available',
    tools_executed: ['tsc'], language: 'typescript' });
  codeQualityApi.getRunFindings.mockResolvedValue({ total: 1, actionable_total: 0, contextual_total: 1, findings: [
    { id: 'CTX', severity: 'high', scope: 'project_context', file_path: 'frontend/tsconfig.json', message: 'TS2688' } ] });
  show();
  expect(await screen.findByText(/No actionable findings were recorded by the checks that ran. This is not proof/)).toBeVisible();
});

it('shows a failed quality gate and its unmeasured conditions beside a high score', async () => {
  codeQualityApi.getRun.mockResolvedValue({ run_id: 'fixture', status: 'completed', quality_analysis_status: 'partial',
    tools_executed: ['ruff'], language: 'python', quality_score: 92, quality_grade: 'A', quality_gate: { status: 'failed', conditions: [
      { condition: 'Critical and high findings', limit: '0', value: 2, status: 'failed' },
      { condition: 'Test coverage (%)', limit: 'at least 80', value: null, status: 'not_measured' } ] } });
  codeQualityApi.getRunFindings.mockResolvedValue({ total: 0, findings: [] });
  show();
  expect(await screen.findByText('Quality gate conditions')).toBeVisible();
  expect(screen.getAllByText('Failed')).toHaveLength(2);
  expect(screen.getByText('Not measured')).toBeVisible();
});
