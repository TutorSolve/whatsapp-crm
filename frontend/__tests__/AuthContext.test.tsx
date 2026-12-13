import React from 'react';
import { render, screen, waitFor, act } from '@testing-library/react';
import { AuthProvider, useAuth } from '@/context/AuthContext';
import AppLayout from '@/app/(app)/layout';

const mockPush = jest.fn();
const mockReplace = jest.fn();

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
  usePathname: () => '/dashboard',
}));

jest.mock('socket.io-client', () => ({
  io: jest.fn(() => ({
    on: jest.fn(),
    off: jest.fn(),
    emit: jest.fn(),
    disconnect: jest.fn(),
  })),
}));

function StatusProbe() {
  const { user, isChecking } = useAuth();
  return <div data-testid="probe">{isChecking ? 'checking' : user ? user.email : 'none'}</div>;
}

describe('Web AuthContext & AppLayout Session Handling', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it('logs out and redirects to /login via replace when crm:session-revoked fires', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        status: 'success',
        data: { id: 'u1', email: 'admin@crm.com', full_name: 'Admin', role: 'ADMIN', agent_status: 'OFFLINE' },
      }),
    }) as jest.Mock;

    render(
      <AuthProvider>
        <StatusProbe />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId('probe')).toHaveTextContent('admin@crm.com');
    });

    act(() => {
      window.dispatchEvent(new CustomEvent('crm:session-revoked'));
    });

    await waitFor(() => {
      expect(screen.getByTestId('probe')).toHaveTextContent('none');
      expect(mockReplace).toHaveBeenCalledWith('/login');
    });
  });

  it('aborts hung /api/auth/me requests after timeout and navigates to /login instead of hanging forever', async () => {
    jest.useFakeTimers();

    global.fetch = jest.fn((_url: RequestInfo | URL, init?: RequestInit) => {
      return new Promise((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => {
          reject(new DOMException('Aborted', 'AbortError'));
        });
      });
    }) as jest.Mock;

    render(
      <AuthProvider>
        <StatusProbe />
      </AuthProvider>
    );

    await act(async () => {
      jest.advanceTimersByTime(12_500);
    });

    await waitFor(() => {
      expect(screen.getByTestId('probe')).toHaveTextContent('none');
      expect(mockReplace).toHaveBeenCalledWith('/login');
    });
  });

  it('does not fetch /api/conversations or mount InboxProvider while session verification fails with 401', async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: false, status: 401 }) as jest.Mock;

    render(
      <AppLayout>
        <div>Dashboard Child</div>
      </AppLayout>
    );

    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith('/login');
    });

    const calledUrls = (global.fetch as jest.Mock).mock.calls.map((c) => String(c[0]));
    expect(calledUrls.some((u) => u.includes('/api/conversations'))).toBe(false);
    expect(calledUrls.some((u) => u.includes('/api/admin/business-settings/status'))).toBe(false);
  });
});
