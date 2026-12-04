/**
 * The Platform Administrator role: account administration, not engineering.
 * Backend counterparts live in backend/tests/test_admin_org_scope.py.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { canOpenPage, showInMenu } from '../routes/access';
import { homePath } from '../routes/home';
import { useAuthStore } from '../store/useAuthStore';
import { EmployeesPage } from '../pages/employees/EmployeesPage';
import { employeesApi } from '../api/employees.api';
import { roleUser } from './utils/roleUser';

vi.mock('../api/employees.api', () => ({
  employeesApi: { list: vi.fn(), create: vi.fn(), update: vi.fn(), delete: vi.fn(), resetPassword: vi.fn() },
}));
vi.mock('../api/teams.api', () => ({ teamsApi: { list: vi.fn().mockResolvedValue([]) } }));
vi.mock('../api/approvals.api', () => ({
  approvalsApi: { listPending: vi.fn().mockResolvedValue({ approvals: [] }), listMine: vi.fn().mockResolvedValue({ approvals: [] }) },
}));

const ADMIN = roleUser('ADMIN', { employee_id: 'ADM-1', is_admin: true });
const EMPLOYEES = [
  { employee_id: 'CEO-1', name: 'Chief', email: 'c@x.test', role: 'CEO', dept: 'Executive', is_active: true, is_admin: false },
  { employee_id: 'DEV-1', name: 'Dana', email: 'd@x.test', role: 'DEVELOPER', dept: 'Engineering', is_active: true, is_admin: false },
  { employee_id: 'ADM-2', name: 'Bo', email: 'b@x.test', role: 'ADMIN', dept: 'Platform', is_active: true, is_admin: true },
  { employee_id: 'ADM-1', name: 'Ada', email: 'a@x.test', role: 'ADMIN', dept: 'Platform', is_active: true, is_admin: true },
];

function renderEmployees(user) {
  useAuthStore.setState({ user, token: 't', isAuthenticated: true });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter><EmployeesPage /></MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  employeesApi.list.mockResolvedValue(EMPLOYEES);
});

describe('Platform Administrator pages', () => {
  it('lands on the administration dashboard', () => {
    expect(homePath(ADMIN)).toBe('/admin/dashboard');
    expect(canOpenPage(ADMIN, 'adminDashboard')).toBe(true);
    expect(canOpenPage(roleUser('DEVOPS', { is_admin: true }), 'adminDashboard')).toBe(false);
  });

  it('gets account administration in the menu', () => {
    for (const page of ['employees', 'approvals', 'teams', 'audit']) expect(showInMenu(ADMIN, page)).toBe(true);
    expect(canOpenPage(ADMIN, 'teamDetail')).toBe(true);
  });

  it('gets no engineering, delivery or performance pages', () => {
    for (const page of ['pipelines', 'deployments', 'algorithmIntelligence', 'codeQuality', 'projects', 'tasks',
      'incidents', 'performance', 'evaluation', 'devopsDashboard', 'ceoRisk']) {
      expect(canOpenPage(ADMIN, page)).toBe(false);
    }
  });
});

describe('Password reset on the Employees page', () => {
  it('lets an admin reset an employee password', async () => {
    employeesApi.resetPassword.mockResolvedValue({ message: 'Password reset for DEV-1' });
    renderEmployees(ADMIN);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: 'Reset password for Dana' }));
    await user.type(screen.getByLabelText(/New employee password/), 'Emp-Passw0rd!k7');
    await user.click(screen.getByRole('button', { name: 'Reset password' }));
    await waitFor(() => expect(employeesApi.resetPassword).toHaveBeenCalledWith('DEV-1', { employee_password: 'Emp-Passw0rd!k7' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Password reset for DEV-1');
  });

  it('offers no reset for the CEO, other admins or yourself', async () => {
    renderEmployees(ADMIN);
    await screen.findByRole('button', { name: 'Reset password for Dana' });
    for (const name of ['Chief', 'Bo', 'Ada']) {
      expect(screen.queryByRole('button', { name: `Reset password for ${name}` })).toBeNull();
    }
  });

  it('offers no reset and no Platform Administrator role to HR', async () => {
    renderEmployees(roleUser('HR', { employee_id: 'HR-1' }));
    await screen.findByText('Dana');
    expect(screen.queryByRole('button', { name: /Reset password/ })).toBeNull();
    await userEvent.setup().click(screen.getByRole('button', { name: /Add Employee|Create|New Employee/ }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('option', { name: 'Software Engineer' })).toBeTruthy();
    expect(within(dialog).queryByRole('option', { name: 'Platform Administrator' })).toBeNull();
  });
});
