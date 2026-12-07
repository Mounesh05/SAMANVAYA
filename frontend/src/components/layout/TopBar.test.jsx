import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import { TopBar } from './TopBar';

vi.mock('../../hooks/useNotifications', () => ({ useNotifications: () => ({ unreadCount: 0 }) }));
vi.mock('./NotificationDrawer', () => ({ NotificationDrawer: () => null }));
vi.mock('./GlobalSearchModal', () => ({ GlobalSearchModal: () => null }));

function CurrentLocation() {
  const { pathname, search } = useLocation();
  return <output aria-label="Current location">{pathname}{search}</output>;
}

it.each([
  ['/code-quality/runs/RUN-saved', 'Code quality', '/code-quality'],
  ['/code-quality/runs/RUN-new?project=proj-2', 'Code quality', '/code-quality?project=proj-2'],
  ['/algorithm-intelligence/pr/PRI-saved?project=proj-2', 'Algorithm Intelligence', '/algorithm-intelligence?project=proj-2'],
  ['/algorithm-intelligence/discovery/RUN-new?project=proj-2', 'Algorithm Intelligence', '/algorithm-intelligence?project=proj-2'],
])('links the report at %s back to its workspace', (reportUrl, workspace, expectedUrl) => {
  render(<MemoryRouter initialEntries={[reportUrl]}><TopBar /><CurrentLocation /></MemoryRouter>);
  const breadcrumb = within(screen.getByRole('navigation', { name: 'Breadcrumb' }));
  expect(breadcrumb.getAllByRole('button').map(button => button.textContent)).toEqual(['Samanvaya', workspace]);
  expect(breadcrumb.getByText(new URL(reportUrl, 'http://localhost').pathname.split('/').at(-1))).toHaveAttribute('aria-current', 'page');
  fireEvent.click(breadcrumb.getByRole('button', { name: workspace }));
  expect(screen.getByLabelText('Current location')).toHaveTextContent(expectedUrl);
});
