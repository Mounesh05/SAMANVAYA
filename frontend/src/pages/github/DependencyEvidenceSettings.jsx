import React, { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import apiClient from '../../api/client';
import { Card } from '../../components/common/Card';
import { Input } from '../../components/common/Input';
import { Button } from '../../components/common/Button';
import { ConfirmDialog } from '../../components/common/ConfirmDialog';
import { useSessionScope } from '../../store/useSessionScope';

const label = (status) => ({
  discovery_pending: 'Discovering dependencies',
  awaiting_owner_approval: 'Awaiting repository owner approval',
  installation_pr_created: 'Installation pull request created',
  installation_pending: 'Waiting for GitHub to register the workflow',
  available: 'Evidence available',
  partial: 'Partial evidence',
  missing: 'Measurement missing',
  evidence_rejected: 'Evidence failed verification',
}[status] || (status ? status[0].toUpperCase() + status.slice(1).replaceAll('_', ' ') : 'Unavailable'));

// Advisory IDs are shown as code: proportional UI fonts can render "7x9" as "7×9".
const REASONS = {
  no_exact_python_pins: 'No exact Python pins, so no exact package inventory could be audited',
  unsupported_python_options: 'Unsupported Python requirement options',
  unsupported_npm_inputs: 'Unsupported npm inputs',
  auditor_failed: 'The auditor failed',
};

const scopes = {
  exact_python_pins: 'Exact Python pins, transitive coverage unverified',
  resolved_python_lock: 'Resolved Python lock inventory',
  npm_lock_inventory: 'npm lock inventory',
};

function ScanDetails({ scan, repository }) {
  const url = 'https://github.com/' + repository + '/actions/runs/' + scan.workflow_run_id + '/attempts/' + scan.run_attempt;
  return <details>
    <summary>{label(scan.status)} · Run {scan.workflow_run_id}, attempt {scan.run_attempt}</summary>
    <p><a href={url}>Inspect workflow run on GitHub</a> · <code>{scan.revision}</code></p>
    {(scan.components || []).map(component => <div key={component.id}>
      <p><strong>{component.tool}</strong> · {label(component.status)} · {scopes[component.scope]}</p>
      <p>{Object.keys(component.inputs).join(', ')} · {component.findings ? `${component.findings.length} findings` : 'Findings not measured'}
        {component.skipped_count > 0 && (' · Unsupported Python requirements: ' + component.skipped_count)}</p>
      {component.reason && <p>{REASONS[component.reason] || label(component.reason)}</p>}
      {component.artifact_id && <details>
        <summary>Artifact {component.artifact_id} and manifest fingerprints</summary>
        <p>SHA-256 <code>{component.artifact_sha256}</code> · Auditor {component.version}</p>
        <ul>{Object.entries(component.inputs).map(([input, hash]) => <li key={input}>{input} <code>{hash}</code></li>)}</ul>
      </details>}
      {component.findings?.length > 0 && <ul>{component.findings.map((item, index) =>
        <li key={item.package + '-' + (item.id || index)}>
          {item.package} {item.version || [...new Set((item.installations || []).map(value => value.version))].join(', ')}
          {' · '}<code>{item.advisory_ids?.join(', ') || item.id}</code>{item.severity && (' · ' + item.severity)}
          {item.direct != null && (item.direct ? ' · direct' : ' · transitive')}
          {item.fix_versions?.length > 0 && (' · Published fixes ' + item.fix_versions.join(', '))}
        </li>
      )}</ul>}
    </div>)}
    {scan.unsupported?.length > 0 && <ul>{scan.unsupported.map(item =>
      <li key={item.path}>{item.path}: {item.reason}</li>
    )}</ul>}
  </details>;
}

// Stored times are UTC without an offset; without the Z the browser would read them as local time.
const when = (value) => new Date(/(?:[zZ]|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z').toLocaleString();

const WAITING = new Set(['awaiting_owner_approval', 'installation_pr_created', 'installation_pending']);

// One status sentence, so the card states where setup is and what happens next.
function headline(current) {
  if (!current.policy) return current.status === 'unsupported_dependency_format'
    ? 'No supported dependency files (pinned requirements.txt or package-lock.json) were found in this repository.'
    : 'Not set up yet. Saving the repository configuration above sets it up automatically.';
  if (current.status === 'manual_installation_required')
    return 'Add the workflow to the repository by hand: open Workflow settings below and copy the YAML.';
  if (WAITING.has(current.status)) return current.policy.pr
    ? 'Waiting for the setup pull request to be merged on GitHub. Scanning starts after the merge.'
    : 'Waiting for GitHub to register the scan workflow.';
  const finished = current.last_successful_scan?.completed_at;
  return 'Scans automatically on every push to ' + current.policy.branches.join(', ')
    + (finished ? '. Last scan finished ' + when(finished) + '.' : '. No scan has finished yet.');
}

// Short, actionable reasons for the summary list; the full wording stays in Scan details.
const SKIP_HINTS = {
  no_exact_python_pins: 'versions are ranges; pin them with == to scan',
  unsupported_python_options: 'uses requirement options the scanner does not support',
  unsupported_npm_inputs: 'npm inputs the scanner does not support',
  auditor_failed: 'the scanner failed on this run',
};

function LatestResults({ scan }) {
  return <ul className="dependency-results">
    {(scan.components || []).map(component => {
      const files = Object.keys(component.inputs).join(', ');
      const count = component.findings?.length;
      const outcome = component.status === 'skipped' || count == null
        ? <span className="dependency-outcome">Not scanned: {SKIP_HINTS[component.reason] || label(component.reason || component.status).toLowerCase()}</span>
        : count === 0 ? <span className="dependency-outcome is-clean">No known vulnerabilities</span>
          : <span className="dependency-outcome is-vulnerable">{count} vulnerable package{count === 1 ? '' : 's'}</span>;
      return <li key={component.id}><code>{files}</code>{outcome}</li>;
    })}
  </ul>;
}

function WorkflowSettings({ path, current, canManage, onChanged }) {
  const [open, setOpen] = useState(current.status === 'manual_installation_required');
  const [branches, setBranches] = useState('');
  const [schedule, setSchedule] = useState('');
  const [retention, setRetention] = useState(30);
  const [existing, setExisting] = useState('');
  const [manualPr, setManualPr] = useState('');
  const [confirmation, setConfirmation] = useState(null);
  const [copyError, setCopyError] = useState('');
  const [dirty, setDirty] = useState(false);
  const setup = current.policy;
  const initial = useQuery({
    queryKey: ['dependency-evidence-preview', path],
    queryFn: () => apiClient.post(path + '/preview', {}),
    retry: false,
    enabled: open,
  });
  const preview = useMutation({
    mutationFn: () => apiClient.post(path + '/preview', {
      branches: branches.trim() ? branches.split(',').map(value => value.trim()) : null,
      schedule, retention, existing: existing || null,
    }),
    onSuccess: () => setDirty(false),
  });
  const approve = useMutation({
    mutationFn: (request) => apiClient.post(path + '/approve', request),
    onSettled: onChanged,
  });
  const viewed = preview.data || initial.data;
  const error = approve.error || preview.error || (!viewed && initial.error);
  const update = (setter, value) => { setter(value); setDirty(true); approve.reset(); };

  return <details className="dependency-settings" open={open || undefined} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Workflow settings</summary>
    {setup && <p>Current workflow: <code>{setup.path}</code> · {setup.branches.join(', ')}
      {setup.schedule && (' · ' + setup.schedule + ' UTC')} · {setup.retention} days retention</p>}
    {canManage && <div className="form-columns">
      <Input label="Branches, comma separated" value={branches} placeholder={setup?.branches?.join(', ') || 'Default branch'}
        onChange={event => update(setBranches, event.target.value)} />
      <Input label="Optional UTC cron schedule" value={schedule} placeholder={setup?.schedule || '0 4 * * 1'}
        onChange={event => update(setSchedule, event.target.value)} />
      <Input label="Artifact retention in days" type="number" min={1} max={90} value={retention}
        onChange={event => update(setRetention, Number(event.target.value))} />
    </div>}
    {canManage && (viewed?.producers || []).filter(item => item.compatible).length > 1 && <label className="dependency-choice">
      Evidence workflow
      <select value={existing} onChange={event => update(setExisting, event.target.value)}>
        <option value="">Automatic</option>
        {viewed.producers.filter(item => item.compatible)
          .map(item => <option value={item.path} key={item.path}>{item.path}</option>)}
      </select>
    </label>}
    {open && !viewed && !error && <p role="status">Loading workflow preview…</p>}
    {viewed && <>
      {viewed.unsupported?.length > 0 && <ul>{viewed.unsupported.map(item => <li key={item.path}>{item.path}: {item.reason}</li>)}</ul>}
      {viewed.yaml && <details>
        <summary>Workflow YAML <code>{viewed.path}</code></summary>
        <p>{viewed.already_present ? 'Review the existing workflow permissions in the YAML.' : 'Permission: read repository contents only.'}</p>
        <p className="dependency-fingerprint">Fingerprint <code>{viewed.workflow_sha256}</code></p>
        <pre className="dependency-yaml">{viewed.yaml}</pre>
        <Button size="sm" variant="secondary" onClick={async () => {
          try { await navigator.clipboard.writeText(viewed.yaml); setCopyError(''); }
          catch { setCopyError('Clipboard unavailable. Select and copy the YAML above.'); }
        }}>Copy YAML</Button>
      </details>}
      {canManage && viewed.yaml && (!viewed.setup_pr_available || current.status === 'manual_installation_required') && !viewed.already_present && <>
        <p>Open a pull request that adds {viewed.path}, ask a repository owner to merge it, and enter its number.</p>
        <Input label="Setup pull request number" type="number" min={1} value={manualPr} onChange={event => setManualPr(event.target.value)} />
      </>}
      {canManage && viewed.yaml && <div className="dependency-actions">
        {dirty
          ? <Button size="sm" variant="secondary" onClick={() => preview.mutate()} isLoading={preview.isPending}>Preview changes</Button>
          : (!setup || preview.isSuccess) && <Button size="sm" onClick={() => setConfirmation({
            ...viewed.settings,
            existing: viewed.already_present ? viewed.path : null,
            create_pr: !manualPr && viewed.setup_pr_available,
            manual_pr: manualPr ? Number(manualPr) : null,
            revision: viewed.revision,
            workflow_sha256: viewed.workflow_sha256,
          })} disabled={approve.isPending}>{setup ? 'Apply settings' : 'Approve workflow'}</Button>}
      </div>}
    </>}
    {copyError && <p role="alert">{copyError}</p>}
    {error && <p role="alert">{error.response?.data?.detail || error.message || 'The workflow preview is unavailable.'}</p>}
    {confirmation && <ConfirmDialog isOpen title="Apply this dependency workflow?"
      message="Samanvaya will use this workflow fingerprint and branch policy. A new workflow is added through a pull request that a repository owner merges on GitHub."
      confirmLabel="Apply workflow" onClose={() => setConfirmation(null)} onConfirm={() => {
        approve.mutate(confirmation);
        setConfirmation(null);
      }} />}
  </details>;
}

export function DependencyEvidenceSettings({ projectId, canManage }) {
  const session = useSessionScope();
  const path = '/github/projects/' + encodeURIComponent(projectId) + '/dependency-evidence';
  const status = useQuery({
    queryKey: ['dependency-evidence', session, projectId],
    queryFn: () => apiClient.get(path),
    retry: false,
    refetchInterval: 30_000,
  });
  const setupNow = useMutation({
    mutationFn: async () => {
      const preview = await apiClient.post(path + '/preview', {});
      return apiClient.post(path + '/approve', { ...preview.settings, existing: null, create_pr: true, manual_pr: null,
        revision: preview.revision, workflow_sha256: preview.workflow_sha256 });
    },
    onSettled: () => status.refetch(),
  });
  const sync = useMutation({
    mutationFn: () => apiClient.post(path + '/sync'),
    onSettled: () => status.refetch(),
  });
  const current = status.data;
  const latest = current?.recent_scans?.[0];
  const error = setupNow.error || sync.error || status.error;

  return <Card title="Dependency scan" style={{ marginBottom: '1.5rem' }}>
    {!current && !error && <p role="status">Loading dependency scan…</p>}
    {current && <p role="status"><strong>{label(current.status)}.</strong> {headline(current)}</p>}
    {current?.policy?.pr && WAITING.has(current.status) &&
      <p><a href={'https://github.com/' + current.repository + '/pull/' + current.policy.pr}>Open setup pull request #{current.policy.pr} on GitHub</a></p>}
    {current?.error && <p role="alert">Last synchronization failed: {current.error.replaceAll('_', ' ')}
      {current.retry_at && ('. Retrying automatically after ' + when(current.retry_at))}.</p>}
    {canManage && current && !current.policy && current.status !== 'unsupported_dependency_format' &&
      <Button size="sm" onClick={() => setupNow.mutate()} isLoading={setupNow.isPending}>Set up dependency scan</Button>}
    {canManage && current?.error && <Button size="sm" variant="secondary" onClick={() => sync.mutate()} isLoading={sync.isPending}>Retry now</Button>}
    {latest && <LatestResults scan={latest} />}
    {current?.recent_scans?.length > 0 && <details className="dependency-more">
      <summary>Scan details ({current.recent_scans.length})</summary>
      {current.recent_scans.map(scan => <ScanDetails key={scan.workflow_run_id} scan={scan} repository={current.repository} />)}
    </details>}
    {current && (canManage || current.policy) &&
      <WorkflowSettings key={current.policy?.identity || 'none'} path={path} current={current} canManage={canManage} onChanged={() => status.refetch()} />}
    {error && <p role="alert">{error.response?.data?.detail || error.message || 'The dependency scan status is unavailable.'}</p>}
  </Card>;
}
