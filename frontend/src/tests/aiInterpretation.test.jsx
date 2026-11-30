import { render, screen, fireEvent } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AIInterpretation, ReportStatusNotice, RiskExplanation, dependencyAuditLabel } from '../pages/code-quality/AIInterpretation';

const completed = {
  status: 'completed', analysis: 'One unused import was added.', errors: [],
  critical_issues: [], recommendations: ['[a.py:3 RUFF-F401] Remove the unused import.'],
  evidence_basis: ['1 analyzer finding(s) from 1 analysed file(s) were given to the model.',
    'Base vs head quality score: 90 -> 88; findings new 1, unchanged 0, resolved 0.'],
};

describe('AI interpretation card', () => {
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
    fireEvent.click(screen.getByText('How the risk score was calculated'));
    expect(screen.getByText('Unavailable (policy fallback)')).toBeVisible();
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

  it('renders model text as text, never HTML', () => {
    render(<AIInterpretation ai={{ ...completed, analysis: '<img src=x onerror=alert(1)>' }} />);
    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeInTheDocument();
    expect(document.querySelector('img')).toBeNull();
  });
});
