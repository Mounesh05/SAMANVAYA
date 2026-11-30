import React, { useEffect, useState } from 'react';
import { useQuery, useMutation } from '@tanstack/react-query';
import { githubApi } from '../../api/github.api';
import { useAuthStore } from '../../store/useAuthStore';
import { hasPermission, PERMISSIONS } from '../../auth/permissions';
import { PageHeader } from '../../components/layout/PageHeader';
import { Card } from '../../components/common/Card';
import { Button } from '../../components/common/Button';
import { Input } from '../../components/common/Input';
import { RiskBadge } from '../../components/common/RiskBadge';
import { LoadingState } from '../../components/common/LoadingState';
import { ManualPRAnalysisPanel } from '../../components/github/ManualPRAnalysisPanel';
import { ReleaseGateSettings } from './ReleaseGateSettings';
import { DependencyEvidenceSettings } from './DependencyEvidenceSettings';

import { GitPullRequest, RefreshCw, ShieldCheck } from 'lucide-react';

export function GitHubSyncPage() {
  const { user } = useAuthStore();
  // CR-003: show each action only to people the backend accepts it from.
  const canManageCi = hasPermission(user, PERMISSIONS.MANAGE_TEST_AUTOMATION);
  const canSyncPr = hasPermission(user, PERMISSIONS.SYNC_PR);
  const [prForm, setPrForm] = useState({
    owner: '',
    repo: '',
    pr_number: '',
    project_id: '',
    use_ai: true,
  });

  const [syncResult, setSyncResult] = useState(null);
  const [qaForm, setQaForm] = useState({ owner: '', repo: '', project_id: '' });
  // E2E check: the form used to start with a developer's demo project,
  // repository and employee ID; it now starts empty.
  const [projectConfigForm, setProjectConfigForm] = useState({
    project_id: '',
    repository_owner: '',
    repository_name: '',
    repository_url: '',
    default_branch: 'main',
    employee_id: '',
    github_username: '',
    branch: '',
  });

  const projectConfigQuery = useQuery({
    queryKey: ['github', 'project-config', projectConfigForm.project_id],
    queryFn: () => githubApi.getProjectConfig(projectConfigForm.project_id),
    enabled: !!projectConfigForm.project_id,
    retry: false,
  });

  useEffect(() => {
    if (projectConfigQuery.data) {
      const mapping = projectConfigQuery.data.developer_mappings?.[0] || {};
      setProjectConfigForm((current) => ({
        ...current,
        ...projectConfigQuery.data,
        employee_id: mapping.employee_id || '',
        github_username: mapping.github_username || '',
        branch: mapping.branch || '',
      }));
    }
  }, [projectConfigQuery.data]);

  const mapping = {
    employee_id: projectConfigForm.employee_id.trim(),
    github_username: projectConfigForm.github_username.trim(),
    branch: projectConfigForm.branch.trim(),
  };
  const hasMapping = Object.values(mapping).some(Boolean);
  const incompleteMapping = hasMapping && !Object.values(mapping).every(Boolean);
  const projectConfigMutation = useMutation({
    mutationFn: (form) =>
      githubApi.saveProjectConfig(form.project_id, {
        project_id: form.project_id,
        repository_owner: form.repository_owner,
        repository_name: form.repository_name,
        repository_url: form.repository_url,
        default_branch: form.default_branch,
        developer_mappings: form.developer_mappings,
      }),
    onSuccess: (data) => {
      projectConfigQuery.refetch();
      setProjectConfigForm((current) => ({
        ...current,
        ...data,
        ...(data.developer_mappings?.[0] || {}),
      }));
    },
  });

  // Health check query
  const health = useQuery({
    queryKey: ['github', 'health'],
    queryFn: () => githubApi.checkHealth(),
    retry: false,
  });
  const connected = !health.isError && health.data?.status === 'operational';
  const connectionStatus = health.isFetching ? 'Checking GitHub connection…'
    : connected ? 'GitHub connection is operational' : 'GitHub connection unavailable';

  const syncMutation = useMutation({
    mutationFn: (data) =>
      githubApi.syncPullRequest({
        ...data,
        pr_number: parseInt(data.pr_number, 10),
      }),
    onSuccess: (res) => {
      setSyncResult(res);
    },
  });

  const handleSync = (e) => {
    e.preventDefault();
    syncMutation.mutate(prForm);
  };

  const provisionMutation = useMutation({
    mutationFn: (data) => githubApi.provisionQaWorkflow(data),
  });

  const handleProvision = (e) => {
    e.preventDefault();
    provisionMutation.mutate(qaForm);
  };

  return (
    <div>
      <PageHeader
        title="GitHub Integration & PR Synchronizer"
        subtitle="Connect GitHub repositories, synchronize pull requests, and trigger AI-assisted code reviews."
      />

      {/* Integration Health Card */}
      <div style={{ marginBottom: '1.75rem' }}>
        <Card padding="md">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '1rem' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
              <div
                style={{
                  width: '40px',
                  height: '40px',
                  borderRadius: 'var(--radius-md)',
                  backgroundColor: connected ? 'var(--success-light)' : 'var(--bg-secondary)',
                  color: connected ? 'var(--success)' : 'var(--text-muted)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                <GitPullRequest size={20} />
              </div>

              <div role="status">
                <strong>{connectionStatus}</strong>
                {!health.isFetching && !connected && <p>{health.isError
                  ? 'The connection check could not be completed. Try again.'
                  : health.data?.message}</p>}
              </div>
            </div>

            <Button variant="ghost" size="sm" leftIcon={<RefreshCw size={14} />} disabled={health.isFetching} onClick={() => health.refetch()}>
              Refresh Status
            </Button>
          </div>
        </Card>
      </div>

      {canManageCi && (
      <Card
        title="Automatic QA Setup"
        subtitle="Install Samanvaya's GitHub Actions test workflow and configure encrypted repository secrets."
        style={{ marginBottom: '1.75rem' }}
      >
        <form onSubmit={handleProvision} className="form-columns" style={{ alignItems: 'end' }}>
          <Input label="Repository Owner" value={qaForm.owner} onChange={(e) => setQaForm({ ...qaForm, owner: e.target.value })} placeholder="Organization or user" required />
          <Input label="Repository Name" value={qaForm.repo} onChange={(e) => setQaForm({ ...qaForm, repo: e.target.value })} placeholder="Repository name" required />
          <Input label="Project ID" value={qaForm.project_id} onChange={(e) => setQaForm({ ...qaForm, project_id: e.target.value })} placeholder="e.g. PRJ-001" required />
          <Button type="submit" variant="primary" isLoading={provisionMutation.isPending} leftIcon={<ShieldCheck size={16} />}>
            Configure QA Automatically
          </Button>
        </form>
        {provisionMutation.isSuccess && (
          <div style={{ marginTop: '1rem', color: 'var(--success)', fontSize: '0.875rem' }}>
            GitHub Actions QA workflow installed successfully.
          </div>
        )}
        {provisionMutation.isError && (
          <div style={{ marginTop: '1rem', color: 'var(--danger)', fontSize: '0.875rem' }}>
            QA setup failed: {provisionMutation.error?.response?.data?.detail || provisionMutation.error?.message}
          </div>
        )}
      </Card>
      )}

      {/* Sync PR Form & Result */}
      <Card
        title="Project Repository Configuration"
        subtitle="Save the repository link and, optionally, a verified developer branch mapping."
        style={{ marginBottom: '1.5rem' }}
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (incompleteMapping || projectConfigQuery.isLoading) return;
            projectConfigMutation.mutate({
              ...projectConfigForm,
              developer_mappings: [
                ...(hasMapping ? [mapping] : []),
                ...(projectConfigQuery.data?.developer_mappings?.slice(1) || []),
              ],
            });
          }}
          style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 220px), 1fr))', gap: '1rem' }}
        >
          {[
            ['project_id', 'Project ID'],
            ['repository_owner', 'Repository Owner'],
            ['repository_name', 'Repository Name'],
            ['repository_url', 'Repository URL'],
            ['default_branch', 'Default Branch'],
            ['employee_id', 'Employee ID'],
            ['github_username', 'GitHub Username'],
            ['branch', 'Developer Branch'],
          ].map(([field, label]) => (
            <Input
              key={field}
              label={label}
              value={projectConfigForm[field]}
              onChange={(e) => setProjectConfigForm({
                ...projectConfigForm,
                ...(field === 'project_id' ? { employee_id: '', github_username: '', branch: '' } : {}),
                [field]: e.target.value,
              })}
              required={!Object.hasOwn(mapping, field) || hasMapping}
            />
          ))}
          <Button type="submit" variant="primary" isLoading={projectConfigMutation.isPending}
            disabled={incompleteMapping || projectConfigQuery.isLoading}>
            Validate & Save Configuration
          </Button>
        </form>
        {incompleteMapping && <p role="status">Complete all three developer mapping fields or leave them blank.</p>}
        {projectConfigForm.project_id && <p role="status" style={{ fontSize: '0.875rem', color: 'var(--text-muted)' }}>
          {projectConfigQuery.isFetching ? 'Loading the saved repository configuration…'
            : projectConfigQuery.data?.project_id ? 'Saved repository configuration loaded. Dependency evidence settings are shown below.'
              : projectConfigQuery.error?.response?.status === 404
                ? 'No repository is connected to this project yet. Save the repository configuration to enable dependency evidence.'
                : projectConfigQuery.isError ? `Could not load the saved configuration: ${projectConfigQuery.error?.response?.data?.detail || projectConfigQuery.error?.message}`
                  : null}
        </p>}
        {projectConfigMutation.isSuccess && (
          <div style={{ marginTop: '1rem', color: 'var(--success)', fontSize: '0.875rem' }}>
            Repository configuration saved.
          </div>
        )}
        {projectConfigMutation.isError && (
          <div style={{ marginTop: '1rem', color: 'var(--danger)', fontSize: '0.875rem' }}>
            Configuration failed: {projectConfigMutation.error?.response?.data?.detail || projectConfigMutation.error?.message}
          </div>
        )}
      </Card>

      {projectConfigQuery.data?.project_id && <DependencyEvidenceSettings
        key={JSON.stringify([user.org_id, user.employee_id, projectConfigQuery.data.project_id])}
        projectId={projectConfigQuery.data.project_id} canManage={canManageCi} />}
      {hasPermission(user, PERMISSIONS.RECORD_RELEASE_DECISION) && (
        <ReleaseGateSettings key={JSON.stringify([user.org_id, user.employee_id, projectConfigForm.project_id])}
          projectId={projectConfigForm.project_id} />
      )}
      {canSyncPr && (
      <div className="work-grid" style={{ '--column-min': '420px' }}>
        <Card title="Synchronize Single PR" subtitle="Fetch PR metadata and analyze risk">
          <form onSubmit={handleSync} style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
            <div className="form-columns">
              <Input
                label="Repository Owner"
                value={prForm.owner}
                onChange={(e) => setPrForm({ ...prForm, owner: e.target.value })}
                placeholder="e.g. organization"
                required
              />
              <Input
                label="Repository Name"
                value={prForm.repo}
                onChange={(e) => setPrForm({ ...prForm, repo: e.target.value })}
                placeholder="e.g. repository-name"
                required
              />
            </div>

            <div className="form-columns">
              <Input
                label="PR Number"
                type="number"
                value={prForm.pr_number}
                onChange={(e) => setPrForm({ ...prForm, pr_number: e.target.value })}
                placeholder="e.g. 42"
                required
              />
              <Input
                label="Target Project ID"
                value={prForm.project_id}
                onChange={(e) => setPrForm({ ...prForm, project_id: e.target.value })}
                placeholder="e.g. PRJ-001"
                required
              />
            </div>

            <Button
              type="submit"
              variant="primary"
              isLoading={syncMutation.isPending}
              leftIcon={<GitPullRequest size={16} />}
              style={{ marginTop: '0.5rem' }}
            >
              Sync & Analyze Pull Request
            </Button>
          </form>
        </Card>

        {/* Sync Result Card */}
        <Card title="Analysis & Sync Results" subtitle="Layer 5 Risk + AI Code Review">
          {syncMutation.isPending ? (
            <LoadingState message="Syncing with GitHub and calculating risk..." />
          ) : syncResult ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <span style={{ fontSize: '0.875rem', fontWeight: '600', color: 'var(--text-primary)' }}>
                  {syncResult.message}
                </span>
                <RiskBadge level={syncResult.risk_level || 'LOW'} score={syncResult.risk_score} size="md" />
              </div>

              {syncResult.ai_analysis && (
                <div
                  style={{
                    padding: '0.85rem 1rem',
                    borderRadius: 'var(--radius-md)',
                    backgroundColor: 'rgba(59, 130, 246, 0.08)',
                    border: '1px solid rgba(59, 130, 246, 0.2)',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', fontWeight: '600', fontSize: '0.8125rem', color: 'var(--cyan)', marginBottom: '0.35rem' }}>
                    AI code review
                  </div>
                  <p style={{ fontSize: '0.8125rem', color: 'var(--text-secondary)', lineHeight: '1.5' }}>
                    {typeof syncResult.ai_analysis === 'string'
                      ? syncResult.ai_analysis
                      : JSON.stringify(syncResult.ai_analysis, null, 2)}
                  </p>
                </div>
              )}
            </div>
          ) : (
            <div style={{ padding: '2rem', textAlign: 'center', color: 'var(--text-muted)', fontSize: '0.875rem' }}>
              Enter repository details on the left and submit to view sync results.
            </div>
          )}
        </Card>
      </div>
      )}
      <ManualPRAnalysisPanel />
    </div>
  );
}
