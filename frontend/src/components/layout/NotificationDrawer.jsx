import React, { useEffect } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { notificationsApi } from '../../api/notifications.api';
import { X, CheckCheck, Bell, Clock } from 'lucide-react';
import { timeAgo } from '../../utils/dates';
import { LoadingState } from '../common/LoadingState';
import { EmptyState } from '../common/EmptyState';
import { ErrorState } from '../common/ErrorState';
import { useDialogFocus } from '../common/useDialogFocus';

export function NotificationDrawer({ isOpen, onClose }) {
  const queryClient = useQueryClient();

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['notifications', 'list'],
    queryFn: () => notificationsApi.list(50),
    enabled: isOpen,
  });

  const markAllReadMutation = useMutation({
    mutationFn: () => notificationsApi.markAllRead(),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['notifications'] });
    },
  });

  const markReadMutation = useMutation({
    mutationFn: (id) => notificationsApi.markRead(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['notifications'] });
    },
  });

  useEffect(() => {
    if (!isOpen) return undefined;
    const closeOnEscape = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [isOpen, onClose]);

  const dialogFocus = useDialogFocus(isOpen, onClose);

  if (!isOpen) return null;

  const notifications = data?.notifications || [];

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 999,
        backgroundColor: 'rgba(17, 20, 31, 0.45)',
        animation: 'backdrop-in 180ms ease-out',
        display: 'flex',
        justifyContent: 'flex-end',
      }}
      onClick={onClose}
    >
      <div
        {...dialogFocus}
        role="dialog"
        aria-modal="true"
        aria-label="Notifications"
        style={{
          width: '100%',
          maxWidth: '420px',
          height: '100%',
          backgroundColor: 'var(--bg-secondary)',
          borderLeft: '1px solid var(--border-default)',
          boxShadow: 'var(--shadow-xl)',
          display: 'flex',
          flexDirection: 'column',
          animation: 'drawer-in 260ms var(--ease-out)',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div
          style={{
            padding: '1.25rem',
            borderBottom: '1px solid var(--border-subtle)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <Bell size={18} style={{ color: 'var(--primary)' }} />
            <h3 style={{ fontSize: '1rem', fontWeight: '600', color: 'var(--text-primary)' }}>
              Notifications
            </h3>
            {data?.unread > 0 && (
              <span
                style={{
                  fontSize: '0.75rem',
                  fontWeight: '600',
                  padding: '0.1rem 0.45rem',
                  borderRadius: 'var(--radius-full)',
                  backgroundColor: 'var(--danger-light)',
                  color: 'var(--danger)',
                }}
              >
                {data.unread} new
              </span>
            )}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            {data?.unread > 0 && (
              <button
                onClick={() => markAllReadMutation.mutate()}
                style={{
                  background: 'transparent',
                  border: 'none',
                  color: 'var(--primary)',
                  fontSize: '0.8125rem',
                  fontWeight: '600',
                  cursor: 'pointer',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '0.25rem',
                }}
              >
                <CheckCheck size={14} /> Mark all read
              </button>
            )}
            <button
              type="button"
              aria-label="Close notifications"
              onClick={onClose}
              style={{
                background: 'transparent',
                border: 'none',
                color: 'var(--text-muted)',
                cursor: 'pointer',
                padding: '0.35rem',
              }}
            >
              <X size={20} />
            </button>
          </div>
        </div>

        {/* Content */}
        <div style={{ flex: 1, overflowY: 'auto', padding: '1rem' }}>
          {isLoading ? (
            <LoadingState message="Loading notifications..." />
          ) : error ? (
            <ErrorState title="Couldn't load notifications" message={error.message} onRetry={refetch} />
          ) : notifications.length === 0 ? (
            <EmptyState
              icon={<Bell size={28} />}
              title="All caught up"
              description="You have no notifications at this time."
            />
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '0.65rem' }}>
              {notifications.map((item) => {
                const isUnread = !item.is_read;
                return (
                  <button
                    type="button"
                    key={item.id}
                    onClick={() => {
                      if (isUnread) markReadMutation.mutate(item.id);
                      if (item.link) window.location.href = item.link;
                    }}
                    style={{
                      display: 'block',
                      width: '100%',
                      textAlign: 'start',
                      font: 'inherit',
                      padding: '0.85rem 1rem',
                      borderRadius: 'var(--radius-md)',
                      backgroundColor: isUnread ? 'var(--bg-elevated)' : 'var(--bg-card-solid)',
                      border: `1px solid ${isUnread ? 'var(--border-accent)' : 'var(--border-subtle)'}`,
                      cursor: 'pointer',
                      transition: 'background var(--transition-fast)',
                    }}
                  >
                    <span style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: '0.5rem' }}>
                      <span style={{ fontWeight: '600', fontSize: '0.875rem', color: 'var(--text-primary)' }}>
                        {item.title || 'Notification'}
                      </span>
                      {isUnread && (
                        <span
                          role="img"
                          aria-label="Unread"
                          style={{
                            width: '8px',
                            height: '8px',
                            borderRadius: '50%',
                            backgroundColor: 'var(--primary)',
                            flexShrink: 0,
                            marginTop: '4px',
                          }}
                        />
                      )}
                    </span>
                    <span style={{ display: 'block', fontSize: '0.8125rem', color: 'var(--text-secondary)', marginTop: '0.25rem', lineHeight: '1.4' }}>
                      {item.message || item.body}
                    </span>
                    <span style={{ display: 'flex', alignItems: 'center', gap: '0.35rem', marginTop: '0.5rem', fontSize: '0.75rem', color: 'var(--text-muted)' }}>
                      <Clock size={12} />
                      <span>{timeAgo(item.created_at)}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
