import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { FeedbackPage } from './FeedbackPage';
import { RoleGuard } from '../../auth/RoleGuard';
import { performanceApi } from '../../api/performance.api';
import { feedbackApi } from '../../api/feedback.api';
import { useAuthStore } from '../../store/useAuthStore';
import { assignment, mockScoringApi, renderScoring } from '../../test/scoringFixtures';
import { quarterLabels } from '../../components/performance/FeedbackAssignments';

beforeEach(mockScoringApi);

it.each(['DEVELOPER', 'LEAD', 'PM', 'QA', 'DEVOPS'])('opens an assigned reviewer inbox for %s', async (role) => {
  renderScoring(<RoleGuard page="feedback"><FeedbackPage /></RoleGuard>, { role, path: '/feedback?target=OTHER' });
  expect(await screen.findByText(/No active assigned reviews/)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Submit feedback' })).toBeNull();
  // Only Leads and PMs can request feedback.
  expect(Boolean(screen.queryByText('Request feedback', { selector: 'h3, h2, div' }))).toBe(['LEAD', 'PM'].includes(role));
});

it('submits 1-5 ratings and "not observed" for the selected assignment', async () => {
  performanceApi.getAssignments.mockResolvedValue([assignment]);
  renderScoring(<FeedbackPage />, { role: 'QA', path: '/feedback' });
  fireEvent.change(await screen.findByLabelText('Assigned review'), { target: { value: assignment.id } });
  fireEvent.click(await screen.findByRole('button', { name: 'Submit feedback' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(/every dimension/);
  expect(performanceApi.submitFeedback).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('communication'), { target: { value: '4' } });
  fireEvent.change(screen.getByLabelText('collaboration'), { target: { value: 'NONE' } });
  fireEvent.change(screen.getByLabelText('Comment on communication (optional)'), { target: { value: ' Clear handovers. ' } });
  fireEvent.click(screen.getByRole('button', { name: 'Submit feedback' }));
  expect(await screen.findByText('Feedback saved.')).toBeVisible();
  expect(performanceApi.submitFeedback).toHaveBeenCalledWith(assignment.id, { summary: '', ratings: [
    { dimension: 'communication', rating: 4, comment: 'Clear handovers.' },
    { dimension: 'collaboration', rating: null, comment: '' }] });
});

it('lets a Lead request feedback for an engineer on their project and cancel it', async () => {
  performanceApi.getEligibleReviewers.mockResolvedValue([{ employee_id: 'Q', name: 'Employee Q', role: 'QA' }]);
  performanceApi.getFeedbackRequests.mockResolvedValue([{ id: 'F1', reviewer_name: 'Employee Q', reviewer_role: 'QA',
    status: 'SUBMITTED', review_score: 80, review: { summary: 'Solid quarter.' } }]);
  renderScoring(<FeedbackPage />, { role: 'LEAD', id: 'L2', path: '/feedback' });
  const engineer = await screen.findByLabelText('Engineer');
  await waitFor(() => expect([...engineer.options].map((o) => o.value)).toEqual(['', 'D', 'Q', 'V', 'L']));
  fireEvent.change(engineer, { target: { value: 'D' } });
  expect(await screen.findByText(/submitted · 80 \/ 100/)).toBeVisible();
  await waitFor(() => expect(performanceApi.getEligibleReviewers).toHaveBeenCalledWith('D'));
  const reviewer = screen.getByLabelText('Reviewer');
  await waitFor(() => expect([...reviewer.options].map((o) => o.value)).toEqual(['', 'Q']));
  fireEvent.change(reviewer, { target: { value: 'Q' } });
  fireEvent.click(screen.getByRole('button', { name: 'Request feedback' }));
  await waitFor(() => expect(performanceApi.requestFeedback).toHaveBeenCalledWith(
    expect.objectContaining({ employee_id: 'D', reviewer_id: 'Q', period: expect.stringMatching(/^\d{4}-Q[1-4]$/) }), expect.anything()));
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(performanceApi.cancelFeedbackRequest).toHaveBeenCalledWith('F1', expect.anything()));
});

it('keeps confidential historical cases read-only for the HR author', async () => {
  const lookup = vi.spyOn(feedbackApi, 'getHRAssessment').mockResolvedValue({
    status: 'draft', general_comments: 'Original private note.', dimensions: {
      professional_conduct: { rating: 2, evidence_description: 'Historical log entry.' },
    },
  });
  renderScoring(<FeedbackPage />, { role: 'HR', id: 'H', path: '/feedback' });
  fireEvent.click(screen.getByRole('button', { name: 'Open case history' }));
  const subject = await screen.findByLabelText('Historical case employee');
  expect(lookup).not.toHaveBeenCalled();
  expect([...subject.options].map((option) => option.value)).toEqual(['', 'D', 'Q', 'V', 'L']);
  fireEvent.change(subject, { target: { value: 'D' } });
  expect(await screen.findByText('Historical log entry.')).toBeVisible();
  expect(lookup).toHaveBeenCalledWith('D');
  expect(screen.getByText('Historical rating · 2/4')).toBeVisible();
  expect(screen.getByText('Original private note.')).toBeVisible();
  expect(screen.queryByRole('textbox')).toBeNull();
});

it('provides executive history without offering a numerical review or private HR cases', () => {
  renderScoring(<FeedbackPage />, { role: 'CEO', path: '/feedback' });
  expect(screen.getByRole('link', { name: 'View assessment history' })).toHaveAttribute('href', '/performance/assessments');
  expect(screen.queryByRole('button', { name: 'Open case history' })).toBeNull();
  expect(performanceApi.getAssignments).not.toHaveBeenCalled();
});

it('reloads assignments when the same employee changes organizations', async () => {
  performanceApi.getAssignments.mockResolvedValue([assignment]);
  renderScoring(<FeedbackPage />, { id: 'R', path: '/feedback' });
  await screen.findByLabelText('Assigned review');
  act(() => useAuthStore.setState({ user: { ...useAuthStore.getState().user, org_id: 'another' } }));
  await waitFor(() => expect(performanceApi.getAssignments).toHaveBeenCalledTimes(2));
});

it('lets HR open a workplace feedback form for any engineer without a request', async () => {
  const hrAssignment = { ...assignment, id: 'HR-1', reviewer_role: 'HR', dimensions: ['professional_conduct'], assigned_by_name: 'Demo HR' };
  performanceApi.startHRFeedback.mockResolvedValue(hrAssignment);
  renderScoring(<FeedbackPage />, { role: 'HR', id: 'H', path: '/feedback' });
  expect(await screen.findByText(/No workplace feedback started yet/)).toBeVisible();
  const employee = screen.getByLabelText('Employee');
  await waitFor(() => expect([...employee.options].map((o) => o.value)).toEqual(['', 'D', 'Q', 'V', 'L']));
  fireEvent.change(employee, { target: { value: 'D' } });
  performanceApi.getAssignments.mockResolvedValue([hrAssignment]);
  fireEvent.click(screen.getByRole('button', { name: 'Open feedback form' }));
  await waitFor(() => expect(performanceApi.startHRFeedback).toHaveBeenCalledWith(
    expect.objectContaining({ employee_id: 'D' }), expect.anything()));
  expect(await screen.findByLabelText('professional conduct')).toBeVisible();
});

it('shows when feedback was submitted and locks it once final', async () => {
  const submitted = { ...assignment, status: 'SUBMITTED', editable: false, locks_at: '2026-07-03T10:00:00Z',
    review: { first_submitted_at: '2026-07-02T10:00:00Z', submitted_at: '2026-07-02T10:00:00Z', revision: 1,
      ratings: [{ dimension: 'communication', rating: 4, comment: '' }, { dimension: 'collaboration', rating: null, comment: '' }] } };
  performanceApi.getAssignments.mockResolvedValue([submitted]);
  renderScoring(<FeedbackPage />, { role: 'QA', path: '/feedback' });
  const select = await screen.findByLabelText('Assigned review');
  expect(select.options[1].textContent).toMatch(/submitted .*final/);
  fireEvent.change(select, { target: { value: submitted.id } });
  expect(await screen.findByText(/Status: submitted .*final/)).toBeVisible();
  expect(screen.getByLabelText('communication')).toBeDisabled();
  expect(screen.queryByRole('button', { name: /feedback$/ })).toBeNull();
});

it('tells HR the employee already has their feedback before reopening it', async () => {
  const mine = { ...assignment, id: 'HR-1', reviewer_role: 'HR', dimensions: ['professional_conduct'], status: 'SUBMITTED',
    editable: true, locks_at: '2099-01-01T00:00:00Z', period: quarterLabels()[0],
    review: { submitted_at: '2026-07-02T10:00:00Z', revision: 1, ratings: [{ dimension: 'professional_conduct', rating: 3, comment: '' }] } };
  performanceApi.getAssignments.mockResolvedValue([mine]);
  renderScoring(<FeedbackPage />, { role: 'HR', id: 'H', path: '/feedback' });
  const employee = await screen.findByLabelText('Employee');
  await waitFor(() => expect(employee.options.length).toBeGreaterThan(1));
  fireEvent.change(employee, { target: { value: 'D' } });
  expect(screen.getByText(/Your feedback for this employee and quarter: submitted .*can be corrected until/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'View submitted feedback' }));
  expect(await screen.findByRole('button', { name: 'Correct feedback' })).toBeVisible();
  expect(performanceApi.startHRFeedback).not.toHaveBeenCalled();
});
