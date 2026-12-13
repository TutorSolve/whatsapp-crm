'use client';

import { useEffect } from 'react';
import { API_URL } from '@/lib/config';
import {
  emitSessionRevoked,
  fetchWithTimeout,
  isPublicAuthUrl,
  type RefreshOutcome,
} from '@/lib/sessionEvents';

// Module-level (not component state) so every concurrent 401 across the app
// awaits the same in-flight refresh instead of each firing its own -- without
// this, N requests failing at once would trigger N refresh calls.
let refreshPromise: Promise<RefreshOutcome> | null = null;

function refreshAccessToken(originalFetch: typeof fetch): Promise<RefreshOutcome> {
  if (!refreshPromise) {
    refreshPromise = fetchWithTimeout(originalFetch, `${API_URL}/api/auth/refresh`, {
      method: 'POST',
      credentials: 'include',
    })
      .then((res): RefreshOutcome => {
        if (res.ok) return 'ok';
        if (res.status === 401 || res.status === 403) return 'revoked';
        return 'error';
      })
      .catch((): RefreshOutcome => 'error')
      .finally(() => {
        refreshPromise = null;
      });
  }
  return refreshPromise;
}

export default function FetchInterceptor() {
  useEffect(() => {
    const originalFetch = window.fetch;
    window.fetch = async (...args) => {
      let response = await originalFetch(...args);

      const url = typeof args[0] === 'string' ? args[0] : (args[0] instanceof Request ? args[0].url : '');

      if (response.status === 401 && url && !isPublicAuthUrl(url)) {
        try {
          const outcome = await refreshAccessToken(originalFetch);

          if (outcome === 'ok') {
            // Retry the original request with the refreshed access cookie
            response = await originalFetch(...args);
          } else if (outcome === 'revoked') {
            emitSessionRevoked();
          }
        } catch (err) {
          console.error("Token refresh failed", err);
        }
      }
      return response;
    };

    return () => {
      window.fetch = originalFetch;
    };
  }, []);

  return null;
}
