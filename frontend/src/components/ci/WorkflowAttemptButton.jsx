import { ArrowRight } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Button } from '../common/Button';

export function workflowAttemptParams(projectId, repository, runId, attempt, sha) {
  const params = { project_id: projectId, repository: repository?.toLowerCase(),
    run_id: Number(runId), attempt: Number(attempt), sha: sha?.toLowerCase() };
  return Boolean(projectId && /^[a-z0-9_-]+\/[a-z0-9_.-]+$/.test(params.repository)
    && [params.run_id, params.attempt].every(value => Number.isSafeInteger(value) && value > 0)
    && /^[a-f0-9]{40}$/.test(params.sha)) ? params : null;
}

export function WorkflowAttemptButton({ projectId, repository, runId, attempt, sha }) {
  const location = useLocation();
  const navigate = useNavigate();
  const params = workflowAttemptParams(projectId, repository, runId, attempt, sha);
  if (!params) return null;

  return <Button variant="outline" size="sm" style={{ whiteSpace: 'nowrap' }}
    rightIcon={<ArrowRight size={14} aria-hidden="true" />}
    onClick={() => navigate(`/workflow-attempt?${new URLSearchParams(params)}`, {
      state: { source: location.pathname, search: location.search },
    })}>
    View details
  </Button>;
}
