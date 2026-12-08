import { render, screen, fireEvent } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AIInterpretation, ReportStatusNotice, missingEvidence, RiskExplanation, dependencyAuditLabel } from '../pages/code-quality/AIInterpretation';

const completed = {
  status: 'completed', analysis: 'One unused import was added.', errors: [],
  critical_issues: [], recommendations: ['[a.py:3 RUFF-F401] Remove the unused import.'],
  evidence_basis: ['1 analyzer finding(s) from 1 analysed file(s) were given to the model.',
    'Base vs head quality score: 90 -> 88; findings new 1, unchanged 0, resolved 0.'],
};

describe('AI interpretation card', () => {
  it('labels model and deterministic recommendations and withheld model output', () => {
    const advisory = { summary: 'Static analysis findings total 14.', summary_source: 'server', rejected_suggestions: 2,
      recommendation_source: 'model_and_deterministic', limitations: [], suggestions: [
        { finding_id: 'FND-1', kind: 'source', source: 'model', file: 'ci/upload_junit_results.py', line: 24,
          rule_id: 'MYPY-assignment', why: 'Incompatible types in assignment', action: 'Declare the variable as int | None.',
          explanation: 'An int is assigned to a str | None variable.' },
        { finding_id: 'dependency:2', kind: 'dependency', source: 'deterministic', why: 'vitest 3.2.7 (critical, direct).',
          action: 'npm reports vitest 5.1.2 as a remediation candidate. This is a major-version change.' } ] };
    render(<AIInterpretation ai={{ ...completed, advisory }} />);
    expect(screen.getByText('ci/upload_junit_results.py:24 MYPY-assignment')).toBeInTheDocument();
    expect(screen.getByText(/Model explanation: An int is assigned/)).toBeInTheDocument();
    expect(screen.getByText(/Deterministic dependency recommendation \(not model-generated\)/)).toBeInTheDocument();
    expect(screen.getByText(/2 model suggestion\(s\) were withheld/)).toBeInTheDocument();
    expect(screen.getByText('Deterministic evidence summary')).toBeInTheDocument();
  });

  it('does not blame the model when it was given no actionable findings', () => {
    const advisory = { summary: 's', summary_source: 'server', rejected_suggestions: 0, recommendation_source: 'deterministic',
      actionable_findings_given: 0, limitations: [],
      suggestions: [{ finding_id: 'dependency:1', kind: 'dependency', source: 'deterministic', why: 'w', action: 'a' }] };
    render(<AIInterpretation ai={{ ...completed, advisory }} />);
    expect(screen.queryByText(/The model produced no recommendation/)).not.toBeInTheDocument();
  });

  it('labels vetted remediation as not model-generated', () => {
    const advisory = { summary: 's', summary_source: 'server', rejected_suggestions: 0, recommendation_source: 'deterministic',
      actionable_findings_given: 1, model_eligible_findings: 0, limitations: [], suggestions: [
        { finding_id: 'F', kind: 'source', source: 'vetted', file: 'ci/upload_junit_results.py', line: 61,
          rule_id: 'BANDIT-B314', why: 'XML parse', action: 'Parse untrusted XML with defusedxml.' }] };
    render(<AIInterpretation ai={{ ...completed, advisory }} />);
    expect(screen.getByText(/Vetted remediation \(not model-generated\)/)).toBeInTheDocument();
    expect(screen.queryByText(/^Model recommendation/)).not.toBeInTheDocument();
    expect(screen.queryByText(/The model produced no recommendation/)).not.toBeInTheDocument();
  });

  it('never attributes deterministic fallback text to the model', () => {
    const advisory = { summary: 's', summary_source: 'server', rejected_suggestions: 3, recommendation_source: 'deterministic',
      limitations: [], suggestions: [{ finding_id: 'dependency:1', kind: 'dependency', source: 'deterministic', why: 'w', action: 'a' }] };
    render(<AIInterpretation ai={{ ...completed, advisory }} />);
    expect(screen.getByText(/The model produced no recommendation that passed evidence validation/)).toBeInTheDocument();
    expect(screen.queryByText(/^Model recommendation/)).not.toBeInTheDocument();
  });

  it('shows a short summary, cited points and collapsible evidence', () => {
    render(<AIInterpretation ai={completed} />);
    expect(screen.getByText('AI interpretation')).toBeInTheDocument();
    expect(screen.getByText(/Advisory only/)).toBeInTheDocument();
    expect(screen.getByText('One unused import was added.')).toBeInTheDocument();
    expect(screen.getByText('[a.py:3 RUFF-F401] Remove the unused import.')).toBeInTheDocument();
    const details = screen.getByText('Evidence used (2)').closest('details');
    expect(details.open).toBe(false);
    fireEvent.click(screen.getByText('Evidence used (2)'));
    expect(details.open).toBe(true);
    expect(screen.getByText(/90 -> 88/)).toBeInTheDocument();
  });

  it('says plainly when there is nothing to recommend', () => {
    render(<AIInterpretation ai={{ ...completed, recommendations: [], evidence_basis: [] }} />);
    expect(screen.getByText(/No recommendations/)).toBeInTheDocument();
    expect(screen.queryByText(/Evidence used/)).not.toBeInTheDocument();
  });

  it('renders structured dependency evidence and its provenance without counting empty entries', () => {
    render(<AIInterpretation ai={{ ...completed, evidence_basis: [' '], dependency_evidence: [
      { ref: 'dependency:1', package: 'vitest', versions: ['3.2.7'], ids: ['GHSA-1'], direct: true,
        severity: 'critical', components: ['frontend/package-lock.json'] },
    ] }} dependencyProvenance={{ workflow_run_id: 45, run_attempt: 1 }} />);
    fireEvent.click(screen.getByText('Evidence used (1)'));
    expect(screen.getByText('vitest 3.2.7')).toBeVisible();
    expect(screen.getByText('Workflow run 45, attempt 1')).toBeVisible();
    expect(screen.getByText('Manifests frontend/package-lock.json')).toBeVisible();
  });

  it('shows the coverage fallback as a risk contribution with unavailable measurement', () => {
    render(<RiskExplanation run={{ testing: { coverage_percentage: null }, risk_policy: {
      base_risk: 10, weights: { delta_missing_tests: 18 },
    }, risk_dimensions: { test_coverage_gap: 70 } }} />);
    fireEvent.click(screen.getByText('How the supporting risk index was calculated'));
    expect(screen.getByText('Not measured (policy fallback estimate, not an observed metric)')).toBeVisible();
    expect(screen.getByText('12.6')).toBeVisible();
  });

  it('explains an interpretation that did not complete', () => {
    render(<AIInterpretation ai={{ status: 'unavailable', errors: ['MODEL_UNAVAILABLE'] }} />);
    expect(screen.getByText(/the AI model could not be reached/)).toBeInTheDocument();
  });

  it('renders nothing for legacy skipped runs', () => {
    const { container } = render(<AIInterpretation ai={{ status: 'skipped', errors: [] }} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('marks an incomplete report and labels unaudited dependencies', () => {
    render(<ReportStatusNotice run={{ report_status: 'incomplete' }} />);
    expect(screen.getByRole('status')).toHaveTextContent('Report incomplete');
    expect(dependencyAuditLabel('not_checked_offline')).toMatch(/^not checked/);
    expect(dependencyAuditLabel('checked')).toBe('checked');
  });

  it('names the unmeasured evidence of a partial run saved without a report status', () => {
    const run = { status: 'completed', quality_analysis_status: 'partial',
      tools_skipped: ['coverage', 'npm-audit:package-manifest-unavailable', 'tsc:configuration-unavailable'] };
    render(<ReportStatusNotice run={run} />);
    const notice = screen.getByRole('status');
    expect(notice).toHaveTextContent('test coverage was not measured');
    expect(notice).toHaveTextContent('dependency vulnerabilities were not measured');
    expect(notice).toHaveTextContent('some analysis tools did not run: tsc:configuration-unavailable');
    expect(missingEvidence(run)).toBe('tsc, test coverage, dependencies');
    expect(missingEvidence({ ...run, quality_analysis_status: 'available' })).toBe('');
  });

  it('renders model text as text, never HTML', () => {
    render(<AIInterpretation ai={{ ...completed, analysis: '<img src=x onerror=alert(1)>' }} />);
    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeInTheDocument();
    expect(document.querySelector('img')).toBeNull();
  });
});
