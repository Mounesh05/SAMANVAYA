import React from 'react';
import { useNavigate } from 'react-router-dom';
import { Card } from '../../components/common/Card';
import { Button } from '../../components/common/Button';
import { LoadingState } from '../../components/common/LoadingState';
import { ErrorState } from '../../components/common/ErrorState';
import { Meter, SegmentedBar, StackedColumns } from '../../components/charts/Charts';
import { trendPoints } from '../../components/charts/chartData';
import { FileBarChart, Award, ShieldAlert, Building2 } from 'lucide-react';
import { Briefing, Figures, ProjectTable } from './ceoShared';
import { RISK_LEVELS, TREND_SERIES, headlineOf, portfolioCounts, rankProjects, useCEOOverview } from './ceoData';

export function CEODashboardPage() {
  const navigate = useNavigate();
  const { data, isLoading, error, refetch, dataUpdatedAt } = useCEOOverview();

  if (isLoading) return <LoadingState message="Loading the executive dashboard..." />;
  if (error) return <ErrorState message={error.message} onRetry={refetch} />;

  const projects = data?.projects || [];
  const counts = portfolioCounts(projects);
  const attention = counts.critical + counts.warning;
  const confidence = data?.delivery_confidence ? parseFloat(data.delivery_confidence) : null;
  const trend = trendPoints(data?.trend || [], TREND_SERIES.map((s) => s.key));
  const watchlist = rankProjects(projects).filter((p) => p.open_risks || p.open_incidents).slice(0, 6);

  return (
    <div className="dash">
      <Briefing
        title="Executive overview"
        headline={headlineOf(data)}
        updatedAt={dataUpdatedAt}
        actions={(
          <Button variant="primary" leftIcon={<FileBarChart size={16} />} onClick={() => navigate('/reports')}>
            Executive reports
          </Button>
        )}
      />

      <Figures items={[
        { label: 'Delivery confidence', value: data?.delivery_confidence ?? '—', note: confidence == null ? 'No active sprints' : 'Average of active sprints', onClick: () => navigate('/quality') },
        { label: 'Active projects', value: projects.length, note: `${counts.good} clear of open risks`, onClick: () => navigate('/organization') },
        { label: 'Need attention', value: attention, note: attention ? `${counts.critical} critical, ${counts.warning} to watch` : 'Every project is clear', onClick: () => navigate('/organization') },
        { label: 'Critical risks', value: data?.critical_risks ?? 0, note: `${data?.open_risks ?? 0} open in total`, onClick: () => navigate('/risk') },
        { label: 'Open incidents', value: data?.active_incidents ?? 0, onClick: () => navigate('/risk') },
      ]} />

      <Card
        title="Projects needing attention"
        subtitle="Ranked by critical risks, then open risks and incidents"
        action={<Button variant="ghost" size="sm" onClick={() => navigate('/organization')}>All projects</Button>}
      >
        <ProjectTable
          projects={watchlist}
          onOpen={(row) => navigate(`/projects/${row.project_id}`)}
          emptyMessage="No project has an open risk or incident."
        />
      </Card>

      <div className="dash-row dash-row--wide">
        <Card title="New risks and incidents" subtitle="Raised per day, last 30 days">
          <StackedColumns
            label="New risks and incidents per day"
            emptyText="No risks or incidents raised in the last 30 days."
            data={trend}
            series={TREND_SERIES}
            height={260}
          />
        </Card>

        <Card title="Portfolio health" subtitle="Projects by most serious open item">
          <SegmentedBar
            label="Portfolio health"
            emptyText="No active projects yet."
            parts={[
              { label: 'Clear', value: counts.good, tone: 'good' },
              { label: 'Watch', value: counts.warning, tone: 'warning' },
              { label: 'Critical', value: counts.critical, tone: 'critical' },
            ]}
          />
          <h4 className="dash-sub">Open risks by level</h4>
          <SegmentedBar
            label="Open risks by level"
            emptyText="No open risks."
            parts={RISK_LEVELS.map((level) => ({ label: level.label, value: data?.risk_levels?.[level.key] || 0, tone: level.tone }))}
          />
          <h4 className="dash-sub">Delivery confidence</h4>
          <Meter
            label="Delivery confidence"
            value={confidence}
            emptyText="No active sprints to measure."
            caption="Share of committed sprint work completed so far."
          />
        </Card>
      </div>


      <div className="dash-links">
        <Button variant="secondary" leftIcon={<ShieldAlert size={16} />} onClick={() => navigate('/risk')}>Risk register</Button>
        <Button variant="secondary" leftIcon={<Building2 size={16} />} onClick={() => navigate('/organization')}>Project portfolio</Button>
        <Button variant="secondary" leftIcon={<Award size={16} />} onClick={() => navigate('/performance')}>Performance reviews</Button>
      </div>
    </div>
  );
}
