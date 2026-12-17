import { authApi } from '../api/auth.api';
import { useToast } from '../components/common/Toast';
import { useAuthStore } from '../store/useAuthStore';

/** The one way to sign out: close the server session, then reload so no cached data outlives it. */
export function useSignOut() {
  const toast = useToast();
  return async () => {
    try {
      await authApi.logout();
    } catch {
      // An expired session is already closed (the API client cleared the user).
      if (useAuthStore.getState().user) {
        toast.error("Couldn't sign you out, so you are still signed in. Check your connection and try again.");
        return;
      }
    }
    useAuthStore.getState().logout({ explicit: true });
    window.location.replace('/login');
  };
}
