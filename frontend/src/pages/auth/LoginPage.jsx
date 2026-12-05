import React, { useState } from 'react';
import { Navigate, useNavigate, useLocation, useSearchParams } from 'react-router-dom';
import { useAuthStore } from '../../store/useAuthStore';
import { safeReturnPath } from '../../routes/home';
import { authApi } from '../../api/auth.api';
import { useThemeStore } from '../../store/useThemeStore';
import { Input } from '../../components/common/Input';
import { Button } from '../../components/common/Button';
import { LogoMark } from '../../components/common/LogoMark';
import { EvidenceThread } from '../../components/common/EvidenceThread';
import {
  Shield, AlertCircle, KeyRound, UserCheck, Info, Lock, Moon, Sun, ArrowRight,
  CalendarRange, GitPullRequest, ShieldCheck, Users, FileClock,
} from 'lucide-react';
import './LoginPage.css';

/**
 * CR-016: one sign-in rule for every employee (larger-company model).
 *
 * - Employee ID or work email, plus the organisation password and the
 *   employee password. Both passwords are always checked by the backend.
 * - One message for every failure, so the page never tells anyone whether
 *   an account exists or is inactive (the backend does the same).
 * - No self-registration and no role list: accounts are created by HR and
 *   admins, and each person lands on their own home page after sign-in.
 */
export const SIGN_IN_FAILED =
  'Sign-in failed. Check your ID and both passwords, or contact your administrator.';


const FEATURES = [
  ['Projects and sprints', 'Plan work and see delivery risk early', CalendarRange],
  ['Code review', 'Pull requests, CI runs and review notes in one place', GitPullRequest],
  ['QA and defects', 'Test results and bugs tied to each release', ShieldCheck],
  ['Team capacity', 'Who is working on what, and how much', Users],
];

function BrandMark() {
  return (
    <>
      <span className="signin-mark"><LogoMark size={24} /></span>
      <span className="signin-wordmark">
        <span className="signin-name">Samanvaya</span>
        <span className="signin-tagline">Engineering intelligence</span>
      </span>
    </>
  );
}

export function LoginPage() {
  const [identifier, setIdentifier] = useState('');
  const [orgPassword, setOrgPassword] = useState('');
  const [empPassword, setEmpPassword] = useState('');
  const [capsLock, setCapsLock] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState('');

  const { setAuth, isAuthenticated, user } = useAuthStore();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const sessionExpired = searchParams.get('expired') === 'true';
  const { theme, toggleTheme } = useThemeStore();

  // Already signed in: go to the home page instead of showing the form.
  if (isAuthenticated && user) {
    return <Navigate to={safeReturnPath(location.state?.from)} replace />;
  }

  const trackCapsLock = (event) => {
    if (typeof event.getModifierState === 'function') setCapsLock(event.getModifierState('CapsLock'));
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (isLoading) return;
    setError('');

    const id = identifier.trim();
    if (!id || !orgPassword || !empPassword) {
      setError('Enter your employee ID or work email and both passwords.');
      return;
    }

    setIsLoading(true);
    try {
      const response = await authApi.login({
        identifier: id,
        organisation_password: orgPassword,
        employee_password: empPassword,
      });
      if (!response?.token || !response?.user) {
        setError(SIGN_IN_FAILED);
        return;
      }
      setAuth(response.token, response.user);
      // The router sends each person to their own home page from "/".
      navigate(safeReturnPath(location.state?.from), { replace: true });
    } catch (err) {
      const status = err?.status ?? err?.response?.status;
      if (status === 429) {
        setError('Too many sign-in attempts. Wait a minute, then try again.');
      } else if (status === undefined) {
        setError('The server could not be reached. Check your connection and try again.');
      } else {
        setError(SIGN_IN_FAILED);
      }
      // Never keep passwords in the form after a failed attempt.
      setOrgPassword('');
      setEmpPassword('');
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="signin">
      <aside className="signin-brand" aria-label="About Samanvaya">
        <div className="signin-logo">
          <BrandMark />
        </div>

        <div className="signin-pitch">
          <h2>Every release, tied to its evidence</h2>
          <p className="lead">
            Plan delivery, review code and test results, and record the decisions your teams make from that evidence.
          </p>

          <figure className="signin-thread">
            <EvidenceThread
              showLabels
              label="Release gates"
              steps={[
                { label: 'Commit', state: 'verified' },
                { label: 'Tests', state: 'verified' },
                { label: 'QA', state: 'verified' },
                { label: 'DevOps', state: 'pending' },
                { label: 'Deploy', state: 'pending' },
              ]}
            />
            <figcaption>Each release is checked against its commit, tests, QA sign-off, DevOps decision and deployment.</figcaption>
          </figure>

          <ul className="signin-features">
            {FEATURES.map(([title, text, Icon]) => (
              <li key={title}>
                <Icon size={18} aria-hidden="true" />
                <strong>{title}</strong>
                <span>{text}</span>
              </li>
            ))}
          </ul>
        </div>

        <ul className="signin-trust" aria-label="Access controls">
          <li><Shield size={14} aria-hidden="true" />Two passwords checked</li>
          <li><FileClock size={14} aria-hidden="true" />Every sign-in recorded</li>
          <li><Users size={14} aria-hidden="true" />Access by role</li>
        </ul>
      </aside>

      <div className="signin-panel">
        <header className="signin-header">
          <div className="signin-logo signin-logo-compact">
            <BrandMark />
          </div>
          <button
            type="button"
            className="signin-theme"
            onClick={toggleTheme}
            aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
          >
            {theme === 'dark' ? <Sun size={15} aria-hidden="true" /> : <Moon size={15} aria-hidden="true" />}
            {theme === 'dark' ? 'Light' : 'Dark'}
          </button>
        </header>

        <main className="signin-card">
          <h1>Sign in</h1>
          <p className="subtitle">Use the account provided by your organisation</p>

          {sessionExpired && !error && (
            <div role="status" className="signin-notice info">
              <Info size={16} aria-hidden="true" />
              <span>Your session has ended. Sign in again to continue.</span>
            </div>
          )}

          {error && (
            <div role="alert" className="signin-notice error" key={error}>
              <AlertCircle size={16} aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} noValidate aria-busy={isLoading} className="signin-fields">
            <Input
              label="Employee ID or work email"
              name="username"
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              value={identifier}
              onChange={(e) => setIdentifier(e.target.value)}
              leftIcon={<UserCheck size={16} />}
              placeholder="EMP-1001 or name@company.com"
              maxLength={254}
              autoFocus
              required
            />
            <Input
              label="Organisation password"
              type="password"
              name="organisation-password"
              autoComplete="current-password"
              value={orgPassword}
              onChange={(e) => setOrgPassword(e.target.value)}
              onKeyUp={trackCapsLock}
              onKeyDown={trackCapsLock}
              leftIcon={<Shield size={16} />}
              helperText="Shared by your organisation's administrator"
              maxLength={256}
              required
            />
            <Input
              label="Employee password"
              type="password"
              name="password"
              autoComplete="current-password"
              value={empPassword}
              onChange={(e) => setEmpPassword(e.target.value)}
              onKeyUp={trackCapsLock}
              onKeyDown={trackCapsLock}
              leftIcon={<KeyRound size={16} />}
              maxLength={256}
              required
            />

            {capsLock && (
              <p role="status" className="signin-caps">
                <AlertCircle size={16} aria-hidden="true" /> Caps Lock is on
              </p>
            )}

            <Button
              type="submit"
              variant="primary"
              size="lg"
              className="signin-submit"
              isLoading={isLoading}
              disabled={isLoading}
              rightIcon={<ArrowRight size={17} aria-hidden="true" className="signin-submit-arrow" />}
            >
              Sign in
            </Button>
          </form>

          <div className="signin-help">
            <div>
              <strong>Forgot a password or locked out?</strong> Contact your IT administrator.
            </div>
            <div>
              <strong>Need an account?</strong> Contact HR. There is no self sign-up.
            </div>
          </div>

          <p className="signin-assurance">
            <Lock size={14} aria-hidden="true" />
            Two-password sign-in. Every sign-in is recorded.
          </p>
        </main>

        <footer className="signin-footer">
          <span>&copy; {new Date().getFullYear()} Samanvaya</span>
          <span>Authorised use only</span>
        </footer>
      </div>
    </div>
  );
}
