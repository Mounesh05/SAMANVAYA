import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { performanceApi } from '../../api/performance.api';
import { employeesApi } from '../../api/employees.api';
import { useAuthStore } from '../../store/useAuthStore';
import { useSessionScope } from '../../store/useSessionScope';
import { Card } from '../common/Card';
import { Button } from '../common/Button';
import { Select } from '../common/Select';
import { Textarea } from '../common/Textarea';
import { requestError } from '../../utils/performanceScoring';
import './scoring.css';

const SUBJECT_ROLES = ['DEVELOPER', 'LEAD', 'QA', 'DEVOPS'];
const label = (dimension) => dimension.replaceAll('_', ' ');
const when = (value) => new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });

/** Plain-language state of one assignment: pending, correctable until X, or final. */
export function feedbackStatus(a) {
  if (!a.review) return 'not submitted yet';
  const submitted = `submitted ${when(a.review.first_submitted_at || a.review.submitted_at)}`;
  return a.editable ? `${submitted}, can be corrected until ${when(a.locks_at)}` : `${submitted}, final`;
}

export function quarterLabels(date = new Date()) {
  const year = date.getFullYear();
  const quarter = Math.floor(date.getMonth() / 3) + 1;
  return [`${year}-Q${quarter}`, quarter === 1 ? `${year - 1}-Q4` : `${year}-Q${quarter - 1}`];
}

/** Reviews assigned to the signed-in user: rate each dimension 1-5 or mark it not observed. */
export function FeedbackInbox({ hrForm = false }) {
  const user = useAuthStore((s) => s.user);
  const scope = useSessionScope();
  const client = useQueryClient();
  const [selected, setSelected] = useState('');
  const assignments = useQuery({ queryKey: ['my-feedback-assignments', scope], queryFn: () => performanceApi.getAssignments(),
    enabled: Boolean(user), retry: false });
  const current = assignments.data?.find((a) => a.id === selected);
  const opened = async (row) => {
    await client.invalidateQueries({ queryKey: ['my-feedback-assignments'] });
    setSelected(row.id);
  };
  return <Card title={hrForm ? 'Workplace feedback' : 'Feedback requested from you'} className="scoring-stack">
    {hrForm && <HRFeedbackStarter onOpened={opened} existing={assignments.data || []} />}
    {assignments.isPending ? <p role="status">Loading your assignments…</p> : assignments.isError ?
      <div role="alert"><p>{requestError(assignments.error)}</p><Button onClick={() => assignments.refetch()}>Retry</Button></div> :
      !assignments.data?.length ? <p>{hrForm ? 'No workplace feedback started yet. Choose an employee above to open a form.'
        : 'No active assigned reviews. A Lead or PM will request your feedback when it is needed.'}</p> : <>
        <Select label="Assigned review" value={selected} onChange={(e) => setSelected(e.target.value)}
          options={assignments.data.map((a) => ({ value: a.id,
            label: `${a.employee_name} · ${a.period} · ${feedbackStatus(a)}` }))} />
        {current && <ReviewForm key={`${current.id}:${current.review?.revision || 0}`} assignment={current} />}
      </>}
  </Card>;
}

function HRFeedbackStarter({ onOpened, existing }) {
  const scope = useSessionScope();
  const periods = quarterLabels();
  const [employeeId, setEmployeeId] = useState('');
  const [period, setPeriod] = useState(periods[0]);
  const people = useQuery({ queryKey: ['hr-feedback-people', scope], queryFn: () => employeesApi.list(), retry: false });
  const subjects = (people.data || []).filter((p) => SUBJECT_ROLES.includes(p.role?.toUpperCase()));
  const start = useMutation({ mutationFn: performanceApi.startHRFeedback, onSuccess: onOpened });
  // Tell HR up front whether this employee already has their feedback for the quarter.
  const already = existing.find((a) => a.employee_id === employeeId && a.period === period);
  return <div className="scoring-stack">
    <Select label="Employee" value={employeeId} onChange={(e) => setEmployeeId(e.target.value)} placeholder="Choose an employee"
      options={subjects.map((p) => ({ value: p.employee_id, label: `${p.name} (${p.role})` }))} />
    <Select label="Feedback quarter" value={period} onChange={(e) => setPeriod(e.target.value)} options={periods.map((p) => ({ value: p, label: p }))} />
    {already && <p role="status">Your feedback for this employee and quarter: {feedbackStatus(already)}.</p>}
    <div className="scoring-actions"><Button disabled={!employeeId} isLoading={start.isPending}
      onClick={() => (already ? onOpened(already) : start.mutate({ employee_id: employeeId, period }))}>
      {!already ? 'Open feedback form' : already.review ? 'View submitted feedback' : 'Continue feedback form'}</Button></div>
    {start.isError && <p role="alert" className="scoring-error">{requestError(start.error)}</p>}
  </div>;
}

function ReviewForm({ assignment }) {
  const client = useQueryClient();
  const previous = Object.fromEntries((assignment.review?.ratings || []).map((r) => [r.dimension, r]));
  const [ratings, setRatings] = useState(assignment.dimensions.map((dimension) => ({ dimension,
    rating: previous[dimension]?.rating ?? '', comment: previous[dimension]?.comment || '' })));
  const [summary, setSummary] = useState(assignment.review?.summary || '');
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);
  const mutation = useMutation({ mutationFn: (body) => performanceApi.submitFeedback(assignment.id, body),
    onSuccess: async () => { setSaved(true); await client.invalidateQueries({ queryKey: ['my-feedback-assignments'] }); },
    onError: (e) => setError(requestError(e)) });
  const change = (index, fields) => { setSaved(false); setRatings(ratings.map((r, i) => (i === index ? { ...r, ...fields } : r))); };
  function save(event) {
    event.preventDefault();
    if (ratings.some((r) => r.rating === '')) { setError('Choose a rating or "Not observed" for every dimension.'); return; }
    if (ratings.every((r) => r.rating === 'NONE')) { setError('Rate at least one dimension you observed.'); return; }
    setError('');
    mutation.mutate({ summary: summary.trim(), ratings: ratings.map((r) => ({ dimension: r.dimension,
      rating: r.rating === 'NONE' ? null : Number(r.rating), comment: r.comment.trim() })) });
  }
  const options = [{ value: 'NONE', label: 'Not observed' },
    ...[5, 4, 3, 2, 1].map((n) => ({ value: String(n), label: `${n} · ${['', 'Needs significant improvement', 'Below expectations', 'Meets expectations', 'Exceeds expectations', 'Outstanding'][n]}` }))];
  return <form noValidate onSubmit={save} className="scoring-stack">
    <p className="scoring-help">Feedback for {assignment.employee_name} ({assignment.period}), requested by {assignment.assigned_by_name}.
      Your ratings make up the reviewer part (10 of 100 points) of their contribution credit.</p>
    <p role="status" className="scoring-help">Status: {feedbackStatus(assignment)}.{assignment.review && assignment.editable
      ? ' Check it carefully: after that time it cannot be changed.' : ''}{!assignment.review
      ? ' After you submit, you have 24 hours to correct it; then it is final.' : ''}</p>
    <fieldset disabled={mutation.isPending || !assignment.editable} className="scoring-stack"><legend>Ratings</legend>
      {ratings.map((r, i) => <div className="scoring-stack" key={r.dimension}>
        <Select label={label(r.dimension)} value={r.rating === null ? 'NONE' : String(r.rating)} placeholder="Choose a rating"
          onChange={(e) => change(i, { rating: e.target.value })} options={options} />
        <Textarea label={`Comment on ${label(r.dimension)} (optional)`} maxLength={2000} value={r.comment}
          onChange={(e) => change(i, { comment: e.target.value })} />
      </div>)}
      <Textarea label="Overall comments (optional)" maxLength={4000} value={summary}
        onChange={(e) => { setSaved(false); setSummary(e.target.value); }} />
    </fieldset>
    {error && <p role="alert" className="scoring-error">{error}</p>}
    {saved && <p role="status">Feedback saved.</p>}
    {assignment.editable && <div className="scoring-actions"><Button type="submit" isLoading={mutation.isPending}>
      {assignment.review ? 'Correct feedback' : 'Submit feedback'}</Button></div>}
  </form>;
}

/** Lead/PM view: ask colleagues for feedback on an engineer they share a project with. */
export function FeedbackRequests() {
  const user = useAuthStore((s) => s.user);
  const scope = useSessionScope();
  const client = useQueryClient();
  const periods = quarterLabels();
  const [period, setPeriod] = useState(periods[0]);
  const [employeeId, setEmployeeId] = useState('');
  const [reviewerId, setReviewerId] = useState('');
  const [error, setError] = useState('');
  const people = useQuery({ queryKey: ['feedback-people', scope], queryFn: () => employeesApi.list(), retry: false });
  const sharesProject = (person) => (person.project_ids || []).some((p) => (user?.project_ids || []).includes(p))
    || Boolean(person.team_id && person.team_id === user?.team_id);
  const all = people.data || [];
  const subjects = all.filter((p) => SUBJECT_ROLES.includes(p.role?.toUpperCase()) && p.employee_id !== user?.employee_id && sharesProject(p));
  // Same rules as the server (shares a project with the engineer, or HR who assesses), so no doomed choices.
  const eligible = useQuery({ queryKey: ['feedback-reviewers', scope, employeeId],
    queryFn: () => performanceApi.getEligibleReviewers(employeeId), enabled: Boolean(employeeId), retry: false });
  const reviewers = eligible.data || [];
  const requestsKey = ['feedback-requests', scope, employeeId, period];
  const requests = useQuery({ queryKey: requestsKey, queryFn: () => performanceApi.getFeedbackRequests(employeeId, period),
    enabled: Boolean(employeeId), retry: false });
  const refresh = () => client.invalidateQueries({ queryKey: ['feedback-requests'] });
  const create = useMutation({ mutationFn: performanceApi.requestFeedback,
    onSuccess: () => { setReviewerId(''); setError(''); refresh(); }, onError: (e) => setError(requestError(e)) });
  const cancel = useMutation({ mutationFn: performanceApi.cancelFeedbackRequest, onSuccess: refresh,
    onError: (e) => setError(requestError(e)) });
  return <Card title="Request feedback" subtitle="Ask colleagues who work with an engineer to rate them for a quarter." className="scoring-stack">
    {people.isError ? <p role="alert">{requestError(people.error)}</p> : <>
      <Select label="Engineer" value={employeeId} onChange={(e) => { setEmployeeId(e.target.value); setReviewerId(''); }}
        options={subjects.map((p) => ({ value: p.employee_id, label: `${p.name} (${p.role})` }))} placeholder="Choose an engineer" />
      <Select label="Quarter" value={period} onChange={(e) => setPeriod(e.target.value)} options={periods.map((p) => ({ value: p, label: p }))} />
      {employeeId && <>
        <Select label="Reviewer" value={reviewerId} onChange={(e) => setReviewerId(e.target.value)} placeholder="Choose a reviewer"
          options={reviewers.map((p) => ({ value: p.employee_id, label: `${p.name} (${p.role})` }))} />
        <div className="scoring-actions"><Button disabled={!reviewerId} isLoading={create.isPending}
          onClick={() => create.mutate({ employee_id: employeeId, reviewer_id: reviewerId, period })}>Request feedback</Button></div>
        {requests.isPending ? <p role="status">Loading requests…</p> : requests.isError ? <p role="alert">{requestError(requests.error)}</p> :
          !requests.data?.length ? <p>No feedback requested for this quarter yet.</p> :
          <ul className="scoring-stack" aria-label="Feedback requests">{requests.data.map((r) => <li key={r.id}>
            <strong>{r.reviewer_name}</strong> ({r.reviewer_role}) · {r.status === 'SUBMITTED'
              ? `submitted · ${r.review_score != null ? `${r.review_score.toFixed(0)} / 100` : 'not observed'}` : 'pending'}
            {r.review?.summary && <p className="scoring-help">“{r.review.summary}”</p>}
            {' '}<Button variant="secondary" size="sm" isLoading={cancel.isPending && cancel.variables === r.id}
              onClick={() => cancel.mutate(r.id)}>Cancel</Button>
          </li>)}</ul>}
      </>}
    </>}
    {error && <p role="alert" className="scoring-error">{error}</p>}
  </Card>;
}
