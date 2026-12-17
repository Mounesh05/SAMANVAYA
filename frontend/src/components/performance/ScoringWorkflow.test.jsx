import React from 'react';
import { beforeEach, describe, expect, it } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { performanceApi } from '../../api/performance.api';
import { AssessmentHistory } from './AssessmentHistory';
import { mockScoringApi, renderScoring } from '../../test/scoringFixtures';

beforeEach(mockScoringApi);


describe('scoped scoring workflow', () => {
  it('separates current disputed status from an earlier approval and replays only explicit approved revisions', async () => {
    performanceApi.getAssessments.mockResolvedValue([{ assessment_id: 'A1', state: 'DISPUTED', can_appeal: false }]);
    performanceApi.getAssessmentHistory.mockResolvedValue({ current: { state: 'DISPUTED', digest: 'a'.repeat(64) }, history: [
      { event_id: 'E1', revision: 1, state: 'APPROVED', approved_score: 85.4 }, { event_id: 'E2', revision: 2, state: 'DISPUTED', approved_score: null }] });
    renderScoring(<AssessmentHistory employeeId="D" />);
    expect(await screen.findByText('Disputed — review pending')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Replay revision 1' }));
    expect(await screen.findByRole('status')).toHaveTextContent(/reproduced/);
    expect(performanceApi.replayAssessment).toHaveBeenCalledWith('A1', 1);
    expect(screen.queryByRole('button', { name: 'Replay revision 2' })).not.toBeInTheDocument();
  });
  it('preserves a factual challenge on server failure and uses the original expected revision', async () => {
    performanceApi.getAssessments.mockResolvedValue([{ assessment_id: 'A1', state: 'DRAFT', can_appeal: true }]);
    performanceApi.getAssessmentHistory.mockResolvedValue({ current: { state: 'DRAFT', digest: 'a'.repeat(64) }, history: [] });
    performanceApi.appealAssessment.mockRejectedValue({ response: { status: 409 } });
    renderScoring(<AssessmentHistory employeeId="D" />, { role: 'DEVELOPER', id: 'D' });
    const field = await screen.findByLabelText('Factual challenge');
    fireEvent.change(field, { target: { value: 'The source belongs to another period.' } });
    fireEvent.click(screen.getByRole('button', { name: 'Record factual challenge' }));
    await waitFor(() => expect(performanceApi.appealAssessment).toHaveBeenCalled());
    expect(field).toHaveValue('The source belongs to another period.');
    expect(performanceApi.appealAssessment.mock.calls[0][1].expected_digest).toBe('a'.repeat(64));
    expect(screen.getByRole('button', { name: 'Reload latest assessment' })).toBeInTheDocument();
    performanceApi.getAssessmentHistory.mockResolvedValue({ current: { state: 'DISPUTED', revision: 2, digest: 'b'.repeat(64) }, history: [] });
    fireEvent.click(screen.getByRole('button', { name: 'Reload latest assessment' }));
    const adopt = await screen.findByRole('button', { name: 'Use latest assessment after review' });
    expect(screen.getByLabelText('Factual challenge')).toHaveValue('The source belongs to another period.');
    expect(performanceApi.appealAssessment).toHaveBeenCalledTimes(1);
    fireEvent.click(adopt);
    fireEvent.click(screen.getByRole('button', { name: 'Record factual challenge' }));
    await waitFor(() => expect(performanceApi.appealAssessment).toHaveBeenCalledTimes(2));
    expect(performanceApi.appealAssessment.mock.calls[1][1]).toMatchObject({ expected_digest: 'b'.repeat(64), reason: 'The source belongs to another period.' });
    expect(performanceApi.appealAssessment.mock.calls[1][1].request_id).not.toBe(performanceApi.appealAssessment.mock.calls[0][1].request_id);
  });

  it('preserves newer challenge notes when an earlier appeal finishes after switching assessments', async () => {
    let finish;
    performanceApi.getAssessments.mockResolvedValue(['A1', 'A2'].map((assessment_id) => ({ assessment_id, state: 'DRAFT', can_appeal: true })));
    performanceApi.getAssessmentHistory.mockResolvedValue({ current: { state: 'DRAFT', digest: 'a'.repeat(64) }, history: [] });
    performanceApi.appealAssessment.mockReturnValue(new Promise((resolve) => { finish = resolve; }));
    renderScoring(<AssessmentHistory employeeId="D" />, { role: 'DEVELOPER', id: 'D' });
    fireEvent.change(await screen.findByLabelText('Factual challenge'), { target: { value: 'First submitted challenge.' } });
    fireEvent.click(screen.getByRole('button', { name: 'Record factual challenge' }));
    await waitFor(() => expect(performanceApi.appealAssessment).toHaveBeenCalled());
    fireEvent.change(screen.getByLabelText('Assessment'), { target: { value: 'A2' } });
    await screen.findByLabelText('Factual challenge');
    fireEvent.change(screen.getByLabelText('Assessment'), { target: { value: 'A1' } });
    fireEvent.change(await screen.findByLabelText('Factual challenge'), { target: { value: 'Newer factual notes must remain.' } });
    finish({ state: 'DISPUTED' });
    await screen.findByText(/Challenge recorded/);
    fireEvent.change(screen.getByLabelText('Assessment'), { target: { value: 'A2' } });
    await screen.findByLabelText('Factual challenge');
    fireEvent.change(screen.getByLabelText('Assessment'), { target: { value: 'A1' } });
    expect(await screen.findByLabelText('Factual challenge')).toHaveValue('Newer factual notes must remain.');
  });

});
