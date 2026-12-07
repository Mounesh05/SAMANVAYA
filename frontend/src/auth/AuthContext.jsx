import React, { createContext, useEffect } from 'react';
import { useAuthStore } from '../store/useAuthStore';
import { authApi } from '../api/auth.api';

export const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const { token, user, isAuthenticated, setAuth, setUser, logout } = useAuthStore();

  useEffect(() => {
    // Refresh the profile from the backend on every session start: it carries
    // the current role and permission list, so a saved copy can never grant
    // stale access in the UI.
    // SEC-05: the session is an HttpOnly cookie; a saved profile means "try it".
    if (!isAuthenticated) return;
    let cancelled = false;
    authApi
      .getMe()
      .then((userData) => {
        if (!cancelled) setUser(userData);
      })
      .catch(() => {
        if (!cancelled && !useAuthStore.getState().user) logout();
      });
    return () => {
      cancelled = true;
    };
  }, [isAuthenticated, setUser, logout]);

  // Tabs share one session cookie. When another tab signs out or signs in as
  // someone else, reload so this tab never shows the previous person's data.
  useEffect(() => {
    const onStorage = (event) => {
      if (event.key !== 'samanvaya_user' && event.key !== null) return;
      const current = useAuthStore.getState().user;
      if (!current) return;
      let next = null;
      try { next = JSON.parse(event.newValue); } catch { /* unreadable: treat as signed out */ }
      if (next?.employee_id !== current.employee_id) window.location.replace(next ? '/' : '/login');
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  return (
    <AuthContext.Provider
      value={{
        token,
        user,
        isAuthenticated,
        role: user?.role?.toUpperCase(),
        isAdmin: user?.is_admin || false,
        setAuth,
        setUser,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}
