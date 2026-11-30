import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import apiClient from '../../api/client';
import { DependencyEvidenceSettings } from './DependencyEvidenceSettings';

vi.mock('../../api/client', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../../store/useSessionScope', () => ({ useSessionScope: () => 'session' }));

const path = '/github/projects/P-1/dependency-evidence';
const preview = {
  repository: 'owner/repo',
  revision: 'a'.repeat(40),
  workflow_sha256: 'b'.repeat(64),
  settings: { branches: ['main'], schedule: '', retention: 30 },
  setup_pr_available: true,
  trusted_events: ['push'],
  path: '.github/workflows/samanvaya-evidence.yml',
  yaml: 'name: Dependency evidence',
  components: [{ id: 'npm', tool: 'npm-audit', scope: 'npm_lock_inventory', inputs: { 'package.json': 'hash' } }],
};

function mount(canManage) {
  apiClient.get.mockResolvedValue({ status: 'setup_required', recent_scans: [] });
  apiClient.post.mockReset();
  apiClient.post.mockResolvedValue(preview);
  const queryClient = new QueryClient();
  return render(<QueryClientProvider client={queryClient}>
    <DependencyEvidenceSettings projectId="P-1" canManage={canManage} />
  </QueryClientProvider>);
}

describe('dependency evidence settings', () => {
  it('shows a preview to read-only project members and hides write actions', async () => {
    mount(false);
    expect(await screen.findByText(/npm lock inventory/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Approve reviewed workflow' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Synchronize evidence' })).toBeNull();
    expect(apiClient.post).toHaveBeenCalledExactlyOnceWith(path + '/preview', {});
  });

  it('requires confirmation and sends the reviewed revision and fingerprint', async () => {
    mount(true);
    fireEvent.click(await screen.findByRole('button', { name: 'Approve reviewed workflow' }));
    expect(apiClient.post).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'Approve workflow' }));
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(path + '/approve', {
      ...preview.settings, revision: preview.revision, workflow_sha256: preview.workflow_sha256,
      create_pr: true, existing: null, manual_pr: null,
    }));
  });
});

describe('dependency evidence scan details', () => {
  it('labels skipped components plainly and shows advisory IDs as code', async () => {
    apiClient.get.mockResolvedValue({ status: 'partial', repository: 'owner/repo', recent_scans: [{
      status: 'partial', workflow_run_id: 46368775495, run_attempt: 1, revision: 'c'.repeat(40), components: [
        { id: 'py', tool: 'pip-audit', status: 'skipped', scope: 'exact_python_pins', reason: 'no_exact_python_pins',
          inputs: { 'backend/requirements.txt': 'h' } },
        { id: 'npm', tool: 'npm-audit', status: 'complete', scope: 'npm_lock_inventory', inputs: { 'frontend/package.json': 'h' },
          findings: [{ package: 'vitest', version: '3.2.7', advisory_ids: ['GHSA-82fw-gwwq-j7x9'], severity: 'critical' }] },
      ] }] });
    apiClient.post.mockResolvedValue(preview);
    render(<QueryClientProvider client={new QueryClient()}>
      <DependencyEvidenceSettings projectId="P-1" canManage={false} />
    </QueryClientProvider>);
    fireEvent.click(await screen.findByText(/Run 46368775495, attempt 1/));
    expect(screen.getByText(/backend\/requirements.txt · Findings not measured/)).toBeInTheDocument();
    expect(screen.getByText(/No exact Python pins, so no exact package inventory could be audited/)).toBeInTheDocument();
    expect(screen.getByText(/frontend\/package.json · 1 findings/)).toBeInTheDocument();
    expect(screen.getByText('GHSA-82fw-gwwq-j7x9').tagName).toBe('CODE');
  });
});
