import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import ForgotPasswordPage from '../src/app/forgot-password/page';
import ResetPasswordPage from '../src/app/reset-password/page';

const mockPush = jest.fn();
let mockTokenParam: string | null = null;

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush }),
  useSearchParams: () => ({
    get: (key: string) => (key === 'token' ? mockTokenParam : null),
  }),
}));

describe('Web Forgot & Reset Password Pages', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockTokenParam = null;
  });

  it('offers navigation to /reset-password both before and after submitting forgot-password', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success' }),
    }) as jest.Mock;

    render(<ForgotPasswordPage />);
    const preSubmitLink = screen.getByRole('link', { name: /already have a reset token/i });
    expect(preSubmitLink).toHaveAttribute('href', '/reset-password');

    fireEvent.change(screen.getByLabelText(/email address/i), { target: { value: 'agent@test.com' } });
    fireEvent.click(screen.getByRole('button', { name: /send reset link/i }));

    await waitFor(() => {
      expect(screen.getByRole('link', { name: /enter reset token/i })).toHaveAttribute('href', '/reset-password');
    });
  });

  it('allows entering pasted reset token or full link on Web /reset-password without ?token=', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success' }),
    }) as jest.Mock;

    render(<ResetPasswordPage />);
    const tokenInput = screen.getByLabelText(/reset code \/ token/i);
    fireEvent.change(tokenInput, {
      target: { value: 'http://localhost:3000/reset-password?token=web-tok-321' },
    });
    fireEvent.change(screen.getByLabelText(/^new password$/i), { target: { value: 'newpass123' } });
    fireEvent.change(screen.getByLabelText(/confirm new password/i), { target: { value: 'newpass123' } });
    fireEvent.click(screen.getByRole('button', { name: /reset password/i }));

    await waitFor(() => {
      expect(global.fetch).toHaveBeenCalledWith(
        expect.stringContaining('/api/auth/reset-password'),
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({ token: 'web-tok-321', new_password: 'newpass123' }),
        })
      );
    });
  });
});
