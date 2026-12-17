import React from 'react';
import { useNavigate } from 'react-router-dom';
import { Card } from '../../components/common/Card';
import { Button } from '../../components/common/Button';
import { LoadingState } from '../../components/common/LoadingState';
import { ErrorState } from '../../components/common/ErrorState';
import { BarList, Meter } from '../../components/charts/Charts';
import { shortDate } from '../../components/charts/chartData';
import { Briefing, Figures } from './ceoShared';
import { useCEOOverview } from './ceoData';

const toneFor = (value) => (value >= 75 ? 'good' : value >= 60 ? 'warning' : 'critical');
const average = (values) => (values.length ? Math.round(values.reduce((sum, v) => sum + v, 0) / values.length) : null);

function qualityHeadline(analysed, total, avgQuality, weak, confidence) {
  if (!total) return 'No active projects in your organisation yet.';
  const parts = [analysed.length
    ? `Average code quality ${avgQuality} across ${analysed.length} of ${total} project${total === 1 ? '' : 's'}`
    : 'No project has a code quality analysis yet'];
  if (weak) parts.push(`${weak} below 60`);
  parts.push(confidence ? `delivery confidence ${confidence}` : 'no active sprints');
  return `${parts.join(' · ')}.`;
}

export function CEOQualityPage() {
  const navigate = useNavigate();
  const { data, isLoading, error, refetch, dataUpdatedAt } = useCEOOverview();

  if (isLoading) return <LoadingState message="Loading quality overview..." />;
  if (error) return <ErrorState message={error.message} onRetry={refetch} />;

  const projects = data?.projects || [];
  const analysed = projects.filter((p) => p.quality_score != null);
  const avgQuality = average(analysed.map((p) => p.quality_score));
  const weak = analysed.filter((p) => p.quality_score < 60).length;
  const inSprint = projects.filter((p) => p.delivery_pct != null);
  const confidence = data?.delivery_confidence ? parseFloat(data.delivery_confidence) : null;

  return (
    <div className="dash">
      <Briefing
        title="Engineering quality"
        headline={qualityHeadline(analysed, projects.length, avgQuality, weak, data?.delivery_confidence)}
        updatedAt={dataUpdatedAt}
        actions={<Button variant="primary" onClick={() => navigate('/code-quality')}>Code quality details</Button>}
      />

      <Figures items={[
        { label: 'Average code quality', value: avgQuality ?? '—', note: avgQuality == null ? 'No analyses yet' : 'Latest run per project, out of 100' },
        { label: 'Projects analysed', value: `${analysed.length}/${projects.length}` },
        { label: 'Below 60', value: weak, note: analysed.length ? `of ${analysed.length} analysed` : undefined },
        { label: 'Delivery confidence', value: data?.delivery_confidence ?? '—', note: `${inSprint.length} project${inSprint.length === 1 ? '' : 's'} in an active sprint` },
      ]} />

      <div className="dash-row">
        <Card title="Code quality by project" subtitle="Latest static analysis score, out of 100">
          <BarList
            label="Quality score"
            emptyText="No project has a code quality analysis yet."
            limit={10}
            items={analysed.map((p) => ({
              key: p.project_id,
              label: p.name,
              value: Math.round(p.quality_score),
              tone: toneFor(p.quality_score),
              note: [p.quality_grade && `Grade ${p.quality_grade}`, p.quality_at && `analysed ${shortDate(p.quality_at)}`].filter(Boolean).join(', ') || undefined,
            }))}
            onSelect={(item) => navigate(`/projects/${item.key}`)}
          />
          <p className="ceo-source">Green from 75, amber from 60. Projects never analysed are left out, not scored as zero.</p>
        </Card>

        <Card title="Sprint completion by project" subtitle="Committed work done in the active sprint">
          <Meter
            label="Delivery confidence"
            value={confidence}
            emptyText="No active sprints to measure."
            caption="Organisation average across active sprints."
          />
          <h4 className="dash-sub">By project</h4>
          <BarList
            label="Sprint completion"
            emptyText="No project is in an active sprint."
            limit={10}
            format={(value) => `${value}%`}
            items={inSprint.map((p) => ({ key: p.project_id, label: p.name, value: p.delivery_pct, tone: p.delivery_pct >= 75 ? 'good' : p.delivery_pct >= 50 ? 'warning' : 'critical' }))}
            onSelect={(item) => navigate(`/projects/${item.key}`)}
          />
        </Card>
      </div>
    </div>
  );
}
