import { describe, expect, it } from 'vitest';
import { attentionOf, headlineOf, portfolioCounts, rankProjects } from './ceoData';

const project = (name, levels = {}, incidents = 0) => ({
  project_id: name, name, open_incidents: incidents,
  risk_levels: { CRITICAL: 0, HIGH: 0, MEDIUM: 0, LOW: 0, ...levels },
  open_risks: Object.values(levels).reduce((sum, n) => sum + n, 0),
});

describe('CEO attention ranking', () => {
  const clear = project('Clear');
  const incidentOnly = project('Incident', {}, 1);
  const high = project('High', { HIGH: 3 });
  const critical = project('Critical', { CRITICAL: 1, LOW: 1 });

  it('classifies by the most serious open item', () => {
    expect([clear, incidentOnly, high, critical].map(attentionOf)).toEqual(['good', 'warning', 'warning', 'critical']);
    expect(portfolioCounts([clear, incidentOnly, high, critical])).toEqual({ good: 1, warning: 2, critical: 1 });
  });

  it('puts critical first, then the most open items', () => {
    expect(rankProjects([clear, incidentOnly, high, critical]).map((p) => p.name)).toEqual(['Critical', 'High', 'Incident', 'Clear']);
  });

  it('writes the headline from the figures', () => {
    expect(headlineOf({ projects: [clear, critical], critical_risks: 1, active_incidents: 0 }))
      .toBe('1 of 2 projects needs attention · 1 critical risk.');
    expect(headlineOf({ projects: [clear] })).toBe('All 1 project is clear of open risks.');
    expect(headlineOf({ projects: [] })).toBe('No active projects in your organisation yet.');
  });
});
