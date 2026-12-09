'use client';

import React, { useState, useEffect, useCallback } from 'react';
import { Users, Plus, X, Trash2, UserX, UserCheck, ShieldAlert, Copy, Check, KeyRound } from 'lucide-react';
import { API_URL } from '@/lib/config';
import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/Input';
import { PageShell } from '@/components/ui/PageShell';
import { PageHeader } from '@/components/ui/PageHeader';
import { LoadingState } from '@/components/ui/LoadingState';
import { ConfirmModal } from '@/components/ui/ConfirmModal';
import { useTeamStore } from '@/store/teamStore';
import { useAuth } from '@/context/AuthContext';
import { useSocket } from '@/hooks/useSocket';

interface PendingOtpRequest {
  id: string;
  user_id: string;
  user_name: string;
  user_email: string;
  user_role: string;
  ip_address: string;
  otp_code: string | null;
  status: string;
  expires_at: string | null;
}

function TeamManagementContent() {
  const { users, isLoading: isFetchingUsers, error, fetch: fetchUsers, setUsers, invalidate } = useTeamStore();
  const { on, off } = useSocket();
  const [pendingOtps, setPendingOtps] = useState<PendingOtpRequest[]>([]);
  const [copiedOtpId, setCopiedOtpId] = useState<string | null>(null);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [formError, setFormError] = useState('');
  const [success, setSuccess] = useState('');
  const [mutationError, setMutationError] = useState('');

  const [formData, setFormData] = useState({
    full_name: '',
    email: '',
    password: '',
    role: 'AGENT'
  });

  const fetchPendingOtps = useCallback(async () => {
    try {
      const res = await fetch(`${API_URL}/api/admin/login-otps`, { credentials: 'include' });
      if (res.ok) {
        const payload = await res.json().catch(() => null);
        if (Array.isArray(payload?.data)) {
          setPendingOtps(payload.data);
        }
      }
    } catch {
      // Non-fatal: table still loads
    }
  }, []);

  // Fetch on mount — store's TTL guard makes this a no-op if data is fresh
  useEffect(() => {
    let active = true;
    fetchUsers();
    Promise.resolve().then(() => {
      if (active) void fetchPendingOtps();
    });
    return () => {
      active = false;
    };
  }, [fetchUsers, fetchPendingOtps]);

  useEffect(() => {
    const onOtpRequested = (payload: unknown) => {
      const req = payload as PendingOtpRequest;
      if (!req?.id) return;
      setPendingOtps((prev) => [req, ...prev.filter((item) => item.id !== req.id)]);
      // Decrypted otp_code is intentionally omitted from Socket.IO alerts; fetch via admin REST API.
      void fetchPendingOtps();
    };
    const onOtpUpdated = (payload: unknown) => {
      const data = payload as { id?: string; status?: string };
      if (!data?.id) return;
      if (data.status && data.status !== 'PENDING') {
        setPendingOtps((prev) => prev.filter((item) => item.id !== data.id));
      }
    };
    on('login_otp_requested', onOtpRequested);
    on('login_otp_updated', onOtpUpdated);
    const onFocusOrVisible = () => {
      if (typeof document === 'undefined' || document.visibilityState === 'visible') {
        fetchPendingOtps();
      }
    };
    window.addEventListener('focus', onFocusOrVisible);
    document.addEventListener('visibilitychange', onFocusOrVisible);
    return () => {
      off('login_otp_requested', onOtpRequested);
      off('login_otp_updated', onOtpUpdated);
      window.removeEventListener('focus', onFocusOrVisible);
      document.removeEventListener('visibilitychange', onFocusOrVisible);
    };
  }, [on, off, fetchPendingOtps]);

  const handleCopyOtp = async (otpId: string, otpCode: string) => {
    try {
      await navigator.clipboard.writeText(otpCode);
      setCopiedOtpId(otpId);
      setTimeout(() => setCopiedOtpId((cur) => (cur === otpId ? null : cur)), 2000);
    } catch {
      setMutationError('Failed to copy OTP to clipboard');
    }
  };

  const handleApproveOtp = async (otpId: string) => {
    try {
      const res = await fetch(`${API_URL}/api/admin/login-otps/${otpId}/approve`, {
        method: 'POST',
        credentials: 'include',
      });
      if (res.ok) {
        setPendingOtps((prev) => prev.filter((item) => item.id !== otpId));
        setSuccess('Login request approved');
      } else {
        const payload = await res.json().catch(() => null);
        setMutationError(payload?.message || 'Failed to approve login request');
      }
    } catch {
      setMutationError('Failed to approve login request');
    }
  };

  const handleDenyOtp = async (otpId: string) => {
    try {
      const res = await fetch(`${API_URL}/api/admin/login-otps/${otpId}`, {
        method: 'DELETE',
        credentials: 'include',
      });
      if (res.ok) {
        setPendingOtps((prev) => prev.filter((item) => item.id !== otpId));
        setSuccess('Login request denied');
      } else {
        const payload = await res.json().catch(() => null);
        setMutationError(payload?.message || 'Failed to deny login request');
      }
    } catch {
      setMutationError('Failed to deny login request');
    }
  };

  const handleClearKnownIps = async (userId: string, fullName: string) => {
    try {
      const res = await fetch(`${API_URL}/api/users/${userId}/known-ips`, {
        method: 'DELETE',
        credentials: 'include',
      });
      if (res.ok) {
        setSuccess(`Cleared known IPs for ${fullName}`);
      } else {
        const payload = await res.json().catch(() => null);
        setMutationError(payload?.message || 'Failed to clear known IPs');
      }
    } catch {
      setMutationError('Failed to clear known IPs');
    }
  };

  const closeModal = () => {
    setIsModalOpen(false);
    setFormError('');
    setFormData({ full_name: '', email: '', password: '', role: 'AGENT' });
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsLoading(true);
    setFormError('');
    setSuccess('');

    try {
      const response = await fetch(`${API_URL}/api/users`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify(formData)
      });

      if (!response.ok) {
        if (response.status === 429) {
          throw new Error('Too many requests. Please wait a moment and try again.');
        }
        const responsePayload = await response.json().catch(() => null);
        let errorMsg = responsePayload?.message || 'Failed to create user';
        if (responsePayload?.errors && typeof responsePayload.errors === 'object') {
          const detailedErrors = Object.entries(responsePayload.errors)
            .map(([field, messages]) => `${field.replace('_', ' ')}: ${(messages as string[]).join(', ')}`)
            .join(' | ');
          errorMsg = `${errorMsg} - ${detailedErrors}`;
        }
        throw new Error(errorMsg);
      }

      setSuccess(`User ${formData.full_name} created successfully! An invitation email has been sent. Please ask them to check their inbox or spam folder.`);
      closeModal();
      invalidate();
      fetchUsers();
    } catch (err: unknown) {
      setFormError(err instanceof Error ? err.message : 'An unexpected error occurred while creating user');
    } finally {
      setIsLoading(false);
    }
  };

  const [pendingDeleteUser, setPendingDeleteUser] = useState<{ id: string; full_name: string } | null>(null);
  const [pendingDeactivateUser, setPendingDeactivateUser] = useState<{ id: string; full_name: string } | null>(null);

  const handleSetSystemStatus = async (userId: string, systemStatus: 'ACTIVE' | 'INACTIVE') => {
    setPendingDeactivateUser(null);
    try {
      const response = await fetch(`${API_URL}/api/users/${userId}/system-status`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ system_status: systemStatus })
      });

      if (response.ok) {
        setSuccess(systemStatus === 'ACTIVE' ? 'Account reactivated' : 'Account deactivated');
        // Optimistic update in-store
        setUsers((prev) => prev.map((u) => u.id === userId ? { ...u, system_status: systemStatus } : u));
      } else {
        if (response.status === 429) {
          setMutationError('Too many requests. Please wait a moment and try again.');
        } else {
          const payload = await response.json().catch(() => null);
          setMutationError(payload?.message || 'Failed to update account status');
        }
      }
    } catch {
      setMutationError('An unexpected error occurred while updating account status');
    }
  };

  const handleDeleteUser = async () => {
    if (!pendingDeleteUser) return;
    const userId = pendingDeleteUser.id;
    setPendingDeleteUser(null);

    try {
      const response = await fetch(`${API_URL}/api/users/${userId}`, {
        method: 'DELETE',
        credentials: 'include'
      });

      if (response.ok) {
        setSuccess('User deleted successfully');
        setUsers((prev) => prev.filter((u) => u.id !== userId));
      } else {
        if (response.status === 429) {
          setMutationError('Too many requests. Please wait a moment and try again.');
        } else {
          const payload = await response.json().catch(() => null);
          setMutationError(payload?.message || 'Failed to delete user');
        }
      }
    } catch {
      setMutationError('An unexpected error occurred while deleting user');
    }
  };

  const roleBadgeStyles: Record<string, string> = {
    ADMIN: 'bg-purple-50 text-purple-700',
    MANAGER: 'bg-blue-50 text-blue-700',
    AGENT: 'bg-emerald-50 text-emerald-700',
  };

  return (
    <PageShell>
      <PageHeader
        icon={<Users className="w-6 h-6" />}
        title="Team Management"
        subtitle="Manage your CRM agents and their permissions."
        actions={
          <Button className="flex items-center" onClick={() => {
            setFormError('');
            setFormData({ full_name: '', email: '', password: '', role: 'AGENT' });
            setIsModalOpen(true);
          }}>
            <Plus className="w-4 h-4 mr-2" />
            Add Employee
          </Button>
        }
      />

      {success && (
        <div className="p-4 bg-green-50 border border-green-200 text-[var(--color-status-success)] rounded-md">
          {success}
        </div>
      )}

      {(error || mutationError) && (
        <div className="p-4 bg-red-50 border border-red-200 text-[var(--color-status-error)] rounded-md">
          {error || mutationError}
        </div>
      )}

      {pendingOtps.length > 0 && (
        <div className="bg-[var(--color-bg-surface)] rounded-xl border border-amber-200 overflow-hidden shadow-sm">
          <div className="p-5 border-b border-amber-200 bg-amber-50/70 flex items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <ShieldAlert className="w-5 h-5 text-amber-600" />
              <h2 className="text-base sm:text-lg font-semibold text-[var(--color-text-primary)]">
                Pending Login OTPs
              </h2>
            </div>
            <span className="text-xs font-semibold px-2.5 py-0.5 rounded-full bg-amber-100 text-amber-800">
              {pendingOtps.length} pending
            </span>
          </div>
          <div className="divide-y divide-[var(--color-border-subtle)]">
            {pendingOtps.map((otp) => (
              <div
                key={otp.id}
                className="p-4 sm:px-6 flex flex-col sm:flex-row sm:items-center justify-between gap-4"
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-semibold text-[var(--color-text-primary)]">{otp.user_name}</span>
                    <span className="text-xs text-[var(--color-text-secondary)]">{otp.user_email}</span>
                    <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-slate-100 text-slate-700">
                      {otp.user_role}
                    </span>
                  </div>
                  <p className="text-xs text-[var(--color-text-secondary)] mt-1">
                    New IP: <span className="font-mono font-semibold text-[var(--color-text-primary)]">{otp.ip_address}</span>
                  </p>
                </div>

                <div className="flex items-center gap-2 flex-wrap">
                  {otp.otp_code ? (
                    <span className="font-mono text-base font-bold tracking-widest px-3 py-1.5 rounded-md bg-slate-100 border border-slate-200 text-[var(--color-text-primary)]">
                      {otp.otp_code}
                    </span>
                  ) : null}
                  {otp.otp_code ? (
                    <Button
                      type="button"
                      variant="ghost"
                      className="text-xs h-9 px-3 border border-[var(--color-border-subtle)]"
                      onClick={() => handleCopyOtp(otp.id, otp.otp_code!)}
                    >
                      {copiedOtpId === otp.id ? (
                        <><Check className="w-3.5 h-3.5 mr-1.5" />Copied</>
                      ) : (
                        <><Copy className="w-3.5 h-3.5 mr-1.5" />Copy OTP</>
                      )}
                    </Button>
                  ) : null}
                  <Button
                    type="button"
                    className="text-xs h-9 px-3"
                    onClick={() => handleApproveOtp(otp.id)}
                  >
                    Approve
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    className="text-xs h-9 px-3 text-[var(--color-status-error)] border border-red-200 hover:bg-red-50"
                    onClick={() => handleDenyOtp(otp.id)}
                  >
                    Deny
                  </Button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Table Section */}
      <div className="bg-[var(--color-bg-surface)] rounded-xl border border-[var(--color-border-subtle)] overflow-hidden">
        <div className="p-6 border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-base)] flex items-center space-x-3">
          <Users className="w-5 h-5 text-[var(--color-text-secondary)]" />
          <h2 className="text-lg font-semibold text-[var(--color-text-primary)]">
            Active Employees
          </h2>
        </div>

        {isFetchingUsers ? (
          <LoadingState label="Loading team..." />
        ) : users.length === 0 ? (
          <div className="p-16 flex flex-col items-center justify-center text-center">
            <div className="w-16 h-16 bg-emerald-50 rounded-full flex items-center justify-center mb-4">
              <Users className="w-8 h-8 text-[var(--color-brand-primary)]" />
            </div>
            <h3 className="text-lg font-medium text-[var(--color-text-primary)]">No team members found</h3>
            <p className="mt-2 text-sm text-[var(--color-text-secondary)] max-w-sm">
              Use the Add Employee button to provision a new Agent or Manager account into the database.
            </p>
          </div>
        ) : (
          <div className="w-full">
            {/* Desktop Table View */}
            <div className="hidden md:block overflow-x-auto">
              <table className="w-full text-left text-sm text-[var(--color-text-secondary)]">
                <thead className="bg-[var(--color-bg-base)] text-[var(--color-text-primary)] uppercase text-xs border-b border-[var(--color-border-subtle)]">
                  <tr>
                    <th className="px-6 py-4 font-medium">Name</th>
                    <th className="px-6 py-4 font-medium">Email</th>
                    <th className="px-6 py-4 font-medium">Role</th>
                    <th className="px-6 py-4 font-medium">Status</th>
                    <th className="px-6 py-4 font-medium text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--color-border-subtle)]">
                  {users.map((user) => (
                    <tr key={user.id} className="hover:bg-[var(--color-bg-base)] transition-colors">
                      <td className="px-6 py-4 font-medium text-[var(--color-text-primary)]">
                        {user.full_name}
                      </td>
                      <td className="px-6 py-4">{user.email}</td>
                      <td className="px-6 py-4">
                        <span className={`px-2 py-1 rounded-md text-xs font-medium ${roleBadgeStyles[user.role] ?? 'bg-[var(--color-bg-base)] text-[var(--color-text-secondary)]'}`}>
                          {user.role}
                        </span>
                      </td>
                      <td className="px-6 py-4">
                        <span className={`px-2 py-1 rounded-md text-xs font-medium ${
                          user.system_status === 'ACTIVE'
                            ? 'bg-emerald-50 text-emerald-700'
                            : 'bg-red-50 text-red-700'
                        }`}>
                          {user.system_status}
                        </span>
                      </td>
                      <td className="px-6 py-4 text-right">
                        {user.is_current_user ? (
                          <span className="text-xs font-medium text-[var(--color-text-muted)] mr-2">
                            (You)
                          </span>
                        ) : (
                          <div className="flex items-center justify-end gap-3">
                            {(user.role === 'AGENT' || user.role === 'MANAGER') && (
                              <button
                                onClick={() => handleClearKnownIps(user.id, user.full_name)}
                                className="text-[var(--color-text-muted)] hover:text-amber-600 transition-colors"
                                title="Clear Known IPs"
                              >
                                <KeyRound className="w-4 h-4 inline-block" />
                              </button>
                            )}
                            {user.system_status === 'ACTIVE' ? (
                              <button
                                onClick={() => setPendingDeactivateUser(user)}
                                className="text-[var(--color-text-muted)] hover:text-orange-600 transition-colors"
                                title="Deactivate User"
                              >
                                <UserX className="w-4 h-4 inline-block" />
                              </button>
                            ) : (
                              <button
                                onClick={() => handleSetSystemStatus(user.id, 'ACTIVE')}
                                className="text-[var(--color-text-muted)] hover:text-[var(--color-brand-primary)] transition-colors"
                                title="Reactivate User"
                              >
                                <UserCheck className="w-4 h-4 inline-block" />
                              </button>
                            )}
                            <button
                              onClick={() => setPendingDeleteUser(user)}
                              className="text-[var(--color-text-muted)] hover:text-[var(--color-status-error)] transition-colors"
                              title="Delete User"
                            >
                              <Trash2 className="w-4 h-4 inline-block" />
                            </button>
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* Mobile Card View */}
            <div className="md:hidden flex flex-col divide-y divide-[var(--color-border-subtle)]">
              {users.map((user) => (
                <div key={user.id} className="p-4 flex flex-col gap-3 hover:bg-[var(--color-bg-base)] transition-colors">
                  <div className="flex justify-between items-start">
                    <div className="min-w-0 pr-2">
                      <p className="font-semibold text-[var(--color-text-primary)] truncate">{user.full_name}</p>
                      <p className="text-xs text-[var(--color-text-secondary)] truncate mt-0.5">{user.email}</p>
                    </div>
                    <div className="flex flex-col items-end gap-1 flex-shrink-0">
                      <span className={`px-2 py-0.5 rounded-md text-[10px] font-bold ${roleBadgeStyles[user.role] ?? 'bg-[var(--color-bg-base)] text-[var(--color-text-secondary)]'}`}>
                        {user.role}
                      </span>
                      <span className={`px-2 py-0.5 rounded-md text-[10px] font-bold ${
                        user.system_status === 'ACTIVE'
                          ? 'bg-emerald-50 text-emerald-700'
                          : 'bg-red-50 text-red-700'
                      }`}>
                        {user.system_status}
                      </span>
                    </div>
                  </div>
                  <div className="flex justify-end gap-1 pt-2">
                    {user.is_current_user ? (
                      <span className="text-xs font-medium text-[var(--color-text-muted)]">
                        (You)
                      </span>
                    ) : (
                      <>
                        {(user.role === 'AGENT' || user.role === 'MANAGER') && (
                          <button
                            onClick={() => handleClearKnownIps(user.id, user.full_name)}
                            className="p-2 text-[var(--color-text-muted)] hover:text-amber-600 hover:bg-amber-50 rounded-lg transition-colors"
                            title="Clear Known IPs"
                          >
                            <KeyRound className="w-4 h-4" />
                          </button>
                        )}
                        {user.system_status === 'ACTIVE' ? (
                          <button
                            onClick={() => setPendingDeactivateUser(user)}
                            className="p-2 text-[var(--color-text-muted)] hover:text-orange-600 hover:bg-orange-50 rounded-lg transition-colors"
                            title="Deactivate User"
                          >
                            <UserX className="w-4 h-4" />
                          </button>
                        ) : (
                          <button
                            onClick={() => handleSetSystemStatus(user.id, 'ACTIVE')}
                            className="p-2 text-[var(--color-text-muted)] hover:text-[var(--color-brand-primary)] hover:bg-emerald-50 rounded-lg transition-colors"
                            title="Reactivate User"
                          >
                            <UserCheck className="w-4 h-4" />
                          </button>
                        )}
                        <button
                          onClick={() => setPendingDeleteUser(user)}
                          className="p-2 text-[var(--color-text-muted)] hover:text-[var(--color-status-error)] hover:bg-red-50 rounded-lg transition-colors"
                          title="Delete User"
                        >
                          <Trash2 className="w-4 h-4" />
                        </button>
                      </>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Add Employee Modal */}
      {isModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          onClick={closeModal}
        >
          <div
            className="bg-[var(--color-bg-surface)] w-full max-w-md max-h-[90vh] overflow-y-auto rounded-xl shadow-lg p-6 relative"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              onClick={closeModal}
              className="absolute top-4 right-4 text-[var(--color-text-muted)] hover:text-[var(--color-text-primary)]"
            >
              <X className="w-5 h-5" />
            </button>

            <h2 className="text-xl font-bold text-[var(--color-text-primary)] mb-6">Create New User</h2>

            <form onSubmit={handleSubmit} className="space-y-4">
              <Input
                id="full_name"
                label="Full Name"
                placeholder="John Doe"
                required
                value={formData.full_name}
                onChange={(e) => setFormData({...formData, full_name: e.target.value})}
              />
              <Input
                id="email"
                type="email"
                label="Email Address"
                placeholder="john.doe@example.com"
                required
                value={formData.email}
                onChange={(e) => setFormData({...formData, email: e.target.value})}
              />
              <Input
                id="password"
                type="password"
                label="Temporary Password"
                placeholder="••••••••"
                required
                value={formData.password}
                onChange={(e) => setFormData({...formData, password: e.target.value})}
              />

              <div className="flex flex-col w-full">
                <label className="mb-1 text-sm font-medium text-[var(--color-text-primary)]">Role</label>
                <select
                  className="px-3 py-2 bg-[var(--color-bg-surface)] border border-[var(--color-border-subtle)] rounded-md text-sm focus:ring-[var(--color-border-focus)] focus:border-transparent outline-none"
                  value={formData.role}
                  onChange={(e) => setFormData({...formData, role: e.target.value})}
                >
                  <option value="AGENT">Agent</option>
                  <option value="MANAGER">Manager</option>
                  <option value="ADMIN">Admin</option>
                </select>
              </div>

              {formError && (
                <div className="p-3 text-sm text-[var(--color-status-error)] bg-red-50 border border-red-200 rounded-md">
                  {formError}
                </div>
              )}

              <div className="pt-4 flex justify-end space-x-3">
                <Button type="button" variant="ghost" onClick={closeModal}>Cancel</Button>
                <Button type="submit" isLoading={isLoading}>Create User</Button>
              </div>
            </form>
          </div>
        </div>
      )}

      {pendingDeleteUser && (
        <ConfirmModal
          title="Remove team member?"
          description={
            <>
              <span className="font-medium text-[var(--color-text-primary)]">{pendingDeleteUser.full_name}</span> will lose access immediately. This can&apos;t be undone.
            </>
          }
          confirmLabel="Remove"
          onConfirm={handleDeleteUser}
          onCancel={() => setPendingDeleteUser(null)}
        />
      )}

      {pendingDeactivateUser && (
        <ConfirmModal
          title="Deactivate this account?"
          description={
            <>
              <span className="font-medium text-[var(--color-text-primary)]">{pendingDeactivateUser.full_name}</span> will immediately lose access -- any open session is signed out on their next request. Their history is kept, and you can reactivate the account anytime.
            </>
          }
          confirmLabel="Deactivate"
          onConfirm={() => handleSetSystemStatus(pendingDeactivateUser.id, 'INACTIVE')}
          onCancel={() => setPendingDeactivateUser(null)}
        />
      )}
    </PageShell>
  );
}

function NotAuthorized() {
  return (
    <div className="h-full flex items-center justify-center">
      <p className="text-[var(--color-text-secondary)]">You don&apos;t have access to this page.</p>
    </div>
  );
}

export default function TeamManagementPage() {
  const { user } = useAuth();
  if (!user) return null;
  return user.role === 'ADMIN' ? <TeamManagementContent /> : <NotAuthorized />;
}
