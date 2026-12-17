import React, { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useAuthStore } from '../../store/useAuthStore';
import { rolesApi } from '../../api/roles.api';
import { githubApi } from '../../api/github.api';
import { projectsApi } from '../../api/projects.api';
import { PageHeader } from '../../components/layout/PageHeader';
import { MetricCard } from '../../components/common/MetricCard';
import { Table } from '../../components/common/Table';
import { Button } from '../../components/common/Button';
import { Modal } from '../../components/common/Modal';
import { Input } from '../../components/common/Input';
import { Select } from '../../components/common/Select';
import { FormError } from '../../components/common/FormError';
import { SearchInput } from '../../components/common/SearchInput';
import { StatusBadge } from '../../components/common/StatusBadge';
import { RiskBadge } from '../../components/common/RiskBadge';
import { LoadingState } from '../../components/common/LoadingState';
import { ErrorState } from '../../components/common/ErrorState';
import { ExternalLink, RefreshCw } from 'lucide-react';
import { useSessionScope } from '../../store/useSessionScope';
import { hasPermission, PERMISSIONS } from '../../auth/permissions';
import { formatDate, timeAgo } from '../../utils/dates';
import { PRAlgorithmIntelligencePanel } from '../code-quality/PRAlgorithmIntelligencePanel';

const MERGE_CHECK = { blocked: 'hold', waiting: 'wait', unverified: 'not verified', passed: 'passed' };

function MergeCheck({ pr }) {
  if (pr.status !== 'open' || !MERGE_CHECK[pr.merge_gate]) return null;
  const missing = (pr.missing_evidence || []).filter((item) => item !== 'CI result');
  return (
    <small style={{ display: 'block', color: 'var(--text-muted)' }}>
      Merge check: {MERGE_CHECK[pr.merge_gate]}{missing.length > 0 && `. Missing: ${missing.join(', ').toLowerCase()}`}
    </small>
  );
}

/** Leads refresh every open pull request of one project from its linked repository. */
function SyncOpenPRs() {
  const sessionScope = useSessionScope();
  const queryClient = useQueryClient();
  const [isOpen, setIsOpen] = useState(false);
  const [selected, setSelected] = useState('');
  const projects = useQuery({
    queryKey: ['projects', 'list', sessionScope],
    queryFn: () => projectsApi.list(),
    enabled: isOpen,
  });
  const projectId = selected || projects.data?.[0]?.id || '';
  const sync = useMutation({
    mutationFn: async () => {
      const config = await githubApi.getProjectConfig(projectId);
      if (!config?.repository_name) throw new Error('This project has no linked repository. Link one on the GitHub Sync page.');
      return githubApi.syncRepositoryPRs({
        owner: config.repository_owner, repo: config.repository_name, project_id: projectId, state: 'open', limit: 100,
      });
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['pull-requests'] }),
  });
  return (
    <>
      <Button leftIcon={<RefreshCw size={16} />} onClick={() => { sync.reset(); setIsOpen(true); }}>Sync open PRs</Button>
      <Modal isOpen={isOpen} onClose={() => setIsOpen(false)} title="Sync open pull requests"
        subtitle="Fetch every open pull request from the project's linked repository"
        footer={<>
          <Button variant="secondary" onClick={() => setIsOpen(false)}>Close</Button>
          <Button onClick={() => sync.mutate()} isLoading={sync.isPending} disabled={!projectId}>Sync now</Button>
        </>}>
        <Select label="Project" value={projectId} disabled={sync.isPending}
          onChange={(e) => { setSelected(e.target.value); sync.reset(); }}
          options={(projects.data || []).map((project) => ({ value: project.id, label: project.name }))} />
        <div style={{ marginTop: 16 }}>
          <FormError error={projects.error || sync.error} />
          <p role="status">
            {sync.isPending ? 'Syncing. This can take a few minutes.'
              : sync.data && `${sync.data.successful} synced${sync.data.failed ? `, ${sync.data.failed} failed` : ''}.`}
          </p>
        </div>
      </Modal>
    </>
  );
}

export function PullRequestsPage() {
  const sessionScope = useSessionScope();
  const { user } = useAuthStore();
  const [search, setSearch] = useState('');
  const [algorithmPR, setAlgorithmPR] = useState(null);
  const [statusFilter, setStatusFilter] = useState('');
  const [isSyncModalOpen, setIsSyncModalOpen] = useState(false);
  const [syncData, setSyncData] = useState({ owner: '', repo: '', pr_number: '' });

  const queryClient = useQueryClient();
  // Team review queue: VIEW_TEAM_DATA (Leads), the same check as the backend.
  const isLead = hasPermission(user, PERMISSIONS.VIEW_TEAM_DATA);
  const role = user?.role?.toUpperCase();  // query cache key only
  // Sync is offered to SYNC_PR holders (backend: assigned projects only).
  const canSyncPr = hasPermission(user, PERMISSIONS.SYNC_PR);
  const canLoadPersonalPRs = isLead || canSyncPr;
  const missingGitHubIdentity = canSyncPr && !isLead && !(typeof user?.github_username === 'string' && user.github_username.trim());
  // CR-002: reviewers and testers who don't author PRs (QA, DevOps) browse a
  // project's pull requests instead of "my PRs".
  const browsesProjects = !canLoadPersonalPRs || missingGitHubIdentity;
  const [selectedProjectId, setSelectedProjectId] = useState('');

  const { data: projects = [], isLoading: projectsLoading, error: projectsError, refetch: refetchProjects } = useQuery({
    queryKey: ['projects', 'list', sessionScope],
    queryFn: () => projectsApi.list(),
    enabled: browsesProjects,
  });
  const activeProjectId = selectedProjectId || projects[0]?.id || '';

  const projectPrQuery = useQuery({
    queryKey: ['pull-requests', 'project', activeProjectId, sessionScope],
    queryFn: () => githubApi.listProjectPullRequests(activeProjectId),
    enabled: browsesProjects && Boolean(activeProjectId),
    retry: 1,
  });

  const { data: prData, isLoading, error, refetch } = useQuery({
    queryKey: ['pull-requests', role, sessionScope],
    queryFn: () => isLead ? rolesApi.getReviewQueue() : rolesApi.getMyPRs(),
    enabled: canLoadPersonalPRs && !browsesProjects,
    retry: 1,
  });

  const syncMutation = useMutation({
    mutationFn: (data) => githubApi.syncPullRequest({
      owner: data.owner,
      repo: data.repo,
      pr_number: parseInt(data.pr_number),
    }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['pull-requests'] });
      setIsSyncModalOpen(false);
      setSyncData({ owner: '', repo: '', pr_number: '' });
    },
  });

  const prs = browsesProjects
    ? (projectPrQuery.data?.pull_requests || [])
    : isLead
      ? (prData?.pending_review || [])
      : (prData?.pull_requests || []);

  const filteredPrs = prs.filter((pr) => {
    const matchesSearch = !search ||
      pr.title?.toLowerCase().includes(search.toLowerCase()) ||
      pr.pr_number?.toString().includes(search) ||
      (pr.author_login || pr.author)?.toLowerCase().includes(search.toLowerCase());
    const matchesStatus = !statusFilter || pr.status === statusFilter;
    return matchesSearch && matchesStatus;
  });

  const columns = [
    {
      key: 'pr_number',
      header: 'PR #',
      render: (pr) => (
        <span style={{ fontFamily: 'var(--font-mono)', fontWeight: '600' }}>
          #{pr.pr_number}
        </span>
      ),
    },
    {
      key: 'title',
      header: 'Title',
      render: (pr) => (
        <div style={{ minWidth: '12rem' }}>
          <span style={{ fontWeight: '600' }}>{pr.title}</span>
          <span className="cell-sub">
            <span>{pr.author_login || pr.author || '—'}</span> · <span title={formatDate(pr.created_at)}>{timeAgo(pr.created_at)}</span>
          </span>
        </div>
      ),
    },
    { key: 'ci_status', header: 'CI', render: (pr) => {
      const actions = pr.github_actions_ci;
      if (!pr.ci_status && actions?.runs?.length) {
        return (
          <div title="GitHub-reported workflow/job outcome. Not independent test verification or proof of correctness.">
            <span>Actions: {actions.reported_outcome || 'unknown'}{actions.status === 'partial' ? ' (partial)' : ''}</span>
            <small style={{ display: 'block', color: 'var(--text-muted)' }}>Other check providers unavailable</small>
            <MergeCheck pr={pr} />
          </div>
        );
      }
      return (
        <span title={pr.ci_unavailable_reason || ''} style={{ display: 'block', minWidth: '10rem' }}>
          {pr.ci_evidence_status === 'unavailable' ? 'Unavailable' : pr.ci_status || 'No check evidence'}
          {pr.failing_checks?.length > 0 && (
            <small style={{ display: 'block', color: 'var(--danger)' }}>{pr.failing_checks.join(', ')}</small>
          )}
          <MergeCheck pr={pr} />
        </span>
      );
    } },
    {
      key: 'status',
      header: 'Status / review',
      render: (pr) => (
        <div style={{ display: 'grid', gap: 4, justifyItems: 'start' }}>
          <StatusBadge status={pr.status} />
          <StatusBadge status={pr.review_status || 'pending'} />
        </div>
      ),
    },
    {
      key: 'risk_level',
      header: 'Review priority',
      render: (pr) => pr.risk_level ? (
        <div style={{ minWidth: '8rem' }}>
          <RiskBadge level={pr.risk_level} size="sm" />
          {pr.risk_factors?.length > 0 && <small style={{ display: 'block', color: 'var(--text-muted)' }}>{pr.risk_factors.join('; ')}</small>}
        </div>
      ) : '—',
    },
    {
      key: 'actions',
      header: 'Actions',
      render: (pr) => (
        <div style={{ display: 'flex', gap: '0.35rem' }}>
          <Button variant="secondary" size="sm" onClick={e => { e.stopPropagation(); setAlgorithmPR(pr.id); }} aria-label={`Algorithm findings for pull request #${pr.pr_number}`}>Findings</Button>
          {(pr.html_url || pr.github_url) && (
            <Button
              variant="ghost"
              size="sm"
              aria-label={`Open pull request #${pr.pr_number} on GitHub`}
              onClick={(e) => {
                e.stopPropagation();
                window.open(pr.html_url || pr.github_url, '_blank', 'noopener,noreferrer');
              }}
            >
              <ExternalLink size={14} />
            </Button>
          )}
        </div>
      ),
    },
  ];

  const listLoading = browsesProjects ? projectsLoading || projectPrQuery.isLoading : isLoading;
  const listError = browsesProjects ? projectsError || projectPrQuery.error : error;
  if (listLoading) return <LoadingState message="Loading pull requests..." />;
  if (listError) {
    return <ErrorState message={listError.message} onRetry={browsesProjects ? projectsError ? refetchProjects : projectPrQuery.refetch : refetch} />;
  }

  return (
    <div>
      <PageHeader
        title={isLead ? 'PR Review Queue' : browsesProjects ? 'Project Pull Requests' : 'My Pull Requests'}
        subtitle={isLead
          ? 'Review pull requests from your team members.'
          : browsesProjects
            ? 'Pull requests in your projects, for testing and review.'
            : 'Track your pull requests, reviews, and CI status.'
        }
        actions={
          canSyncPr ? (
            <Button
              variant="primary"
              leftIcon={<RefreshCw size={16} />}
              onClick={() => setIsSyncModalOpen(true)}
            >
              Sync PR
            </Button>
          ) : hasPermission(user, PERMISSIONS.SYNC_REPOSITORY_PRS) ? <SyncOpenPRs /> : undefined
        }
      />

      {missingGitHubIdentity && (
        <p role="status" style={{ marginBottom: '1rem', color: 'var(--text-secondary)' }}>
          Your GitHub account is not linked. Showing authorized project pull requests; an administrator can link your identity in Employees for the personal view.
        </p>
      )}
      {/* Summary Cards */}
      <div className="work-grid" style={{ '--column-min': '9rem', }}>
        <MetricCard title="Total PRs" value={prs.length} />
        <MetricCard title="Open" value={prs.filter((pr) => pr.status === 'open').length} />
        <MetricCard
          title="Pending review"
          value={prs.filter((pr) => pr.status === 'open' && (pr.review_status || 'pending') === 'pending').length}
        />
        <MetricCard title="Merged" value={prs.filter((pr) => pr.status === 'merged').length} />
      </div>

      {/* Filters */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '1rem', marginBottom: '1.5rem', flexWrap: 'wrap' }}>
        {browsesProjects && (
          <div style={{ width: '220px' }}>
            <Select
              aria-label="Project"
              value={activeProjectId}
              onChange={(e) => setSelectedProjectId(e.target.value)}
              placeholder="Select Project"
              options={projects.map((p) => ({ value: p.id, label: p.name }))}
            />
          </div>
        )}
        <SearchInput
          value={search}
          onChange={setSearch}
          placeholder="Search PRs by title, number, or author..."
          width="320px"
        />
        <div style={{ width: '180px' }}>
          <Select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            placeholder="All Statuses"
            options={[
              { value: 'open', label: 'Open' },
              { value: 'merged', label: 'Merged' },
              { value: 'closed', label: 'Closed' },
            ]}
          />
        </div>
      </div>

      <Table
        columns={columns}
        data={filteredPrs}
        emptyMessage="No pull requests found matching your filters."
      />

      {/* Sync PR Modal */}
      <Modal isOpen={Boolean(algorithmPR)} onClose={() => setAlgorithmPR(null)} title="PR algorithm findings" maxWidth="1100px">
        {algorithmPR && <PRAlgorithmIntelligencePanel prId={algorithmPR} />}
      </Modal>
      <Modal
        isOpen={isSyncModalOpen}
        onClose={() => setIsSyncModalOpen(false)}
        title="Sync Pull Request"
        subtitle="Fetch a PR from GitHub and run AI analysis"
        footer={
          <>
            <Button variant="secondary" onClick={() => setIsSyncModalOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              onClick={() => syncMutation.mutate(syncData)}
              isLoading={syncMutation.isPending}
            >
              Sync PR
            </Button>
          </>
        }
      >
        <form onSubmit={(e) => { e.preventDefault(); syncMutation.mutate(syncData); }} style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <Input
            label="Repository Owner"
            value={syncData.owner}
            onChange={(e) => setSyncData({ ...syncData, owner: e.target.value })}
            placeholder="e.g. contributor-name"
            required
          />
          <Input
            label="Repository Name"
            value={syncData.repo}
            onChange={(e) => setSyncData({ ...syncData, repo: e.target.value })}
            placeholder="e.g. repository-name"
            required
          />
          <Input
            label="PR Number"
            type="number"
            value={syncData.pr_number}
            onChange={(e) => setSyncData({ ...syncData, pr_number: e.target.value })}
            placeholder="e.g. 123"
            required
          />
        </form>
      </Modal>
    </div>
  );
}
