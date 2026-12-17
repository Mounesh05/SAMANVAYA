/**
 * The real route table (routes/index.jsx) serves "/dashboard" for every role.
 * The app shell and dashboard pages are stand-ins; routing and guards are real.
 */
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Outlet, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AppRoutes } from '../routes';
import { useAuthStore } from '../store/useAuthStore';
import { ROLES } from '../utils/constants';
import { authApi } from '../api/auth.api';
import { useSignOut } from '../auth/useSignOut';
import { ToastProvider } from '../components/common/Toast';

vi.mock('../components/layout/AppShell', () => ({ AppShell: () => <Outlet /> }));
const page = (name) => () => <p>{name}</p>;
vi.mock('../pages/developer/DeveloperDashboardPage', () => ({ DeveloperDashboardPage: page('DEVELOPER dashboard') }));
vi.mock('../pages/lead/LeadDashboardPage', () => ({ LeadDashboardPage: LeadDashboard }));
vi.mock('../pages/pm/PMDashboardPage', () => ({ PMDashboardPage: page('PM dashboard') }));
vi.mock('../pages/qa/QADashboardPage', () => ({ QADashboardPage: page('QA dashboard') }));
vi.mock('../pages/devops/DevOpsDashboardPage', () => ({ DevOpsDashboardPage: page('DEVOPS dashboard') }));
vi.mock('../pages/hr/HRDashboardPage', () => ({ HRDashboardPage: page('HR dashboard') }));
vi.mock('../pages/ceo/CEODashboardPage', () => ({ CEODashboardPage: page('CEO dashboard') }));
vi.mock('../pages/admin/AdminDashboardPage', () => ({ AdminDashboardPage: page('ADMIN dashboard') }));

function LeadDashboard() {
  const signOut = useSignOut();
  return <><p>LEAD dashboard</p><button onClick={signOut}>Sign out</button></>;
}

function ReturnPath() {
  const { state } = useLocation();
  return <output aria-label="Saved page">{state?.from?.pathname}</output>;
}

beforeEach(() => useAuthStore.getState().logout());

describe('AppRoutes: /dashboard', () => {
  it.each(Object.values(ROLES))('%s gets their own dashboard, not 404', async (role) => {
    useAuthStore.setState({ user: { employee_id: `E-${role}`, role, permissions: [] }, token: null, isAuthenticated: true });
    render(<MemoryRouter initialEntries={['/dashboard']}><ToastProvider><AppRoutes /></ToastProvider></MemoryRouter>);
    expect(await screen.findByText(`${role} dashboard`, {}, { timeout: 5000 })).toBeInTheDocument();
  });
});

it('signing out as Lead does not pass the Lead dashboard to the next Admin sign-in', async () => {
  vi.spyOn(authApi, 'logout').mockResolvedValue();
  vi.spyOn(authApi, 'login').mockResolvedValue({ token: 'jwt', user: { employee_id: 'E-ADMIN', role: 'ADMIN' } });
  useAuthStore.getState().setAuth(null, { employee_id: 'E-LEAD', role: 'LEAD' });

  // Exercise the routing that can happen before the browser finishes its reload.
  const originalUrl = window.location.href;
  window.history.replaceState(null, '', '/login');
  try {
    render(<MemoryRouter initialEntries={['/lead/dashboard']}>
      <ToastProvider><ReturnPath /><AppRoutes /></ToastProvider>
    </MemoryRouter>);

    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }, { timeout: 5000 }));
    const identifier = await screen.findByLabelText(/employee id or work email/i, {}, { timeout: 5000 });
    expect(screen.getByLabelText('Saved page')).toBeEmptyDOMElement();
    fireEvent.change(identifier, { target: { value: 'E-ADMIN' } });
    fireEvent.change(screen.getByLabelText(/organisation password/i), { target: { value: 'org-pass' } });
    fireEvent.change(screen.getByLabelText(/employee password/i), { target: { value: 'emp-pass' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByText('ADMIN dashboard')).toBeInTheDocument();
  } finally {
    window.history.replaceState(null, '', originalUrl);
  }
});
