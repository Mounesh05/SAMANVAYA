import React from 'react';
import { PageHeader } from '../../components/layout/PageHeader';
import { FeedbackInbox, FeedbackRequests } from '../../components/performance/FeedbackAssignments';
import { useAuthStore } from '../../store/useAuthStore';
import { useSessionScope } from '../../store/useSessionScope';
import { hasPermission, PERMISSIONS } from '../../auth/permissions';

export function AssignedFeedbackPage() {
  const user = useAuthStore((s) => s.user);
  const sessionScope = useSessionScope();
  // Same rule as the backend: Leads and PMs request feedback for engineers they share a project with.
  const canRequest = ['LEAD', 'PM'].includes(user?.role?.toUpperCase());
  return <div className="scoring-stack">
    <PageHeader title="Assigned feedback" subtitle="Rate the engineers you were asked to review, and request feedback for your team." />
    {hasPermission(user, PERMISSIONS.SUBMIT_HR_FEEDBACK) && <p className="scoring-help">HR assignments cover workplace observations only.</p>}
    {user?.role === 'CEO' ? <p>No active assigned reviews. Executive access includes assessment history.</p> :
      <FeedbackInbox key={sessionScope} hrForm={hasPermission(user, PERMISSIONS.SUBMIT_HR_PERFORMANCE_ASSESSMENT)} />}
    {canRequest && <FeedbackRequests key={`requests:${sessionScope}`} />}
  </div>;
}
