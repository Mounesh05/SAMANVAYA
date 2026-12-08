import React, { useRef, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { codeQualityApi } from '../../api/codeQuality.api';
import { PageHeader } from '../../components/layout/PageHeader';
import { Card } from '../../components/common/Card';
import { Table } from '../../components/common/Table';
import { Button } from '../../components/common/Button';
import { Select } from '../../components/common/Select';
import { LoadingState } from '../../components/common/LoadingState';
import { ErrorState } from '../../components/common/ErrorState';
import { ArrowLeft } from 'lucide-react';
import { getGradeColor } from '../../utils/formatters';
import { PermissionGuard } from '../../auth/PermissionGuard';
import { PERMISSIONS } from '../../auth/permissions';
import { fileScopeLabel, qualityStatus, qualityTone } from './qualityStatus';

const TONE_COLOR = { success: 'var(--success)', warning: 'var(--warning)', danger: 'var(--danger)', active: 'var(--text-secondary)' };
import { DiscoveredFunctions } from './DiscoveredFunctions';
import { AIInterpretation, DependencyDetails, ReportStatusNotice, RiskExplanation, ScoreExplanation, dependencyAuditLabel } from './AIInterpretation';

// CQ-02: why a before/after quality change is not shown.
const WITHHELD_REASONS = {
  score_unavailable: 'one revision has no measured score',
  partial_evidence: 'evidence is partial on at least one revision',
  policy_changed: 'quality policy differs between revisions',
  tools_differ: 'different analysis tools ran on each revision',
  dimensions_differ: 'different quality dimensions were measured',
};

const PAGE_SIZE = 25;
const ACTIVE = ['pending', 'running', 'analyzing'];
const TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'findings', label: 'Findings' },
  { id: 'metrics', label: 'Metrics' },
  { id: 'evidence', label: 'Evidence' },
];
const SEVERITY_COLOR = { critical: 'var(--danger)', high: 'var(--viz-serious)', medium: 'var(--warning)' };

// CQ-03: findings matched across the PR's base and head revisions. Identity
// ignores line numbers and follows renamed files.
function FindingList({ title, items }) {
  if (!items?.length) return null;
  return (
    <div style={{ marginTop: 12 }}>
      <h4>{title}</h4>
      <ul>
        {items.map((item) => (
          <li key={item.fingerprint}>
            <strong>{item.severity}</strong> · {item.rule_id} ({item.source_tool}) ·{' '}
            <code style={{ overflowWrap: 'anywhere' }}>{item.file_path}{item.line_number ? `:${item.line_number}` : ''}</code> — {item.message}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function FindingChanges({ changes }) {
  if (changes.status !== 'available') {
    return (
      <Card title="Findings since base" style={{ marginBottom: 24 }}>
        <p>Not compared: evidence is partial on at least one revision, so findings could look new or resolved only because they were not measured.</p>
      </Card>
    );
  }
  const { counts } = changes;
  return (
    <Card title="Findings since base" style={{ marginBottom: 24 }}>
      <p>
        <strong>{counts.new}</strong> new · <strong>{counts.existing}</strong> still present ·{' '}
        <strong>{counts.resolved}</strong> resolved
      </p>
      <FindingList title="New in this PR" items={changes.new} />
      <FindingList title="Resolved by this PR" items={changes.resolved} />
      {changes.truncated && <p>Only the first 100 of each are listed.</p>}
    </Card>
  );
}

function Severity({ value }) {
  return (
    <span style={{ fontWeight: 600, fontSize: '0.75rem', textTransform: 'capitalize',
      color: SEVERITY_COLOR[value] || 'var(--success)' }}>{value}</span>
  );
}

function Location({ finding }) {
  const line = finding.line_number || finding.line;
  return (
    <span style={{ fontFamily: 'var(--font-mono)', fontSize: '0.8125rem', overflowWrap: 'anywhere' }}>
      <span>{finding.file_path || finding.file}</span>{line && <span style={{ color: 'var(--text-muted)' }}>:L{line}</span>}
    </span>
  );
}

const FINDING_COLUMNS = [
  { key: 'severity', header: 'Severity', render: (f) => <Severity value={f.severity} /> },
  { key: 'file', header: 'Location', render: (f) => <Location finding={f} /> },
  { key: 'rule', header: 'Rule', render: (f) => <span style={{ fontSize: '0.8125rem' }}>{f.rule_id}{f.source_tool && <small style={{ color: 'var(--text-muted)' }}> ({f.source_tool})</small>}</span> },
  { key: 'description', header: 'Finding', render: (f) => <>{f.message || f.description}{f.scope === 'project_context' && <small> · Contextual diagnostic, excluded from scoring</small>}{f.comparison_status && <small> · {f.comparison_status}</small>}</> },
  // The analyzer's own fix, when it provides one. AI advice is shown separately and never presented as a fix.
  { key: 'fix', header: 'Analyzer fix', render: (f) => <span style={{ fontSize: '0.8125rem' }}>{f.suggested_fix || f.recommendation || 'None provided'}</span> },
];

/** Accessible tab list: arrow keys move between tabs (WAI-ARIA tabs pattern). */
function Tabs({ active, onChange }) {
  const refs = useRef({});
  const onKeyDown = (event) => {
    const index = TABS.findIndex((tab) => tab.id === active);
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const next = TABS[(index + step + TABS.length) % TABS.length].id;
    onChange(next);
    refs.current[next]?.focus();
  };
  return (
    <div role="tablist" aria-label="Report sections" onKeyDown={onKeyDown}
      style={{ display: 'flex', gap: '0.25rem', flexWrap: 'wrap', borderBottom: '1px solid var(--border)', marginBottom: 24 }}>
      {TABS.map((tab) => (
        <button key={tab.id} type="button" role="tab" id={`tab-${tab.id}`} aria-controls={`panel-${tab.id}`}
          aria-selected={active === tab.id} tabIndex={active === tab.id ? 0 : -1}
          ref={(node) => { refs.current[tab.id] = node; }} onClick={() => onChange(tab.id)}
          style={{ padding: '0.5rem 0.9rem', background: 'none', border: 'none', cursor: 'pointer', color: 'var(--text-primary)',
            fontWeight: active === tab.id ? 600 : 400,
            borderBottom: active === tab.id ? '2px solid var(--primary, currentColor)' : '2px solid transparent' }}>
          {tab.label}
        </button>
      ))}
    </div>
  );
}

const GATE_STATUS = { passed: 'Passed', failed: 'Failed', not_verified: 'Not verified', not_measured: 'Not measured' };

function QualityGate({ gate }) {
  if (!gate) return null;
  return (
    <Card title="Quality gate conditions"
      subtitle="Adapted from SonarQube's Sonar way and applied to the analysed files" style={{ marginBottom: 24 }}>
      <div style={{ overflowX: 'auto' }}><table style={{ borderCollapse: 'collapse', minWidth: 420 }}>
        <thead><tr>{['Condition', 'Required', 'Measured', 'Result'].map((label) =>
          <th key={label} scope="col" style={{ textAlign: 'left', padding: '0.25rem 1.25rem 0.25rem 0' }}>{label}</th>)}</tr></thead>
        <tbody>{gate.conditions.map((item) => <tr key={item.condition}>
          <td style={{ padding: '0.25rem 1.25rem 0.25rem 0' }}>{item.condition}</td>
          <td>{item.limit}</td>
          <td>{item.value == null ? '—' : Number(item.value.toFixed(1))}</td>
          <td>{GATE_STATUS[item.status]}</td>
        </tr>)}</tbody>
      </table></div>
    </Card>
  );
}

function ScoreCards({ run, findingsTotal, qualityRan, findingsError }) {
  const isCompleted = run?.status === 'completed';
  const qualityGrade = isCompleted ? (run?.quality_grade || '—') : '—';
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(100%, 200px), 1fr))', gap: '1.25rem', marginBottom: 24 }}>
      <Card padding="md">
        <span style={{ fontSize: '0.8125rem', fontWeight: 600, color: 'var(--text-muted)' }}>Quality score</span>
        <div style={{ display: 'flex', alignItems: 'baseline', gap: '0.5rem', marginTop: '0.35rem' }}>
          <span style={{ fontSize: '2.25rem', fontWeight: 600, color: 'var(--text-primary)' }}>
            {run?.quality_score != null ? run.quality_score : '—'}
          </span>
          <span style={{ fontSize: '1rem', color: 'var(--text-muted)' }}>/ 100</span>
          <span style={{ fontSize: '1rem', fontWeight: 600, color: getGradeColor(qualityGrade), marginLeft: '0.35rem' }}>
            {isCompleted && run?.quality_grade && `(${qualityGrade})`}
          </span>
        </div>
        {run?.quality_score == null && <p>Quality score unavailable</p>}
        {run?.quality_comparison && <p style={{ margin: 0, color: 'var(--text-muted)', fontSize: '0.8125rem' }}>Head revision</p>}
      </Card>
      <Card padding="md">
        <span style={{ fontSize: '0.8125rem', fontWeight: 600, color: 'var(--text-muted)' }}>Quality gate</span>
        <div style={{ marginTop: '0.5rem' }}>
          {isCompleted && run?.quality_gate ? (
            <span style={{ fontSize: '1.5rem', fontWeight: 600, color: 'var(--text-primary)' }}>{GATE_STATUS[run.quality_gate.status]}</span>
          ) : (
            <span style={{ color: 'var(--text-muted)', fontSize: '0.875rem' }}>
              {ACTIVE.includes(run?.status) ? 'Available after analysis completes' : 'Not measured in this run'}
            </span>
          )}
        </div>
      </Card>
      <Card padding="md">
        <span style={{ fontSize: '0.8125rem', fontWeight: 600, color: 'var(--text-muted)' }}>Detected languages</span>
        <div style={{ fontSize: '1.25rem', fontWeight: 600, color: 'var(--text-primary)', marginTop: '0.35rem', textTransform: 'capitalize' }}>
          {run?.detected_languages?.length ? run.detected_languages.join(', ')
            : run?.language && run.language !== 'unknown' ? run.language : 'Undetermined'}
        </div>
        {run?.detected_languages?.length > 1 && run.language !== 'unknown' && <small>Primary language: {run.language}</small>}
      </Card>
      {!run?.quality_comparison && <Card padding="md">
        <span style={{ fontSize: '0.8125rem', fontWeight: 600, color: 'var(--text-muted)' }}>Total findings</span>
        <div style={{ fontSize: '1.5rem', fontWeight: 600, color: 'var(--text-primary)', marginTop: '0.35rem' }}>
          {findingsError ? 'Retrieval failed' : qualityRan && isCompleted && findingsTotal != null ? `${findingsTotal} recorded findings` : 'Quality checks not established'}
        </div>
      </Card>}
    </div>
  );
}

const SIDE_STATUS = { available: 'fully measured', partial: 'measured with gaps (see limitations)', unavailable: 'not measured' };

function RevisionComparison({ run, navigate }) {
  const comparison = run.quality_comparison;
  const partialDelta = comparison.delta != null && [comparison.base_status, comparison.head_status].includes('partial');
  return (
    <Card title="Revision comparison" style={{ marginBottom: 24 }}>
      {Object.entries(run.child_run_ids || {}).map(([side, id]) => <p key={id}>
        <Button variant="ghost" onClick={() => navigate('/code-quality/runs/' + id)}>{side} {run[side + '_sha']?.slice(0, 12)}</Button>
        {' '}Quality score: {comparison[side + '_score'] ?? 'Not measured'}
        {' · '}{SIDE_STATUS[comparison[side + '_status']] || comparison[side + '_status'] || 'status not recorded'}
      </p>)}
      <p>The displayed quality score and gate use the head revision.</p>
      <p>Quality score change: {comparison.delta ?? 'Not comparable'}
        {comparison.delta == null && WITHHELD_REASONS[comparison.delta_withheld_reason]
          ? ` (${WITHHELD_REASONS[comparison.delta_withheld_reason]})` : ''}</p>
      {partialDelta && <p>This change covers only the tools and metrics measured on both revisions. Open each revision to see the gaps.</p>}
      {run.dependency_audit && Object.entries(run.dependency_audit).map(([side, status]) =>
        <p key={side}>Dependency vulnerabilities ({side}): {dependencyAuditLabel(status)}</p>)}
    </Card>
  );
}

const COVERAGE_UNITS = {
  executable_lines: 'executable lines',
  executable_statements: 'executable statements',
};

const COVERAGE_GAPS = {
  missing_trust_configuration: 'Coverage and CI test-report workflow trust is not configured.',
  workflow_identity_mismatch: 'The workflow path or branch does not match the trusted configuration.',
  workflow_digest_mismatch: 'The workflow file digest does not match the trusted configuration.',
  workflow_provenance_unverified: 'GitHub workflow provenance could not be verified.',
  artifact_attempt_unverified: 'The artifact could not be linked to the current workflow attempt.',
  imported_but_untrusted: 'The report was imported without trusted workflow provenance.',
  revision_mismatch: 'The report provenance does not match this revision.',
  superseded_workflow_attempt: 'A later workflow attempt superseded the imported report.',
  ambiguous_coverage_evidence: 'Multiple reports overlap or provide competing measurements.',
  incomplete_measurement_scope: 'The reports cover only part of the eligible application source.',
  no_eligible_application_sources: 'This scope contains no eligible application source.',
  no_import_for_revision: 'No coverage artifact is recorded for this exact revision.',
  coverage_evidence_limit: 'The number of available coverage reports exceeds the evidence limit.',
  unsuccessful_workflow: 'The workflow did not finish successfully.',
};

function CoverageEvidence({ tests }) {
  const coverage = tests?.coverage_provenance;
  const percentage = tests?.coverage_percentage;
  const gaps = tests?.coverage_unavailable_reason?.split(', ') || [];
  const scope = { repository: 'whole repository', selected_files: 'selected files', pr_changed_files: 'PR changed files' }[coverage?.scope];
  return <>
    <p>Test coverage: {percentage != null ? `${Number(percentage.toFixed(2))}%` : 'Not measured'}{scope ? ` (${scope})` : ''}</p>
    {gaps.filter(gap => COVERAGE_GAPS[gap]).map(gap => <p key={gap}>{COVERAGE_GAPS[gap]}</p>)}
    {coverage?.aggregation_method === 'count_weighted' && <p>Count-weighted across coverage reports.</p>}
    {coverage?.components?.length > 0 && <ul aria-label="Coverage breakdown">
      {coverage.components.map(component => <li key={`${component.artifact_id}-${component.report_sha256}`}>
        {component.test_suite || component.report_path}: {component.covered_count}/{component.measured_count}{' '}
        {COVERAGE_UNITS[component.measurement_unit] || 'measured units'}.
        {component.workflow_run_id != null && <> Workflow run {component.workflow_run_id}, attempt {component.run_attempt}.</>}
      </li>)}
    </ul>}
    {coverage?.unmeasured_paths?.length > 0 && <p>Eligible files without measurements: {coverage.unmeasured_paths.length}.</p>}
  </>;
}

const COMPONENT_REASONS = {
  no_exact_python_pins: 'no exact Python pins, so no exact inventory could be audited',
  unsupported_python_options: 'unsupported Python requirement options',
  unsupported_npm_inputs: 'unsupported npm inputs',
  auditor_failed: 'the auditor failed',
};
const COMPONENT_STATUS = {
  complete: 'verified audit complete', partial: 'verified audit of exact pins only', skipped: 'audit skipped',
  missing: 'no artifact for this run', expired: 'artifact expired', failed: 'audit failed', unavailable: 'auditor unavailable',
};
const DEPENDENCY_STATE = {
  complete: 'Measured. Verified evidence covers every applicable component.',
  partial: 'Partially measured. Verified evidence covers some applicable components; the others remain unmeasured.',
  unmeasured: 'Not measured for this scope. This is not a zero-vulnerability result.',
};

function componentLabel(item) {
  const reason = COMPONENT_REASONS[item.reason];
  return `${item.tool} · ${item.manifests?.join(', ')} · ${COMPONENT_STATUS[item.status] || item.status}${reason ? ` (${reason})` : ''}`;
}

export function DependencyScope({ run }) {
  const scope = run?.dependency_scope;
  const provenance = run?.dependency_advisory_provenance;
  const state = provenance?.scope === 'complete' ? 'complete' : provenance ? 'partial' : 'unmeasured';
  const components = scope?.components || provenance?.components?.map(item => ({ ...item, applicable: true })) || [];
  const applicable = components.filter(item => item.applicable);
  const excluded = components.filter(item => !item.applicable);
  return <div aria-label="Dependency evidence">
    <p>Dependency vulnerabilities: {DEPENDENCY_STATE[state]}</p>
    {state === 'unmeasured' && scope?.state === 'partial' &&
      <p>The applicable components that were audited reported no advisories, but other applicable dependencies were not audited.</p>}
    {!scope && !provenance && <p>No verified dependency workflow evidence was recorded for this exact revision.</p>}
    {applicable.length > 0 && <>
      <p>Applicable components ({scope?.rule === 'nearest-manifest-v1' ? 'nearest governing manifest' : 'recorded'}):</p>
      <ul>{applicable.map(item => <li key={item.id}>{componentLabel(item)}</li>)}</ul>
    </>}
    {scope && applicable.length === 0 && <p>No audited dependency component governs the analysed files.</p>}
    {scope?.ungoverned_count > 0 && <p>{scope.ungoverned_count} analysed file(s) have no governing dependency manifest: {scope.ungoverned_paths?.join(', ')}.</p>}
    {scope?.unsupported_inputs?.length > 0 && <p>Unsupported dependency inputs in scope: {scope.unsupported_inputs.join(', ')}.</p>}
    {excluded.length > 0 && <p>
      Not applicable to this scope and not scored: {excluded.map(item => item.manifests?.join(', ')).join('; ')}
      {scope?.excluded_package_records > 0 && ` (${scope.excluded_package_records} affected package record(s) there, shown in a whole-repository report)`}.
    </p>}
    {run?.dependency_advisories?.length > 0 && <p>Findings show component exposure. They do not show that an analysed file imports or reaches the vulnerable package.</p>}
  </div>;
}

function AnalysisScope({ run, discoveryOnly }) {
  const tests = run?.testing;
  const counts = tests?.test_count_provenance;
  const provenance = run?.dependency_advisory_provenance;
  const advisoryCount = provenance && Array.isArray(run.dependency_advisories)
    ? run.dependency_advisories.length : null;
  const skipped = [...new Set(run?.tools_skipped || [])];
  const otherSkips = skipped.filter(tool => !['dependency-advisories-offline', 'coverage', 'pytest',
    'npm-audit:package-manifest-unavailable'].includes(tool));
  const reason = [...new Set((run?.quality_unavailable_reason || '').split(/;\s*/))]
    .filter(part => !part.includes('dependency-advisories-offline') && !/['"]coverage['"] not available/i.test(part))
    .join('; ');
  const advisoryIds = new Set((run?.dependency_advisories || []).flatMap(item => item.advisory_ids || [item.id]).filter(Boolean));
  const selected = Array.isArray(run?.selected_scope) ? run.selected_scope : [];
  return (
    <Card title="Analysis scope" style={{ marginBottom: 24 }}>
      <p>Source scope: {fileScopeLabel(run)}</p>
      {selected.length > 0 && <p>Selected paths: <code style={{ overflowWrap: 'anywhere' }}>{selected.join(', ')}</code></p>}
      {run?.changed_files?.length > 0 && <details>
        <summary>Analysed files ({run.changed_files.length})</summary>
        <ul style={{ overflowWrap: 'anywhere' }}>{run.changed_files.map(path => <li key={path}><code>{path}</code></li>)}</ul>
      </details>}
      {(reason || discoveryOnly || run?.error) && <p>
        {reason || (discoveryOnly ? 'Static function discovery only. Quality and risk were not measured.' : run?.error)}
      </p>}
      {/* Discovery is static function listing only: no analyzer, coverage or dependency measurement exists to show. */}
      {!discoveryOnly && <>
      <h4>Static analysis</h4>
      <p>Tools executed: {run?.tools_executed?.join(', ') || 'None recorded'}</p>
      {otherSkips.length > 0 && <p>Other tools skipped or unavailable: {otherSkips.join(', ')}</p>}
      <h4>Test coverage (coverage workflow trust)</h4>
      <CoverageEvidence tests={tests} />
      {counts?.workflow_run_id != null && <p>
        Published CI suites: {tests.total_tests} tests, {tests.passed_tests} passed, {tests.failed_tests} failed, {tests.skipped_tests} skipped.
        {' '}Workflow run {counts.workflow_run_id}, attempt {counts.run_attempt}.
      </p>}
      {counts?.missing_suites?.length > 0 && <p>Configured suites without a report: {counts.missing_suites.join(', ')}.</p>}
      {tests?.coverage_percentage == null && !tests?.coverage_unavailable_reason && run?.execution_provenance?.method === 'quality-snapshot-v1' &&
        <p>The static worker does not run repository tests. Measuring coverage requires a coverage report for this revision.</p>}
      <h4>Dependency vulnerabilities (dependency workflow trust)</h4>
      {(run?.execution_provenance?.method === 'quality-snapshot-v1' || skipped.includes('dependency-advisories-offline')) &&
        <p>Local dependency auditing is disabled in the network-isolated worker; only verified GitHub Actions evidence is used.</p>}
      <DependencyScope run={run} />
      {advisoryCount != null && <p>
        Verified evidence for this scope: {advisoryCount} affected package record(s) across {advisoryIds.size} unique advisory ID(s).
      </p>}
      {advisoryCount != null && <details open>
        <summary>Dependency advisory details ({advisoryCount})</summary>
        <DependencyDetails items={run.dependency_advisories} provenance={provenance} />
      </details>}
      </>}
      {run?.is_truncated && <p>Analysis was limited to {run.changed_files?.length ?? 0} of {run.source_selection_count} selected files.</p>}
    </Card>
  );
}

function AIProvenance({ run }) {
  const provenance = run?.ai_provenance;
  if (!run?.ai_required && !run?.ai_analysis) {
    return <Card title="AI interpretation record" style={{ marginBottom: 24 }}>
      <p>{run?.status === 'completed' ? 'Legacy run: no AI interpretation was recorded.' : 'Not recorded yet.'}</p>
    </Card>;
  }
  return (
    <Card title="AI interpretation record" style={{ marginBottom: 24 }}>
      <p>Status: {run.ai_status || 'Not recorded'}{run.ai_attempts ? ` · attempts ${run.ai_attempts}` : ''}</p>
      {provenance?.model && <p>Model: {provenance.model}</p>}
      {provenance?.policy_version && <p>Contract: {provenance.policy_version}</p>}
      {provenance?.latency_ms != null && <p>Latency: {provenance.latency_ms} ms</p>}
      {provenance?.evidence_digest && <p style={{ overflowWrap: 'anywhere' }}>Evidence digest: <code>{provenance.evidence_digest}</code></p>}
      {run.use_ai_requested === false && <p>The request asked for no AI; AI interpretation is required for quality reports, so it ran.</p>}
    </Card>
  );
}

export function RunDetailPage() {
  const { runId } = useParams();
  const navigate = useNavigate();
  const [tab, setTab] = useState('overview');
  const [filters, setFilters] = useState({ severity: '', category: '', file: '', search: '', comparison_status: '' });
  const [page, setPage] = useState(0);

  const { data: run, isLoading: isRunLoading, error: runError } = useQuery({
    queryKey: ['code-quality-run', runId],
    queryFn: () => codeQualityApi.getRun(runId),
    refetchInterval: (query) => ACTIVE.includes(query.state.data?.status) ? 3000 : false,
  });

  const queryClient = useQueryClient();
  const cancelRun = useMutation({
    mutationFn: () => codeQualityApi.cancelRun(runId),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['code-quality-run', runId] }),
  });
  const discoveryOnly = run?.analysis_scope === 'purpose_discovery' || run?.analysis_level === 'purpose_discovery';
  const findingsEnabled = Boolean(run) && !run.quality_comparison && !ACTIVE.includes(run.status) && run.status !== 'cancelled' && !discoveryOnly;
  const params = Object.fromEntries(Object.entries(filters).filter(([, value]) => value));
  const { data: findingsData, isLoading: isFindingsLoading, error: findingsError } = useQuery({
    queryKey: ['code-quality-findings', runId, params, page],
    queryFn: () => codeQualityApi.getRunFindings(runId, { ...params, limit: PAGE_SIZE, skip: page * PAGE_SIZE }),
    enabled: findingsEnabled,
  });
  // Overview: the highest-priority findings (the API orders by severity, path and line).
  const { data: topData, error: topError } = useQuery({
    queryKey: ['code-quality-findings', runId, 'top'],
    queryFn: () => codeQualityApi.getRunFindings(runId, { limit: 5 }),
    enabled: findingsEnabled,
  });

  if (isRunLoading) return <LoadingState message="Loading analysis run details..." />;
  if (runError) return <ErrorState message={runError.message} onRetry={() => window.location.reload()} />;

  const isCompleted = run?.status === 'completed';
  const qualityRan = !discoveryOnly && (['available', 'partial'].includes(run?.quality_analysis_status) || run?.tools_executed?.length > 0);
  const total = findingsData?.total ?? 0;
  const setFilter = (key) => (event) => { setFilters((current) => ({ ...current, [key]: event.target.value })); setPage(0); };
  const emptyMessage = qualityRan
    ? 'No findings recorded by the checks that ran. This is not proof the code is defect-free; see the Evidence tab.'
    : 'Quality checks were not run or their evidence is unavailable. No clean-code conclusion can be made.';

  const header = (
    <>
      <div style={{ marginBottom: '1rem' }}>
        <Button variant="ghost" size="sm" leftIcon={<ArrowLeft size={16} />} onClick={() => navigate('/code-quality')}>
          Back to Code Quality
        </Button>
      </div>
      <PageHeader
        title={`Analysis Run: ${run?.run_id}`}
        subtitle={`Repository: ${run?.repository_id} ${run?.pr_number ? `• PR #${run.pr_number}` : ''}`}
        badge={<span style={{ color: TONE_COLOR[qualityTone(run)] || 'var(--text-secondary)', fontWeight: 600 }}>{qualityStatus(run)}</span>}
      />
      <ReportStatusNotice run={run} />
      {run?.can_cancel && <PermissionGuard permission={PERMISSIONS.TRIGGER_CODE_ANALYSIS}>
        <Button variant="secondary" disabled={cancelRun.isPending} onClick={() => cancelRun.mutate()}>
          Cancel analysis
        </Button>
      </PermissionGuard>}
      {cancelRun.error && <p role="alert">{cancelRun.error.message || 'Cancellation failed.'}</p>}
      {run?.findings_truncated && <p role="note" style={{ marginTop: 0 }}>
        {`This run detected ${run.findings_detected} findings. Only the ${run.findings_count} highest-priority findings were stored, so lists and filters below cover those ${run.findings_count}. Scores use every detected finding.`}
      </p>}
    </>
  );

  if (discoveryOnly) {
    // A discovery-only run is not a quality report: no tabs, scores or AI.
    return (
      <div>
        {header}
        <AnalysisScope run={run} discoveryOnly />
        <DiscoveredFunctions key={runId} runId={runId} pending={ACTIVE.includes(run?.status)} />
      </div>
    );
  }

  return (
    <div>
      {header}
      <p style={{ marginTop: 0 }}>
        Scope: {fileScopeLabel(run)}
        {run?.selected_scope?.length > 0 && <> (<code style={{ overflowWrap: 'anywhere' }}>{run.selected_scope.join(', ')}</code>)</>}
        {run?.files_analyzed != null && <> · {run.files_analyzed} file(s) analysed</>}
        {run?.commit_sha &&<> · Revision <code style={{ overflowWrap: 'anywhere' }}>{run.commit_sha}</code></>}
      </p>
      <Tabs active={tab} onChange={setTab} />

      {tab === 'overview' && <div role="tabpanel" id="panel-overview" aria-labelledby="tab-overview">
        <ScoreCards run={run} findingsTotal={findingsData?.total ?? topData?.total} qualityRan={qualityRan} findingsError={findingsError} />
        <QualityGate gate={run?.quality_gate} />
        {run?.quality_comparison && <RevisionComparison run={run} navigate={navigate} />}
        {run?.finding_changes && <FindingChanges changes={run.finding_changes} />}
        {findingsEnabled && <Card title="Highest-priority findings" style={{ marginBottom: 24 }}>
          {topData?.actionable_total === 0 && topData?.contextual_total > 0 &&
            <p>No actionable findings were recorded by the checks that ran. This is not proof the code is defect-free.
              {' '}{topData.contextual_total} contextual diagnostic(s) are listed for review and excluded from scoring.</p>}
          {topError ? <ErrorState message={topError.message} /> : topData?.findings?.length ? <ol style={{ paddingLeft: '1.25rem', lineHeight: 1.6, marginTop: 0 }}>
            {topData.findings.map((f) => <li key={f.id || `${f.file_path}:${f.line_number}:${f.rule_id}`}>
              {f.scope === 'project_context'
                ? <span style={{ fontWeight: 600, fontSize: '0.75rem' }}>Contextual</span>
                : <Severity value={f.severity} />}
              {' · '}<Location finding={f} /> · {f.message}
              {f.scope === 'project_context' && <small> · Contextual diagnostic (reported {f.severity}), likely caused by the isolated analysis environment; excluded from scoring</small>}
            </li>)}
          </ol> : <p>{emptyMessage}</p>}
          {topData?.total > (topData?.findings?.length || 0) &&
            <Button variant="secondary" size="sm" onClick={() => setTab('findings')}>View all {topData.total} findings</Button>}
        </Card>}
        <AIInterpretation ai={run?.ai_analysis} runId={runId} attempts={run?.ai_attempts}
          dependencyProvenance={run?.dependency_advisory_provenance} />
        {isCompleted && !run?.ai_analysis && !run?.ai_required && <p>AI interpretation: legacy run, not recorded.</p>}
        {run?.commit_sha && !ACTIVE.includes(run.status) &&
          <PermissionGuard permission={PERMISSIONS.TRIGGER_CODE_ANALYSIS}><Button variant="secondary"
            onClick={() => navigate('/code-quality', {state: {reanalysis: {
              run_id: runId, repository_id: run.repository_id, pr_number: run.pr_number, changed_files: run.changed_files,
              file_scope: run.file_scope, selected_scope: run.selected_scope
            }}})}>Reanalyze revision</Button></PermissionGuard>}
      </div>}

      {tab === 'findings' && <div role="tabpanel" id="panel-findings" aria-labelledby="tab-findings">
        {run?.quality_comparison ? <>
          {run?.finding_changes && <FindingChanges changes={run.finding_changes} />}
          <p>Each revision's complete findings are in its own report: use the base and head links in the Overview tab.</p>
        </> : <Card title="Quality & security findings" subtitle="Ordered by severity, then file and line">
          <div style={{ display: 'flex', gap: '1rem', marginBottom: '1.25rem', flexWrap: 'wrap' }}>
            <div style={{ width: 170 }}>
              <Select aria-label="Severity" value={filters.severity} onChange={setFilter('severity')} placeholder="All severities"
                options={['critical', 'high', 'medium', 'low', 'info'].map((v) => ({ value: v, label: v[0].toUpperCase() + v.slice(1) }))} />
            </div>
            <div style={{ width: 170 }}>
              <Select aria-label="Category" value={filters.category} onChange={setFilter('category')} placeholder="All categories"
                options={['security', 'syntax', 'type', 'maintainability', 'architecture'].map((v) => ({ value: v, label: v[0].toUpperCase() + v.slice(1) }))} />
            </div>
            {run?.parent_run_id && <div style={{ width: 170 }}>
              <Select aria-label="Change in this PR" value={filters.comparison_status} onChange={setFilter('comparison_status')} placeholder="All PR changes"
                options={[{ value: 'new', label: 'New' }, { value: 'existing', label: 'Still present' }, { value: 'resolved', label: 'Resolved' }]} />
            </div>}
            <input aria-label="File or folder" placeholder="File or folder" value={filters.file} onChange={setFilter('file')} maxLength={500}
              style={{ minWidth: 160, flex: '1 1 160px', padding: '0.4rem 0.6rem' }} />
            <input aria-label="Search findings" placeholder="Search message or rule" value={filters.search} onChange={setFilter('search')} maxLength={100}
              style={{ minWidth: 160, flex: '1 1 160px', padding: '0.4rem 0.6rem' }} />
          </div>
          {findingsError ? <ErrorState message={findingsError.message} /> : isFindingsLoading
            ? <LoadingState message="Loading findings..." />
            : <Table columns={FINDING_COLUMNS} data={findingsData?.findings || []} emptyMessage={emptyMessage} />}
          {total > 0 && <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', marginTop: '1rem', flexWrap: 'wrap' }}>
            <span aria-live="polite">Showing {page * PAGE_SIZE + 1}–{Math.min(total, (page + 1) * PAGE_SIZE)} of {total}</span>
            <Button variant="secondary" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</Button>
            <Button variant="secondary" size="sm" disabled={(page + 1) * PAGE_SIZE >= total} onClick={() => setPage(page + 1)}>Next</Button>
          </div>}
        </Card>}
      </div>}

      {tab === 'metrics' && <div role="tabpanel" id="panel-metrics" aria-labelledby="tab-metrics">
        {run?.complexity ? <Card title="Source metrics" style={{ marginBottom: 24 }}>
          <p>Average cyclomatic complexity: {run.complexity.average_complexity ?? 'Not measured'}</p>
          <p>Maximum cyclomatic complexity: {run.complexity.max_complexity ?? 'Not measured'}</p>
          <p>Maintainability index: {run.complexity.maintainability_index ?? 'Not measured'}</p>
          <p>Duplicated lines: {run.duplication?.duplicated_lines_count ?? 'Not measured'}</p>
          <p style={{ color: 'var(--text-muted)', fontSize: '0.8125rem' }}>Cyclomatic complexity is not algorithmic (Big-O) complexity.</p>
        </Card> : <p>No source metrics were recorded for this run.</p>}
        <p>Test coverage: {run?.testing?.coverage_percentage != null ? `${run.testing.coverage_percentage}%` : 'Not measured'}</p>
        <ScoreExplanation explanation={run?.score_explanation} policyDigest={run?.policy_digest} />
        <RiskExplanation run={run} />
      </div>}

      {tab === 'evidence' && <div role="tabpanel" id="panel-evidence" aria-labelledby="tab-evidence">
        {!run?.quality_comparison && <AnalysisScope run={run} />}
        {run?.quality_comparison && <RevisionComparison run={run} navigate={navigate} />}
        <AIProvenance run={run} />
        {/* Function discovery is separate from the quality report: secondary and collapsed (Phase 1 UI spec). */}
        {!run?.quality_comparison && <details>
          <summary style={{ cursor: 'pointer', fontWeight: 600 }}>Function discovery (not part of the quality score)</summary>
          <DiscoveredFunctions key={runId} runId={runId} pending={ACTIVE.includes(run?.status)} />
        </details>}
      </div>}
    </div>
  );
}
