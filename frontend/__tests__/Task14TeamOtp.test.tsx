import '@testing-library/jest-dom';
import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import TeamManagementPage from '../src/app/(app)/admin/team/page';

const socketListeners: Record<string, (...args: unknown[]) => void> = {};

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn() }),
  usePathname: () => '/admin/team',
}));

jest.mock('@/context/AuthContext', () => ({
  useAuth: () => ({
    user: { id: 'admin-1', email: 'admin@test.com', full_name: 'Admin User', role: 'ADMIN' },
  }),
}));

jest.mock('@/hooks/useSocket', () => ({
  useSocket: () => ({
    isConnected: true,
    on: (event: string, cb: (...args: unknown[]) => void) => {
      socketListeners[event] = cb;
    },
    off: jest.fn(),
  }),
}));

const mockUsers = [
  { id: 'admin-1', full_name: 'Admin User', email: 'admin@test.com', role: 'ADMIN', system_status: 'ACTIVE', is_current_user: true },
  { id: 'agent-1', full_name: 'Agent Carol', email: 'carol@test.com', role: 'AGENT', system_status: 'ACTIVE' },
];

const mockPendingOtps = [
  {
    id: 'otp-sess-1',
    user_id: 'agent-1',
    user_name: 'Agent Carol',
    user_email: 'carol@test.com',
    user_role: 'AGENT',
    ip_address: '203.0.113.77',
    otp_code: '654321',
    status: 'PENDING',
    expires_at: new Date(Date.now() + 300_000).toISOString(),
  },
];

describe('Task 1.4 - Admin Team Pending Login OTPs & Clear Known IPs', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    Object.assign(navigator, {
      clipboard: { writeText: jest.fn().mockResolvedValue(undefined) },
    });
    global.fetch = jest.fn().mockImplementation((url: string, opts?: RequestInit) => {
      if (url.includes('/api/admin/login-otps/otp-sess-1/approve') && opts?.method === 'POST') {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success' }) });
      }
      if (url.includes('/api/admin/login-otps/otp-sess-1') && opts?.method === 'DELETE') {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success' }) });
      }
      if (url.includes('/api/admin/login-otps')) {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockPendingOtps }) });
      }
      if (url.includes('/api/users/agent-1/known-ips') && opts?.method === 'DELETE') {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success' }) });
      }
      if (url.includes('/api/users')) {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockUsers }) });
      }
      return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: [] }) });
    });
  });

  it('displays pending login OTP requests with Copy, Approve, and Deny controls', async () => {
    render(<TeamManagementPage />);

    await waitFor(() => {
      expect(screen.getByText('Pending Login OTPs')).toBeInTheDocument();
      expect(screen.getByText('654321')).toBeInTheDocument();
      expect(screen.getByText(/203\.0\.113\.77/)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /Copy OTP/i }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('654321');

    fireEvent.click(screen.getByRole('button', { name: /Approve/i }));
    await waitFor(() => {
      expect(global.fetch).toHaveBeenCalledWith(
        expect.stringContaining('/api/admin/login-otps/otp-sess-1/approve'),
        expect.objectContaining({ method: 'POST', credentials: 'include' })
      );
    });
  });

  it('denies a pending OTP request and clears employee known IPs', async () => {
    render(<TeamManagementPage />);

    await waitFor(() => {
      expect(screen.getByText('654321')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /Deny/i }));
    await waitFor(() => {
      expect(global.fetch).toHaveBeenCalledWith(
        expect.stringContaining('/api/admin/login-otps/otp-sess-1'),
        expect.objectContaining({ method: 'DELETE', credentials: 'include' })
      );
    });

    const clearButtons = screen.getAllByTitle('Clear Known IPs');
    fireEvent.click(clearButtons[0]);
    await waitFor(() => {
      expect(global.fetch).toHaveBeenCalledWith(
        expect.stringContaining('/api/users/agent-1/known-ips'),
        expect.objectContaining({ method: 'DELETE', credentials: 'include' })
      );
    });
  });

  it('refetches admin-only /api/admin/login-otps when login_otp_requested socket payload omits otp_code', async () => {
    render(<TeamManagementPage />);

    await waitFor(() => {
      expect(screen.getByText('654321')).toBeInTheDocument();
    });

    (global.fetch as jest.Mock).mockImplementation((url: string) => {
      if (url.includes('/api/admin/login-otps')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            status: 'success',
            data: [
              ...mockPendingOtps,
              {
                id: 'otp-sess-2',
                user_id: 'agent-1',
                user_name: 'Agent Carol',
                user_email: 'carol@test.com',
                user_role: 'AGENT',
                ip_address: '198.51.100.77',
                otp_code: '991122',
                status: 'PENDING',
                expires_at: '2026-12-09T12:10:00Z',
              },
            ],
          }),
        });
      }
      return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockUsers }) });
    });

    // Socket alert intentionally omits otp_code; UI must fetch it via authenticated REST endpoint
    socketListeners['login_otp_requested']?.({
      id: 'otp-sess-2',
      user_id: 'agent-1',
      user_name: 'Agent Carol',
      user_email: 'carol@test.com',
      user_role: 'AGENT',
      ip_address: '198.51.100.77',
      status: 'PENDING',
      expires_at: '2026-12-09T12:10:00Z',
    });

    await waitFor(() => {
      expect(screen.getByText('991122')).toBeInTheDocument();
    });
  });
});
