import React from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { AIAdvisory } from '../../components/common/AIAdvisory';
import { Button } from '../../components/common/Button';
import { PermissionGuard } from '../../auth/PermissionGuard';
import { PERMISSIONS } from '../../auth/permissions';
import { codeQualityApi } from '../../api/codeQuality.api';

// Why an interpretation did not complete, in words a reviewer can act on.
const SOURCE_LABELS = {
  tool: 'Analyzer fix (from the tool itself, not model-generated)',
  vetted: 'Vetted remediation (not model-generated)',
}

const AI_ERRORS = {
  MODEL_UNAVAILABLE: 'the AI model could not be reached',
  MODEL_TIMEOUT: 'the AI model did not answer in time',
  INVALID_MODEL_RESPONSE: 'the AI model returned an invalid answer',
  INVALID_AGENT_RESULT: 'the AI model returned an invalid answer',
  AGENT_FAILED: 'the AI step failed',
  AGENT_ADAPTER_FAILED: 'the AI step failed',
  MISSING_EVIDENCE: 'there was no measured evidence to interpret',
  AUTHORIZATION_FAILED: 'the AI request was not authorized',
  AUTHORIZATION_MISSING: 'the AI request was not authorized',
  AI_RESULT_ACCESS_DENIED: 'you do not have access to AI results for this project',
};

const REPORT_REASONS = {
  static_evidence_unavailable: 'static analysis results are unavailable',
  static_tools_skipped: 'some analysis tools did not run',
  comparison_partial: 'the two revisions could not be compared finding by finding',
  base_revision_not_measured: 'the base revision was not measured',
  head_revision_not_measured: 'the head revision was not measured',
  base_revision_partially_measured: 'the base revision was partially measured',
  head_revision_partially_measured: 'the head revision was partially measured',
  scope_truncated: 'the selection exceeded the file limit, so some files were not analysed',
  dependency_evidence_partial: 'verified dependency evidence is available for some applicable components; the other applicable dependencies remain unmeasured',
  dependency_unmeasured: 'dependency vulnerabilities were not measured: they come only from a verified GitHub Actions dependency report, so finish dependency evidence setup on the GitHub Sync page',
  coverage_unmeasured: 'test coverage was not measured: the analyzer does not run tests, and no coverage data from a test run was found for this revision',
  coverage_partial: 'test coverage was measured for only part of the eligible source',
  revision_partially_measured: 'some measurements are incomplete',
};

// Environment states that older reports recorded as skipped "tools".
const ENVIRONMENT_SKIPS = {
  coverage: 'coverage_unmeasured',
  pytest: 'coverage_unmeasured',
  'dependency-advisories-offline': 'dependency_unmeasured',
  'npm-audit:package-manifest-unavailable': 'dependency_unmeasured',
};

// "kind:detail", where the detail itself may contain colons (npm-audit:package-manifest-unavailable).
const splitReason = (reason) => {
  const [kind, ...detail] = String(reason).split(':');
  return [kind, detail.join(':')];
};

// Runs saved without a composite report status (PR revisions, older runs) still record what was skipped.
const isPartialWithoutReport = (run) => !run?.report_status && run?.status === 'completed' && run.quality_analysis_status === 'partial';

function recordedReasons(run) {
  if (run?.report_incomplete_reasons || !isPartialWithoutReport(run)) return run?.report_incomplete_reasons || [];
  return [
    ...(run.tools_skipped?.length ? ['static_tools_skipped:' + run.tools_skipped.join(',')] : []),
    ...['base', 'head'].filter((side) => run.quality_comparison?.[side + '_status'] === 'partial')
      .map((side) => side + '_revision_partially_measured'),
    ...(run.is_truncated ? ['scope_truncated'] : []),
  ];
}

const SHORT_GAPS = { coverage_unmeasured: 'test coverage', coverage_partial: 'some test coverage',
  dependency_unmeasured: 'dependencies', dependency_evidence_partial: 'some dependencies' };

/** Short list of unmeasured evidence for the run history, e.g. "test coverage, dependencies". */
export function missingEvidence(run) {
  if (run?.status !== 'completed' || run.quality_analysis_status !== 'partial') return '';
  return reportReasons(run).map((reason) => {
    const [kind, detail] = splitReason(reason);
    return kind === 'static_tools_skipped' ? detail.split(',').map((tool) => tool.split(':')[0]).join(', ') : SHORT_GAPS[kind];
  }).filter(Boolean).join(', ');
}

/** Human-readable, de-duplicated report reasons (historical reports are translated, not changed). */
export function reportReasons(run) {
  const partialDependencies = run?.dependency_advisory_provenance?.scope === 'partial';
  const out = [];
  for (const reason of recordedReasons(run)) {
    const [kind, detail] = splitReason(reason);
    if (kind !== 'static_tools_skipped') { out.push(reason); continue; }
    const tools = (detail || '').split(',').filter(Boolean);
    const remaining = tools.filter(tool => !ENVIRONMENT_SKIPS[tool]);
    if (remaining.length) out.push('static_tools_skipped:' + remaining.join(','));
    for (const tool of tools.filter(item => ENVIRONMENT_SKIPS[item])) {
      const code = ENVIRONMENT_SKIPS[tool];
      out.push(code === 'dependency_unmeasured' && partialDependencies ? 'dependency_evidence_partial' : code);
    }
  }
  return [...new Set(out)];
}

const DEPENDENCY_AUDIT = {
  not_checked_offline: 'not checked (the isolated worker cannot reach advisory databases)',
  not_checked: 'not checked (no dependency auditor ran)',
  partial: 'partially measured (verified findings cover part of the inventory)',
  checked: 'checked',
};

export function dependencyAuditLabel(status) {
  return DEPENDENCY_AUDIT[status] || 'unknown';
}

function reasonLabel(reason) {
  const [kind, detail] = splitReason(reason);
  if (kind.startsWith('ai_interpretation_')) {
    const codes = (detail || '').split(',').filter(Boolean);
    return `the AI interpretation is ${kind.replace('ai_interpretation_', '')}`
      + (codes.length ? ` (${codes.map((code) => AI_ERRORS[code] || code).join('; ')})` : '');
  }
  return REPORT_REASONS[kind] ? REPORT_REASONS[kind] + (detail && kind === 'static_tools_skipped' ? `: ${detail}` : '') : reason;
}

/** Composite report status: shown in words, never by colour alone. */
export function ReportStatusNotice({ run }) {
  const status = run?.report_status || (isPartialWithoutReport(run) ? 'partial' : null);
  // A discovery-only run is not a quality report; its status line already says quality was not run.
  if (!status || status === 'complete' || status === 'not_a_quality_report') return null;
  const reasons = reportReasons(run);
  return (
    <div role="status" style={{ margin: '0 0 1rem', padding: '0.75rem 1rem', borderRadius: 8,
      border: '1px solid var(--warning)', color: 'var(--text-primary)' }}>
      <strong>{status === 'failed' ? 'Report failed' : 'Report incomplete'}:</strong>{' '}
      {status === 'failed' ? 'no measured results are available.'
        : reasons.length ? 'the measured results below stand, but:' : 'the measured results below stand, but some measurements did not finish.'}
      {reasons.length > 0 && <ul style={{ margin: '0.35rem 0 0', paddingLeft: '1.25rem' }}>
        {reasons.map((reason) => <li key={reason}>{reasonLabel(reason)}</li>)}
      </ul>}
    </div>
  );
}

function RetryButton({ runId }) {
  const queryClient = useQueryClient();
  const retry = useMutation({
    mutationFn: () => codeQualityApi.retryAiInterpretation(runId),
    onSuccess: (run) => queryClient.setQueryData(['code-quality-run', runId], run),
  });
  return (
    <PermissionGuard permission={PERMISSIONS.TRIGGER_CODE_ANALYSIS}>
      <Button variant="secondary" size="sm" onClick={() => retry.mutate()} disabled={retry.isPending}>
        {retry.isPending ? 'Retrying AI interpretation…' : 'Retry AI interpretation'}
      </Button>
      {retry.error && <p role="alert">{retry.error.message}</p>}
    </PermissionGuard>
  );
}

/** Advisory AI interpretation: short summary, at most three finding-bound suggestions, limitations, evidence. */
export function DependencyDetails({ items, provenance }) {
  const workflow = provenance?.trusted_workflow;
  return <div style={{ overflowWrap: 'anywhere', marginTop: '0.5rem' }}>
    {provenance?.workflow_run_id != null && <p>
      {provenance.repository ? <a href={`https://github.com/${provenance.repository}/actions/runs/${provenance.workflow_run_id}/attempts/${provenance.run_attempt}`}>
        Workflow run {provenance.workflow_run_id}, attempt {provenance.run_attempt}
      </a> : <>Workflow run {provenance.workflow_run_id}, attempt {provenance.run_attempt}</>}
      {workflow?.path && <> · {workflow.path} · {workflow.branch}</>}
      {provenance.artifact_id && <> · Artifact {provenance.artifact_id}</>}
    </p>}
    {workflow?.sha256 && <p>Approved workflow SHA-256 <code>{workflow.sha256}</code></p>}
    {items.filter(item => item?.package).map((item, index) => {
      const versions = item.versions || (item.version ? [item.version] : item.installations?.map(entry => entry.version) || []);
      const ids = item.ids || item.advisory_ids || (item.id ? [item.id] : []);
      const paths = item.input_paths || item.components || (item.manifest ? [item.manifest] : []);
      return <article key={item.ref || `${item.package}-${index}`} style={{ padding: '0.5rem 0' }}>
        <p><strong>{item.package} {[...new Set(versions)].join(', ')}</strong>
          {item.severity && <> · {item.severity}</>}
          {item.direct != null && <> · {item.direct ? 'direct' : 'transitive'}</>}
        </p>
        {ids.filter(Boolean).length > 0 && <p>Advisories <code>{ids.filter(Boolean).join(', ')}</code></p>}
        {paths.length > 0 && <p>Manifests {paths.join(', ')}</p>}
        {item.fix_versions?.length > 0 && <p>Published fixes {item.fix_versions.join(', ')}</p>}
        {item.npm_fix && <p>npm remediation candidate: {item.npm_fix.package} {item.npm_fix.version}
          {item.npm_fix.major && ' · major-version change'}</p>}
      </article>;
    })}
  </div>;
}

export function AIInterpretation({ ai, runId, attempts, dependencyProvenance }) {
  if (!ai || ai.status === 'skipped') return null;
  const completed = ai.status === 'completed';
  const reason = (ai.errors || []).map((code) => AI_ERRORS[code] || code).join('; ');
  const advisory = ai.advisory;
  const facts = (ai.evidence_basis || []).filter(fact => typeof fact === 'string' && fact.trim());
  const dependencyEvidence = (ai.dependency_evidence || []).filter(item => item?.package);
  const legacyPoints = [...(ai.critical_issues || []), ...(ai.recommendations || [])];
  const canRetry = ['failed', 'unavailable'].includes(ai.status) && runId && (attempts || 1) < 3;
  return (
    <AIAdvisory
      title="AI interpretation"
      state={completed ? 'ready' : 'unavailable'}
      grounding={completed && advisory ? facts.length + dependencyEvidence.length : undefined}
      style={{ marginBottom: 24 }}
    >
      <p style={{ marginTop: 0, color: 'var(--text-muted)', fontSize: '0.8125rem' }}>
        Advisory only. Scores and findings are measured by the analysis tools and are not changed by AI.
      </p>
      {!completed && <>
        <p><strong>{ai.status === 'blocked' ? 'Blocked' : 'Not available'}:</strong> {reason || 'the interpretation did not complete'}.</p>
        {canRetry && <RetryButton runId={runId} />}
      </>}
      {completed && advisory && <>
        <p style={{ lineHeight: 1.5 }}>{advisory.summary}</p>
        {advisory.summary_source && <p>{advisory.summary_source === 'model' ? 'Model explanation' : 'Deterministic evidence summary'}</p>}
        {advisory.suggestions.length > 0
          ? <ol style={{ paddingLeft: '1.25rem', lineHeight: 1.5 }}>
            {advisory.suggestions.map((item) => <li key={item.finding_id} style={{ marginBottom: '0.5rem' }}>
              <div style={{ color: 'var(--text-muted)', fontSize: '0.8125rem' }}>
                {item.kind === 'dependency'
                  ? 'Deterministic dependency recommendation (not model-generated)'
                  : <>{SOURCE_LABELS[item.source] || 'Model recommendation'} · <code style={{ overflowWrap: 'anywhere' }}>{item.file ? `${item.file}${item.line ? `:${item.line}` : ''} ${item.rule_id || ''}` : item.finding_id}</code></>}
              </div>
              <div>{item.action}</div>
              {item.explanation && <div style={{ fontSize: '0.875rem' }}>Model explanation: {item.explanation}</div>}
              <div style={{ color: 'var(--text-muted)', fontSize: '0.8125rem' }}>
                {item.kind === 'dependency' ? 'Evidence' : 'Analyzer finding'}: {item.why}
              </div>
              {item.docs_url?.startsWith('https://') &&
                <a href={item.docs_url} target="_blank" rel="noopener noreferrer" style={{ fontSize: '0.8125rem' }}>Rule documentation</a>}
            </li>)}
          </ol>
          : <p>No suggestions. This does not mean the code is free of defects; see the limitations.</p>}
        {advisory.recommendation_source === 'deterministic' && advisory.suggestions.length > 0 && (advisory.model_eligible_findings ?? advisory.actionable_findings_given) !== 0 &&
          <p style={{ fontSize: '0.8125rem' }}>The model produced no recommendation that passed evidence validation; the recommendations above are deterministic.</p>}
        {advisory.rejected_suggestions > 0 &&
          <p style={{ color: 'var(--text-muted)', fontSize: '0.8125rem' }}>{advisory.rejected_suggestions} model suggestion(s) were withheld because they failed evidence validation.</p>}
        {advisory.limitations?.length > 0 && <>
          <h4 style={{ margin: '0.75rem 0 0.25rem', fontSize: '0.875rem' }}>Limitations</h4>
          <ul style={{ paddingLeft: '1.25rem', marginTop: 0, lineHeight: 1.5 }}>
            {advisory.limitations.map((text) => <li key={text}>{text}</li>)}
          </ul>
        </>}
      </>}
      {completed && !advisory && <>
        {/* Legacy record from before the advisory contract; shown as recorded. */}
        {ai.analysis && <p style={{ lineHeight: 1.5 }}>{ai.analysis}</p>}
        {legacyPoints.length > 0
          ? <ul style={{ paddingLeft: '1.25rem', lineHeight: 1.5 }}>
            {legacyPoints.map((text, index) => <li key={index}>{text}</li>)}
          </ul>
          : <p>No recommendations.</p>}
      </>}
      {completed && facts.length + dependencyEvidence.length > 0 && <details style={{ marginTop: '0.75rem' }}>
        <summary style={{ cursor: 'pointer' }}>Evidence used ({facts.length + dependencyEvidence.length})</summary>
        {facts.map((fact, index) => <p key={index}>{fact}</p>)}
        {dependencyEvidence.length > 0 && <DependencyDetails items={dependencyEvidence} provenance={dependencyProvenance} />}
      </details>}
    </AIAdvisory>
  );
}

const RISK_DIMENSIONS = {
  size_deviation: ['Size deviation', 'alpha_size_zscore'],
  hotspot_files: ['Hotspot files', 'beta_hotspot'],
  dependency_vulnerabilities: ['Dependency vulnerabilities', 'gamma_dependency'],
  test_coverage_gap: ['Test coverage gap', 'delta_missing_tests'],
  security_findings: ['Security findings', 'epsilon_security'],
  complexity_spike: ['Complexity spike', 'zeta_complexity'],
};

export function RiskExplanation({ run }) {
  const explanation = run?.risk_score_explanation;
  const policy = run?.risk_policy;
  if (!explanation && !policy?.weights) return null;
  const dimensions = explanation?.dimensions || Object.entries(run.risk_dimensions || {}).flatMap(([dimension, signal]) => {
    const weight = policy.weights[RISK_DIMENSIONS[dimension]?.[1]];
    if (weight == null) return [];
    return [{ dimension, configured_weight: weight, signal, contribution: signal == null ? null : weight * signal / 100,
      measured: signal != null && (dimension !== 'test_coverage_gap' || run.testing?.coverage_percentage != null) }];
  });
  const points = value => value == null ? '—' : Number(value.toFixed(4));
  return <details style={{ marginBottom: 24 }}>
    <summary>How the supporting risk index was calculated</summary>
    <p>Base risk {explanation?.base_risk ?? policy?.base_risk}. Each signal contributes its weight multiplied by the signal divided by 100.</p>
    <div className="table-container"><table className="work-table">
      <thead><tr>{['Dimension', 'Measurement', 'Weight', 'Signal', 'Risk points'].map(label =>
        <th key={label} scope="col">{label}</th>)}</tr></thead>
      <tbody>{dimensions.map(row => <tr key={row.dimension}>
        <td>{RISK_DIMENSIONS[row.dimension]?.[0] || row.dimension}</td>
        <td>{row.dimension === 'dependency_vulnerabilities' && run.dependency_advisory_provenance?.scope === 'partial'
          ? 'Partially measured' : row.measured ? 'Measured' : 'Not measured'}
          {row.dimension === 'test_coverage_gap' && !row.measured
            ? row.contribution ? ' (policy fallback estimate, not an observed metric)' : ' (no risk points added)' : ''}
          {row.dimension === 'dependency_vulnerabilities' && !row.measured ? ' (no contribution under policy; not a zero-vulnerability result)' : ''}</td>
        <td>{row.configured_weight}</td><td>{points(row.signal)}</td><td>{points(row.contribution)}</td>
      </tr>)}</tbody>
    </table></div>
    {explanation && <p>Weighted points {points(explanation.weighted_points)} · change adjustment {points(explanation.change_points)}
      {' · '}CI adjustment {points(explanation.ci_points)} · confidence adjustment {points(explanation.confidence_points)}.
      The engine clamps the base, weighted and adjustment points to 0–100 and truncates to a whole number before applying the confidence adjustment.
    </p>}
    {!explanation && <p>Historical report. Contributions are shown from recorded signals and weights.</p>}
  </details>;
}

const DIMENSION_LABELS = {
  static_security: 'Static, security and dependency findings', testing: 'Testing', complexity: 'Complexity',
  architecture: 'Architecture', duplication: 'Duplication',
};

/** How the existing engine produced the quality score (CQ-15/CQ-17). */
export function ScoreExplanation({ explanation, policyDigest }) {
  if (!explanation) return null;
  return (
    <details style={{ marginBottom: 24 }}>
      <summary style={{ cursor: 'pointer', fontWeight: 600 }}>How the quality score was calculated</summary>
      <p style={{ lineHeight: 1.5 }}>{explanation.formula}.
        {explanation.renormalized && ' Some dimensions were not measured, so the weights of the measured ones were rescaled to add up to 1.'}
      </p>
      <div className="table-container">
        <table className="work-table">
          <thead><tr>
            {['Dimension', 'Measured', 'Configured weight', 'Effective weight', 'Penalty', 'Score'].map((h) =>
              <th key={h} scope="col">{h}</th>)}
          </tr></thead>
          <tbody>{explanation.dimensions.map((d) => <tr key={d.dimension}>
            <td>{DIMENSION_LABELS[d.dimension] || d.dimension}</td>
            <td>{d.measured ? 'Yes' : 'Not measured'}</td>
            <td>{d.configured_weight}</td>
            <td>{d.effective_weight ?? '—'}</td>
            <td>{d.penalty ?? '—'}</td>
            <td>{d.score ?? '—'}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <p style={{ color: 'var(--text-muted)', fontSize: '0.8125rem' }}>
        Weighted penalty {explanation.weighted_penalty}{policyDigest ? ` · policy ${policyDigest}` : ''}
      </p>
      {explanation.static_security_components && <p>
        Static, security and dependency penalty before the 100-point cap · static findings {explanation.static_security_components.static_findings}
        {' · '}security findings {explanation.static_security_components.security_findings}
        {' · '}dependency package exposures {explanation.static_security_components.dependency_exposures}
      </p>}
    </details>
  );
}
