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

function mount(canManage, state = { status: 'setup_required', recent_scans: [] }) {
  apiClient.get.mockResolvedValue(state);
  apiClient.post.mockReset();
  apiClient.post.mockResolvedValue(preview);
  return render(<QueryClientProvider client={new QueryClient()}>
    <DependencyEvidenceSettings projectId="P-1" canManage={canManage} />
  </QueryClientProvider>);
}

const policy = { identity: 'p1', path: '.github/workflows/samanvaya-evidence.yml', branches: ['main'], schedule: '', retention: 30 };

describe('dependency scan card', () => {
  it('tells read-only members it is not set up, without write actions or a background preview', async () => {
    mount(false);
    expect(await screen.findByText(/Saving the repository configuration above sets it up automatically/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Set up dependency scan' })).toBeNull();
    expect(screen.queryByText('Workflow settings')).toBeNull();
    expect(apiClient.post).not.toHaveBeenCalled();
  });

  it('sets up the default workflow with one click', async () => {
    mount(true);
    fireEvent.click(await screen.findByRole('button', { name: 'Set up dependency scan' }));
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(path + '/approve', {
      ...preview.settings, revision: preview.revision, workflow_sha256: preview.workflow_sha256,
      create_pr: true, existing: null, manual_pr: null,
    }));
    expect(apiClient.post).toHaveBeenNthCalledWith(1, path + '/preview', {});
  });

  it('points to the setup pull request while waiting for the merge', async () => {
    mount(true, { status: 'installation_pr_created', repository: 'owner/repo', policy: { ...policy, pr: 7 }, recent_scans: [] });
    expect(await screen.findByRole('link', { name: 'Open setup pull request #7 on GitHub' }))
      .toHaveAttribute('href', 'https://github.com/owner/repo/pull/7');
    expect(screen.queryByRole('button', { name: 'Set up dependency scan' })).toBeNull();
    expect(screen.queryByRole('button', { name: /Synchroni/ })).toBeNull();
  });

  it('keeps advanced settings closed and applies a previewed change only after confirmation', async () => {
    mount(true, { status: 'available', repository: 'owner/repo', policy, recent_scans: [] });
    expect(await screen.findByText(/Scans automatically on every push to main/)).toBeVisible();
    expect(apiClient.post).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Workflow settings'));
    await screen.findByText(/Workflow YAML/);
    expect(screen.queryByRole('button', { name: 'Apply settings' })).toBeNull();  // nothing changed yet
    fireEvent.change(screen.getByLabelText('Artifact retention in days'), { target: { value: '14' } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview changes' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Apply settings' }));
    fireEvent.click(screen.getByRole('button', { name: 'Apply workflow' }));
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith(path + '/approve', expect.objectContaining({
      revision: preview.revision, workflow_sha256: preview.workflow_sha256, create_pr: true })));
  });
});

describe('dependency scan results', () => {
  it('summarises each scanned file and keeps advisory IDs as code in the details', async () => {
    mount(false, { status: 'partial', repository: 'owner/repo', policy, recent_scans: [{
      status: 'partial', workflow_run_id: 46368775495, run_attempt: 1, revision: 'c'.repeat(40), components: [
        { id: 'py', tool: 'pip-audit', status: 'skipped', scope: 'exact_python_pins', reason: 'no_exact_python_pins',
          inputs: { 'backend/requirements.txt': 'h' } },
        { id: 'npm', tool: 'npm-audit', status: 'complete', scope: 'npm_lock_inventory', inputs: { 'frontend/package.json': 'h' },
          findings: [{ package: 'vitest', version: '3.2.7', advisory_ids: ['GHSA-82fw-gwwq-j7x9'], severity: 'critical' }] },
      ] }] });
    expect(await screen.findByText(/Not scanned: versions are ranges; pin them with == to scan/)).toBeVisible();
    expect(screen.getByText('1 vulnerable package')).toBeVisible();
    fireEvent.click(screen.getByText('Scan details (1)'));
    fireEvent.click(screen.getByText(/Run 46368775495, attempt 1/));
    expect(screen.getByText('GHSA-82fw-gwwq-j7x9').tagName).toBe('CODE');
  });
});
