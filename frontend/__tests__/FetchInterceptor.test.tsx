import React from 'react';
import { render } from '@testing-library/react';
import FetchInterceptor from '../src/components/layout/FetchInterceptor';

describe('FetchInterceptor', () => {
  let originalWindowFetch: typeof fetch;

  beforeEach(() => {
    originalWindowFetch = window.fetch;
  });

  afterEach(() => {
    window.fetch = originalWindowFetch;
  });

  it('shares a single /api/auth/refresh call across concurrent 401s instead of one per request', async () => {
    let refreshCallCount = 0;

    const mockFetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.includes('/api/auth/refresh')) {
        refreshCallCount++;
        return Promise.resolve({ ok: true, status: 200 });
      }
      // Every other endpoint 401s, simulating an expired access token.
      return Promise.resolve({ ok: false, status: 401 });
    });

    window.fetch = mockFetch as unknown as typeof fetch;

    render(<FetchInterceptor />);

    await Promise.all([
      window.fetch('/api/thing-a', { credentials: 'include' }),
      window.fetch('/api/thing-b', { credentials: 'include' }),
    ]);

    expect(refreshCallCount).toBe(1);
  });

  it('dispatches crm:session-revoked when /api/auth/refresh fails with 401 and skips public auth endpoints', async () => {
    const revokedListener = jest.fn();
    window.addEventListener('crm:session-revoked', revokedListener);

    const mockFetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.includes('/api/auth/refresh')) {
        return Promise.resolve({ ok: false, status: 401 });
      }
      return Promise.resolve({ ok: false, status: 401 });
    });
    window.fetch = mockFetch as unknown as typeof fetch;

    render(<FetchInterceptor />);

    // Invalid OTP on login must NOT trigger refresh or session revocation
    await window.fetch('/api/auth/verify-login-otp', { method: 'POST' });
    expect(mockFetch).toHaveBeenCalledTimes(1);
    expect(revokedListener).not.toHaveBeenCalled();

    // Protected route returning 401 -> refresh returns 401 -> revokes session
    await window.fetch('/api/conversations', { credentials: 'include' });
    expect(revokedListener).toHaveBeenCalledTimes(1);

    window.removeEventListener('crm:session-revoked', revokedListener);
  });
});
