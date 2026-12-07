import React from 'react';
import { Outlet, useLocation } from 'react-router-dom';
import { Sidebar } from './Sidebar';
import { TopBar } from './TopBar';

export function AppShell() {
  const { state } = useLocation();
  return (
    <div className="app-shell">
      {/* Dynamic Role-Aware Sidebar */}
      <Sidebar />

      {/* Main Content Area */}
      <div className="app-shell-content">
        <TopBar />
        <main className="app-main">
          {state?.accessDenied && (
            <p role="alert" className="access-notice">
              You don't have access to that page, so we brought you to your dashboard. Ask an administrator if you need it.
            </p>
          )}
          <Outlet />
        </main>
      </div>
    </div>
  );
}
