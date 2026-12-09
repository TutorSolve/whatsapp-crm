import '@testing-library/jest-dom';
import { render, screen } from '@testing-library/react';
import AnalyticsPage from '@/app/(app)/admin/analytics/page';
import { AuthProvider } from '@/context/AuthContext';
import { useAnalyticsStore } from '@/store/analyticsStore';

jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: jest.fn() }),
}));

const admin = { id: '1', email: 'admin@test.com', full_name: 'Admin User', role: 'ADMIN' };

beforeEach(() => {
  useAnalyticsStore.setState(useAnalyticsStore.getInitialState(), true);
});

it('shows the analytics counters returned by the server', async () => {
  global.fetch = jest.fn().mockImplementation(async (url: string) => ({
    ok: true,
    json: async () => ({
      data: url.endsWith('/api/auth/me') ? admin : {
        total_agents: 2,
        online_agents: 1,
        total_conversations: 5,
        open_conversations: 2,
        resolved_conversations: 3,
      },
    }),
  }));

  render(<AuthProvider><AnalyticsPage /></AuthProvider>);

  expect(await screen.findByText('1 currently online')).toBeInTheDocument();
  expect(screen.getByText('Active Chats')).toBeInTheDocument();
  expect(screen.getByText('Resolved')).toBeInTheDocument();
});

it('does not fetch analytics for an agent', async () => {
  global.fetch = jest.fn().mockResolvedValue({
    ok: true,
    json: async () => ({ data: { ...admin, role: 'AGENT' } }),
  });

  render(<AuthProvider><AnalyticsPage /></AuthProvider>);

  expect(await screen.findByText('Access Restricted')).toBeInTheDocument();
  expect(global.fetch).not.toHaveBeenCalledWith(expect.stringContaining('/api/admin/analytics'), expect.anything());
});
