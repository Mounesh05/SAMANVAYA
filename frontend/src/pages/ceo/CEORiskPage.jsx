import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { rolesApi } from '../../api/roles.api';
import { Card } from '../../components/common/Card';
import { Table } from '../../components/common/Table';
import { LoadingState } from '../../components/common/LoadingState';
import { ErrorState } from '../../components/common/ErrorState';
import { BarList, SegmentedBar, StackedColumns } from '../../components/charts/Charts';
import { shortDate, trendPoints } from '../../components/charts/chartData';
import { Briefing, Figures } from './ceoShared';
import { RISK_LEVELS, SEVERITIES, TREND_SERIES, useCEOOverview } from './ceoData';

const ENTITY = { pull_request: 'Pull request', sprint: 'Sprint', deployment: 'Deployment', story: 'Story', member: 'Team member' };

function riskHeadline(data) {
  const critical = data?.critical_risks || 0;
  const projects = data?.organization_health?.critical_projects || 0;
  if (!data?.open_risks && !data?.active_incidents) return 'No open risks or incidents across the organisation.';
  const parts = [critical
    ? `${critical} critical risk${critical === 1 ? '' : 's'} across ${projects} project${projects === 1 ? '' : 's'}`
    : 'No critical risks'];
  parts.push(`${data.open_risks} open in total`);
  if (data.active_incidents) parts.push(`${data.active_incidents} open incident${data.active_incidents === 1 ? '' : 's'}`);
  return `${parts.join(' · ')}.`;
}

export function CEORiskPage() {
  const navigate = useNavigate();
  const { data, isLoading, error, refetch, dataUpdatedAt } = useCEOOverview();
  const register = useQuery({
    queryKey: ['ceo-critical-risks'],
    queryFn: () => rolesApi.getCriticalRisks(),
  });

  if (isLoading) return <LoadingState message="Loading risk overview..." />;
  if (error) return <ErrorState message={error.message} onRetry={refetch} />;

  const projects = data?.projects || [];
  const levels = data?.risk_levels || {};
  const severity = data?.incident_severity || {};
  const trend = trendPoints(data?.trend || [], TREND_SERIES.map((s) => s.key));

  return (
    <div className="dash">
      <Briefing title="Organisation risk" headline={riskHeadline(data)} updatedAt={dataUpdatedAt} />

      <Figures items={[
        { label: 'Open risks', value: data?.open_risks ?? 0 },
        { label: 'Critical', value: levels.CRITICAL || 0, note: 'Open, highest level' },
        { label: 'High', value: levels.HIGH || 0 },
        { label: 'Projects with critical risk', value: data?.organization_health?.critical_projects ?? 0, note: `of ${projects.length} active` },
        { label: 'Open incidents', value: data?.active_incidents ?? 0, note: severity.critical ? `${severity.critical} critical` : undefined, onClick: () => navigate('/incidents') },
      ]} />

      <div className="dash-row">
        <Card title="Open risks by level">
          <SegmentedBar
            label="Open risks by level"
            emptyText="No open risks."
            parts={RISK_LEVELS.map((level) => ({ label: level.label, value: levels[level.key] || 0, tone: level.tone }))}
          />
          <h4 className="dash-sub">Open incidents by severity</h4>
          <SegmentedBar
            label="Open incidents by severity"
            emptyText="No open incidents."
            parts={SEVERITIES.map((level) => ({ label: level.label, value: severity[level.key] || 0, tone: level.tone }))}
          />
        </Card>

        <Card title="Open risks by project" subtitle="Bar colour shows the most serious open risk">
          <BarList
            label="Open risks"
            emptyText="No open risks."
            items={projects.map((project) => ({
              key: project.project_id,
              label: project.name,
              value: project.open_risks,
              tone: project.risk_levels?.CRITICAL ? 'critical' : project.risk_levels?.HIGH ? 'serious' : 'warning',
              note: project.risk_levels?.CRITICAL ? `${project.risk_levels.CRITICAL} critical` : undefined,
            }))}
            onSelect={(item) => navigate(`/projects/${item.key}`)}
          />
        </Card>
      </div>

      <Card title="New risks and incidents" subtitle="Raised per day, last 30 days">
        <StackedColumns
          label="New risks and incidents per day"
          emptyText="No risks or incidents raised in the last 30 days."
          data={trend}
          series={TREND_SERIES}
          height={160}
        />
      </Card>

      <Card title="Critical risk register" subtitle="Open critical risks, highest score first">
        {register.error ? (
          <ErrorState message={register.error.message} onRetry={register.refetch} />
        ) : register.isLoading ? (
          <LoadingState message="Loading critical risks..." />
        ) : (
          <Table
            className="ceo-table"
            data={register.data?.critical_risks || []}
            keyExtractor={(risk) => risk.id}
            onRowClick={(risk) => navigate(`/projects/${risk.project_id}`)}
            emptyMessage="No open critical risks."
            columns={[
              { key: 'project', header: 'Project', render: (risk) => <span className="ceo-project-name">{risk.project_name}</span> },
              { key: 'entity', header: 'Raised on', width: 140, render: (risk) => ENTITY[risk.entity_type] || risk.entity_type || '—' },
              { key: 'factor', header: 'Main factor', render: (risk) => {
                const top = [...(risk.factors || [])].sort((a, b) => (b.contribution || 0) - (a.contribution || 0))[0];
                return top ? top.detail || top.factor : <span className="ceo-muted">Not recorded</span>;
              } },
              { key: 'score', header: 'Score', width: 80, align: 'right', render: (risk) => <span className="ceo-num">{risk.risk_score ?? '—'}</span> },
              { key: 'since', header: 'Since', width: 100, render: (risk) => (risk.created_at ? shortDate(String(risk.created_at).slice(0, 10)) : '—') },
            ]}
          />
        )}
      </Card>
    </div>
  );
}
