import React, { useEffect, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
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
  });
  // One row per developer; an empty trailing row is ignored on save.
  const blankMapping = { employee_id: '', github_username: '', branch: '' };
  const [mappings, setMappings] = useState([blankMapping]);

  const projectConfigQuery = useQuery({
    queryKey: ['github', 'project-config', projectConfigForm.project_id],
    queryFn: () => githubApi.getProjectConfig(projectConfigForm.project_id),
    enabled: !!projectConfigForm.project_id,
    retry: false,
  });

  useEffect(() => {
    if (projectConfigQuery.data) {
      const { developer_mappings: saved = [], ...repository } = projectConfigQuery.data;
      setProjectConfigForm((current) => ({ ...current, ...repository }));
      setMappings(saved.length ? saved : [blankMapping]);
    }
  }, [projectConfigQuery.data]);
  const configStatus = projectConfigQuery.error?.status ?? projectConfigQuery.error?.response?.status;
  const configMissing = projectConfigQuery.isError && configStatus === 404;
  // Saving replaces every mapping: never save over a configuration we have not loaded.
  const configUnknown = projectConfigQuery.isFetching || (projectConfigQuery.isError && !configMissing);
  useEffect(() => {
    if (configMissing) setMappings([blankMapping]);  // a new project must not inherit another project's mappings
  }, [configMissing, projectConfigForm.project_id]);

  const trimmed = mappings.map((m) => ({ employee_id: m.employee_id.trim(), github_username: m.github_username.trim(), branch: m.branch.trim() }));
  const filled = trimmed.filter((m) => Object.values(m).some(Boolean));
  const incompleteMapping = filled.some((m) => !Object.values(m).every(Boolean));
  // The evaluation check needs each employee and each GitHub account mapped exactly once.
  const repeated = (key) => new Set(filled.map((m) => m[key].toLowerCase())).size !== filled.length;
  const duplicateMapping = !incompleteMapping && (repeated('employee_id') || repeated('github_username'));
  const updateMapping = (index, field, value) => setMappings(mappings.map((m, i) => (i === index ? { ...m, [field]: value } : m)));
  const queryClient = useQueryClient();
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
      // Saving a link also starts dependency evidence setup on the server.
      queryClient.invalidateQueries({ queryKey: ['dependency-evidence'] });
      const { developer_mappings: saved = [], ...repository } = data;
      setProjectConfigForm((current) => ({ ...current, ...repository }));
      setMappings(saved.length ? saved : [blankMapping]);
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
        subtitle="Save the repository link and map each developer to their GitHub account and branch."
        style={{ marginBottom: '1.5rem' }}
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (incompleteMapping || duplicateMapping || configUnknown) return;
            projectConfigMutation.mutate({ ...projectConfigForm, developer_mappings: filled });
          }}
          style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 220px), 1fr))', gap: '1rem' }}
        >
          {[
            ['project_id', 'Project ID'],
            ['repository_owner', 'Repository Owner'],
            ['repository_name', 'Repository Name'],
            ['repository_url', 'Repository URL'],
            ['default_branch', 'Default Branch'],
          ].map(([field, label]) => (
            <Input
              key={field}
              label={label}
              value={projectConfigForm[field]}
              onChange={(e) => {
                if (field === 'project_id') setMappings([blankMapping]);
                setProjectConfigForm({ ...projectConfigForm, [field]: e.target.value });
              }}
              required
            />
          ))}
          <fieldset style={{ gridColumn: '1 / -1', display: 'grid', gap: '0.75rem', border: 0, padding: 0, margin: 0 }}>
            <legend style={{ fontWeight: 600, marginBottom: '0.5rem' }}>Developer mappings</legend>
            {mappings.map((m, i) => {
              const n = mappings.length > 1 ? ` (developer ${i + 1})` : '';
              const rowFilled = Object.values(m).some((v) => v.trim());
              return <div key={i} style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 180px), 1fr)) auto', gap: '0.75rem', alignItems: 'end' }}>
                <Input label={`Employee ID${n}`} value={m.employee_id} required={rowFilled} onChange={(e) => updateMapping(i, 'employee_id', e.target.value)} />
                <Input label={`GitHub Username${n}`} value={m.github_username} required={rowFilled} onChange={(e) => updateMapping(i, 'github_username', e.target.value)} />
                <Input label={`Developer Branch${n}`} value={m.branch} required={rowFilled} onChange={(e) => updateMapping(i, 'branch', e.target.value)} />
                <Button type="button" variant="ghost" size="sm" aria-label={`Remove developer ${i + 1}`}
                  onClick={() => setMappings(mappings.length > 1 ? mappings.filter((_, j) => j !== i) : [blankMapping])}>Remove</Button>
              </div>;
            })}
            <div><Button type="button" variant="secondary" size="sm" onClick={() => setMappings([...mappings, blankMapping])}>Add developer</Button></div>
          </fieldset>
          <Button type="submit" variant="primary" isLoading={projectConfigMutation.isPending}
            disabled={incompleteMapping || duplicateMapping || configUnknown}>
            Validate & Save Configuration
          </Button>
        </form>
        {incompleteMapping && <p role="status">Complete all three fields for each developer, or remove the row.</p>}
        {duplicateMapping && <p role="status">Each employee and each GitHub username can be mapped only once.</p>}
        {projectConfigForm.project_id && <p role="status" style={{ fontSize: '0.875rem', color: 'var(--text-muted)' }}>
          {projectConfigQuery.isFetching ? 'Loading the saved repository configuration…'
            : projectConfigQuery.data?.project_id ? 'Saved repository configuration loaded. Dependency evidence settings are shown below.'
              : configMissing
                ? 'No repository is connected to this project yet. Save the repository configuration to enable dependency evidence.'
                : projectConfigQuery.isError ? `Could not load the saved configuration, so saving is disabled to protect its developer mappings: ${projectConfigQuery.error?.response?.data?.detail || projectConfigQuery.error?.message}`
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
                    backgroundColor: 'var(--primary-light)',
                    border: '1px solid var(--border-accent)',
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
