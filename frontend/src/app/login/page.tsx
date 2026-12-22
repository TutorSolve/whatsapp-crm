'use client';

import React, { useEffect, useState, useCallback, useRef } from 'react';
import { useRouter } from 'next/navigation';
import Link from 'next/link';
import { Eye, EyeOff, ShieldCheck } from 'lucide-react';
import { BrandLogo } from '@/components/ui/BrandLogo';
import { API_URL } from '@/lib/config';
import { Input } from '@/components/ui/Input';
import { Button } from '@/components/ui/Button';

interface PendingOtpChallenge {
  otp_session_id: string;
  approval_secret: string;
  ip_address: string;
  expires_in_seconds: number;
  expires_at?: number;
}

const PENDING_OTP_STORAGE_KEY = 'tutorsolve_pending_otp';

function readStoredPendingOtp(): PendingOtpChallenge | null {
  if (typeof window === 'undefined') return null;
  try {
    const raw = window.sessionStorage.getItem(PENDING_OTP_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as PendingOtpChallenge;
    if (!parsed?.otp_session_id || !parsed?.approval_secret) {
      window.sessionStorage.removeItem(PENDING_OTP_STORAGE_KEY);
      return null;
    }
    if (typeof parsed.expires_at === 'number' && Date.now() >= parsed.expires_at) {
      window.sessionStorage.removeItem(PENDING_OTP_STORAGE_KEY);
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

function writeStoredPendingOtp(challenge: PendingOtpChallenge | null): void {
  if (typeof window === 'undefined') return;
  try {
    if (!challenge) {
      window.sessionStorage.removeItem(PENDING_OTP_STORAGE_KEY);
      return;
    }
    const expiresAt =
      typeof challenge.expires_at === 'number'
        ? challenge.expires_at
        : Date.now() + (challenge.expires_in_seconds || 600) * 1000;
    window.sessionStorage.setItem(
      PENDING_OTP_STORAGE_KEY,
      JSON.stringify({ ...challenge, expires_at: expiresAt })
    );
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}

export default function LoginPage() {
  const router = useRouter();
  const [isLoading, setIsLoading] = useState(false);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [rememberMe, setRememberMe] = useState(false);

  const [pendingOtp, setPendingOtpState] = useState<PendingOtpChallenge | null>(null);
  const [otpCode, setOtpCode] = useState('');
  const [isOtpRejected, setIsOtpRejected] = useState(false);
  const [error, setError] = useState('');
  const otpCompletedRef = useRef(false);

  const setPendingOtp = useCallback((challenge: PendingOtpChallenge | null) => {
    writeStoredPendingOtp(challenge);
    setPendingOtpState(challenge);
    if (challenge) {
      otpCompletedRef.current = false;
    }
  }, []);

  const cancelOtpSession = useCallback((challenge: PendingOtpChallenge | null) => {
    if (!challenge) return;
    fetch(`${API_URL}/api/auth/cancel-login-otp`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      keepalive: true,
      body: JSON.stringify({
        otp_session_id: challenge.otp_session_id,
        approval_secret: challenge.approval_secret,
      }),
    }).catch(() => undefined);
  }, []);

  // Restore unexpired pending OTP challenge after page reload / mobile tab refresh.
  useEffect(() => {
    const stored = readStoredPendingOtp();
    if (!stored) return;
    const timer = setTimeout(() => {
      setPendingOtpState(stored);
      otpCompletedRef.current = false;
    }, 0);
    return () => clearTimeout(timer);
  }, []);

  const redirectByRole = useCallback(
    (role?: string) => {
      if (role === 'ADMIN') {
        router.push('/admin/team');
      } else {
        router.push('/dashboard');
      }
    },
    [router]
  );

  useEffect(() => {
    if (!pendingOtp || isOtpRejected) return;
    const timer = setInterval(async () => {
      try {
        const res = await fetch(`${API_URL}/api/auth/complete-approved-otp`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'include',
          body: JSON.stringify({
            otp_session_id: pendingOtp.otp_session_id,
            approval_secret: pendingOtp.approval_secret,
          }),
        });
        const payload = await res.json().catch(() => null);
        if (!res.ok) {
          if (res.status === 400 || res.status === 403 || res.status === 429) {
            otpCompletedRef.current = true;
            setError(payload?.message || 'Login request was denied by an administrator.');
            setIsOtpRejected(true);
          }
          return;
        }
        if (payload?.status === 'success' && payload?.data?.user) {
          otpCompletedRef.current = true;
          writeStoredPendingOtp(null);
          redirectByRole(payload.data.user.role);
        }
      } catch {
        // Ignore transient poll errors while waiting
      }
    }, 3000);
    return () => clearInterval(timer);
  }, [isOtpRejected, pendingOtp, redirectByRole]);

  useEffect(() => {
    if (!isOtpRejected) return;
    const redirectTimer = setTimeout(() => {
      setPendingOtp(null);
      setOtpCode('');
      setIsOtpRejected(false);
      setError('');
    }, 3000);
    return () => clearTimeout(redirectTimer);
  }, [isOtpRejected, setPendingOtp]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsLoading(true);
    setError('');
    
    try {
      const response = await fetch(`${API_URL}/api/auth/login`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        credentials: 'include', // Important to receive the HttpOnly cookie
        body: JSON.stringify({ email, password, remember_me: rememberMe })
      });

      if (!response.ok) {
        if (response.status === 429) {
          throw new Error('Too many login attempts. Please wait a few minutes and try again.');
        }
        if (response.status >= 500) {
          throw new Error('Server is temporarily unavailable. Please try again shortly.');
        }

        const payload = await response.json().catch(() => null);
        throw new Error(payload?.message || 'Invalid email or password');
      }

      const responsePayload = await response.json().catch(() => null);
      if (responsePayload?.status === 'otp_required' && responsePayload?.data?.otp_session_id) {
        setPendingOtp(responsePayload.data as PendingOtpChallenge);
        setOtpCode('');
        return;
      }

      if (!responsePayload?.data?.user) {
        throw new Error('Invalid response received from server');
      }

      redirectByRole(responsePayload.data.user.role);
    } catch (err: unknown) {
      if (err instanceof Error) {
        setError(err.message);
      } else {
        setError('An unexpected error occurred during login');
      }
    } finally {
      setIsLoading(false);
    }
  };

  const handleVerifyOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pendingOtp) return;
    setIsLoading(true);
    setError('');

    try {
      const response = await fetch(`${API_URL}/api/auth/verify-login-otp`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({
          otp_session_id: pendingOtp.otp_session_id,
          otp: otpCode.trim(),
        }),
      });

      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        if (response.status === 400 || response.status === 403 || response.status === 429) {
          otpCompletedRef.current = true;
          setIsOtpRejected(true);
        }
        throw new Error(payload?.message || 'Invalid OTP code');
      }
      if (!payload?.data?.user) {
        throw new Error('Invalid response received from server');
      }

      otpCompletedRef.current = true;
      writeStoredPendingOtp(null);
      redirectByRole(payload.data.user.role);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to verify OTP');
    } finally {
      setIsLoading(false);
    }
  };

  if (pendingOtp) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[var(--color-bg-base)] px-4 sm:px-6 lg:px-8">
        <div className="max-w-md w-full space-y-6 bg-[var(--color-bg-surface)] p-6 sm:p-8 rounded-xl shadow-lg border border-[var(--color-border-subtle)] mx-4">
          <div className="flex flex-col items-center text-center">
            <div className="w-12 h-12 rounded-full bg-emerald-50 border border-emerald-200 flex items-center justify-center mb-4">
              <ShieldCheck className="text-[var(--color-brand-primary)] w-6 h-6" />
            </div>
            <h1 className="text-2xl font-bold text-[var(--color-text-primary)] tracking-tight">
              New IP Verification
            </h1>
            <p className="mt-2 text-sm text-[var(--color-text-secondary)]">
              Sign-in detected from IP <span className="font-semibold text-[var(--color-text-primary)]">{pendingOtp.ip_address}</span>.
              Ask your Admin for the 6-digit OTP or wait for Admin approval.
            </p>
          </div>

          <form className="space-y-5" onSubmit={handleVerifyOtp}>
            <Input
              id="otp"
              type="text"
              inputMode="numeric"
              maxLength={6}
              label="6-Digit Admin OTP"
              placeholder="000000"
              required
              value={otpCode}
              onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
            />

            {error && (
              <div className="p-3 text-sm text-[var(--color-status-error)] bg-red-50 border border-red-200 rounded-md">
                {error}
              </div>
            )}

            <Button type="submit" className="w-full h-11" isLoading={isLoading}>
              Verify &amp; Continue
            </Button>

            <button
              type="button"
              onClick={() => {
                otpCompletedRef.current = true;
                cancelOtpSession(pendingOtp);
                setPendingOtp(null);
                setOtpCode('');
                setIsOtpRejected(false);
                setError('');
              }}
              className="w-full text-sm text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] font-medium py-1"
            >
              Back to Sign In
            </button>
          </form>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-[var(--color-bg-base)] px-4 sm:px-6 lg:px-8">
      <div className="max-w-md w-full space-y-8 bg-[var(--color-bg-surface)] p-6 sm:p-8 rounded-xl shadow-lg border border-[var(--color-border-subtle)] mx-4">
        
        <div className="flex flex-col items-center">
          <div className="mb-4">
            <BrandLogo size={56} />
          </div>
          <h1 className="text-2xl font-bold text-[var(--color-text-primary)] text-center tracking-tight">
            Sign in to your account
          </h1>
          <p className="mt-2 text-sm text-[var(--color-text-secondary)] text-center">
            Welcome back to the WhatsApp CRM
          </p>
        </div>

        <form className="mt-8 space-y-6" onSubmit={handleLogin}>
          <div className="space-y-4">
            <Input
              id="email"
              type="email"
              label="Email address"
              placeholder="admin@example.com"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
            
            <div>
              <div className="flex justify-between items-center mb-1">
                <label htmlFor="password" className="text-sm font-medium text-[var(--color-text-primary)]">Password</label>
              </div>
              <Input
                id="password"
                type={showPassword ? 'text' : 'password'}
                placeholder="••••••••"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                rightElement={
                  <button 
                    type="button" 
                    onClick={() => setShowPassword(!showPassword)}
                    className="focus:outline-none hover:text-gray-800 transition-colors"
                  >
                    {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
                  </button>
                }
              />
              <div className="flex justify-end mt-2">
                <Link href="/forgot-password" className="text-sm text-[var(--color-brand-primary)] hover:underline font-medium">Forgot password?</Link>
              </div>
            </div>
          </div>

          {error && (
            <div className="p-3 text-sm text-[var(--color-status-error)] bg-red-50 border border-red-200 rounded-md">
              {error}
            </div>
          )}

          <div className="flex items-center space-x-2">
            <input 
              type="checkbox" 
              id="remember" 
              className="rounded text-emerald-600 focus:ring-emerald-500 w-4 h-4"
              checked={rememberMe}
              onChange={(e) => setRememberMe(e.target.checked)}
            />
            <label htmlFor="remember" className="text-sm text-gray-500 font-medium">Remember me</label>
          </div>

          <Button type="submit" className="w-full h-11" isLoading={isLoading}>
            Sign in
          </Button>
        </form>
      </div>
    </div>
  );
}
