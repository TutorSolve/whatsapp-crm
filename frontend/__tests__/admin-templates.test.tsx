import '@testing-library/jest-dom'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { AuthProvider } from '@/context/AuthContext';
import { useTemplatesStore } from '@/store/templatesStore';
import { useRouter } from 'next/navigation'
import TemplatesPage from '@/app/(app)/admin/templates/page'

jest.mock('next/navigation', () => ({
  useRouter: jest.fn(),
  usePathname: () => '/admin/templates',
}))

const mockTemplates = [
  { id: 't1', template_name: 'hello_world', meta_template_id: '9988776655', language_code: 'en_US', status: 'APPROVED', body: 'Hello there!' },
];

const mockAdminUser = { id: '1', email: 'admin@test.com', full_name: 'Admin User', role: 'ADMIN' };
const mockAgentUser = { id: '2', email: 'agent@test.com', full_name: 'Agent User', role: 'AGENT' };

describe('Admin Meta Templates Page', () => {
  beforeEach(() => {
    useTemplatesStore.setState(useTemplatesStore.getInitialState(), true);
    (useRouter as jest.Mock).mockReturnValue({ push: jest.fn() });
  });

  afterEach(() => {
    jest.clearAllMocks();
  });

  it('renders the template list', async () => {
    global.fetch = jest.fn().mockImplementation((url: string) => {
      if (url.includes('/api/auth/me')) {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockAdminUser }) });
      }
      return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockTemplates }) });
    });

    render(<AuthProvider><TemplatesPage /></AuthProvider>)

    await waitFor(() => {
      expect(screen.getByText('hello_world')).toBeInTheDocument();
    });
    expect(screen.getByText('en_US')).toBeInTheDocument();
    expect(screen.getByText('Hello there!')).toBeInTheDocument();
  });

  it('syncs templates from Meta and reloads the list', async () => {
    let synced = false;
    global.fetch = jest.fn().mockImplementation(async (url: string, opts?: RequestInit) => {
      if (url.includes('/api/auth/me')) {
        return { ok: true, json: async () => ({ status: 'success', data: mockAdminUser }) };
      }
      if (url.endsWith('/meta-templates/sync') && opts?.method === 'POST') {
        synced = true;
        return { ok: true, json: async () => ({ status: 'success' }) };
      }
      return { ok: true, json: async () => ({ status: 'success', data: synced ? mockTemplates : [] }) };
    });

    render(<AuthProvider><TemplatesPage /></AuthProvider>);
    await screen.findByText('No templates yet');
    fireEvent.click(screen.getByRole('button', { name: /sync from meta/i }));
    expect(await screen.findByText('hello_world')).toBeInTheDocument();
  });

  it('deletes a template via confirmation', async () => {
    global.fetch = jest.fn().mockImplementation((url: string, opts?: RequestInit) => {
      if (url.includes('/api/auth/me')) {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockAdminUser }) });
      }
      if (opts?.method === 'DELETE') {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success' }) });
      }
      return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockTemplates }) });
    });

    render(<AuthProvider><TemplatesPage /></AuthProvider>)
    await waitFor(() => screen.getByText('hello_world'));

    fireEvent.click(screen.getByTitle('Hide template'));
    fireEvent.click(screen.getByRole('button', { name: /^Delete$/i }));

    await waitFor(() => {
      expect(screen.queryByText('hello_world')).not.toBeInTheDocument();
    });
  });

  it('gives agents read-only access', async () => {
    global.fetch = jest.fn().mockImplementation((url: string) => {
      if (url.includes('/api/auth/me')) {
        return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: mockAgentUser }) });
      }
      return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: [] }) });
    });

    render(<AuthProvider><TemplatesPage /></AuthProvider>)

    await screen.findByRole('heading', { name: 'Message Templates' });
    expect(screen.queryByRole('button', { name: /sync/i })).not.toBeInTheDocument();
    expect(screen.queryByTitle('Hide template')).not.toBeInTheDocument();
  });
})
