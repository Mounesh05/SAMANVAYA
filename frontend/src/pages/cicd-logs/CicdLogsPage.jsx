import React, { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { cicdLogsApi } from '../../api/cicdLogs.api';
import { PageHeader } from '../../components/layout/PageHeader';
import { Card } from '../../components/common/Card';
import { Button } from '../../components/common/Button';
import { Select } from '../../components/common/Select';
import { RiskBadge } from '../../components/common/RiskBadge';
import { LoadingState } from '../../components/common/LoadingState';
import { ErrorState } from '../../components/common/ErrorState';
import { EmptyState } from '../../components/common/EmptyState';
import { AIAdvisory } from '../../components/common/AIAdvisory';
import { Terminal } from 'lucide-react';

export function CicdLogsPage() {
  const [logType, setLogType] = useState('build');
  const [logContent, setLogContent] = useState(
    'ERROR: npm ERR! code ELIFECYCLE\nnpm ERR! errno 1\nnpm ERR! build failed: TypeScript syntax error in auth.ts:42\nnpm ERR! TS2304: Cannot find name "jwtSecret".'
  );

  const [analysisResult, setAnalysisResult] = useState(null);

  const analyzeMutation = useMutation({
    mutationFn: (data) => cicdLogsApi.analyzeLog(data),
    onMutate: () => setAnalysisResult(null),
    onSuccess: (res) => {
      setAnalysisResult(res);
    },
  });

  const handleAnalyze = (e) => {
    e.preventDefault();
    analyzeMutation.mutate({
      log_content: logContent,
      log_type: logType,
      use_ai: true,
    });
  };

  return (
    <div>
      <PageHeader
        title="CI/CD log analysis"
        subtitle="Paste a failing build, test or deployment log. Samanvaya classifies the failure and rates its risk; the AI model then suggests a likely cause and fixes."
      />

      <div className="work-grid" style={{ '--column-min': '420px' }}>
        {/* Input Card */}
        <Card title="Log" subtitle="From GitHub Actions, Jenkins or Docker">
          <form onSubmit={handleAnalyze} style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
            <div style={{ width: '220px' }}>
              <Select
                label="Log type"
                value={logType}
                onChange={(e) => setLogType(e.target.value)}
                options={[
                  { value: 'build', label: 'Build Log' },
                  { value: 'test', label: 'Test Suite Log' },
                  { value: 'deployment', label: 'Deployment Log' },
                ]}
              />
            </div>

            <div>
              <label htmlFor="cicd-log" style={{ fontSize: '0.8125rem', fontWeight: '600', color: 'var(--text-secondary)' }}>
                Log or stack trace
              </label>
              <textarea
                id="cicd-log"
                aria-describedby="cicd-log-help"
                rows={10}
                value={logContent}
                onChange={(e) => setLogContent(e.target.value)}
                style={{
                  width: '100%',
                  padding: '0.85rem',
                  fontSize: '0.8125rem',
                  backgroundColor: 'var(--bg-input)',
                  color: 'var(--text-primary)',
                  border: '1px solid var(--border-default)',
                  borderRadius: 'var(--radius-md)',
                  fontFamily: 'var(--font-mono)',
                  outline: 'none',
                  marginTop: '0.35rem',
                  lineHeight: '1.5',
                }}
                required
              />
              <p id="cicd-log-help" style={{ fontSize: '0.8125rem', color: 'var(--text-muted)' }}>
                Remove passwords, tokens and personal data first. This text is sent to the AI model.
              </p>
            </div>

            <Button
              type="submit"
              variant="primary"
              isLoading={analyzeMutation.isPending}
              leftIcon={<Terminal size={16} />}
            >
              Diagnose Log with AI
            </Button>
          </form>
        </Card>

        {/* Results: the measured result first, then the AI advisory. */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, minWidth: 0 }}>
          {analyzeMutation.isPending ? (
            <Card><LoadingState message="Reading the log and asking the AI model…" /></Card>
          ) : analyzeMutation.isError ? (
            <ErrorState
              title="The log wasn't analysed"
              message={analyzeMutation.error?.status === 503
                ? 'The AI service is unavailable right now, so the log could not be analysed. Try again shortly, or ask an administrator to check the AI service.'
                : analyzeMutation.error?.message || 'The analysis service did not respond.'}
              kept="Your pasted log is still in the box."
              onRetry={() => analyzeMutation.mutate(analyzeMutation.variables)}
            />
          ) : analysisResult ? (
            <>
              <Card title="Measured result" subtitle="Rule-based classification of the log">
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
                  <div>
                    <div style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}>Failure type</div>
                    <div style={{ fontSize: '1.125rem', fontWeight: 600, textTransform: 'capitalize' }}>
                      {analysisResult.failure_type || analysisResult.log_type}
                    </div>
                  </div>
                  <RiskBadge level={analysisResult.risk_level || 'HIGH'} score={analysisResult.risk_score} size="md" />
                </div>
                <p style={{ marginTop: 12, fontSize: '0.8125rem', color: 'var(--text-muted)' }}>
                  Deterministic log risk is separate from AI availability and does not establish that the build passed.
                </p>
              </Card>

              {analysisResult.ai_status === 'completed' ? (
                <AIAdvisory
                  title="Root cause and fixes"
                  footnote={<span role="status">AI-assisted advisory interpretation. Review suggestions against the supplied log; they are not verified fixes.</span>}
                >
                  {analysisResult.root_cause && (
                    <div>
                      <h4>Likely root cause</h4>
                      <p>{analysisResult.root_cause}</p>
                    </div>
                  )}
                  {analysisResult.fix_recommendations?.length > 0 && (
                    <div>
                      <h4>Suggested fixes</h4>
                      <ol>
                        {analysisResult.fix_recommendations.map((rec, idx) => <li key={idx}>{rec}</li>)}
                      </ol>
                    </div>
                  )}
                  {!analysisResult.root_cause && !analysisResult.fix_recommendations?.length && (
                    <p>The model returned no root cause or fixes for this log.</p>
                  )}
                </AIAdvisory>
              ) : (
                <AIAdvisory title="Root cause and fixes" state="unavailable">
                  <p role="alert" className="ai-unavailable-note">
                    AI analysis {analysisResult.ai_status || 'unavailable'}. No validated AI diagnosis is available; the measured result above still stands.
                    {(analysisResult.ai_errors || []).length > 0 && ` Details: ${analysisResult.ai_errors.join(', ')}`}
                  </p>
                </AIAdvisory>
              )}
            </>
          ) : (
            <EmptyState
              title="No log analysed yet"
              description="Paste a log on the left and choose Diagnose Log with AI. The measured result appears first; AI suggestions follow."
            />
          )}
        </div>
      </div>
    </div>
  );
}
