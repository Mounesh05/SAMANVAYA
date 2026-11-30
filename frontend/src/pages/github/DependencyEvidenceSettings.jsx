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

export function DependencyEvidenceSettings({ projectId, canManage }) {
  const session = useSessionScope();
  const path = '/github/projects/' + encodeURIComponent(projectId) + '/dependency-evidence';
  const [branches, setBranches] = useState('');
  const [schedule, setSchedule] = useState('');
  const [retention, setRetention] = useState(30);
  const [existing, setExisting] = useState('');
  const [manualPr, setManualPr] = useState('');
  const [confirmation, setConfirmation] = useState(null);
  const [copyError, setCopyError] = useState('');
  const [dirty, setDirty] = useState(false);
  const status = useQuery({
    queryKey: ['dependency-evidence', session, projectId],
    queryFn: () => apiClient.get(path),
    retry: false,
    refetchInterval: 30_000,
  });
  const automatic = useQuery({
    queryKey: ['dependency-evidence-preview', session, projectId],
    queryFn: () => apiClient.post(path + '/preview', {}),
    retry: false,
    enabled: Boolean(status.data && !status.data.policy),
  });
  const preview = useMutation({
    mutationFn: () => apiClient.post(path + '/preview', {
      branches: branches.trim() ? branches.split(',').map(value => value.trim()) : null,
      schedule, retention, existing: existing || null,
    }),
    onSuccess: () => setDirty(false),
  });
  const viewed = preview.data || automatic.data;
  const approve = useMutation({
    mutationFn: (request) => apiClient.post(path + '/approve', request),
    onSettled: () => status.refetch(),
  });
  const sync = useMutation({
    mutationFn: () => apiClient.post(path + '/sync'),
    onSettled: () => status.refetch(),
  });
  const current = status.data;
  const last = current?.last_successful_scan;
  const setup = current?.policy;
  const error = approve.error || sync.error || preview.error || (!viewed && automatic.error) || status.error;
  const busy = preview.isPending || approve.isPending || sync.isPending;
  const update = (setter, value) => {
    setter(value);
    setDirty(true);
    approve.reset();
  };
  const review = () => setConfirmation({
    ...viewed.settings,
    existing: viewed.already_present ? viewed.path : null,
    create_pr: !manualPr && viewed.setup_pr_available,
    manual_pr: manualPr ? Number(manualPr) : null,
    revision: viewed.revision,
    workflow_sha256: viewed.workflow_sha256,
  });

  return <Card title="Dependency evidence" style={{ marginBottom: '1.5rem' }}>
    {!current && !error && <p role="status">Loading dependency evidence…</p>}
    {current && <p role="status">{label(current.status)}
      {current.installation_status === 'installed' && current.status !== 'installed' && ' · Workflow installed'}
      {current.last_sync_at && (' · Last synchronized ' + new Date(current.last_sync_at).toLocaleString())}
    </p>}
    {setup && <p>Trusted policy: {setup.path} · {setup.branches.join(', ')}
      {setup.schedule && (' · ' + setup.schedule + ' UTC')} · {setup.retention} days retention</p>}
    {setup?.pr && <p><a href={'https://github.com/' + current.repository + '/pull/' + setup.pr}>Review setup PR #{setup.pr}</a></p>}
    {current?.retry_at && <p>Retry after {new Date(current.retry_at).toLocaleString()}.</p>}
    {current?.error && <p>{current.error.replaceAll('_', ' ')}</p>}
    {last && <p>Last evidence collected {new Date(last.completed_at).toLocaleString()} · Run {last.workflow_run_id}
      {' · '}<code>{last.revision}</code></p>}
    {canManage && <Button size="sm" onClick={() => sync.mutate()} disabled={busy} isLoading={sync.isPending}>
      {current?.error ? 'Retry synchronization' : 'Synchronize evidence'}
    </Button>}
    {(current?.recent_scans || []).map(scan => <ScanDetails key={scan.workflow_run_id} scan={scan} repository={current.repository} />)}
    <details open={!setup || undefined}>
      <summary>{setup ? 'Review workflow configuration or reapprove' : 'Review dependency workflow'}</summary>
      <div className="form-columns">
        <Input label="Branches, comma separated" value={branches} placeholder={setup?.branches?.join(', ') || 'Default branch'}
          onChange={event => update(setBranches, event.target.value)} />
        <Input label="Optional UTC cron schedule" value={schedule} placeholder={setup?.schedule || '0 4 * * 1'}
          onChange={event => update(setSchedule, event.target.value)} />
        <Input label="Artifact retention in days" type="number" min={1} max={90} value={retention}
          onChange={event => update(setRetention, Number(event.target.value))} />
        <label>Evidence workflow
          <select value={existing} onChange={event => update(setExisting, event.target.value)}>
            <option value="">Automatic</option>
            {(viewed?.producers || []).filter(item => item.compatible)
              .map(item => <option value={item.path} key={item.path}>{item.path}</option>)}
          </select>
        </label>
      </div>
      <Button size="sm" onClick={() => preview.mutate()} isLoading={preview.isPending}>Refresh workflow preview</Button>
      {viewed && <div>
        <p>{viewed.repository} · <code>{viewed.revision}</code> · {viewed.settings.branches.join(', ')}</p>
        {viewed.components?.length > 0 && <ul>{viewed.components.map(component =>
          <li key={component.id}>{component.tool} · {scopes[component.scope]} · {Object.keys(component.inputs).join(', ')}</li>
        )}</ul>}
        {viewed.unsupported?.length > 0 && <ul>{viewed.unsupported.map(item =>
          <li key={item.path}>{item.path}: {item.reason}</li>
        )}</ul>}
        {viewed.producers?.length > 0 && <p>Detected workflows: {viewed.producers.map(item =>
          item.path + (item.compatible ? ' (compatible)' : '')).join(', ')}</p>}
        {viewed.yaml && <>
          <p>Workflow SHA-256 <code>{viewed.workflow_sha256}</code></p>
          <p>{viewed.already_present ? 'Review the existing workflow permissions in the YAML.' : 'Workflow permission: Contents read.'}
            {' '}Trusted evidence events: {viewed.trusted_events.join(', ')}.</p>
          <details><summary>{viewed.path}</summary><pre style={{ maxHeight: 360, overflow: 'auto' }}>{viewed.yaml}</pre></details>
          <Button size="sm" onClick={async () => {
            try { await navigator.clipboard.writeText(viewed.yaml); setCopyError(''); }
            catch { setCopyError('Clipboard unavailable. Select and copy the YAML from the preview.'); }
          }}>Copy workflow YAML</Button>
          {(!viewed.setup_pr_available || current?.status === 'manual_installation_required') && !viewed.already_present &&
            <p>Open a GitHub pull request to add {viewed.path} on a new branch. Ask a repository owner to review it and enter its number here.</p>}
          {canManage && <Input label="Manual setup PR number (optional)" type="number" min={1}
            value={manualPr} onChange={event => setManualPr(event.target.value)} />}
          {canManage && !dirty && !preview.isError && <Button size="sm" onClick={review} disabled={busy}>
            {setup ? 'Reapprove reviewed workflow' : 'Approve reviewed workflow'}
          </Button>}
        </>}
      </div>}
    </details>
    {copyError && <p role="alert">{copyError}</p>}
    {error && <p role="alert">{error.response?.data?.detail || error.message || 'Dependency evidence is unavailable.'}</p>}
    {confirmation && <ConfirmDialog isOpen title="Approve dependency evidence workflow?"
      message="Approve the reviewed workflow fingerprint and branch policy. Repository-owner approval is verified on GitHub for a new installation."
      confirmLabel="Approve workflow" onClose={() => setConfirmation(null)} onConfirm={() => {
        approve.mutate(confirmation);
        setConfirmation(null);
      }} />}
  </Card>;
}
