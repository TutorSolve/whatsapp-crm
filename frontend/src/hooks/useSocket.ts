import { useCallback, useEffect, useRef, useState } from 'react';
import { io, Socket } from 'socket.io-client';
import { API_URL } from '@/lib/config';
import { emitSessionRevoked, fetchWithTimeout, type RefreshOutcome } from '@/lib/sessionEvents';

type SocketEventHandler = (...args: unknown[]) => void;

// Module-level (not per-hook-instance) so concurrent connect_error events
// share one in-flight refresh instead of each firing its own -- mirrors
// FetchInterceptor's dedup for the same reason.
let socketRefreshPromise: Promise<RefreshOutcome> | null = null;

function refreshAccessTokenForSocket(): Promise<RefreshOutcome> {
  if (!socketRefreshPromise) {
    socketRefreshPromise = fetchWithTimeout(fetch, `${API_URL}/api/auth/refresh`, {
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
        socketRefreshPromise = null;
      });
  }
  return socketRefreshPromise;
}

export function useSocket() {
  const [isConnected, setIsConnected] = useState(false);
  const socketRef = useRef<Socket | null>(null);

  useEffect(() => {
    let isDisposed = false;
    // Use empty string if API_URL is relative (e.g. proxy) or the actual API_URL
    const socketUrl = API_URL.startsWith('http') ? API_URL : window.location.origin;

    const socket = io(socketUrl, {
      withCredentials: true,
      transports: ['polling', 'websocket'], // Connect immediately via polling, then upgrade
    });

    socketRef.current = socket;

    socket.on('connect', () => {
      if (!isDisposed) setIsConnected(true);
    });

    socket.on('disconnect', () => {
      if (!isDisposed) setIsConnected(false);
    });

    socket.on('session_revoked', () => {
      if (isDisposed) return;
      isDisposed = true;
      socket.disconnect();
      emitSessionRevoked();
    });

    socket.on('connect_error', (err) => {
      if (isDisposed) return;
      console.warn('Socket connection error:', err.message);
      // A stale/expired access_token cookie is a common cause of a
      // reconnect failing -- unlike plain fetch() calls (see
      // FetchInterceptor), Socket.IO has no built-in way to retry after a
      // 401-equivalent, so proactively refresh here. If the refresh token is
      // also revoked (401/403), stop reconnecting and sign the user out cleanly.
      refreshAccessTokenForSocket().then((outcome) => {
        if (isDisposed) return;
        if (outcome === 'revoked') {
          socket.disconnect();
          emitSessionRevoked();
        }
      });
    });

    return () => {
      isDisposed = true;
      socket.disconnect();
      socketRef.current = null;
    };
  }, []);

  // Ref reads must happen in event handlers/effects, never during render, so
  // the raw socket instance is never returned directly -- these stable
  // wrappers defer the ref read until a consumer's own effect actually calls them.
  const on = useCallback((event: string, handler: SocketEventHandler) => {
    socketRef.current?.on(event, handler);
  }, []);

  const off = useCallback((event: string, handler: SocketEventHandler) => {
    socketRef.current?.off(event, handler);
  }, []);

  const emit = useCallback((event: string, ...args: unknown[]) => {
    socketRef.current?.emit(event, ...args);
  }, []);

  return { on, off, emit, isConnected };
}
