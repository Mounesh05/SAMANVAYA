import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { renderWithProviders } from '../../tests/utils/test-utils';
import { githubApi } from '../../api/github.api';
import { GitHubSyncPage } from './GitHubSyncPage';
import { useAuthStore } from '../../store/useAuthStore';
import { withPermissions } from '../../tests/utils/roleUser';

vi.mock('../../api/github.api', () => ({
  githubApi: {
    checkHealth: vi.fn(),
    getProjectConfig: vi.fn(),
    saveProjectConfig: vi.fn(),
    syncPullRequest: vi.fn(),
    provisionQaWorkflow: vi.fn(),
  },
}));

const quality = {
  quality_score: 83,
  quality_grade: 'B',
  dimension_scores: { static_security: 90, testing: 80, complexity: 70, architecture: 100, duplication: 75 },
  penalties: { static_security: 10, testing: 20, complexity: 30, architecture: 0, duplication: 25 },
};
const risk = { risk_score: 27, risk_level: 'low', risk_factors: [], dimension_scores: { size: 12 } };
const engineResults = { schema_version: 'engine-results-v1', quality, risk };

async function submitResult(analysis, report) {
  githubApi.syncPullRequest.mockResolvedValue({
    message: 'PR synced successfully',
    risk_score: risk.risk_score,
    risk_level: risk.risk_level,
    ai_analysis: analysis,
    code_quality_report: report,
    details: { code_quality_report: report, engine_results_v1: engineResults },
  });
  renderWithProviders(<GitHubSyncPage />);
  const button = screen.getByRole('button', { name: 'Sync & Analyze Pull Request' });
  const form = within(button.closest('form'));
  fireEvent.change(form.getByLabelText(/Repository Owner/), { target: { value: 'owner' } });
  fireEvent.change(form.getByLabelText(/Repository Name/), { target: { value: 'repo' } });
  fireEvent.change(form.getByLabelText(/PR Number/), { target: { value: '7' } });
  fireEvent.change(form.getByLabelText(/Target Project ID/), { target: { value: 'P1' } });
  fireEvent.click(button);
  await screen.findByText('PR synced successfully');
  expect(githubApi.syncPullRequest).toHaveBeenCalledWith({
    owner: 'owner', repo: 'repo', pr_number: 7, project_id: 'P1', use_ai: true,
  });
}

describe('GitHubSyncPage report compatibility', () => {
  beforeEach(() => {
    useAuthStore.setState({ user: withPermissions({ employee_id: 'A', role: 'DEVELOPER', org_id: 'O1' }) });
    githubApi.checkHealth.mockResolvedValue({ status: 'operational' });
    githubApi.getProjectConfig.mockResolvedValue(null);
  });

  it('shows a failed connection and retries the health check without clearing the form', async () => {
    githubApi.checkHealth.mockResolvedValueOnce({ status: 'error', message: 'GitHub connection failed' })
      .mockResolvedValueOnce({ status: 'operational' });
    renderWithProviders(<GitHubSyncPage />);
    expect(await screen.findByText('GitHub connection failed')).toBeVisible();
    const projectInput = screen.getByLabelText(/Target Project ID/);
    fireEvent.change(projectInput, { target: { value: 'P1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Refresh Status' }));
    expect(await screen.findByText(/GitHub connection is operational/)).toBeVisible();
    expect(projectInput).toHaveValue('P1');
  });

  it.each([false, true])('saves a repository with a developer mapping present: %s', async (withMapping) => {
    const config = {
      project_id: 'P1',
      repository_owner: 'owner',
      repository_name: 'repo',
      repository_url: 'https://github.com/owner/repo',
      default_branch: 'main',
      developer_mappings: withMapping ? [{ employee_id: 'E1', github_username: 'dev', branch: 'feature' }] : [],
    };
    githubApi.saveProjectConfig.mockClear();
    githubApi.saveProjectConfig.mockResolvedValue(config);
    renderWithProviders(<GitHubSyncPage />);
    const save = screen.getByRole('button', { name: 'Validate & Save Configuration' });
    const form = within(save.closest('form'));
    for (const [label, value] of [
      ['Project ID', config.project_id],
      ['Repository Owner', config.repository_owner],
      ['Repository Name', config.repository_name],
      ['Repository URL', config.repository_url],
    ]) {
      fireEvent.change(form.getByLabelText(label, { exact: false }), { target: { value } });
    }
    await waitFor(() => expect(save).toBeEnabled());
    if (withMapping) {
      fireEvent.change(form.getByLabelText(/Employee ID/), { target: { value: ' E1 ' } });
      expect(save).toBeDisabled();
      fireEvent.change(form.getByLabelText(/GitHub Username/), { target: { value: 'dev' } });
      fireEvent.change(form.getByLabelText(/Developer Branch/), { target: { value: ' feature ' } });
    } else {
      fireEvent.change(form.getByLabelText(/Developer Branch/), { target: { value: '   ' } });
    }
    fireEvent.click(save);
    await waitFor(() => expect(githubApi.saveProjectConfig).toHaveBeenCalledExactlyOnceWith('P1', config));
  });

  it('maps several developers and refuses the same GitHub account twice', async () => {
    const saved = [{ employee_id: 'E1', github_username: 'dev', branch: 'feature' }];
    githubApi.getProjectConfig.mockResolvedValue({ project_id: 'P1', repository_owner: 'owner', repository_name: 'repo',
      repository_url: 'https://github.com/owner/repo', default_branch: 'main', developer_mappings: saved });
    githubApi.saveProjectConfig.mockClear();
    githubApi.saveProjectConfig.mockImplementation(async (_, body) => body);
    renderWithProviders(<GitHubSyncPage />);
    const save = screen.getByRole('button', { name: 'Validate & Save Configuration' });
    const form = within(save.closest('form'));
    fireEvent.change(form.getByLabelText('Project ID', { exact: false }), { target: { value: 'P1' } });
    expect(await form.findByDisplayValue('dev')).toBeVisible();
    fireEvent.click(form.getByRole('button', { name: 'Add developer' }));
    fireEvent.change(form.getByLabelText(/Employee ID \(developer 2\)/), { target: { value: 'E2' } });
    fireEvent.change(form.getByLabelText(/GitHub Username \(developer 2\)/), { target: { value: 'DEV' } });
    fireEvent.change(form.getByLabelText(/Developer Branch \(developer 2\)/), { target: { value: 'main' } });
    expect(screen.getByText(/can be mapped only once/)).toBeVisible();
    expect(save).toBeDisabled();
    fireEvent.change(form.getByLabelText(/GitHub Username \(developer 2\)/), { target: { value: 'second' } });
    await waitFor(() => expect(save).toBeEnabled());
    fireEvent.click(save);
    await waitFor(() => expect(githubApi.saveProjectConfig).toHaveBeenCalledWith('P1', expect.objectContaining({
      developer_mappings: [saved[0], { employee_id: 'E2', github_username: 'second', branch: 'main' }] })));
    fireEvent.click(form.getByRole('button', { name: 'Remove developer 1' }));
    expect(form.queryByDisplayValue('dev')).toBeNull();
  });

  it('loads a connected project without re-entering repository or developer details', async () => {
    githubApi.getProjectConfig.mockResolvedValue({
      project_id: 'P1', repository_owner: 'owner', repository_name: 'repo', repository_url: 'https://github.com/owner/repo',
      default_branch: 'main', developer_mappings: [{ employee_id: 'E1', github_username: 'dev', branch: 'feature' }],
    });
    renderWithProviders(<GitHubSyncPage />);
    const save = screen.getByRole('button', { name: 'Validate & Save Configuration' });
    const form = within(save.closest('form'));
    fireEvent.change(form.getByLabelText('Project ID', { exact: false }), { target: { value: 'P1' } });
    expect(await screen.findByText(/Saved repository configuration loaded/)).toBeVisible();
    expect(form.getByLabelText(/Repository Name/)).toHaveValue('repo');
    expect(form.getByLabelText(/GitHub Username/)).toHaveValue('dev');
  });

  it('refuses to save over a configuration it could not load, so mappings are never wiped', async () => {
    githubApi.getProjectConfig.mockRejectedValue(Object.assign(new Error('Server error'), { status: 500, response: { status: 500 } }));
    renderWithProviders(<GitHubSyncPage />);
    const save = screen.getByRole('button', { name: 'Validate & Save Configuration' });
    fireEvent.change(within(save.closest('form')).getByLabelText('Project ID', { exact: false }), { target: { value: 'P1' } });
    expect(await screen.findByText(/saving is disabled to protect its developer mappings/)).toBeVisible();
    expect(save).toBeDisabled();
    expect(githubApi.saveProjectConfig).not.toHaveBeenCalled();
  });

  it('explains when a project has no connected repository yet', async () => {
    githubApi.getProjectConfig.mockRejectedValue(Object.assign(new Error('Not found'), { response: { status: 404 } }));
    renderWithProviders(<GitHubSyncPage />);
    const save = screen.getByRole('button', { name: 'Validate & Save Configuration' });
    fireEvent.change(within(save.closest('form')).getByLabelText('Project ID', { exact: false }), { target: { value: 'P9' } });
    expect(await screen.findByText(/No repository is connected to this project yet/)).toBeVisible();
  });

  it('renders versioned engine values with a null legacy breakdown', async () => {
    const analysis = { status: 'completed', analysis: 'Advisory review', recommendations: [], engine_results_v1: engineResults };
    const report = {
      quality_representation: 'quality-engine-v1', quality_breakdown: null,
      engine_quality: { schema_version: 'quality-engine-v1', ...quality },
      engine_risk: risk, quality_score: 83, failure_risk: 27,
    };
    await submitResult(analysis, report);
    const output = screen.getByText((_, element) => element.tagName === 'P' && element.textContent === JSON.stringify(analysis, null, 2));
    expect(output).toHaveTextContent('engine-results-v1');
    expect(output).toHaveTextContent('"architecture": 100');
    expect(output).toHaveTextContent('"testing": 80');
    expect(output).not.toHaveTextContent('NaN');
    expect(output).not.toHaveTextContent('[object Object]');
  });

  it('retains historical reports in their existing result view', async () => {
    const analysis = { analysis: 'Historical advisory review', recommendations: ['Inspect evidence'] };
    await submitResult(analysis, { quality_score: 78, quality_breakdown: {
      correctness: 18, maintainability: 15, security: 16, testing: 10, performance: 8, architecture: 8, readability: 3,
    } });
    expect(screen.getByText((_, element) => element.tagName === 'P' && element.textContent.includes('Historical advisory review'))).toBeVisible();
  });

  it.each(['failed', 'unavailable'])('preserves an explicit %s interpretation with available engine measurements', async (status) => {
    const analysis = { status, analysis: null, errors: ['MODEL_UNAVAILABLE'], engine_results_v1: engineResults };
    await submitResult(analysis, { quality_representation: 'quality-engine-v1', quality_breakdown: null });
    expect(screen.getByText((_, element) => element.tagName === 'P' && element.textContent === JSON.stringify(analysis, null, 2))).toHaveTextContent(status);
    expect(screen.getByText((_, element) => element.tagName === 'P' && element.textContent.includes('MODEL_UNAVAILABLE'))).toBeVisible();
  });

  it('handles absent AI and report data', async () => {
    await submitResult(null, null);
    await waitFor(() => expect(screen.queryByText('AI Code Review')).not.toBeInTheDocument());
  });

  it('shows missing-source analysis without inventing quality measurements', async () => {
    const analysis = { status: 'failed', analysis: null, errors: ['MISSING_SOURCE_EVIDENCE'],
      quality_analysis_status: 'not_run', quality_score: null, risk_score: null,
      quality_unavailable_reason: 'No validated source worktree is available' };
    await submitResult(analysis, null);
    const output = screen.getByText((_, element) => element.tagName === 'P' && element.textContent === JSON.stringify(analysis, null, 2));
    expect(output).toHaveTextContent('MISSING_SOURCE_EVIDENCE');
    expect(output).toHaveTextContent('"quality_score": null');
    expect(output).toHaveTextContent('"risk_score": null');
    expect(output).not.toHaveTextContent('"quality_score": 100');
  });
});
