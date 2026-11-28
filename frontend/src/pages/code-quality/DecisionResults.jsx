import React from 'react';

const LIMIT = 50;
const text = value => { const s = String(value); return s.length > 300 ? s.slice(0, 300) + '…' : s; };

/** Evidence as labelled fields: bounded depth, items and text, never a raw JSON dump. */
export function EvidenceFields({ value, depth = 0 }) {
  if (value === null || value === undefined || value === '') return <span>Not recorded</span>;
  if (typeof value !== 'object') return <span>{text(value)}</span>;
  if (depth >= 4) return <span>Nested evidence omitted</span>;
  const entries = Array.isArray(value) ? value.map((item, i) => [String(i + 1), item]) : Object.entries(value);
  if (!entries.length) return <span>None</span>;
  return <dl className="evidence-fields">{entries.slice(0, LIMIT).map(([key, item]) => <React.Fragment key={key}>
    <dt>{key.replaceAll('_', ' ')}</dt><dd><EvidenceFields value={item} depth={depth + 1} /></dd></React.Fragment>)}
    {entries.length > LIMIT && <><dt>More</dt><dd>{entries.length - LIMIT} further entries not shown</dd></>}</dl>;
}

export function DecisionResults({ decision, revisions = [] }) {
  if (!decision) return null;
  return <section aria-label="Deterministic decision">
    <h4>Deterministic decision: {decision.task_suitability.status}</h4>
    <p>Engine: {decision.engine_version} · Policy: {decision.policy_id} v{decision.policy_version} · Revision: {decision.revision_number} ({decision.revision_id})</p>
    <p>Task eligibility is evaluated against established requirements. Dataset winners establish no global optimum or untested correctness.</p>
    <p>Eligible for all required datasets: {decision.task_suitability.eligible_candidates.join(', ') || 'None verified'}</p>
    {decision.candidates.map((candidate) => <div key={candidate.candidate}>
      <h5>{candidate.candidate}: {candidate.task_eligibility}</h5>
      <p>Tested correctness: {candidate.correctness}</p>
      {candidate.missing_required_dataset_ids.length > 0 && <p>Missing required datasets: {candidate.missing_required_dataset_ids.join(', ')}</p>}
      <ul>{candidate.datasets.map((dataset) => <li key={dataset.dataset_id}>
        {dataset.dataset_id}: eligibility {dataset.eligibility}; correctness {dataset.correctness}.
        {' '}Timing {dataset.timing.status}: count {dataset.timing.count}, median {dataset.timing.median ?? 'unavailable'} s,
        min {dataset.timing.minimum ?? 'unavailable'} s, max {dataset.timing.maximum ?? 'unavailable'} s,
        variability (range/median) {dataset.timing.variability_ratio ?? 'unavailable'}.
        {' '}Memory {dataset.memory.status}: {dataset.memory.bytes ?? 'unavailable'} bytes ({dataset.memory.metric || 'metric unavailable'}).
        <p>Evidence: {dataset.evidence_reference}</p>
      </li>)}</ul>
      <ul aria-label={`Constraint evaluations for ${candidate.candidate}`}>{candidate.constraint_evaluations.map((check, i) => <li key={i}>
        {check.constraint_id}: {check.status} · {check.classification} · Scope: {check.dataset_id ?? 'required dataset set'} · Source: {check.source_reference}
        <details><summary>Constraint evidence</summary>
          <EvidenceFields value={check} />
        </details>
      </li>)}</ul>
    </div>)}
    <h5>Dataset comparisons</h5>
    <ul>{decision.dataset_comparisons.map((comparison) => <li key={comparison.dataset_id}>
      {comparison.dataset_id}: {comparison.status} · Dataset winner: {comparison.winner || 'Not established'}
      <p>{comparison.reason}</p>
    </li>)}</ul>
    <h5>Unknown requirements</h5>
    <p>Unknown thresholds do not imply failure or establish compliance.</p>
    <ul>{decision.unknown_requirements.map((requirement) => <li key={requirement.id}>{requirement.id}: {requirement.description}</li>)}</ul>
    <h5>Missing measurements</h5>
    <ul>{decision.missing_evidence.map((item, i) => <li key={i}>{item.candidate} / {item.dataset_id}: {item.measurement} {item.status} · {item.evidence_reference || 'No measured case'}</li>)}</ul>
    <h5>Unverified requirements</h5>
    <ul>{(decision.unverified_requirements || []).map((item, i) => <li key={i}>{item.candidate} / {item.dataset_id ?? 'required dataset set'}: {item.constraint_id} · {item.metric || item.type} · {item.status}</li>)}</ul>
    <ul>{decision.limitations.map((limitation, i) => <li key={i}>{limitation}</li>)}</ul>
    <details>
      <summary>Policy, provenance, fingerprints and preserved revisions ({revisions.length})</summary>
      <EvidenceFields value={{ policy: decision.policy_snapshot, identities: decision.identities,
        policy_fingerprint: decision.policy_fingerprint, provenance: decision.provenance, revisions }} />
    </details>
  </section>;
}
