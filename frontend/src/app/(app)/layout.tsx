'use client';

import React from 'react';
import { AuthProvider, useAuth } from '@/context/AuthContext';
import AppShell from '@/components/layout/AppShell';
import { InboxProvider } from '@/context/InboxContext';

function AuthenticatedAppGate({ children }: { children: React.ReactNode }) {
  const { user, isChecking } = useAuth();

  if (isChecking || !user) {
    // Render AppShell without InboxProvider until auth succeeds so unauthenticated
    // visits do not fire premature /api/conversations calls or Socket.IO connects.
    return <AppShell>{children}</AppShell>;
  }

  return (
    <InboxProvider>
      <AppShell>{children}</AppShell>
    </InboxProvider>
  );
}

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <AuthProvider>
      <AuthenticatedAppGate>{children}</AuthenticatedAppGate>
    </AuthProvider>
  );
}
