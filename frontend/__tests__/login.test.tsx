import '@testing-library/jest-dom'
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react'
import { useRouter } from 'next/navigation'
import LoginPage from '@/app/login/page'

jest.mock('next/navigation', () => ({
  useRouter: jest.fn(),
}))

describe('Login Page', () => {
  const mockPush = jest.fn();

  beforeEach(() => {
    global.fetch = jest.fn();
    (useRouter as jest.Mock).mockReturnValue({ push: mockPush });
    window.sessionStorage.clear();
  });

  afterEach(() => {
    jest.clearAllMocks();
  });

  it('renders the login form', () => {
    render(<LoginPage />)
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Sign in to your account')
  })

  it('shows error message on failed login', async () => {
    (global.fetch as jest.Mock).mockResolvedValue({
      ok: false,
      json: async () => ({ message: 'Invalid credentials' }),
    });

    render(<LoginPage />)

    fireEvent.change(screen.getByLabelText(/Email/i), { target: { value: 'test@test.com' } });
    fireEvent.change(screen.getByLabelText(/Password/i), { target: { value: 'wrong' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign in/i }));

    await waitFor(() => {
      expect(screen.getByText('Invalid credentials')).toBeInTheDocument();
    });
  });

  it('shows the distinct deactivated-account message, not a generic credentials error', async () => {
    (global.fetch as jest.Mock).mockResolvedValue({
      ok: false,
      json: async () => ({
        status: 'error',
        message: 'This account has been deactivated. Contact an administrator.',
        code: 'ACCOUNT_DEACTIVATED',
      }),
    });

    render(<LoginPage />)

    fireEvent.change(screen.getByLabelText(/Email/i), { target: { value: 'deactivated@test.com' } });
    fireEvent.change(screen.getByLabelText(/Password/i), { target: { value: 'correctpassword' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign in/i }));

    await waitFor(() => {
      expect(screen.getByText(/deactivated/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/invalid email or password/i)).not.toBeInTheDocument();
  });

  it('shows a loading spinner on the submit button while the request is in flight', async () => {
    let resolveFetch: (value: unknown) => void;
    (global.fetch as jest.Mock).mockReturnValue(new Promise((resolve) => { resolveFetch = resolve; }));

    render(<LoginPage />)

    fireEvent.change(screen.getByLabelText(/Email/i), { target: { value: 'test@test.com' } });
    fireEvent.change(screen.getByLabelText(/Password/i), { target: { value: 'password123' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign in/i }));

    const submitButton = screen.getByRole('button', { name: /Sign in/i });
    await waitFor(() => {
      expect(submitButton.querySelector('.animate-spin')).toBeInTheDocument();
    });

    resolveFetch!({ ok: true, json: async () => ({ status: 'success', data: { user: { role: 'AGENT' } } }) });
  });

  it('redirects to admin team page for ADMIN role', async () => {
    (global.fetch as jest.Mock).mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: { user: { role: 'ADMIN' } } }),
    });

    render(<LoginPage />)

    fireEvent.change(screen.getByLabelText(/Email/i), { target: { value: 'admin@test.com' } });
    fireEvent.change(screen.getByLabelText(/Password/i), { target: { value: 'password123' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign in/i }));

    await waitFor(() => {
      expect(mockPush).toHaveBeenCalledWith('/admin/team');
    });
  });

  it('redirects to dashboard for AGENT role', async () => {
    (global.fetch as jest.Mock).mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: { user: { role: 'AGENT' } } }),
    });

    render(<LoginPage />)

    fireEvent.change(screen.getByLabelText(/Email/i), { target: { value: 'agent@test.com' } });
    fireEvent.change(screen.getByLabelText(/Password/i), { target: { value: 'password123' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign in/i }));

    await waitFor(() => {
      expect(mockPush).toHaveBeenCalledWith('/dashboard');
    });
  });

  it('switches to 6-digit OTP step when login responds with otp_required and verifies code', async () => {
    (global.fetch as jest.Mock)
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          status: 'otp_required',
          data: {
            otp_session_id: 'sess-web-1',
            approval_secret: 'sec-web-1',
            ip_address: '203.0.113.50',
            expires_in_seconds: 600,
          },
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          status: 'success',
          data: { user: { role: 'AGENT' } },
        }),
      });

    render(<LoginPage />);

    fireEvent.change(screen.getByLabelText(/Email/i), { target: { value: 'agent@test.com' } });
    fireEvent.change(screen.getByLabelText(/Password/i), { target: { value: 'password123' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign in/i }));

    await waitFor(() => {
      expect(screen.getByText(/New IP Verification/i)).toBeInTheDocument();
      expect(screen.getByText(/203\.0\.113\.50/)).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText(/6-Digit Admin OTP/i), { target: { value: '123456' } });
    fireEvent.click(screen.getByRole('button', { name: /Verify & Continue/i }));

    await waitFor(() => {
      expect(global.fetch).toHaveBeenCalledWith(
        expect.stringContaining('/api/auth/verify-login-otp'),
        expect.objectContaining({
          method: 'POST',
          credentials: 'include',
          body: JSON.stringify({ otp_session_id: 'sess-web-1', otp: '123456' }),
        })
      );
      expect(mockPush).toHaveBeenCalledWith('/dashboard');
    });
  });

  it('auto-completes login when Admin approves via polling', async () => {
    jest.useFakeTimers();
    (global.fetch as jest.Mock)
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          status: 'otp_required',
          data: {
            otp_session_id: 'sess-web-2',
            approval_secret: 'sec-web-2',
            ip_address: '203.0.113.51',
            expires_in_seconds: 600,
          },
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          status: 'success',
          data: { user: { role: 'MANAGER' } },
        }),
      });

    render(<LoginPage />);
    fireEvent.change(screen.getByLabelText(/Email/i), { target: { value: 'mgr@test.com' } });
    fireEvent.change(screen.getByLabelText(/Password/i), { target: { value: 'password123' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign in/i }));

    await waitFor(() => {
      expect(screen.getByText(/New IP Verification/i)).toBeInTheDocument();
    });

    jest.advanceTimersByTime(3100);

    await waitFor(() => {
      expect(global.fetch).toHaveBeenCalledWith(
        expect.stringContaining('/api/auth/complete-approved-otp'),
        expect.objectContaining({ method: 'POST', credentials: 'include' })
      );
      expect(mockPush).toHaveBeenCalledWith('/dashboard');
    });
    jest.useRealTimers();
  });

  it('shows denial message for 3 seconds then returns to login form when Admin denies', async () => {
    jest.useFakeTimers();
    (global.fetch as jest.Mock)
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          status: 'otp_required',
          data: {
            otp_session_id: 'sess-web-deny',
            approval_secret: 'sec-web-deny',
            ip_address: '203.0.113.52',
            expires_in_seconds: 600,
          },
        }),
      })
      .mockResolvedValueOnce({
        ok: false,
        status: 403,
        json: async () => ({
          status: 'error',
          message: 'Login request was denied by an administrator.',
        }),
      });

    render(<LoginPage />);
    fireEvent.change(screen.getByLabelText(/Email/i), { target: { value: 'agent@test.com' } });
    fireEvent.change(screen.getByLabelText(/Password/i), { target: { value: 'password123' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign in/i }));

    await waitFor(() => {
      expect(screen.getByText(/New IP Verification/i)).toBeInTheDocument();
    });

    await act(async () => {
      jest.advanceTimersByTime(3000);
    });

    await waitFor(() => {
      expect(screen.getByText(/denied by an administrator/i)).toBeInTheDocument();
    });

    await act(async () => {
      jest.advanceTimersByTime(3000);
    });

    await waitFor(() => {
      expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Sign in to your account');
    });
    jest.useRealTimers();
  });

  it('restores unexpired pending OTP screen from sessionStorage after page refresh', async () => {
    window.sessionStorage.setItem(
      'tutorsolve_pending_otp',
      JSON.stringify({
        otp_session_id: 'sess-refresh-1',
        approval_secret: 'sec-refresh-1',
        ip_address: '203.0.113.99',
        expires_in_seconds: 600,
        expires_at: Date.now() + 5 * 60 * 1000,
      })
    );

    render(<LoginPage />);

    await waitFor(() => {
      expect(screen.getByText(/New IP Verification/i)).toBeInTheDocument();
      expect(screen.getByText('203.0.113.99')).toBeInTheDocument();
    });
    expect(global.fetch).not.toHaveBeenCalledWith(
      expect.stringContaining('/api/auth/cancel-login-otp'),
      expect.anything()
    );
  });

  it('clears expired pending OTP from sessionStorage and shows sign-in form', async () => {
    window.sessionStorage.setItem(
      'tutorsolve_pending_otp',
      JSON.stringify({
        otp_session_id: 'sess-expired-1',
        approval_secret: 'sec-expired-1',
        ip_address: '203.0.113.98',
        expires_in_seconds: 600,
        expires_at: Date.now() - 1000,
      })
    );

    render(<LoginPage />);

    await waitFor(() => {
      expect(screen.getByLabelText(/Email/i)).toBeInTheDocument();
    });
    expect(window.sessionStorage.getItem('tutorsolve_pending_otp')).toBeNull();
  });
})
