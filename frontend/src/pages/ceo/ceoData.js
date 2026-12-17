/* Data helpers for the CEO pages: the shared overview query and the rule
   that ranks projects by how much attention they need. */
import { useQuery } from '@tanstack/react-query';
import { rolesApi } from '../../api/roles.api';

export function useCEOOverview() {
  return useQuery({
    queryKey: ['role-dashboard', 'ceo'],
    queryFn: () => rolesApi.getCEODashboard(),
  });
}

export const RISK_LEVELS = [
  { key: 'CRITICAL', label: 'Critical', tone: 'critical' },
  { key: 'HIGH', label: 'High', tone: 'serious' },
  { key: 'MEDIUM', label: 'Medium', tone: 'warning' },
  { key: 'LOW', label: 'Low', tone: 'neutral' },
];

export const SEVERITIES = [
  { key: 'critical', label: 'Critical', tone: 'critical' },
  { key: 'high', label: 'High', tone: 'serious' },
  { key: 'medium', label: 'Medium', tone: 'warning' },
  { key: 'low', label: 'Low', tone: 'neutral' },
];

export const TREND_SERIES = [
  { key: 'risks_opened', label: 'Risks raised', tone: 'blue' },
  { key: 'incidents_reported', label: 'Incidents reported', tone: 'neutral' },
];

export const ATTENTION_RANK = { critical: 2, warning: 1, good: 0 };

/* Critical: an open critical risk. Watch: any other open risk or incident. */
export function attentionOf(project) {
  if (project.risk_levels?.CRITICAL) return 'critical';
  if (project.open_risks || project.open_incidents) return 'warning';
  return 'good';
}

export function rankProjects(projects = []) {
  return [...projects].sort((a, b) =>
    ATTENTION_RANK[attentionOf(b)] - ATTENTION_RANK[attentionOf(a)]
    || (b.risk_levels?.CRITICAL || 0) - (a.risk_levels?.CRITICAL || 0)
    || (b.open_risks + b.open_incidents) - (a.open_risks + a.open_incidents)
    || a.name.localeCompare(b.name));
}

export function portfolioCounts(projects = []) {
  const counts = { good: 0, warning: 0, critical: 0 };
  projects.forEach((project) => { counts[attentionOf(project)] += 1; });
  return counts;
}

/* "3 of 8 projects need attention · 2 critical risks · 1 open incident." */
export function headlineOf(data) {
  const projects = data?.projects || [];
  if (!projects.length) return 'No active projects in your organisation yet.';
  const counts = portfolioCounts(projects);
  const attention = counts.critical + counts.warning;
  const parts = [attention
    ? `${attention} of ${projects.length} project${projects.length === 1 ? '' : 's'} need${attention === 1 ? 's' : ''} attention`
    : `All ${projects.length} project${projects.length === 1 ? ' is' : 's are'} clear of open risks`];
  if (data.critical_risks) parts.push(`${data.critical_risks} critical risk${data.critical_risks === 1 ? '' : 's'}`);
  if (data.active_incidents) parts.push(`${data.active_incidents} open incident${data.active_incidents === 1 ? '' : 's'}`);
  return `${parts.join(' · ')}.`;
}
