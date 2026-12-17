/* Shared pieces of the four CEO pages: one cached overview query, the rule
   that ranks projects by how much attention they need, and the briefing
   header, figures strip, risk-mix bar and project table they all use. */
import React from 'react';
import { AlertTriangle, CheckCircle2, CircleAlert, Printer } from 'lucide-react';
import { PageHeader } from '../../components/layout/PageHeader';
import { Button } from '../../components/common/Button';
import { Table } from '../../components/common/Table';
import { toneOf } from '../../components/charts/chartData';
import '../../components/dashboard/Dashboard.css';
import { RISK_LEVELS, attentionOf } from './ceoData';
import './CEO.css';

const ATTENTION = {
  critical: { label: 'Critical', Icon: AlertTriangle },
  warning: { label: 'Watch', Icon: CircleAlert },
  good: { label: 'Clear', Icon: CheckCircle2 },
};

export function AttentionTag({ state }) {
  const { label, Icon } = ATTENTION[state];
  return (
    <span className={`viz-state viz-state--${state}`}>
      <Icon size={14} aria-hidden="true" /> {label}
    </span>
  );
}

const asOf = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });

/* Page title, the one-sentence reading of the figures, and print for board packs. */
export function Briefing({ title, headline, updatedAt, actions }) {
  return (
    <div className="ceo-brief">
      <PageHeader
        title={title}
        actions={(
          <>
            <Button variant="secondary" leftIcon={<Printer size={16} />} onClick={() => window.print()}>
              Print briefing
            </Button>
            {actions}
          </>
        )}
      />
      <p className="ceo-headline">{headline}</p>
      {updatedAt ? <p className="ceo-asof">Figures as of {asOf.format(updatedAt)}</p> : null}
    </div>
  );
}

/* One surface of key figures. A figure with `onClick` drills into its page. */
export function Figures({ items }) {
  return (
    <div className="ceo-figures">
      {items.map((item) => {
        const body = (
          <>
            <span className="ceo-figure-label">{item.label}</span>
            <span className="ceo-figure-value">{item.value}</span>
            {item.note ? <span className="ceo-figure-note">{item.note}</span> : null}
          </>
        );
        return item.onClick ? (
          <button key={item.label} type="button" className="ceo-figure is-link" onClick={item.onClick}>{body}</button>
        ) : (
          <div key={item.label} className="ceo-figure">{body}</div>
        );
      })}
    </div>
  );
}

/* A compact stacked bar of a project's open risks by level. */
export function RiskMix({ levels = {} }) {
  const parts = RISK_LEVELS.filter((level) => levels[level.key] > 0);
  if (!parts.length) return <span className="ceo-muted">None open</span>;
  const summary = parts.map((level) => `${levels[level.key]} ${level.label.toLowerCase()}`).join(', ');
  return (
    <span className="ceo-mix" role="img" aria-label={`Open risks: ${summary}`} title={summary}>
      {parts.map((level) => (
        <span key={level.key} style={{ flexGrow: levels[level.key], background: toneOf(level.tone).fill }} />
      ))}
    </span>
  );
}

function Percent({ value }) {
  if (value == null) return <span className="ceo-muted">No active sprint</span>;
  const state = value >= 75 ? 'good' : value >= 50 ? 'warning' : 'critical';
  return (
    <span className="ceo-pct">
      <span className="ceo-pct-track" aria-hidden="true">
        <span style={{ width: `${Math.max(0, Math.min(100, value))}%`, background: toneOf(state).fill }} />
      </span>
      <span className="ceo-num">{value}%</span>
    </span>
  );
}

export function ProjectTable({ projects, onOpen, emptyMessage = 'No active projects yet.', showQuality = false }) {
  const columns = [
    { key: 'name', header: 'Project', render: (row) => <span className="ceo-project-name">{row.name}</span> },
    { key: 'state', header: 'Status', width: 112, render: (row) => <AttentionTag state={attentionOf(row)} /> },
    { key: 'mix', header: 'Open risks', width: 200, render: (row) => (
      <span className="ceo-mix-cell"><span className="ceo-num">{row.open_risks}</span><RiskMix levels={row.risk_levels} /></span>
    ) },
    { key: 'incidents', header: 'Incidents', width: 96, align: 'right', render: (row) => <span className="ceo-num">{row.open_incidents}</span> },
    { key: 'delivery', header: 'Sprint completion', width: 190, render: (row) => <Percent value={row.delivery_pct} /> },
  ];
  if (showQuality) {
    columns.push({ key: 'quality', header: 'Code quality', width: 120, align: 'right', render: (row) => (
      row.quality_score == null
        ? <span className="ceo-muted">Not analysed</span>
        : <span className="ceo-num">{Math.round(row.quality_score)}{row.quality_grade ? ` · ${row.quality_grade}` : ''}</span>
    ) });
  }
  return (
    <Table
      className="ceo-table"
      columns={columns}
      data={projects}
      keyExtractor={(row) => row.project_id}
      onRowClick={onOpen}
      emptyMessage={emptyMessage}
    />
  );
}

