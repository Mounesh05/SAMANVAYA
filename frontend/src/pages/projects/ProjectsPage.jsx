import React, { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { projectsApi } from '../../api/projects.api';
import { teamsApi } from '../../api/teams.api';
import { PageHeader } from '../../components/layout/PageHeader';
import { Table } from '../../components/common/Table';
import { Button } from '../../components/common/Button';
import { Modal } from '../../components/common/Modal';
import { FormError } from '../../components/common/FormError';
import { Input } from '../../components/common/Input';
import { Select } from '../../components/common/Select';
import { StatusBadge } from '../../components/common/StatusBadge';
import { LoadingState } from '../../components/common/LoadingState';
import { ErrorState } from '../../components/common/ErrorState';
import { Plus, ArrowRight } from 'lucide-react';
import { formatDate } from '../../utils/dates';
import { useSessionScope } from '../../store/useSessionScope';
import { PermissionGuard } from '../../auth/PermissionGuard';
import { hasAnyPermission, hasPermission, PERMISSIONS, TEAM_LIST_PERMISSIONS } from '../../auth/permissions';
import { useAuthStore } from '../../store/useAuthStore';

const EMPTY_FORM = {
  name: '',
  description: '',
  team_id: '',
  start_date: '',
  end_date: '',
  main_module: '',
};

export function ProjectsPage() {
  const sessionScope = useSessionScope();
  const [formData, setFormData] = useState(EMPTY_FORM);

  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { user } = useAuthStore();
  // The dialog lives in the URL so other pages can link straight to it.
  const [params, setParams] = useSearchParams();
  const isCreateModalOpen = params.has('create') && hasPermission(user, PERMISSIONS.CREATE_PROJECT);
  const setIsCreateModalOpen = (open) => setParams(open ? { create: '1' } : {}, { replace: true });
  const [formError, setFormError] = useState('');

  const { data: projects = [], isLoading, error, refetch } = useQuery({
    queryKey: ['projects', 'list', sessionScope],
    queryFn: () => projectsApi.list(),
  });

  // Teams are only needed by the Create Project form, and only people who can
  // list teams may ask for them (E2E check: Developers got 403 here).
  const canPickTeam = hasPermission(user, PERMISSIONS.CREATE_PROJECT)
    && hasAnyPermission(user, [...TEAM_LIST_PERMISSIONS, PERMISSIONS.MANAGE_TEAMS]);
  const { data: teams = [] } = useQuery({
    queryKey: ['teams', 'list'],
    queryFn: () => teamsApi.list(),
    enabled: canPickTeam,
  });

  const createMutation = useMutation({
    mutationFn: (data) => projectsApi.create(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['projects'] });
      queryClient.invalidateQueries({ queryKey: ['teams'] });
      queryClient.invalidateQueries({ queryKey: ['team'] });
      setIsCreateModalOpen(false);
      setFormData(EMPTY_FORM);
    },
  });

  // Closing discards the draft, but not while a save is still running.
  const closeCreate = () => {
    if (createMutation.isPending) return;
    createMutation.reset();
    setFormError('');
    setIsCreateModalOpen(false);
    setFormData(EMPTY_FORM);
  };

  const handleCreate = (e) => {
    e.preventDefault();
    if (!user?.org_id) {
      setFormError('Your account needs an organisation assignment before creating a project.');
      return;
    }
    setFormError('');
    createMutation.mutate({
      ...formData,
      org_id: user.org_id,
      team_id: formData.team_id || null,
      start_date: formData.start_date || null,
      end_date: formData.end_date || null,
      main_module: formData.main_module || null,
    });
  };

  if (isLoading) return <LoadingState message="Loading projects..." />;
  if (error) return <ErrorState message={error.message} onRetry={refetch} />;

  const columns = [
    { key: 'name', header: 'Project Name', render: (p) => <span style={{ fontWeight: '600' }}>{p.name}</span> },
    { key: 'id', header: 'Project ID', render: (p) => <span className="font-mono">{p.id}</span> },
    { key: 'team_id', header: 'Team', render: (p) => p.team_id || 'Unassigned' },
    { key: 'status', header: 'Status', render: (p) => <StatusBadge status={p.status} /> },
    { key: 'start_date', header: 'Start Date', render: (p) => formatDate(p.start_date) },
    { key: 'end_date', header: 'Target Completion', render: (p) => formatDate(p.end_date) },
    {
      key: 'actions',
      header: 'Actions',
      render: (p) => (
        <Button variant="secondary" size="sm" onClick={() => navigate(`/projects/${p.id}`)}>
          Details <ArrowRight size={14} />
        </Button>
      ),
    },
  ];

  return (
    <div>
      <PageHeader
        title="Project Management"
        subtitle="Manage software delivery projects, team alignments, sprint execution, and health analytics."
        actions={
          <PermissionGuard permission={PERMISSIONS.CREATE_PROJECT}>
            <Button
              variant="primary"
              leftIcon={<Plus size={16} />}
              onClick={() => setIsCreateModalOpen(true)}
            >
              Create Project
            </Button>
          </PermissionGuard>
        }
      />

      <Table
        columns={columns}
        data={projects}
        emptyMessage="No active projects found. Click 'Create Project' to start."
        onRowClick={(p) => navigate(`/projects/${p.id}`)}
      />

      {/* Create Project Modal */}
      <Modal
        isOpen={isCreateModalOpen}
        onClose={closeCreate}
        title="Create New Project"
        subtitle="PM & Executive Project Definition"
        footer={
          <>
            <Button variant="secondary" onClick={closeCreate}>
              Cancel
            </Button>
            <Button variant="primary" type="submit" form="create-project" isLoading={createMutation.isPending}>
              Create Project
            </Button>
          </>
        }
      >
        <form id="create-project" onSubmit={handleCreate} style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <FormError error={formError || createMutation.error} />
          <Input
            label="Project Name"
            value={formData.name}
            onChange={(e) => setFormData({ ...formData, name: e.target.value })}
            placeholder="Enter the project name"
            required
          />

          <Input
            label="Description"
            value={formData.description}
            onChange={(e) => setFormData({ ...formData, description: e.target.value })}
            placeholder="Describe the project objectives and scope"
          />

          <div className="form-columns">
            <Select
              label="Assigned Team"
              value={formData.team_id}
              onChange={(e) => setFormData({ ...formData, team_id: e.target.value })}
              placeholder="Choose a team"
              options={teams.map((t) => ({ value: t.team_id, label: t.name }))}
            />
            <Input
              label="Main Module"
              value={formData.main_module}
              onChange={(e) => setFormData({ ...formData, main_module: e.target.value })}
              placeholder="e.g. customer-portal"
            />
          </div>

          <div className="form-columns">
            <Input
              label="Start Date"
              type="date"
              value={formData.start_date}
              onChange={(e) => setFormData({ ...formData, start_date: e.target.value })}
            />
            <Input
              label="End Date"
              type="date"
              min={formData.start_date || undefined}
              value={formData.end_date}
              onChange={(e) => setFormData({ ...formData, end_date: e.target.value })}
            />
          </div>
        </form>
      </Modal>
    </div>
  );
}
