import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ToastProvider } from '../components/common/Toast';
import { AppShell } from '../components/layout/AppShell';
import { NotificationDrawer } from '../components/layout/NotificationDrawer';
import { GlobalSearchModal } from '../components/layout/GlobalSearchModal';
import { AutomatedTestRunsTable } from '../components/qa/AutomatedTestRunsTable';
import { WorkflowAttemptPage } from '../components/ci/WorkflowAttemptDetails';
import { RoleGuard } from '../auth/RoleGuard';
import { ProfilePage } from '../pages/profile/ProfilePage';
import { ProjectsPage } from '../pages/projects/ProjectsPage';
import { SprintsPage } from '../pages/sprints/SprintsPage';
import { EmployeesPage } from '../pages/employees/EmployeesPage';
import { AdminDashboardPage } from '../pages/admin/AdminDashboardPage';
import { authApi } from '../api/auth.api';
import { notificationsApi } from '../api/notifications.api';
import { projectsApi } from '../api/projects.api';
import { sprintsApi } from '../api/sprints.api';
import { teamsApi } from '../api/teams.api';
import { employeesApi } from '../api/employees.api';
import { approvalsApi } from '../api/approvals.api';
import { auditApi } from '../api/audit.api';
import { rolesApi } from '../api/roles.api';
import { useAuthStore } from '../store/useAuthStore';
import { permissionsFor } from './utils/roleUser';

const signIn = (role, isAdmin = false) => useAuthStore.getState().setAuth(null, {
  employee_id: `${role}-1`, name: role, role, org_id: 'O', is_admin: isAdmin, permissions: permissionsFor(role, isAdmin),
});
const show = (ui, path = '/') => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <ToastProvider><MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter></ToastProvider>
  </QueryClientProvider>,
);
const showQaRuns = runs => show(<Routes>
  <Route path="/qa/dashboard" element={<AutomatedTestRunsTable runs={runs} />} />
  <Route path="/workflow-attempt" element={<WorkflowAttemptPage />} />
</Routes>, '/qa/dashboard');

beforeEach(() => {
  vi.restoreAllMocks();
  vi.spyOn(notificationsApi, 'list').mockResolvedValue({ notifications: [], unread: 0 });
  vi.spyOn(projectsApi, 'list').mockResolvedValue([{ id: 'P', name: 'Shop' }]);
  vi.spyOn(teamsApi, 'list').mockResolvedValue([]);
  vi.spyOn(sprintsApi, 'listByProject').mockResolvedValue([]);
  vi.spyOn(approvalsApi, 'listPending').mockResolvedValue({ approvals: [] });
  vi.spyOn(approvalsApi, 'listMine').mockResolvedValue({ approvals: [] });
  vi.spyOn(auditApi, 'list').mockResolvedValue({ logs: [] });
});

describe('role walkthrough fixes', () => {
  it('keeps the person signed in and says so when the server cannot close the session', async () => {
    signIn('PM');
    vi.spyOn(authApi, 'logout').mockRejectedValue(new Error('offline'));
    show(<ProfilePage />);
    await userEvent.click(screen.getByRole('button', { name: /sign out/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent('still signed in');
    expect(useAuthStore.getState().isAuthenticated).toBe(true);
  });

  it('explains a refused page on the dashboard', async () => {
    signIn('PM');
    show(<Routes><Route element={<AppShell />}>
      <Route path="/admin/dashboard" element={<RoleGuard page="adminDashboard"><p>secret</p></RoleGuard>} />
      <Route path="/pm/dashboard" element={<p>home</p>} />
    </Route></Routes>, '/admin/dashboard');
    expect(await screen.findByRole('alert')).toHaveTextContent("You don't have access to that page");
    expect(screen.queryByText('secret')).toBeNull();
  });

  it('opens the create form from ?create=1 only for people who may create projects', async () => {
    signIn('PM');
    const view = show(<ProjectsPage />, '/projects?create=1');
    expect(await screen.findByRole('dialog', { name: 'Create New Project' })).toBeInTheDocument();
    view.unmount();
    signIn('DEVELOPER');
    show(<ProjectsPage />, '/projects?create=1');
    await screen.findByText('Shop');
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('validates a sprint, shows a refusal, keeps the input, and discards it on Cancel', async () => {
    signIn('PM');
    const create = vi.spyOn(sprintsApi, 'create').mockRejectedValue(new Error('Name already used'));
    show(<SprintsPage />);
    const open = () => userEvent.click(screen.getAllByRole('button', { name: /sprint/i })[0]);
    await screen.findByText('No sprints found for this project.');
    await open();
    const dialog = screen.getByRole('dialog');
    const save = [...dialog.querySelectorAll('button')].at(-1);
    await userEvent.click(save);
    expect(create).not.toHaveBeenCalled();
    const field = (name) => screen.getByLabelText(name);
    fireEvent.change(field(/Sprint Name/), { target: { value: 'S1' } });
    fireEvent.change(field(/Sprint Goal/), { target: { value: 'G' } });
    fireEvent.change(field(/Start Date/), { target: { value: '2026-12-10' } });
    fireEvent.change(field(/End Date/), { target: { value: '2026-12-01' } });
    await userEvent.click(save);
    expect(create).not.toHaveBeenCalled();
    fireEvent.change(field(/End Date/), { target: { value: '2026-12-20' } });
    await userEvent.click(save);
    expect(await screen.findByRole('alert')).toHaveTextContent('Name already used');
    expect(field(/Sprint Name/)).toHaveValue('S1');
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await open();
    expect(field(/Sprint Name/)).toHaveValue('');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('filters the directory from the admin metric links', async () => {
    signIn('ADMIN', true);
    const person = (id, extra) => ({ employee_id: id, name: id, email: `${id}@x.io`, role: 'DEVELOPER', is_active: true, ...extra });
    vi.spyOn(employeesApi, 'list').mockResolvedValue([person('ann'), person('bob', { is_active: false }), person('cat', { is_admin: true })]);
    show(<EmployeesPage />, '/employees?status=inactive');
    expect((await screen.findAllByText('bob')).length).toBeGreaterThan(0);
    expect(screen.queryByText('ann')).toBeNull();
    await userEvent.selectOptions(screen.getByLabelText('Account status'), 'admin');
    expect(screen.getAllByText('cat').length).toBeGreaterThan(0);
    expect(screen.queryByText('bob')).toBeNull();
  });

  it('does not report zero approvals when they failed to load', async () => {
    signIn('ADMIN', true);
    vi.spyOn(employeesApi, 'list').mockResolvedValue([]);
    approvalsApi.listPending.mockRejectedValue(new Error('down'));
    show(<AdminDashboardPage />);
    expect(await screen.findByText("Couldn't load approvals")).toBeInTheDocument();
    expect(screen.queryByText('Nothing to approve.')).toBeNull();
  });

  it('makes notifications keyboard operable and shows load failures', async () => {
    notificationsApi.list.mockResolvedValue({ unread: 1, notifications: [{ id: 'N', title: 'Build failed', is_read: false }] });
    const read = vi.spyOn(notificationsApi, 'markRead').mockResolvedValue({});
    const view = show(<NotificationDrawer isOpen onClose={() => {}} />);
    (await screen.findByRole('button', { name: /Build failed/ })).focus();
    await userEvent.keyboard('{Enter}');
    await waitFor(() => expect(read).toHaveBeenCalledWith('N'));
    expect(screen.getByRole('button', { name: 'Close notifications' })).toBeInTheDocument();
    view.unmount();
    notificationsApi.list.mockRejectedValue(new Error('down'));
    show(<NotificationDrawer isOpen onClose={() => {}} />);
    expect(await screen.findByText("Couldn't load notifications")).toBeInTheDocument();
  });

  it('returns focus to the opener when search closes', async () => {
    signIn('PM');
    function Harness() {
      const [open, setOpen] = React.useState(false);
      return <><button onClick={() => setOpen(true)}>Find</button><GlobalSearchModal isOpen={open} onClose={() => setOpen(false)} /></>;
    }
    show(<Harness />);
    await userEvent.click(screen.getByRole('button', { name: 'Find' }));
    expect(screen.getByLabelText('Search pages')).toHaveFocus();
    await userEvent.keyboard('{Escape}');
    expect(screen.getByRole('button', { name: 'Find' })).toHaveFocus();
  });

  it('links a QA row to its exact run, attempt and commit', () => {
    show(<AutomatedTestRunsTable runs={[{ id: 'R', workflow_run_id: '47659336651', run_attempt: 2, workflow_name: 'QA',
      repository: 'acme/shop', commit_sha: 'a'.repeat(40), test_suite: 'python', status: 'passed', received_at: '2026-12-06T10:00:00Z' }]} />);
    expect(screen.getByRole('link', { name: /QA #47659336651/ })).toHaveAttribute('href', 'https://github.com/acme/shop/actions/runs/47659336651/attempts/2');
    expect(screen.getByText('python')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'aaaaaaaaaaaa' })).toBeInTheDocument();
  });

  it('loads failure evidence only when an eligible GitHub Actions row is expanded', async () => {
    signIn('QA');
    const details = { workflow: { conclusion: 'failure' }, test_suites: [{ id: 'failed', test_suite: 'python', status: 'failed' }],
      can_analyze: true, failure: { status: 'available', reported_tests: ['test_save'], jobs: [{
        name: 'QA', conclusion: 'failure', failed_steps: ['Run tests'],
      }] },
    };
    const saved = { status: 'explained', saved_at: '2026-12-07T12:30:00Z',
      explanation: 'The cache uses an old schema.', recommendation: 'Invalidate the old cache.',
      evidence: [{ job: 'QA', line: 'Cache migration found schema 3 but requires schema 4.' }],
    };
    const lookup = vi.spyOn(rolesApi, 'getWorkflowAttempt').mockResolvedValue(details);
    const analyze = vi.spyOn(rolesApi, 'analyzeWorkflowAttempt').mockResolvedValue(saved);
    const run = { project_id: 'P', source: 'github_actions', workflow_run_id: '731', run_attempt: 1,
      repository: 'Acme/Shop', commit_sha: 'a'.repeat(40), id: 'failed', status: 'failed' };
    const params = { project_id: 'P', run_id: 731, attempt: 1, repository: 'acme/shop', sha: 'a'.repeat(40) };
    const rows = [run];
    const firstView = showQaRuns(rows);
    expect(lookup).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'View details' }));
    expect(await screen.findByRole('heading', { name: /Workflow #731.*attempt 1/ })).toBeVisible();
    expect(await screen.findByText('Failed steps: Run tests')).toBeVisible();
    expect(screen.getByText('test_save')).toBeVisible();
    expect(screen.getByRole('row', { name: /python failed/i })).toBeVisible();
    expect(lookup).toHaveBeenCalledExactlyOnceWith(params);
    expect(analyze).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'Analyze failure with AI' }));
    expect(await screen.findByText('The cache uses an old schema.')).toBeVisible();
    expect(screen.getByText('Invalidate the old cache.')).toBeVisible();
    expect(screen.getByText('Evidence', { exact: true })).toBeVisible();
    expect(screen.getByRole('list', { name: 'Log excerpts cited by AI' })).toHaveTextContent('Cache migration found schema 3');
    expect(analyze).toHaveBeenCalledExactlyOnceWith(params);

    firstView.unmount();
    lookup.mockResolvedValue({ ...details, failure: { ...details.failure, analysis: saved } });
    showQaRuns(rows);
    await userEvent.click(screen.getByRole('button', { name: 'View details' }));
    expect(await screen.findByText('Invalidate the old cache.')).toBeVisible();
    expect(screen.queryByText('Saved analysis')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Analyze failure with AI' })).not.toBeInTheDocument();
    expect(analyze).toHaveBeenCalledTimes(1);
  });

  it('lets QA retry an older saved result that did not explain the failure', async () => {
    signIn('QA');
    vi.spyOn(rolesApi, 'getWorkflowAttempt').mockResolvedValue({ workflow: null, test_suites: [], can_analyze: true,
      failure: { jobs: [], analysis: { status: 'insufficient_evidence', saved_at: '2026-12-07T12:30:00Z' } },
    });
    const analyze = vi.spyOn(rolesApi, 'analyzeWorkflowAttempt').mockResolvedValue({ status: 'explained',
      saved_at: '2026-12-07T12:35:00Z', explanation: 'The test tool was missing.',
      recommendation: 'Install the test dependency.', evidence: [],
    });
    showQaRuns([{ id: 'failed', project_id: 'P', source: 'github_actions',
      workflow_run_id: '731', run_attempt: 1, repository: 'acme/shop', commit_sha: 'a'.repeat(40), status: 'failed' }]);

    await userEvent.click(screen.getByRole('button', { name: 'View details' }));
    const retry = await screen.findByRole('button', { name: 'Retry AI analysis' });
    expect(screen.queryByText('Saved analysis')).not.toBeInTheDocument();
    expect(analyze).not.toHaveBeenCalled();
    await userEvent.click(retry);
    expect(await screen.findByText('The test tool was missing.')).toBeVisible();
    expect(screen.getByText('Install the test dependency.')).toBeVisible();
    expect(analyze).toHaveBeenCalledExactlyOnceWith({ project_id: 'P', repository: 'acme/shop', run_id: 731, attempt: 1, sha: 'a'.repeat(40) });
  });

  it('offers a suggested fix when a saved diagnosis has none', async () => {
    signIn('QA');
    const saved = { status: 'explained', explanation: 'Pytest is missing.', saved_at: '2026-12-07T12:30:00Z', evidence: [] };
    vi.spyOn(rolesApi, 'getWorkflowAttempt').mockResolvedValue({ test_suites: [], can_analyze: true, failure: { analysis: saved } });
    const analyze = vi.spyOn(rolesApi, 'analyzeWorkflowAttempt').mockResolvedValue({ ...saved, recommendation: 'Install pytest.' });
    showQaRuns([{ id: 'failed', project_id: 'P', source: 'github_actions', workflow_run_id: '731',
      run_attempt: 1, repository: 'acme/shop', commit_sha: 'a'.repeat(40), status: 'failed' }]);

    await userEvent.click(screen.getByRole('button', { name: 'View details' }));
    const button = await screen.findByRole('button', { name: 'Generate suggested fix' });
    expect(analyze).not.toHaveBeenCalled();
    await userEvent.click(button);
    expect(await screen.findByText('Install pytest.')).toBeVisible();
    expect(screen.getByText('Pytest is missing.')).toBeVisible();
    expect(screen.getByText('AI advisory')).toBeVisible();
    expect(screen.getByText('Possible cause', { exact: true })).toBeVisible();
    expect(screen.getByText('Suggested fix', { exact: true })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Generate suggested fix' })).not.toBeInTheDocument();
  });
});
