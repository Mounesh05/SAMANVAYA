import React from 'react';
import { beforeEach, describe, expect, it } from 'vitest';
import { screen } from '@testing-library/react';
import { AssignedFeedbackPage as FeedbackPage } from './AssignedFeedbackPage';
import { performanceApi } from '../../api/performance.api';
import { mockScoringApi, renderScoring } from '../../test/scoringFixtures';

beforeEach(mockScoringApi);
describe('server-assigned observation boundaries', () => {
  it.each(['DEVELOPER', 'QA', 'DEVOPS', 'LEAD', 'PM', 'HR', 'CEO'])('%s sees no review form without an assignment', async (role) => {
    renderScoring(<FeedbackPage />, { role });
    expect(await screen.findByText(role === 'HR' ? /No workplace feedback started yet/ : /No active assigned reviews/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Submit feedback' })).not.toBeInTheDocument();
    expect(performanceApi.submitFeedback).not.toHaveBeenCalled();
  });
  it('reports expired or revoked scope without showing a cached observation form', async () => {
    performanceApi.getAssignments.mockRejectedValue({ response: { status: 403 } });
    renderScoring(<FeedbackPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent(/current account cannot access/);
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  });
});
