import React from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft } from 'lucide-react';
import { rolesApi } from '../../api/roles.api';
import { canOpenPage } from '../../routes/access';
import { useAuthStore } from '../../store/useAuthStore';
import { useSessionScope } from '../../store/useSessionScope';
import { AttemptLink, CommitLink } from '../../pages/devops/OperationsHistory';
import { Button } from '../common/Button';
import { Card } from '../common/Card';
import { ErrorState } from '../common/ErrorState';
import { StatusBadge } from '../common/StatusBadge';
import { Table } from '../common/Table';
import { PageHeader } from '../layout/PageHeader';
import { workflowAttemptParams } from './WorkflowAttemptButton';
import '../dashboard/Dashboard.css';
import './WorkflowAttemptDetails.css';

const suiteColumns = [
  { key: 'test_suite', header: 'Suite' },
  { key: 'status', header: 'Status', render: suite => <StatusBadge status={suite.status} /> },
  { key: 'tests_passed', header: 'Passed', align: 'right', render: suite => suite.tests_passed ?? '—' },
  { key: 'tests_failed', header: 'Failed', align: 'right', render: suite => suite.tests_failed ?? '—' },
  { key: 'tests_skipped', header: 'Skipped', align: 'right', render: suite => suite.tests_skipped ?? '—' },
];

function AttemptReport({ params }) {
  const scope = useSessionScope();
  const queryClient = useQueryClient();
  const queryKey = ['workflow-attempt-details', scope, params];
  const analysis = useMutation({
    mutationFn: () => rolesApi.analyzeWorkflowAttempt(params),
    onSuccess: result => queryClient.setQueryData(queryKey, previous => ({
      ...previous, failure: { ...previous?.failure, analysis: result },
    })),
  });
  const details = useQuery({
    queryKey, queryFn: () => rolesApi.getWorkflowAttempt(params), retry: false,
    refetchInterval: query => query.state.data?.failure?.analysis?.status === 'running' ? 3000 : false,
  });
  if (details.isPending) return <p role="status">Loading workflow and test results…</p>;
  if (details.isError) return <ErrorState title="Couldn’t load attempt details" message={details.error.message} onRetry={details.refetch} />;

  const { workflow, test_suites: suites, failure, can_analyze: canAnalyze, suites_limited: suitesLimited } = details.data;
  const result = failure?.analysis;
  const busy = analysis.isPending || result?.status === 'running';
  const hasDiagnosis = result?.status === 'explained';

  return <>
    <Card title="Workflow status" className="attempt-report">
      <div className="attempt-meta">
        {workflow?.name && <strong>{workflow.name}</strong>}
        {workflow ? <StatusBadge status={workflow.conclusion || workflow.status || 'unconfirmed'} /> : <span>Unavailable</span>}
        {workflow?.branch && <span>{workflow.branch}</span>}
        <CommitLink repository={params.repository} sha={params.sha} />
      </div>
    </Card>
    <Card title="Submitted test suites" className="attempt-report">
      {suites == null ? <p>Test results are unavailable for this account.</p> : suites.length === 0
        ? <p>No test results were submitted for this attempt.</p>
        : <Table columns={suiteColumns} data={suites} />}
      {suitesLimited && <p>Showing the latest 50 submitted results.</p>}
    </Card>
    {failure && <Card title="Failure details" className="attempt-report">
      {failure.status === 'unavailable' && <p>GitHub job details are unavailable. Open the GitHub run for logs.</p>}
      {failure.jobs?.map((job, index) => <div className="attempt-block" key={index}>
        <strong>{job.name}</strong>
        <p>{job.failed_steps.length ? `Failed steps: ${job.failed_steps.join(', ')}` : `Job result: ${job.conclusion.replaceAll('_', ' ')}`}</p>
      </div>)}
      {failure.reported_tests?.length > 0 && <ul aria-label="Failed tests reported by CI">
        {failure.reported_tests.map(test => <li key={test}><code>{test}</code></li>)}
      </ul>}
      {failure.limited && <p>Open GitHub to review all jobs in this attempt.</p>}
    </Card>}
    {canAnalyze && <Card title={<span className="attempt-advisory-title">
      <span>Failure analysis</span>
      <span className="ai-tag">AI advisory</span>
    </span>}
      className="attempt-report" action={(!hasDiagnosis || !result.recommendation) &&
      <Button variant="secondary" size="sm" isLoading={busy} onClick={() => analysis.mutate()}>
        {hasDiagnosis ? 'Generate suggested fix' : result?.status === 'insufficient_evidence' ? 'Retry AI analysis' : 'Analyze failure with AI'}
      </Button>}>
      {busy && <p role="status">{hasDiagnosis ? 'Generating a fix from the saved evidence…' : 'Checking the workflow logs with AI…'}</p>}
      {(analysis.isError || result?.status === 'unavailable') && <p role="status">AI analysis unavailable. Try again or open the GitHub run.</p>}
      {result?.status === 'insufficient_evidence' && <p role="status">AI couldn’t confirm a cause from the log excerpts it reviewed.</p>}
      {hasDiagnosis && <div className="attempt-advisory-content">
        <div>
          <strong>Possible cause</strong>
          <p>{result.explanation}</p>
        </div>
        {result.recommendation ? <div>
          <strong>Suggested fix</strong>
          <p>{result.recommendation}</p>
        </div> : <p>{analysis.isSuccess ? 'AI couldn’t suggest a fix from the saved evidence.' : 'No suggested fix is available yet.'}</p>}
        {result.evidence.length > 0 && <div>
          <strong>Evidence</strong>
          <ul aria-label="Log excerpts cited by AI">
            {result.evidence.map((entry, index) => <li key={index}><strong>{entry.job}</strong> · <code>{entry.line}</code></li>)}
          </ul>
        </div>}
      </div>}
    </Card>}
  </>;
}

export function WorkflowAttemptPage() {
  const [search] = useSearchParams();
  const { state } = useLocation();
  const navigate = useNavigate();
  const user = useAuthStore(store => store.user);
  const params = workflowAttemptParams(search.get('project_id'), search.get('repository'), search.get('run_id'),
    search.get('attempt'), search.get('sha'));
  const canOpenQa = canOpenPage(user, 'qaDashboard');
  const canOpenPipelines = canOpenPage(user, 'pipelines');
  const backPath = canOpenQa && (state?.source === '/qa/dashboard' || !canOpenPipelines) ? '/qa/dashboard'
    : canOpenPipelines ? '/pipelines' : '/';
  const backSearch = state?.source === backPath && typeof state.search === 'string' && state.search.startsWith('?') ? state.search : '';
  const link = params && { repository: params.repository, id: params.run_id, attempt: params.attempt };

  return <div className="dash">
    <div>
      <Button variant="ghost" size="sm" leftIcon={<ArrowLeft size={14} aria-hidden="true" />}
        onClick={() => navigate(backPath + backSearch, { state: backPath === '/qa/dashboard' ? { projectId: params?.project_id } : null })}>
        {backPath === '/qa/dashboard' ? 'Back to QA dashboard' : backPath === '/pipelines' ? 'Back to Pipelines' : 'Back to dashboard'}
      </Button>
    </div>
    <PageHeader title={params ? `Workflow #${params.run_id} · attempt ${params.attempt}` : 'Workflow attempt'}
      subtitle={params?.repository} actions={link && <AttemptLink run={link} label="Open in GitHub" />} />
    {params ? <AttemptReport key={search.toString()} params={params} />
      : <ErrorState title="Invalid workflow attempt" message="Open an attempt from QA or Pipelines." />}
  </div>;
}
