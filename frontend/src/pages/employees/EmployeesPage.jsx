import React, { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { employeesApi } from '../../api/employees.api';
import { approvalsApi } from '../../api/approvals.api';
import { teamsApi } from '../../api/teams.api';
import { PageHeader } from '../../components/layout/PageHeader';
import { Table } from '../../components/common/Table';
import { Button } from '../../components/common/Button';
import { Modal } from '../../components/common/Modal';
import { Input } from '../../components/common/Input';
import { Select } from '../../components/common/Select';
import { SearchInput } from '../../components/common/SearchInput';
import { LoadingState } from '../../components/common/LoadingState';
import { ErrorState } from '../../components/common/ErrorState';
import { ConfirmDialog } from '../../components/common/ConfirmDialog';
import { UserPlus, Edit, Trash2, ShieldCheck, ShieldOff, KeyRound } from 'lucide-react';
import { ROLES, ROLE_LABELS, HR_DESIGNATION_LABELS, designationLabel } from '../../utils/constants';
import { useAuthStore } from '../../store/useAuthStore';
import { hasPermission, PERMISSIONS } from '../../auth/permissions';

const ASSIGNABLE_ROLES = Object.keys(ROLES).filter((r) => r !== 'CEO');
const NON_ADMIN_ROLES = ASSIGNABLE_ROLES.filter((r) => r !== 'ADMIN');
const NO_RESET = { organisation_password: '', employee_password: '' };

// The same counts the admin dashboard shows; its cards link here with ?status=.
const ACCOUNT_FILTERS = {
  active: { label: 'Active', matches: (e) => e.is_active !== false },
  inactive: { label: 'Deactivated', matches: (e) => e.is_active === false },
  admin: { label: 'Active admins', matches: (e) => e.is_active !== false && Boolean(e.is_admin) },
};

export function EmployeesPage() {
  const { user } = useAuthStore();
  // CR-006: show only actions the backend accepts. Create and edit check
  // MANAGE_EMPLOYEES; deactivation is system-admin only (Decision 2).
  const canManageEmployees = hasPermission(user, PERMISSIONS.MANAGE_EMPLOYEES);
  const canDeactivate = Boolean(user?.is_admin);
  // CR-008: only admins grant or remove admin rights (the backend's existing
  // is_admin field). The backend refuses to remove the last active admin.
  const canManageAdmins = Boolean(user?.is_admin);
  // Only admins reset passwords and give the Platform Administrator role.
  const assignableRoles = user?.is_admin ? ASSIGNABLE_ROLES : NON_ADMIN_ROLES;
  const [adminError, setAdminError] = useState('');
  const [resetFor, setResetFor] = useState(null);
  const [resetData, setResetData] = useState(NO_RESET);
  // CR-010: admin rights, role and active-status changes need a second person.
  const [notice, setNotice] = useState('');
  const showResult = (result) => {
    if (result?.status === 'pending_approval') {
      setNotice(`Sent for approval (${result.approval_id}). A second person must approve it on the Approvals page.`);
    } else if (result?.second_approver === 'none_available') {
      setNotice('Applied. No second approver was available, so this was recorded in the audit log.');
    }
  };
  // CR-009: admins and HR Managers assign HR designations (never their own).
  const canAssignDesignations = hasPermission(user, PERMISSIONS.MANAGE_HR_DESIGNATIONS);
  const [search, setSearch] = useState('');
  const [roleFilter, setRoleFilter] = useState('');
  const [params, setParams] = useSearchParams();
  const statusFilter = params.get('status') || '';
  const [isCreateModalOpen, setIsCreateModalOpen] = useState(false);
  const [editEmployee, setEditEmployee] = useState(null);
  const [deleteId, setDeleteId] = useState(null);

  // Form states
  const [formData, setFormData] = useState({
    employee_id: '',
    name: '',
    email: '',
    role: 'DEVELOPER',
    dept: 'Engineering',
    organisation_password: '',
    employee_password: '',
    team_id: '',
    github_username: '',
    designation: '',
  });

  const queryClient = useQueryClient();

  // CR-010: mark rows with a pending account change that you raised or must decide.
  const canSeeApprovals = canManageEmployees || Boolean(user?.is_admin);
  const pendingMine = useQuery({ queryKey: ['approvals', 'mine'], queryFn: approvalsApi.listMine, enabled: canSeeApprovals });
  const pendingForMe = useQuery({ queryKey: ['approvals', 'pending'], queryFn: approvalsApi.listPending, enabled: canSeeApprovals });
  const pendingSubjects = new Set(
    [...(pendingMine.data?.approvals || []), ...(pendingForMe.data?.approvals || [])]
      .filter((a) => a.kind === 'employee_change')
      .map((a) => a.change?.employee_id),
  );

  const { data: employees = [], isLoading, error, refetch } = useQuery({
    queryKey: ['employees', { role: roleFilter }],
    queryFn: () => employeesApi.list(roleFilter ? { role: roleFilter } : {}),
  });

  const { data: teams = [] } = useQuery({
    queryKey: ['teams', 'list'],
    queryFn: () => teamsApi.list(),
  });

  const createMutation = useMutation({
    mutationFn: (data) => employeesApi.create(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['employees'] });
      setIsCreateModalOpen(false);
      resetForm();
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({ id, updates }) => employeesApi.update(id, updates),
    onSuccess: (result) => {
      showResult(result);
      queryClient.invalidateQueries({ queryKey: ['employees'] });
      queryClient.invalidateQueries({ queryKey: ['approvals'] });
      setEditEmployee(null);
      resetForm();
    },
  });

  const adminMutation = useMutation({
    mutationFn: ({ id, isAdmin }) => employeesApi.update(id, { is_admin: isAdmin }),
    onSuccess: (result) => {
      setAdminError('');
      showResult(result);
      queryClient.invalidateQueries({ queryKey: ['employees'] });
      queryClient.invalidateQueries({ queryKey: ['approvals'] });
    },
    onError: (error) => {
      setAdminError(error?.response?.data?.detail || error?.message || 'Could not change admin rights');
    },
  });

  const adminButton = (e) => (
    canManageAdmins && e.employee_id !== user?.employee_id && (
      <Button
        variant="ghost"
        size="sm"
        onClick={() => adminMutation.mutate({ id: e.employee_id, isAdmin: !e.is_admin })}
        title={e.is_admin ? `Remove admin rights from ${e.name}` : `Make ${e.name} an admin`}
        aria-label={e.is_admin ? `Remove admin rights from ${e.name}` : `Make ${e.name} an admin`}
      >
        {e.is_admin ? <ShieldOff size={15} style={{ color: 'var(--warning)' }} /> : <ShieldCheck size={15} />}
      </Button>
    )
  );

  const resetMutation = useMutation({
    mutationFn: ({ id, passwords }) => employeesApi.resetPassword(id, passwords),
    onSuccess: (result) => {
      setNotice(result?.message || 'Password reset.');
      setResetFor(null);
      setResetData(NO_RESET);
    },
  });
  const closeReset = () => { setResetFor(null); setResetData(NO_RESET); resetMutation.reset(); };
  const submitReset = () => {
    const passwords = Object.fromEntries(Object.entries(resetData).filter(([, value]) => value));
    resetMutation.mutate({ id: resetFor.employee_id, passwords });
  };
  // The backend refuses resets for the CEO, other admins and yourself.
  const resetButton = (e) => (
    canManageAdmins && !e.is_admin && e.role !== 'CEO' && e.employee_id !== user?.employee_id && (
      <Button variant="ghost" size="sm" onClick={() => setResetFor(e)}
        title={`Reset password for ${e.name}`} aria-label={`Reset password for ${e.name}`}>
        <KeyRound size={15} />
      </Button>
    )
  );

  const deleteMutation = useMutation({
    mutationFn: (id) => employeesApi.delete(id),
    onSuccess: (result) => {
      showResult(result);
      queryClient.invalidateQueries({ queryKey: ['employees'] });
      queryClient.invalidateQueries({ queryKey: ['approvals'] });
      setDeleteId(null);
    },
  });

  const resetForm = () => {
    setFormData({
      employee_id: '',
      name: '',
      email: '',
      role: 'DEVELOPER',
      dept: 'Engineering',
      organisation_password: '',
      employee_password: '',
      team_id: '',
      github_username: '',
      designation: '',
    });
  };

  const canEditDesignation = canAssignDesignations && editEmployee?.employee_id !== user?.employee_id;

  const closeForm = () => {
    if (createMutation.isPending || updateMutation.isPending) return;
    createMutation.reset();
    updateMutation.reset();
    setIsCreateModalOpen(false);
    setEditEmployee(null);
  };

  const handleSave = (e) => {
    e.preventDefault();
    if (editEmployee) {
      updateMutation.mutate({
        id: editEmployee.employee_id,
        updates: {
          name: formData.name,
          email: formData.email,
          // The CEO's role is never changed here (the backend refuses CEO assignments).
          ...(editEmployee.role === 'CEO' ? {} : { role: formData.role }),
          dept: formData.dept,
          github_username: formData.github_username || null,
          // Send the designation only when this user may change it and it changed.
          ...(canEditDesignation && (formData.designation || '') !== (editEmployee.designation || '')
            ? { designation: formData.role === 'HR' ? formData.designation || null : null }
            : {}),
        },
      });
    } else {
      const { designation, ...rest } = formData;
      createMutation.mutate(
        canAssignDesignations && rest.role === 'HR' && designation ? { ...rest, designation } : rest,
      );
    }
  };

  const openEdit = (emp) => {
    // The CEO account is protected; only admins may edit it (same as the backend).
    if (emp.role === 'CEO' && !user?.is_admin) return;
    setEditEmployee(emp);
    setFormData({
      employee_id: emp.employee_id,
      name: emp.name,
      email: emp.email,
      role: emp.role,
      dept: emp.dept,
      organisation_password: '',
      employee_password: '',
      team_id: emp.team_id || '',
      github_username: emp.github_username || '',
      designation: emp.designation || '',
    });
  };

  const filteredEmployees = employees.filter(
    (e) =>
      (ACCOUNT_FILTERS[statusFilter]?.matches(e) ?? true) &&
      (e.name.toLowerCase().includes(search.toLowerCase()) ||
        e.email.toLowerCase().includes(search.toLowerCase()) ||
        e.employee_id.toLowerCase().includes(search.toLowerCase()))
  );

  const columns = [
    { key: 'name', header: 'Name', render: (e) => <span style={{ fontWeight: '600' }}>{e.name}</span> },
    { key: 'employee_id', header: 'Employee ID', render: (e) => <span className="font-mono">{e.employee_id}</span> },
    {
      key: 'role',
      header: 'Role',
      render: (e) => (e.role === 'HR' && e.designation
        ? `${ROLE_LABELS[e.role] || e.role} · ${designationLabel(e.designation)}`
        : ROLE_LABELS[e.role] || e.role),
    },
    {
      key: 'dept',
      header: 'Department',
      render: (e) => {
        const r = e.role?.toUpperCase();
        if (r === 'CEO' && (e.dept === 'Engineering' || !e.dept)) return 'Executive';
        if (r === 'HR' && (e.dept === 'Engineering' || !e.dept)) return 'People & Culture';
        return e.dept || '—';
      },
    },
    {
      key: 'team_id',
      header: 'Team',
      render: (e) => {
        const r = e.role?.toUpperCase();
        if (r === 'CEO' || r === 'HR') return '—';
        return e.team_id || e.current_team_id || '—';
      },
    },
    { key: 'github_username', header: 'GitHub', render: (e) => e.github_username || '—' },
    {
      key: 'status',
      header: 'Status',
      render: (e) => (
        <span style={{ color: e.is_active ? 'var(--success)' : 'var(--danger)', fontWeight: '600', fontSize: '0.8125rem' }}>
          {e.is_active ? 'Active' : 'Inactive'}
          {pendingSubjects.has(e.employee_id) && (
            <span style={{ marginLeft: '0.4rem', color: 'var(--warning)', fontWeight: 500 }}>· pending approval</span>
          )}
        </span>
      ),
    },
    {
      key: 'actions',
      header: 'Actions',
      render: (e) => {
        const isCEO = e.role === 'CEO';
        const isSelf = e.employee_id === user?.employee_id;
        if (isCEO || isSelf) {
          return (
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.35rem' }}>
              {canManageEmployees && (!isCEO || user?.is_admin) && (
                <Button variant="ghost" size="sm" onClick={() => openEdit(e)} title="Edit Profile">
                  <Edit size={15} />
                </Button>
              )}
              {adminButton(e)}
              <span
                style={{
                  fontSize: '0.75rem',
                  color: isCEO ? 'var(--text-muted)' : 'var(--primary)',
                  padding: '0.2rem 0.5rem',
                  borderRadius: 'var(--radius-sm)',
                  backgroundColor: isCEO ? 'var(--bg-tertiary)' : 'var(--primary-light)',
                  border: isCEO ? '1px solid var(--border-subtle)' : '1px solid var(--border-accent)',
                  fontWeight: isSelf ? '600' : 'normal',
                  fontStyle: isCEO ? 'italic' : 'normal',
                }}
              >
                {isCEO ? 'Protected' : 'You'}
              </span>
            </div>
          );
        }
        return (
          <div style={{ display: 'flex', gap: '0.35rem' }}>
            {canManageEmployees && (
              <Button variant="ghost" size="sm" onClick={() => openEdit(e)} title="Edit Employee">
                <Edit size={15} />
              </Button>
            )}
            {adminButton(e)}
            {resetButton(e)}
            {canDeactivate && (
              <Button variant="ghost" size="sm" onClick={() => setDeleteId(e.employee_id)} title="Deactivate Employee">
                <Trash2 size={15} style={{ color: 'var(--danger)' }} />
              </Button>
            )}
          </div>
        );
      },
    },
  ];

  if (isLoading) return <LoadingState message="Loading employees..." />;
  if (error) return <ErrorState message={error.message} onRetry={refetch} />;

  return (
    <div>
      <PageHeader
        title="Employee Directory"
        subtitle="Manage company staff, role assignments, department allocation, and authentication accounts."
        actions={
          canManageEmployees && (
            <Button
              variant="primary"
              leftIcon={<UserPlus size={16} />}
              onClick={() => {
                resetForm();
                setIsCreateModalOpen(true);
              }}
            >
              Add Employee
            </Button>
          )
        }
      />

      {adminError && <p role="alert" style={{ color: 'var(--danger)' }}>{adminError}</p>}
      {notice && <p role="status" style={{ color: 'var(--primary)' }}>{notice}</p>}

      {/* Filters Bar */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: '1rem',
          marginBottom: '1.25rem',
        }}
      >
        <SearchInput
          value={search}
          onChange={setSearch}
          placeholder="Search by name, ID, or email..."
          width="320px"
        />

        <div style={{ display: 'flex', gap: '0.75rem', width: '420px', maxWidth: '100%' }}>
          <Select
            aria-label="Account status"
            value={statusFilter}
            onChange={(e) => setParams(e.target.value ? { status: e.target.value } : {}, { replace: true })}
            placeholder="All accounts"
            options={Object.entries(ACCOUNT_FILTERS).map(([value, { label }]) => ({ value, label }))}
          />
          <Select
            aria-label="Role"
            value={roleFilter}
            onChange={(e) => setRoleFilter(e.target.value)}
            placeholder="All Roles"
            options={Object.keys(ROLES).map((r) => ({ value: r, label: ROLE_LABELS[r] || r }))}
          />
        </div>
      </div>

      {/* Employees Table */}
      <Table
        columns={columns}
        data={filteredEmployees}
        emptyMessage="No employees found matching your criteria."
      />

      {/* Create / Edit Modal */}
      <Modal
        isOpen={isCreateModalOpen || !!editEmployee}
        onClose={closeForm}
        title={editEmployee ? `Edit Employee — ${editEmployee.employee_id}` : 'Create New Employee'}
        subtitle="HR & Organizational Administration"
        footer={
          <>
            <Button
              variant="secondary"
              onClick={closeForm}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              type="submit"
              form="employee-form"
              isLoading={createMutation.isPending || updateMutation.isPending}
            >
              {editEmployee ? 'Save Changes' : 'Create Employee'}
            </Button>
          </>
        }
      >
        {(createMutation.error || updateMutation.error) && (
          <div
            style={{
              padding: '0.75rem',
              borderRadius: 'var(--radius-md)',
              background: 'var(--danger-light)',
              border: '1px solid var(--danger)',
              color: 'var(--danger)',
              fontSize: '0.85rem',
              marginBottom: '1rem',
            }}
          >
            {createMutation.error?.response?.data?.detail ||
              updateMutation.error?.response?.data?.detail ||
              'An error occurred while saving employee record.'}
          </div>
        )}
        <form id="employee-form" onSubmit={handleSave} style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <div className="form-columns">
            <Input
              label="Employee ID"
              value={formData.employee_id}
              onChange={(e) => setFormData({ ...formData, employee_id: e.target.value })}
              placeholder="e.g. EMP001"
              disabled={!!editEmployee}
              required
            />
            <Input
              label="Full Name"
              value={formData.name}
              onChange={(e) => setFormData({ ...formData, name: e.target.value })}
              placeholder="Full name"
              required
            />
          </div>

          <div className="form-columns">
            <Input
              label="Email"
              type="email"
              value={formData.email}
              onChange={(e) => setFormData({ ...formData, email: e.target.value })}
              placeholder="employee@example.com"
              required
            />
            {!editEmployee && (
              <Input
                label="Organization password"
                type="password"
                value={formData.organisation_password}
                onChange={(e) => setFormData({ ...formData, organisation_password: e.target.value })}
                placeholder="At least 12 characters"
                required
              />
            )}
            {!editEmployee && (
              <Input
                label="Employee password"
                type="password"
                value={formData.employee_password}
                onChange={(e) => setFormData({ ...formData, employee_password: e.target.value })}
                placeholder="Different from organization password"
                required
              />
            )}
          </div>

          <div className="form-columns">
            <Select
              label="Role"
              value={formData.role}
              onChange={(e) => {
                const newRole = e.target.value;
                let defaultDept = formData.dept;
                if (!editEmployee) {
                  if (newRole === 'HR') defaultDept = 'People & Culture';
                  else if (newRole === 'PM') defaultDept = 'Product';
                  else if (newRole === 'ADMIN') defaultDept = 'Platform';
                  else if (['DEVELOPER', 'LEAD', 'QA', 'DEVOPS'].includes(newRole)) defaultDept = 'Engineering';
                }
                setFormData({ ...formData, role: newRole, dept: defaultDept });
              }}
              options={(editEmployee?.role === 'CEO' ? ['CEO']
                : assignableRoles.includes(formData.role) ? assignableRoles : [...assignableRoles, formData.role]).map((r) => ({ value: r, label: ROLE_LABELS[r] || r }))}
              disabled={editEmployee?.role === 'CEO'}
              required
            />
            <Input
              label="Department"
              value={formData.dept}
              onChange={(e) => setFormData({ ...formData, dept: e.target.value })}
              placeholder="Engineering"
              required
            />
          </div>

          {formData.role === 'HR' && (
            <Select
              label="HR designation"
              value={formData.designation}
              onChange={(e) => setFormData({ ...formData, designation: e.target.value })}
              placeholder="HR generalist (no designation)"
              options={Object.entries(HR_DESIGNATION_LABELS).map(([value, label]) => ({ value, label }))}
              disabled={editEmployee ? !canEditDesignation : !canAssignDesignations}
            />
          )}

          <div className="form-columns">
            {editEmployee ? (
              <div>
                <label style={{ display: 'block', fontSize: '0.8125rem', fontWeight: '600', marginBottom: '0.35rem', color: 'var(--text-secondary)' }}>
                  Assigned Team
                </label>
                <div
                  style={{
                    padding: '0.55rem 0.75rem',
                    background: 'var(--bg-tertiary)',
                    borderRadius: 'var(--radius-md)',
                    border: '1px solid var(--border-subtle)',
                    fontSize: '0.875rem',
                    color: 'var(--text-primary)',
                  }}
                >
                  {teams.find((t) => t.team_id === formData.team_id)?.name || formData.team_id || 'No team assigned'}
                </div>
                <span style={{ fontSize: '0.72rem', color: 'var(--text-muted)', marginTop: '0.25rem', display: 'block' }}>
                  Engineering team assignments require an Organizational Transfer Request.
                </span>
              </div>
            ) : (
              <Select
                label="Assigned Team"
                value={formData.team_id}
                onChange={(e) => setFormData({ ...formData, team_id: e.target.value })}
                placeholder="No team assigned"
                options={teams.map((t) => ({ value: t.team_id, label: t.name }))}
              />
            )}
            <Input
              label="GitHub Username"
              value={formData.github_username}
              onChange={(e) => setFormData({ ...formData, github_username: e.target.value })}
              placeholder="GitHub username"
            />
          </div>
        </form>
      </Modal>

      <Modal
        isOpen={!!resetFor}
        onClose={closeReset}
        title={`Reset password — ${resetFor?.name || ''}`}
        subtitle="Their open sessions are signed out. Leave a field empty to keep that password."
        footer={
          <>
            <Button variant="secondary" onClick={closeReset}>Cancel</Button>
            <Button
              variant="primary"
              onClick={submitReset}
              isLoading={resetMutation.isPending}
              disabled={!resetData.organisation_password && !resetData.employee_password}
            >
              Reset password
            </Button>
          </>
        }
      >
        <form onSubmit={(event) => { event.preventDefault(); submitReset(); }} className="form-columns">
          <Input
            label="New organisation password"
            type="password"
            autoComplete="new-password"
            value={resetData.organisation_password}
            onChange={(event) => setResetData({ ...resetData, organisation_password: event.target.value })}
          />
          <Input
            label="New employee password"
            type="password"
            autoComplete="new-password"
            value={resetData.employee_password}
            onChange={(event) => setResetData({ ...resetData, employee_password: event.target.value })}
          />
        </form>
        {resetMutation.error && (
          <p role="alert" style={{ color: 'var(--danger)' }}>
            {(() => {
              const detail = resetMutation.error?.response?.data?.detail;
              if (Array.isArray(detail)) return detail.map((d) => d.msg).join('; ');
              return detail || resetMutation.error.message || 'Could not reset the password';
            })()}
          </p>
        )}
        <p style={{ fontSize: '0.8125rem', color: 'var(--text-muted)' }}>
          At least 12 characters with upper and lower case, a number and a symbol.
        </p>
      </Modal>

      {/* Delete / Deactivate Dialog */}
      <ConfirmDialog
        isOpen={!!deleteId}
        onClose={() => setDeleteId(null)}
        onConfirm={() => deleteMutation.mutate(deleteId)}
        title="Deactivate Employee"
        message={`Are you sure you want to deactivate employee ${deleteId}? They will no longer be able to log in.`}
        isDangerous
        isLoading={deleteMutation.isPending}
      />
    </div>
  );
}
