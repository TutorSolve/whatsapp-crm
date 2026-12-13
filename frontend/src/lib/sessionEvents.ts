export const SESSION_REVOKED_EVENT = 'crm:session-revoked';
export const AUTH_REQUEST_TIMEOUT_MS = 12_000;

export type RefreshOutcome = 'ok' | 'revoked' | 'error';

const PUBLIC_AUTH_PATHS = [
  '/api/auth/login',
  '/api/auth/refresh',
  '/api/auth/verify-login-otp',
  '/api/auth/complete-approved-otp',
  '/api/auth/cancel-login-otp',
  '/api/auth/forgot-password',
  '/api/auth/reset-password',
];

export function isPublicAuthUrl(url: string): boolean {
  return PUBLIC_AUTH_PATHS.some((path) => url.includes(path));
}

export function emitSessionRevoked(): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(SESSION_REVOKED_EVENT));
  }
}

export async function fetchWithTimeout(
  fetchFn: typeof fetch,
  input: RequestInfo | URL,
  init: RequestInit = {},
  timeoutMs = AUTH_REQUEST_TIMEOUT_MS
): Promise<Response> {
  if (init.signal) {
    return fetchFn(input, init);
  }
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetchFn(input, { ...init, signal: controller.signal });
  } finally {
    clearTimeout(timeoutId);
  }
}
