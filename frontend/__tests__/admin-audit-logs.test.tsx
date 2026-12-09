import '@testing-library/jest-dom'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { useRouter } from 'next/navigation'
import AuditLogsPage from '@/app/(app)/admin/audit-logs/page'
import { AuthProvider } from '@/context/AuthContext'
import { useAuditLogsStore } from '@/store/auditLogsStore'

function renderWithAuth(ui: React.ReactElement) {
  return render(<AuthProvider>{ui}</AuthProvider>);
}

jest.mock('next/navigation', () => ({
  useRouter: jest.fn(),
  usePathname: () => '/admin/audit-logs',
}))

const mockEntries = [
  {
    id: 'log-1',
    action: 'REVEAL_NUMBER',
    entity_type: 'CUSTOMER',
    entity_id: 'cust-1',
    ip_address: '127.0.0.1',
    timestamp: '2026-01-02T10:00:00Z',
    user: { full_name: 'Admin User', email: 'admin@test.com' },
  },
  {
    id: 'log-2',
    action: 'REVEAL_NUMBER',
    entity_type: 'CUSTOMER',
    entity_id: 'cust-2',
    ip_address: '10.0.0.5',
    timestamp: '2026-01-01T10:00:00Z',
    user: { full_name: 'Unknown User', email: null },
  },
];

const mockAdminUser = { id: '1', email: 'admin@test.com', full_name: 'Admin User', role: 'ADMIN' };
const mockAgentUser = { id: '2', email: 'agent@test.com', full_name: 'Agent User', role: 'AGENT' };

describe('Admin Audit Logs Page', () => {
  const mockPush = jest.fn();

  beforeEach(() => {
    (useRouter as jest.Mock).mockReturnValue({ push: mockPush, replace: jest.fn() });
    useAuditLogsStore.setState({
      entries: [],
      isLoading: false,
      isLoadingMore: false,
      hasMore: false,
      nextCursor: null,
      error: '',
      lastFetchedAt: 0,
    });
  });

  afterEach(() => {
    jest.clearAllMocks();
  });

  it('renders audit log entries for an admin', async () => {
    global.fetch = jest.fn().mockImplementation((url: string) => {
      if (url.includes('/api/auth/me')) {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockAdminUser }) });
      }
      return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockEntries }) });
    });

    renderWithAuth(<AuditLogsPage />)

    await waitFor(() => {
      expect(screen.getAllByText('REVEAL_NUMBER').length).toBeGreaterThan(0);
    });
    expect(screen.getAllByText(/Admin User/).length).toBeGreaterThan(0);
    expect(screen.getAllByText('cust-1').length).toBeGreaterThan(0);
    expect(screen.getAllByText('127.0.0.1').length).toBeGreaterThan(0);
  });

  it('falls back gracefully when the acting user has been deleted', async () => {
    global.fetch = jest.fn().mockImplementation((url: string) => {
      if (url.includes('/api/auth/me')) {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockAdminUser }) });
      }
      return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockEntries }) });
    });

    renderWithAuth(<AuditLogsPage />)

    await waitFor(() => {
      expect(screen.getAllByText('Unknown User').length).toBeGreaterThan(0);
    });
  });

  it('shows a not-authorized message for non-admin roles', async () => {
    global.fetch = jest.fn().mockImplementation((url: string) => {
      if (url.includes('/api/auth/me')) {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockAgentUser }) });
      }
      return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: [] }) });
    });

    renderWithAuth(<AuditLogsPage />)

    await waitFor(() => {
      expect(screen.getByText(/only administrators/i)).toBeInTheDocument();
    });
  });

  it('shows an empty state when there are no entries yet', async () => {
    global.fetch = jest.fn().mockImplementation((url: string) => {
      if (url.includes('/api/auth/me')) {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockAdminUser }) });
      }
      return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: [] }) });
    });

    renderWithAuth(<AuditLogsPage />)

    await waitFor(() => {
      expect(screen.getByText(/no audit log entries/i)).toBeInTheDocument();
    });
  });

  it('renders human-readable summaries, supports filtering, and loads next page via cursor', async () => {
    const page1 = [
      {
        id: 'log-10',
        action: 'CONVERSATION_MARKED_READ',
        action_label: 'Marked Chat Read',
        category: 'INBOX',
        severity: 'info',
        summary: 'Marked Priya Nair (HSP3063) chat as read',
        entity_type: 'CONVERSATION',
        entity_id: 'conv-uuid-1234',
        entity_label: 'Priya Nair (HSP3063)',
        ip_address: '127.0.0.1',
        timestamp: '2026-12-09T12:44:00Z',
        user: { full_name: 'System Admin', email: 'admin@crm.com' },
      },
    ];
    const page2 = [
      {
        id: 'log-11',
        action: 'REVEAL_NUMBER',
        action_label: 'Revealed Phone Number',
        category: 'SECURITY',
        severity: 'critical',
        summary: 'Revealed phone number for US Lead (XYZ1001)',
        entity_type: 'CUSTOMER',
        entity_id: 'cust-uuid-5678',
        entity_label: 'US Lead (XYZ1001)',
        ip_address: '198.51.100.1',
        timestamp: '2026-12-09T11:00:00Z',
        user: { full_name: 'System Admin', email: 'admin@crm.com' },
      },
    ];

    global.fetch = jest.fn().mockImplementation((url: string) => {
      if (url.includes('/api/auth/me')) {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockAdminUser }) });
      }
      if (url.includes('cursor=log-10')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({ status: 'success', data: page2, pagination: { limit: 25, has_more: false, next_cursor: null } }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({ status: 'success', data: page1, pagination: { limit: 25, has_more: true, next_cursor: 'log-10' } }),
      });
    });

    renderWithAuth(<AuditLogsPage />);

    await waitFor(() => {
      expect(screen.getAllByText('Marked Chat Read').length).toBeGreaterThan(0);
      expect(screen.getAllByText('Marked Priya Nair (HSP3063) chat as read').length).toBeGreaterThan(0);
    });

    // Load older page via pagination button
    fireEvent.click(screen.getByRole('button', { name: /load older logs/i }));
    await waitFor(() => {
      expect(screen.getAllByText('Revealed Phone Number').length).toBeGreaterThan(0);
    });

    // Apply Security filter
    fireEvent.click(screen.getByRole('button', { name: /^Security$/i }));
    await waitFor(() => {
      expect(global.fetch).toHaveBeenCalledWith(
        expect.stringContaining('category=SECURITY'),
        expect.any(Object)
      );
    });
  });

  it('keeps Load older logs visible even when a filtered scan window returned zero matches', async () => {
    global.fetch = jest.fn().mockImplementation((url: string) => {
      if (url.includes('/api/auth/me')) {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockAdminUser }) });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({
          status: 'success',
          data: [],
          pagination: { limit: 25, has_more: true, next_cursor: 'scan-cursor-1500' },
        }),
      });
    });

    renderWithAuth(<AuditLogsPage />);

    await waitFor(() => {
      expect(screen.getByText(/no audit log entries/i)).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /load older logs/i })).toBeInTheDocument();
    });
  });
})
