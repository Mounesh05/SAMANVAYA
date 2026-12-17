import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { Card } from '../components/common/Card';
import { NotificationDrawer } from '../components/layout/NotificationDrawer';

vi.mock('../api/notifications.api', () => ({ notificationsApi: { list: vi.fn().mockResolvedValue({ notifications: [] }) } }));

describe('keyboard access', () => {
  it('opens a clickable card with Enter and Space', () => {
    const onClick = vi.fn();
    render(<Card onClick={onClick}>Team</Card>);
    const card = screen.getByRole('button', { name: 'Team' });
    fireEvent.keyDown(card, { key: 'Enter' });
    fireEvent.keyDown(card, { key: ' ' });
    expect(onClick).toHaveBeenCalledTimes(2);
  });

  it('leaves a plain card out of the tab order', () => {
    render(<Card>Static</Card>);
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('closes the notifications panel with Escape', () => {
    const onClose = vi.fn();
    render(<QueryClientProvider client={new QueryClient()}><NotificationDrawer isOpen onClose={onClose} /></QueryClientProvider>);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalled();
  });
});
