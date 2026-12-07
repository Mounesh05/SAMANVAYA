import React from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { useAuthStore } from '../store/useAuthStore';

export function ProtectedRoute({ children }) {
  const { isAuthenticated, token, signedOutExplicitly } = useAuthStore();
  const location = useLocation();

  if (!isAuthenticated && !token) {
    // The route guard can render before the full sign-out navigation completes.
    return <Navigate to="/login" state={signedOutExplicitly ? null : { from: location }} replace />;
  }

  return children;
}
