import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { employeesApi } from '../../api/employees.api';
import { approvalsApi } from '../../api/approvals.api';
import { auditApi } from '../../api/audit.api';
import { PageHeader } from '../../components/layout/PageHeader';
import { MetricCard } from '../../components/common/MetricCard';
import { Card } from '../../components/common/Card';
import { Table } from '../../components/common/Table';
import { Button } from '../../components/common/Button';
import { LoadingState } from '../../components/common/LoadingState';
import { ErrorState } from '../../components/common/ErrorState';
import { BarList } from '../../components/charts/Charts';
import { ROLE_LABELS } from '../../utils/constants';
import { timeAgo } from '../../utils/dates';
import '../../components/dashboard/Dashboard.css';
import { UserPlus, ArrowRight } from 'lucide-react';

/** Platform Administrator home: accounts, pending account changes and recent admin activity. */
export function AdminDashboardPage() {
  const navigate = useNavigate();

  const { data: employees = [], isLoading, error, refetch } = useQuery({
    queryKey: ['employees', {}],
    queryFn: () => employeesApi.list(),
  });
  const pendingQuery = useQuery({ queryKey: ['approvals', 'pending'], queryFn: approvalsApi.listPending });
  const auditQuery = useQuery({ queryKey: ['audit-logs', 'recent'], queryFn: () => auditApi.list({ limit: 8 }) });

  if (isLoading) return <LoadingState message="Loading the administration dashboard..." />;
  if (error) return <ErrorState message={error.message} onRetry={refetch} />;

  const active = employees.filter((e) => e.is_active !== false);
  const admins = active.filter((e) => e.is_admin).length;
  const pendingList = pendingQuery.data?.approvals || [];
  const pending = pendingList.length;
  const recent = auditQuery.data?.logs || [];
  const byRole = active.reduce((counts, e) => ({ ...counts, [e.role]: (counts[e.role] || 0) + 1 }), {});

  const approvalColumns = [
    { key: 'description', header: 'Change', render: (a) => a.description },
    { key: 'requested_by', header: 'Requested by', render: (a) => a.requested_by || a.agent_name || '—' },
    { key: 'created_at', header: 'Requested', render: (a) => timeAgo(a.created_at) },
  ];

  const activityColumns = [
    { key: 'timestamp', header: 'When', render: (l) => timeAgo(l.timestamp) },
    { key: 'action', header: 'What', render: (l) => (l.action || '').replaceAll('_', ' ').toLowerCase() },
    { key: 'actor', header: 'By', render: (l) => l.actor_name || l.actor_id || '—' },
    { key: 'resource', header: 'On', render: (l) => l.resource_id || '—' },
  ];

  return (
    <div className="dash">
      <PageHeader
        title="Platform administration"
        subtitle="Accounts, admin rights, teams and the audit trail for your organisation."
        actions={
          <Button variant="primary" leftIcon={<UserPlus size={16} />} onClick={() => navigate('/employees')}>
            Manage employees
          </Button>
        }
      />

      <div className="dash-kpis">
        <MetricCard title="Active accounts" value={active.length} subtitle="Can sign in" onClick={() => navigate('/employees?status=active')} />
        <MetricCard title="Deactivated accounts" value={employees.length - active.length} subtitle="Cannot sign in" onClick={() => navigate('/employees?status=inactive')} />
        <MetricCard title="Admins" value={admins} subtitle="Active accounts with admin rights" onClick={() => navigate('/employees?status=admin')} />
        <MetricCard title="Waiting for you" value={pendingQuery.data ? pending : '—'} subtitle={pendingQuery.error ? "Couldn't load" : 'Account changes to approve'} onClick={() => navigate('/approvals')} />
      </div>

      {/* The work queue comes first. */}
      <Card
        title="Waiting for you"
        subtitle="Account changes to approve"
        action={
          <Button variant="ghost" size="sm" rightIcon={<ArrowRight size={14} />} onClick={() => navigate('/approvals')}>
            Approvals
          </Button>
        }
      >
        {pendingQuery.error ? (
          <ErrorState title="Couldn't load approvals" message={pendingQuery.error.message} onRetry={pendingQuery.refetch} minHeight="0" />
        ) : (
          <Table columns={approvalColumns} data={pendingList.slice(0, 5)} emptyMessage={pendingQuery.isLoading ? 'Loading…' : 'Nothing to approve.'} onRowClick={() => navigate('/approvals')} />
        )}
      </Card>

      <div className="dash-row">
        <Card title="Accounts by role">
          <BarList
            label="Accounts"
            emptyText="No accounts yet."
            items={Object.entries(byRole).map(([role, count]) => ({ key: role, label: ROLE_LABELS[role] || role, value: count }))}
          />
        </Card>
        <Card
          title="Recent activity"
          action={
            <Button variant="ghost" size="sm" rightIcon={<ArrowRight size={14} />} onClick={() => navigate('/audit')}>
              Audit log
            </Button>
          }
        >
          {auditQuery.error ? (
            <ErrorState title="Couldn't load recent activity" message={auditQuery.error.message} onRetry={auditQuery.refetch} minHeight="0" />
          ) : (
            <Table columns={activityColumns} data={recent} emptyMessage={auditQuery.isLoading ? 'Loading…' : 'No activity recorded yet.'} />
          )}
        </Card>
      </div>
    </div>
  );
}
