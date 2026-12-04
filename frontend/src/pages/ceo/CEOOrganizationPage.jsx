import React from 'react';
import { useNavigate } from 'react-router-dom';
import { Card } from '../../components/common/Card';
import { LoadingState } from '../../components/common/LoadingState';
import { ErrorState } from '../../components/common/ErrorState';
import { SegmentedBar } from '../../components/charts/Charts';
import { Briefing, Figures, ProjectTable } from './ceoShared';
import { headlineOf, portfolioCounts, rankProjects, useCEOOverview } from './ceoData';

export function CEOOrganizationPage() {
  const navigate = useNavigate();
  const { data, isLoading, error, refetch, dataUpdatedAt } = useCEOOverview();

  if (isLoading) return <LoadingState message="Loading organization overview..." />;
  if (error) return <ErrorState message={error.message} onRetry={refetch} />;

  const projects = data?.projects || [];
  const counts = portfolioCounts(projects);
  const inSprint = projects.filter((p) => p.delivery_pct != null).length;

  return (
    <div className="dash">
      <Briefing title="Project portfolio" headline={headlineOf(data)} updatedAt={dataUpdatedAt} />

      <Figures items={[
        { label: 'Active projects', value: projects.length, onClick: () => navigate('/projects') },
        { label: 'Clear', value: counts.good, note: 'No open risk or incident' },
        { label: 'Watch', value: counts.warning, note: 'Open risks or incidents' },
        { label: 'Critical', value: counts.critical, note: 'An open critical risk', onClick: () => navigate('/risk') },
        { label: 'In an active sprint', value: inSprint, note: `of ${projects.length}` },
      ]} />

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
        <p className="ceo-source">Critical: an open critical risk. Watch: any other open risk or an open incident. Clear: neither.</p>
      </Card>

      <Card title="All active projects" subtitle="Most attention first. Open a row for the project.">
        <ProjectTable
          projects={rankProjects(projects)}
          onOpen={(row) => navigate(`/projects/${row.project_id}`)}
          showQuality
        />
      </Card>
    </div>
  );
}
