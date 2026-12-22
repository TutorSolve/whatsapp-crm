import '@testing-library/jest-dom'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { useRouter } from 'next/navigation'
import { AuthProvider, useAuth } from '@/context/AuthContext';
import AppShell from '@/components/layout/AppShell'

jest.mock('next/navigation', () => ({
  useRouter: jest.fn(),
  usePathname: () => '/dashboard',
}))

function Greeting() {
  return <div>Hello {useAuth().user?.full_name}</div>;
}

describe('AppShell', () => {
  const mockReplace = jest.fn();

  beforeEach(() => {
    (useRouter as jest.Mock).mockReturnValue({ replace: mockReplace });
  });

  afterEach(() => {
    jest.clearAllMocks();
  });

  it('shows a loading state while verifying the session', () => {
    global.fetch = jest.fn(() => new Promise(() => {})) as jest.Mock;
    render(<AuthProvider><AppShell><div>Content</div></AppShell></AuthProvider>);
    expect(screen.getByText(/Loading/i)).toBeInTheDocument();
  });

  it('redirects to login when session verification fails', async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: false, status: 401 }) as jest.Mock;
    render(<AuthProvider><AppShell><div>Content</div></AppShell></AuthProvider>);
    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith('/login');
    });
  });

  it('renders children with the resolved user once authenticated', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: { id: '1', email: 'agent@test.com', full_name: 'Ann Agent', role: 'AGENT' } })
    }) as jest.Mock;

    render(<AuthProvider><AppShell><Greeting /></AppShell></AuthProvider>);

    await waitFor(() => {
      expect(screen.getByText('Hello Ann Agent')).toBeInTheDocument();
    });
  });

  it('only shows the Team nav link to admins', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: { id: '1', email: 'agent@test.com', full_name: 'Ann Agent', role: 'AGENT' } })
    }) as jest.Mock;

    render(<AuthProvider><AppShell><div>Content</div></AppShell></AuthProvider>);

    await waitFor(() => screen.getByText('Content'));
    expect(screen.queryByTitle('Team')).not.toBeInTheDocument();
    expect(screen.getByTitle('Inbox')).toBeInTheDocument();
  });

  it('shows the Team nav link to admins', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: { id: '1', email: 'admin@test.com', full_name: 'Ada Admin', role: 'ADMIN' } })
    }) as jest.Mock;

    render(<AuthProvider><AppShell><div>Content</div></AppShell></AuthProvider>);

    await waitFor(() => screen.getByText('Content'));
    expect(screen.getByTitle('Team')).toBeInTheDocument();
  });

  it('shows the Quick Replies nav link to managers', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: { id: '1', email: 'manager@test.com', full_name: 'Mo Manager', role: 'MANAGER' } })
    }) as jest.Mock;

    render(<AuthProvider><AppShell><div>Content</div></AppShell></AuthProvider>);

    await waitFor(() => screen.getByText('Content'));
    expect(screen.getByTitle('Quick Replies')).toBeInTheDocument();
  });

  it('shows the Quick Replies nav link to admins', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: { id: '1', email: 'admin@test.com', full_name: 'Ada Admin', role: 'ADMIN' } })
    }) as jest.Mock;

    render(<AuthProvider><AppShell><div>Content</div></AppShell></AuthProvider>);

    await waitFor(() => screen.getByText('Content'));
    expect(screen.getByTitle('Quick Replies')).toBeInTheDocument();
  });

  it('uses a short mobile label for Quick Replies so it does not wrap onto two lines in the bottom nav', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: { id: '1', email: 'admin@test.com', full_name: 'Ada Admin', role: 'ADMIN' } })
    }) as jest.Mock;

    render(<AuthProvider><AppShell><div>Content</div></AppShell></AuthProvider>);

    await waitFor(() => screen.getByText('Content'));
    const link = screen.getByTitle('Quick Replies');
    // Full label stays on the tooltip/title for accessibility and desktop,
    // but the visible mobile text must be short enough not to wrap in the
    // narrow bottom-nav slot (unlike "Team" or "Inbox", "Quick Replies" does).
    expect(link).toHaveAttribute('title', 'Quick Replies');
    expect(link.textContent).not.toContain('Quick Replies');
  });

  it('closes the status menu when clicking outside the nav', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: { id: '1', email: 'admin@test.com', full_name: 'Ada Admin', role: 'ADMIN' } })
    }) as jest.Mock;

    render(<AuthProvider><AppShell><div>Content</div></AppShell></AuthProvider>);
    await waitFor(() => screen.getByText('Content'));

    const profileButton = screen.getByRole('button', { name: /^Offline$/ });
    fireEvent.click(profileButton);
    expect(screen.getAllByRole('button', { name: /^Online$/i }).length).toBeGreaterThan(0);

    // Clicking the page content (outside the nav entirely) must close it --
    // previously the only way to close was the toggle button or the X.
    fireEvent.mouseDown(screen.getByText('Content'));

    expect(screen.queryAllByRole('button', { name: /^Online$/i }).length).toBe(0);
  });

  it('does not close the status menu when clicking inside it', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: { id: '1', email: 'admin@test.com', full_name: 'Ada Admin', role: 'ADMIN' } })
    }) as jest.Mock;

    render(<AuthProvider><AppShell><div>Content</div></AppShell></AuthProvider>);
    await waitFor(() => screen.getByText('Content'));

    fireEvent.click(screen.getByRole('button', { name: /^Offline$/ }));
    const onlineButtons = screen.getAllByRole('button', { name: /^Online$/i });

    fireEvent.mouseDown(onlineButtons[0]);
    // The click itself (handleUpdateStatus) is a separate concern covered
    // elsewhere; here we only care that the outside-click handler doesn't
    // spuriously fire for a click that's inside the nav.
    expect(screen.getAllByRole('button', { name: /Busy/i }).length).toBeGreaterThan(0);
  });

  it('logs out and redirects to login', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: { id: '1', email: 'admin@test.com', full_name: 'Ada Admin', role: 'ADMIN' } })
    }) as jest.Mock;

    render(<AuthProvider><AppShell><div>Content</div></AppShell></AuthProvider>);
    await waitFor(() => screen.getByText('Content'));

    fireEvent.click(screen.getByTitle('Logout'));

    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith('/login');
    });
    expect(global.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/api/auth/logout'),
      expect.objectContaining({ method: 'POST' })
    );
  });

  it('shows pending login approval count badge on the Team sidebar icon for admins', async () => {
    global.fetch = jest.fn().mockImplementation((url: string) => {
      if (typeof url === 'string' && url.includes('/api/admin/login-otps')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            status: 'success',
            data: [{ id: 'otp-1' }, { id: 'otp-2' }],
          }),
        });
      }
      if (typeof url === 'string' && url.includes('/api/admin/business-settings/status')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({ status: 'success', data: { is_open: true } }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({
          status: 'success',
          data: { id: '1', email: 'admin@test.com', full_name: 'Ada Admin', role: 'ADMIN' },
        }),
      });
    }) as jest.Mock;

    render(<AuthProvider><AppShell><div>Content</div></AppShell></AuthProvider>);
    await waitFor(() => screen.getByTitle('Team'));

    await waitFor(() => {
      const teamLink = screen.getByTitle('Team');
      expect(teamLink).toHaveTextContent('2');
    });
  });
});
