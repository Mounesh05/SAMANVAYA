import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { PerformancePage } from './PerformancePage';
import { performanceApi } from '../../api/performance.api';
import { employeesApi } from '../../api/employees.api';
import { useAuthStore } from '../../store/useAuthStore';
import { ToastProvider } from '../../components/common/Toast';
import { ROLES } from '../../utils/constants';
import { permissionsFor } from '../../tests/utils/roleUser';

vi.mock('../../api/performance.api', () => ({
  performanceApi: {
    getDeveloperDashboard: vi.fn(),
    evaluateDeveloper: vi.fn(),
  },
}));

vi.mock('../../api/employees.api', () => ({
  employeesApi: {
    list: vi.fn(),
  },
}));

const mockEmployees = [
  { employee_id: 'DEMO-HR', name: 'HR Manager', role: 'HR', designation: 'HR Lead' },
  { employee_id: 'DEMO-CEO', name: 'Executive CEO', role: 'CEO', designation: 'Chief Executive' },
  { employee_id: 'DEMO-PM', name: 'Product Manager', role: 'PM', designation: 'Senior PM' },
  { employee_id: 'DEMO-DEV1', name: 'Alice Developer', role: 'DEVELOPER', designation: 'Fullstack Dev' },
  { employee_id: 'DEMO-LEAD1', name: 'Bob Lead', role: 'LEAD', designation: 'Tech Lead' },
  { employee_id: 'DEMO-QA1', name: 'Charlie QA', role: 'QA', designation: 'Quality Analyst' },
  { employee_id: 'DEMO-OPS1', name: 'Dave DevOps', role: 'DEVOPS', designation: 'Site Reliability' },
];

const mockDashboardData = {
  developer_id: 'DEMO-DEV1',
  developer_name: 'Alice Developer',
  overall_score: 88,
  final_score: 88,
  grade: 'A',
  trend: 'improving',
  is_hr_view: true,
  summary: 'Consistent delivery and high code quality.',
  strengths: ['Architecture', 'Testing'],
  areas_for_growth: ['Mentorship'],
  recommendations: ['Consider presenting tech talks.'],
};

function renderPage(initialEntries = ['/performance']) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={initialEntries}>
        <ToastProvider>
          <PerformancePage />
        </ToastProvider>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe('PerformancePage Evaluation Eligibility & Auto-Defaulting', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useAuthStore.getState().logout();
    employeesApi.list.mockResolvedValue(mockEmployees);
    performanceApi.getDeveloperDashboard.mockResolvedValue(mockDashboardData);
  });

  it('as HR user, does not query DEMO-HR or DEMO-CEO and defaults to first eligible engineering contributor', async () => {
    useAuthStore.getState().setAuth('mock-token', {
      employee_id: 'DEMO-HR',
      name: 'HR Manager',
      role: ROLES.HR,
      permissions: permissionsFor(ROLES.HR, false),
      is_admin: false,
    });

    renderPage(['/performance']);

    // Wait for the performance dashboard data to load
    await waitFor(() => {
      expect(performanceApi.getDeveloperDashboard).toHaveBeenCalledWith('DEMO-DEV1');
    });

    // Ensure it NEVER called DEMO-HR or DEMO-CEO
    const calledIds = performanceApi.getDeveloperDashboard.mock.calls.map(([id]) => id);
    expect(calledIds).not.toContain('DEMO-HR');
    expect(calledIds).not.toContain('DEMO-CEO');
    expect(calledIds).not.toContain('');
  });

  it('restricts dropdown strictly to engineering contributors, excluding HR, CEO, and PM', async () => {
    useAuthStore.getState().setAuth('mock-token', {
      employee_id: 'DEMO-HR',
      name: 'HR Manager',
      role: ROLES.HR,
      permissions: permissionsFor(ROLES.HR, false),
      is_admin: false,
    });

    renderPage(['/performance']);

    // Wait for the select dropdown to appear
    const select = await screen.findByRole('combobox');
    expect(select).toBeInTheDocument();

    const options = Array.from(select.querySelectorAll('option'))
      .map((o) => o.value)
      .filter(Boolean);

    // Eligible engineering roles should be included
    expect(options).toEqual(['DEMO-DEV1', 'DEMO-LEAD1', 'DEMO-QA1', 'DEMO-OPS1']);

    // Non-engineering roles and excluded IDs must NOT be in the options
    expect(options).not.toContain('DEMO-HR');
    expect(options).not.toContain('DEMO-CEO');
    expect(options).not.toContain('DEMO-PM');
    expect(options).toHaveLength(4);
  });

  it('allows switching to another engineering contributor in the dropdown', async () => {
    useAuthStore.getState().setAuth('mock-token', {
      employee_id: 'DEMO-HR',
      name: 'HR Manager',
      role: ROLES.HR,
      permissions: permissionsFor(ROLES.HR, false),
      is_admin: false,
    });

    renderPage(['/performance']);

    const select = await screen.findByRole('combobox');
    fireEvent.change(select, { target: { value: 'DEMO-QA1' } });

    await waitFor(() => {
      expect(performanceApi.getDeveloperDashboard).toHaveBeenCalledWith('DEMO-QA1');
    });
  });

  it('does not render missing advisory dimensions as measured zeroes', async () => {
    useAuthStore.getState().setAuth('mock-token', {
      employee_id: 'DEMO-DEV1', role: ROLES.DEVELOPER,
      permissions: permissionsFor(ROLES.DEVELOPER, false),
    });
    performanceApi.getDeveloperDashboard.mockResolvedValue({ current_performance: null });
    renderPage();
    expect(await screen.findByText('No advisory dimension measurements are available.')).toBeInTheDocument();
    expect(screen.queryByText('0.0 / 25')).not.toBeInTheDocument();
  });

  it('keeps a reported zero distinct from an absent dimension', async () => {
    useAuthStore.getState().setAuth('mock-token', {
      employee_id: 'DEMO-DEV1', role: ROLES.DEVELOPER,
      permissions: permissionsFor(ROLES.DEVELOPER, false),
    });
    performanceApi.getDeveloperDashboard.mockResolvedValue({ current_performance: {
      ai_evaluation: { dimension_scores: { code_quality: 0 } },
    } });
    renderPage();
    expect(await screen.findByText('0.0 / 25')).toBeInTheDocument();
    expect(screen.getAllByText('Unavailable')).toHaveLength(5);
  });

  it('shows the 90 + 10 split with the reviewer part pending until feedback arrives', async () => {
    useAuthStore.getState().setAuth('mock-token', {
      employee_id: 'DEMO-DEV1', role: ROLES.DEVELOPER,
      permissions: permissionsFor(ROLES.DEVELOPER, false),
    });
    const credit = (reviewer) => ({ current_performance: { contribution_credit: { score: 54 + (reviewer || 0), confidence: 'medium',
      components: { evidence_points: 54, reviewer_points: reviewer }, areas: [
        { key: 'delivery', name: 'Accepted tasks', status: 'scored', points: 30, max: 40, done: 9, target: 12 },
        { key: 'incidents', name: 'Incidents resolved', status: 'nothing_to_do', points: null, max: 30, done: 0, target: 0 },
      ] } } });
    performanceApi.getDeveloperDashboard.mockResolvedValue(credit(null));
    const { unmount } = renderPage();
    expect(await screen.findByText('Evidence 54.0 / 90')).toBeInTheDocument();
    expect(screen.getByText('Reviewer pending / 10')).toBeInTheDocument();
    expect(screen.getByText('Accepted tasks: 30.0 / 40 (9 of 12)')).toBeInTheDocument();
    expect(screen.getByText('Incidents resolved: nothing to do, not counted')).toBeInTheDocument();
    unmount();
    performanceApi.getDeveloperDashboard.mockResolvedValue(credit(8));
    renderPage();
    expect(await screen.findByText('Reviewer 8.0 / 10')).toBeInTheDocument();
    expect(screen.getByText('62.0 / 100')).toBeInTheDocument();
  });
});
