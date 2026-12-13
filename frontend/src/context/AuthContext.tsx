'use client';

import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { API_URL } from '@/lib/config';
import { fetchWithTimeout, SESSION_REVOKED_EVENT } from '@/lib/sessionEvents';
import type { CurrentUser } from '@/types/auth';

interface AuthContextType {
  user: CurrentUser | null;
  agentStatus: 'ONLINE' | 'BUSY' | 'OFFLINE';
  isChecking: boolean;
  setAgentStatus: (status: 'ONLINE' | 'BUSY' | 'OFFLINE') => void;
  handleLogout: () => Promise<void>;
  handleUpdateStatus: (newStatus: 'ONLINE' | 'BUSY' | 'OFFLINE') => Promise<void>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);
const VISIBILITY_RECHECK_MIN_MS = 5_000;

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [isChecking, setIsChecking] = useState(true);
  const [agentStatus, setAgentStatus] = useState<'ONLINE' | 'BUSY' | 'OFFLINE'>('OFFLINE');
  const lastVisibilityCheckRef = useRef(0);

  const forceLocalLogout = useCallback(() => {
    setUser(null);
    setAgentStatus('OFFLINE');
    setIsChecking(false);
    router.replace('/login');
  }, [router]);

  useEffect(() => {
    window.addEventListener(SESSION_REVOKED_EVENT, forceLocalLogout);
    return () => window.removeEventListener(SESSION_REVOKED_EVENT, forceLocalLogout);
  }, [forceLocalLogout]);

  useEffect(() => {
    let active = true;
    const verifySession = async () => {
      try {
        const res = await fetchWithTimeout(fetch, `${API_URL}/api/auth/me`, { credentials: 'include' });
        if (!active) return;
        if (!res.ok) {
          forceLocalLogout();
          return;
        }
        const body = await res.json();
        if (!active) return;
        setUser(body.data);
        if (body.data.agent_status) {
          setAgentStatus(body.data.agent_status);
        }
      } catch (err) {
        if (!active) return;
        console.error('Failed to verify session', err);
        forceLocalLogout();
      } finally {
        if (active) {
          setIsChecking(false);
        }
      }
    };
    verifySession();
    return () => {
      active = false;
    };
  }, [forceLocalLogout]);

  const handleLogout = async () => {
    try {
      await fetch(`${API_URL}/api/auth/logout`, { method: 'POST', credentials: 'include' });
    } catch (err) {
      console.error('Logout failed', err);
    } finally {
      forceLocalLogout();
    }
  };

  useEffect(() => {
    if (!user) return;

    const handleVisibilityChange = () => {
      if (document.visibilityState !== 'visible') return;
      const now = Date.now();
      if (now - lastVisibilityCheckRef.current < VISIBILITY_RECHECK_MIN_MS) return;
      lastVisibilityCheckRef.current = now;
      fetchWithTimeout(fetch, `${API_URL}/api/auth/me`, { credentials: 'include' })
        .then((res) => {
          if (res.status === 401 || res.status === 403) {
            forceLocalLogout();
          }
        })
        .catch(() => undefined);
    };

    document.addEventListener('visibilitychange', handleVisibilityChange);

    // Heartbeat every 5 minutes (300000 ms) to keep the agent online
    const heartbeatInterval = setInterval(async () => {
      try {
        await fetch(`${API_URL}/api/auth/heartbeat`, { method: 'PUT', credentials: 'include' });
      } catch (err) {
        console.error('Heartbeat failed', err);
      }
    }, 300000);

    return () => {
      document.removeEventListener('visibilitychange', handleVisibilityChange);
      clearInterval(heartbeatInterval);
    };
  }, [user, forceLocalLogout]);

  const handleUpdateStatus = async (newStatus: 'ONLINE' | 'BUSY' | 'OFFLINE') => {
    if (!user) return;

    // Optimistic update
    const previousStatus = agentStatus;
    setAgentStatus(newStatus);

    try {
      const res = await fetch(`${API_URL}/api/users/${user.id}/status`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ agent_status: newStatus, agent_status_reason: 'MANUAL' })
      });
      if (!res.ok) {
        setAgentStatus(previousStatus);
        console.error('Failed to update status on server');
      }
    } catch (err) {
      setAgentStatus(previousStatus);
      console.error('Failed to update status', err);
    }
  };

  return (
    <AuthContext.Provider value={{ user, agentStatus, isChecking, setAgentStatus, handleLogout, handleUpdateStatus }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}
