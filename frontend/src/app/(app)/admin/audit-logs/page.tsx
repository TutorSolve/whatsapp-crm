'use client';

import React, { useEffect, useRef, useState } from 'react';
import { ShieldAlert, Search, RefreshCw, X } from 'lucide-react';
import { PageShell } from '@/components/ui/PageShell';
import { PageHeader } from '@/components/ui/PageHeader';
import { LoadingState } from '@/components/ui/LoadingState';
import { Button } from '@/components/ui/Button';
import { useAuditLogsStore, type AuditLogEntry } from '@/store/auditLogsStore';
import { useAuth } from '@/context/AuthContext';

const CATEGORIES = [
  { key: '', label: 'All' },
  { key: 'SECURITY', label: 'Security' },
  { key: 'AUTH', label: 'Auth' },
  { key: 'TEAM', label: 'Team' },
  { key: 'INBOX', label: 'Inbox' },
];

const ACTION_OPTIONS = [
  { key: '', label: 'All Actions' },
  { key: 'REVEAL_NUMBER', label: 'Revealed Phone Number' },
  { key: 'KNOWN_IPS_CLEARED', label: 'Cleared Known IPs' },
  { key: 'OTP_EXEMPT_UPDATED', label: 'Updated OTP Exemption' },
  { key: 'LOGIN_FAILED', label: 'Failed Sign-In' },
  { key: 'LOGIN_SUCCESS', label: 'Signed In' },
  { key: 'LOGIN_OTP_REQUESTED', label: 'Requested Login OTP' },
  { key: 'LOGIN_OTP_APPROVED', label: 'Approved Login OTP' },
  { key: 'LOGIN_OTP_DENIED', label: 'Denied Login OTP' },
  { key: 'LOGIN_OTP_LOCKED', label: 'Login OTP Locked Out' },
  { key: 'PASSWORD_RESET_COMPLETED', label: 'Reset Password' },
  { key: 'USER_CREATED', label: 'Created Team Member' },
  { key: 'USER_DELETED', label: 'Deleted Team Member' },
  { key: 'USER_SYSTEM_STATUS_CHANGED', label: 'Changed Account Status' },
  { key: 'CONVERSATION_ASSIGNED', label: 'Assigned Conversation' },
  { key: 'CONVERSATION_STATUS_CHANGED', label: 'Changed Chat Status' },
  { key: 'CONVERSATION_MARKED_READ', label: 'Marked Chat Read' },
  { key: 'CONVERSATION_TAGS_UPDATED', label: 'Updated Chat Tags' },
  { key: 'MESSAGE_SENT', label: 'Sent Message' },
  { key: 'CUSTOMER_BLOCKED', label: 'Blocked Customer' },
  { key: 'CUSTOMER_UNBLOCKED', label: 'Unblocked Customer' },
];

function formatTimestamp(iso: string): string {
  return new Date(iso).toLocaleString([], {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function badgeClasses(severity?: AuditLogEntry['severity']): string {
  if (severity === 'critical') return 'bg-red-50 text-red-700 border border-red-200';
  if (severity === 'warning') return 'bg-amber-50 text-amber-800 border border-amber-200';
  return 'bg-emerald-50 text-emerald-800 border border-emerald-200';
}

function renderDetailSummary(entry: AuditLogEntry): string {
  if (entry.summary) return entry.summary;
  return `${entry.entity_type}: ${entry.entity_id || 'N/A'}`;
}

function AuditLogsContent() {
  const {
    entries,
    isLoading,
    isLoadingMore,
    hasMore,
    category,
    action,
    error,
    fetch: fetchLogs,
    fetchMore,
  } = useAuditLogsStore();
  const [searchInput, setSearchInput] = useState('');
  const searchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    fetchLogs();
    return () => {
      if (searchTimerRef.current) clearTimeout(searchTimerRef.current);
    };
  }, [fetchLogs]);

  const handleSearchChange = (value: string) => {
    setSearchInput(value);
    if (searchTimerRef.current) clearTimeout(searchTimerRef.current);
    searchTimerRef.current = setTimeout(() => {
      fetchLogs({ search: value, force: true });
    }, 250);
  };

  const handleClearFilters = () => {
    setSearchInput('');
    if (searchTimerRef.current) clearTimeout(searchTimerRef.current);
    fetchLogs({ category: '', action: '', search: '', force: true });
  };

  const hasActiveFilters = Boolean(category || action || searchInput.trim());

  return (
    <PageShell>
      <PageHeader
        icon={<ShieldAlert className="w-6 h-6" />}
        title="Audit Log"
        subtitle="Track security events, logins, team changes, and inbox activity in plain language."
      />

      {/* Filter & Search Bar */}
      <div className="bg-[var(--color-bg-surface)] rounded-xl border border-[var(--color-border-subtle)] p-4 flex flex-col gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            {CATEGORIES.map((cat) => {
              const active = category === cat.key;
              return (
                <button
                  key={cat.key || 'ALL'}
                  type="button"
                  onClick={() => fetchLogs({ category: cat.key, force: true })}
                  className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
                    active
                      ? 'bg-[var(--color-brand-primary)] text-white'
                      : 'bg-[var(--color-bg-base)] text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]'
                  }`}
                >
                  {cat.label}
                </button>
              );
            })}
          </div>

          <div className="flex items-center gap-2">
            {hasActiveFilters && (
              <button
                type="button"
                onClick={handleClearFilters}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
              >
                <X className="w-3.5 h-3.5" />
                Clear
              </button>
            )}
            <button
              type="button"
              onClick={() => fetchLogs({ force: true })}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-[var(--color-bg-base)] text-[var(--color-text-primary)] hover:bg-emerald-50 border border-[var(--color-border-subtle)]"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          </div>
        </div>

        <div className="flex flex-col sm:flex-row gap-2">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-[var(--color-text-muted)] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={searchInput}
              onChange={(e) => handleSearchChange(e.target.value)}
              placeholder="Search user, customer name, masked ID, or IP..."
              className="w-full pl-9 pr-3 py-2 text-sm bg-[var(--color-bg-base)] border border-[var(--color-border-subtle)] rounded-lg text-[var(--color-text-primary)] focus:outline-none focus:ring-2 focus:ring-[var(--color-border-focus)]"
            />
          </div>

          <select
            aria-label="Filter by action"
            value={action}
            onChange={(e) => fetchLogs({ action: e.target.value, force: true })}
            className="sm:w-60 px-3 py-2 text-sm bg-[var(--color-bg-base)] border border-[var(--color-border-subtle)] rounded-lg text-[var(--color-text-primary)] focus:outline-none focus:ring-2 focus:ring-[var(--color-border-focus)]"
          >
            {ACTION_OPTIONS.map((opt) => (
              <option key={opt.key || 'ALL_ACTIONS'} value={opt.key}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      {error && (
        <div className="p-4 bg-red-50 border border-red-200 text-[var(--color-status-error)] rounded-md shadow-sm">
          {error}
        </div>
      )}

      <div className="bg-[var(--color-bg-surface)] rounded-xl border border-[var(--color-border-subtle)] overflow-hidden">
        {isLoading && entries.length === 0 ? (
          <LoadingState label="Loading audit log..." />
        ) : entries.length === 0 ? (
          <div className="p-16 flex flex-col items-center justify-center text-center">
            <div className="w-16 h-16 bg-emerald-50 rounded-full flex items-center justify-center mb-4">
              <ShieldAlert className="w-8 h-8 text-[var(--color-brand-primary)]" />
            </div>
            <h3 className="text-lg font-medium text-[var(--color-text-primary)]">No audit log entries yet</h3>
            <p className="mt-2 text-sm text-[var(--color-text-secondary)] max-w-sm">
              {hasMore
                ? 'No matches in the most recent logs. Click "Load older logs" below to keep searching.'
                : hasActiveFilters
                  ? 'Try clearing your active search or category filters.'
                  : 'Security, login, team, and inbox activity will appear here.'}
            </p>
          </div>
        ) : (
          <div className="w-full">
            {/* Desktop Table View */}
            <div className="hidden md:block overflow-x-auto">
              <table className="w-full text-left text-sm text-[var(--color-text-secondary)]">
                <thead className="bg-[var(--color-bg-base)] text-[var(--color-text-primary)] uppercase text-xs border-b border-[var(--color-border-subtle)]">
                  <tr>
                    <th className="px-6 py-4 font-medium">When</th>
                    <th className="px-6 py-4 font-medium">Action</th>
                    <th className="px-6 py-4 font-medium">Performed By</th>
                    <th className="px-6 py-4 font-medium">Details</th>
                    <th className="px-6 py-4 font-medium">IP Address</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--color-border-subtle)]">
                  {entries.map((entry) => (
                    <tr key={entry.id} className="hover:bg-[var(--color-bg-base)] transition-colors">
                      <td className="px-6 py-4 whitespace-nowrap text-xs">{formatTimestamp(entry.timestamp)}</td>
                      <td className="px-6 py-4 whitespace-nowrap">
                        <span
                          title={entry.action}
                          className={`px-2.5 py-1 rounded-md text-xs font-medium ${badgeClasses(entry.severity)}`}
                        >
                          {entry.action_label || entry.action}
                        </span>
                      </td>
                      <td className="px-6 py-4 font-medium text-[var(--color-text-primary)]">
                        {entry.user.full_name}
                        {entry.user.email && (
                          <span className="block text-xs font-normal text-[var(--color-text-muted)]">
                            {entry.user.email}
                          </span>
                        )}
                      </td>
                      <td className="px-6 py-4">
                        <p className="text-sm text-[var(--color-text-primary)]">
                          {renderDetailSummary(entry)}
                        </p>
                        {(entry.entity_label || entry.entity_id) && (
                          <p className="text-xs text-[var(--color-text-muted)] mt-0.5">
                            {entry.entity_label || entry.entity_id}
                            {entry.entity_sublabel ? ` · ${entry.entity_sublabel}` : ''}
                          </p>
                        )}
                      </td>
                      <td className="px-6 py-4 font-mono text-xs whitespace-nowrap">
                        {entry.ip_address || 'unknown'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* Mobile Card View */}
            <div className="md:hidden flex flex-col divide-y divide-[var(--color-border-subtle)]">
              {entries.map((entry) => (
                <div key={entry.id} className="p-4 flex flex-col gap-2">
                  <div className="flex justify-between items-start gap-2">
                    <span
                      title={entry.action}
                      className={`px-2 py-0.5 rounded-md text-[11px] font-semibold ${badgeClasses(entry.severity)}`}
                    >
                      {entry.action_label || entry.action}
                    </span>
                    <span className="text-[11px] text-[var(--color-text-muted)]">
                      {formatTimestamp(entry.timestamp)}
                    </span>
                  </div>
                  <p className="text-sm font-medium text-[var(--color-text-primary)]">
                    {renderDetailSummary(entry)}
                  </p>
                  <div className="text-xs text-[var(--color-text-secondary)]">
                    <span>{entry.user.full_name}</span>
                    {entry.user.email ? ` (${entry.user.email})` : ''}
                    {entry.entity_label || entry.entity_id ? (
                      <span className="block text-[var(--color-text-muted)]">
                        Target: {entry.entity_label || entry.entity_id}
                      </span>
                    ) : null}
                  </div>
                  <p className="text-xs font-mono text-[var(--color-text-muted)]">{entry.ip_address || 'unknown'}</p>
                </div>
              ))}
            </div>
          </div>
        )}
        {(entries.length > 0 || hasMore) && !(isLoading && entries.length === 0) && (
          <div className="px-6 py-4 border-t border-[var(--color-border-subtle)] bg-[var(--color-bg-base)] flex flex-col sm:flex-row items-center justify-between gap-3">
            <span className="text-xs text-[var(--color-text-muted)]">
              Showing {entries.length} {entries.length === 1 ? 'entry' : 'entries'}
            </span>
            {hasMore && (
              <Button
                variant="secondary"
                isLoading={isLoadingMore}
                onClick={() => fetchMore()}
              >
                Load older logs
              </Button>
            )}
          </div>
        )}
      </div>
    </PageShell>
  );
}

function NotAuthorized() {
  return (
    <div className="h-full flex items-center justify-center bg-[var(--color-bg-base)]">
      <div className="text-center">
        <div className="w-16 h-16 bg-red-50 text-[var(--color-status-error)] rounded-full flex items-center justify-center mx-auto mb-4">
          <ShieldAlert size={32} />
        </div>
        <h2 className="text-xl font-bold text-[var(--color-text-primary)]">Access Restricted</h2>
        <p className="text-[var(--color-text-secondary)] mt-2">Only administrators can view the audit log.</p>
      </div>
    </div>
  );
}

export default function AuditLogsPage() {
  const { user } = useAuth();
  if (!user) return null;
  return user.role === 'ADMIN' ? <AuditLogsContent /> : <NotAuthorized />;
}
