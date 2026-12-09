import React from 'react';
import { useMutation } from '@tanstack/react-query';
import { algorithmsApi } from '../../api/algorithms.api';
import { Button } from '../../components/common/Button';
import { Badge } from '../../components/common/Badge';
import { AIAdvisory, AICitation } from '../../components/common/AIAdvisory';
import { useAuthStore } from '../../store/useAuthStore';
import { hasPermission, PERMISSIONS } from '../../auth/permissions';

const statusText = { running: 'Generating…', completed: 'Ready', invalid: 'Model output rejected by the evidence check',
  timed_out: 'Model timed out', failed: 'Model unavailable', superseded: 'Superseded by a newer revision' };
const typeText = { EXPLANATION: 'Explanation', OPTIMIZATION_HYPOTHESIS: 'Optimization idea', TEST_PROPOSAL: 'Test to add',
  REQUIREMENT_PROPOSAL: 'Requirement to define' };

export function AlgorithmAdvisory({ run, kind, refresh }) {
  const user = useAuthStore(state => state.user);
  const allowed = hasPermission(user, PERMISSIONS.USE_ENGINEERING_INTELLIGENCE);
  const retry = useMutation({
    mutationFn: () => kind === 'pr' ? algorithmsApi.retryPRAdvisory(run.run_id)
      : kind === 'discovery' ? algorithmsApi.generateDiscoveryAdvisory(run.run_id) : algorithmsApi.retryBenchmarkAdvisory(run.run_id),
    onSuccess: () => refresh?.(),
  });
  // Show the mutation result at once; the refetch brings the stored copy.
  const report = (retry.data?.schema && retry.data) || run.algorithm_advisory;
  const status = report?.status;
  const lease = status === 'running' ? report.lease_expires_at : null;
  const [expiredLease, setExpiredLease] = React.useState(null);
  React.useEffect(() => {
    const deadline = Date.parse(lease);
    if (!Number.isFinite(deadline)) return;
    const timer = setTimeout(() => setExpiredLease(lease), Math.max(0, deadline - Date.now()));
    return () => clearTimeout(timer);
  }, [lease]);
  const expired = Boolean(lease && lease === expiredLease);
  const terminal = ['completed', 'failed', 'insufficient_evidence', 'unsupported', 'unavailable'].includes(run.status);
  const names = Object.fromEntries((run.functions || []).map(row => [row.current?.function_id, row.current?.qualified_name]));
  const label = ref => names[report?.evidence?.find(fact => fact.id === ref)?.function_id] || ref;
  const named = text => String(text).replace(/`?\bfunction-\d+\b`?/gi, ref => label(ref.replaceAll('`', '').toLowerCase()));
  const legacy = Boolean(report) && report.schema !== 'algorithm-advisory-v6';
  const records = report?.evidence?.length || 0;
  const recordType = kind === 'benchmark' ? 'evidence' : 'function';
  const canRun = allowed && terminal && !run.historical_only && (status !== 'completed' || legacy) && (status !== 'running' || expired)
    && (legacy || (report?.attempt || 0) < 3);
  const source = [report?.model, report?.completed_at && new Date(report.completed_at).toLocaleString()].filter(Boolean).join(' · ');
  const failed = status && !['completed', 'running'].includes(status);
  return <AIAdvisory
    title="AI recommendations"
    className="ai-stack"
    state={failed && !retry.isPending ? 'unavailable' : 'ready'}
    grounding={status === 'completed' ? records : undefined}
    groundingLabel={`Used ${records} ${recordType} record${records === 1 ? '' : 's'}`}
    source={source || null}
    actions={canRun && <Button size="sm" isLoading={retry.isPending} onClick={() => retry.mutate()}>
      {report ? 'Retry AI recommendations' : 'Generate AI recommendations'}</Button>}
    footnote={status === 'completed' && report.advisory
      ? 'AI suggestions are hypotheses checked against the recorded evidence. Deterministic results stay authoritative.' : null}
  >
    <p style={{ color: 'var(--text-muted)', fontSize: '0.8125rem' }}>
      {retry.isPending ? 'Generating…' : expired ? 'Interrupted' : legacy && status === 'completed' ? 'Earlier advisory. Regenerate to check each suggestion against its own record.' : statusText[status] || 'Not generated yet'}
    </p>
    {status === 'completed' && !legacy && report.advisory && <>
      {(report.advisory.suggestions || []).map((s, i) => <div className="ai-review" key={i}>
        <div><Badge size="sm" variant={s.type === 'OPTIMIZATION_HYPOTHESIS' ? 'warning' : 'info'}>{typeText[s.type] || s.type}</Badge>
          {' '}{s.evidence_refs.map((ref) => <AICitation key={ref}>{label(ref)}</AICitation>)}</div>
        <p>{named(s.why)}</p><p><strong>Suggested action:</strong> {named(s.action)}</p>
      </div>)}
    </>}
    {!report && !canRun && <p>{terminal ? 'AI recommendations are not available for this report.' : 'AI recommendations start once analysis finishes.'}</p>}
    {report?.error && status !== 'completed' && <p role="status">{report.error}</p>}
    {retry.isError && <p role="alert">{retry.error.message}</p>}
  </AIAdvisory>;
}
