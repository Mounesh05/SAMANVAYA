import React from 'react';
import { WorkflowAttemptButton } from '../ci/WorkflowAttemptButton';
import { Table } from '../common/Table';
import { StatusBadge } from '../common/StatusBadge';
import { AttemptLink, CommitLink, utcTimestamp } from '../../pages/devops/OperationsHistory';

export function AutomatedTestRunsTable({ runs = [], isLoading = false }) {
  const columns = [
    {
      key: 'workflow_run_id',
      header: 'Run',
      render: (r) => (Number(r.workflow_run_id) > 0 && Number(r.run_attempt) > 0
        ? <AttemptLink run={{ name: r.workflow_name, id: Number(r.workflow_run_id), attempt: Number(r.run_attempt), repository: r.repository }} />
        : r.workflow_run_id || r.id),
    },
    { key: 'test_suite', header: 'Suite and source', render: (r) => <>{r.test_suite || '—'} <span className="cell-sub">
      {r.ingestion_provenance === 'project_workflow_artifact'
        ? 'Project CI artifact' : r.workflow_name === 'Samanvaya QA' ? 'Samanvaya QA · supplemental' : null}</span></> },
    { key: 'status', header: 'Status', render: (r) => <StatusBadge status={String(r.status || '').toLowerCase()} /> },
    { key: 'branch', header: 'Branch and repository', render: (r) => <div style={{ minWidth: '14rem' }}>{r.branch || '—'} <span className="cell-sub">{r.repository}</span></div> },
    { key: 'commit_sha', header: 'Commit, received (UTC)', render: (r) => <><CommitLink repository={r.repository} sha={r.commit_sha} />{' '}
      <span className="cell-sub" style={{ whiteSpace: 'nowrap' }}>{utcTimestamp(r.received_at || r.created_at)}</span></> },
    { key: 'details', header: 'Details', render: (r) => r.source === 'github_actions' && r.project_id
      ? <WorkflowAttemptButton projectId={r.project_id} repository={r.repository} runId={r.workflow_run_id}
        attempt={r.run_attempt} sha={r.commit_sha} /> : null },
  ];

  if (isLoading) {
    return <div style={{ padding: '1rem', color: 'var(--text-muted)' }}>Loading automated test runs...</div>;
  }

  return <Table columns={columns} data={runs} emptyMessage="No test results received from CI yet." />;
}
