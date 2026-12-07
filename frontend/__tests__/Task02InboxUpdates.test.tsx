import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import '@testing-library/jest-dom';
import ChatList from '../src/components/inbox/ChatList';
import MessageThread from '../src/components/inbox/MessageThread';
import CrmSidebar from '../src/components/inbox/CrmSidebar';
import type { Conversation, Message } from '../src/types/inbox';
import type { CurrentUser } from '../src/types/auth';

const mockMarkAsRead = jest.fn();

jest.mock('@/context/AuthContext', () => ({
  useAuth: () => ({
    user: { id: 'agent_1', email: 'agent@crm.com', full_name: 'Anita Agent', role: 'AGENT' },
  }),
}));

jest.mock('@/context/InboxContext', () => ({
  useInbox: () => ({
    markAsRead: mockMarkAsRead,
  }),
}));

window.HTMLElement.prototype.scrollIntoView = jest.fn();

const sampleConv: Conversation = {
  id: 'conv_1',
  status: 'OPEN',
  unread_count: 1,
  last_message_preview: 'Hello there',
  last_message_at: '2026-12-07T06:00:00Z',
  assigned_agent_id: 'agent_1',
  assigned_agent_name: 'Anita Agent',
  masked_id: 'ABF3030',
  whatsapp_name: 'Rahul Sharma',
  profile_photo_url: null,
  tags: [],
  whatsapp_window_expires_at: new Date(Date.now() + 3600 * 1000).toISOString(),
};

const adminUser: CurrentUser = {
  id: 'admin_1',
  email: 'admin@crm.com',
  full_name: 'Admin User',
  role: 'ADMIN',
};

describe('Task 0.2 - Web CRM AAA1234 Pill, Debounced Server Search, and Two-Way Quoted Replies', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it('displays whatsapp_name alongside AAA1234 code pill in ChatList, MessageThread header, and CrmSidebar', async () => {
    global.fetch = jest.fn(() =>
      Promise.resolve({
        ok: true,
        json: () => Promise.resolve({ status: 'success', data: [] }),
      })
    ) as jest.Mock;

    render(<ChatList conversations={[sampleConv]} selectedId={null} onSelect={jest.fn()} />);
    expect(screen.getByText('Rahul Sharma')).toBeInTheDocument();
    expect(screen.getByText('ABF3030')).toBeInTheDocument();

    const { unmount } = render(<MessageThread conversationId="conv_1" conversation={sampleConv} />);
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /Rahul Sharma/i })).toBeInTheDocument();
    });
    expect(screen.getAllByText('ABF3030').length).toBeGreaterThanOrEqual(1);
    unmount();

    render(<CrmSidebar conversation={sampleConv} currentUser={adminUser} />);
    await waitFor(() => {
      expect(screen.getAllByText('Rahul Sharma').length).toBeGreaterThanOrEqual(1);
    });
    expect(screen.getAllByText('ABF3030').length).toBeGreaterThanOrEqual(2);
  });

  it('debounces search input by 300ms and calls onSearchChange without firing on mount', () => {
    jest.useFakeTimers();
    const onSearchChange = jest.fn();

    render(
      <ChatList
        conversations={[sampleConv]}
        selectedId={null}
        onSelect={jest.fn()}
        onSearchChange={onSearchChange}
      />
    );

    expect(onSearchChange).not.toHaveBeenCalled();

    const input = screen.getByPlaceholderText(/search/i);
    fireEvent.change(input, { target: { value: 'F30' } });

    act(() => {
      jest.advanceTimersByTime(250);
    });
    expect(onSearchChange).not.toHaveBeenCalled();

    act(() => {
      jest.advanceTimersByTime(60);
    });
    expect(onSearchChange).toHaveBeenCalledWith('F30');
  });

  it('renders inbound/outbound quoted previews, scrolls on click, and sends reply_to_message_id', async () => {
    const initialMessages: Message[] = [
      {
        id: 'm_orig',
        direction: 'INBOUND',
        sender_type: 'CUSTOMER',
        message_type: 'TEXT',
        text_body: 'What is the fee?',
        delivery_status: 'DELIVERED',
        timestamp: '2026-12-07T06:00:00Z',
      },
      {
        id: 'm_reply',
        direction: 'INBOUND',
        sender_type: 'CUSTOMER',
        message_type: 'TEXT',
        text_body: 'Also is there a discount?',
        delivery_status: 'DELIVERED',
        timestamp: '2026-12-07T06:01:00Z',
        reply_to_message_id: 'm_orig',
        reply_to_preview: {
          sender_label: 'Rahul Sharma',
          message_type: 'TEXT',
          text_snippet: 'What is the fee?',
        },
      },
      {
        id: 'm_note',
        direction: null,
        sender_type: 'INTERNAL_NOTE',
        message_type: 'TEXT',
        text_body: 'Internal handoff note',
        delivery_status: 'DELIVERED',
        timestamp: '2026-12-07T06:02:00Z',
      },
    ];

    global.fetch = jest.fn((url: string, opts?: RequestInit) => {
      if (url.includes('/messages') && (!opts?.method || opts.method === 'GET')) {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve({ status: 'success', data: initialMessages }),
        });
      }
      if (url.includes('/messages') && opts?.method === 'POST') {
        const sent = JSON.parse(opts.body as string);
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve({
            status: 'success',
            data: {
              id: 'm_out_1',
              direction: 'OUTBOUND',
              sender_type: 'AGENT',
              message_type: 'TEXT',
              text_body: sent.text,
              reply_to_message_id: sent.reply_to_message_id,
              reply_to_preview: {
                sender_label: 'Rahul Sharma',
                message_type: 'TEXT',
                text_snippet: 'What is the fee?',
              },
              delivery_status: 'SENT',
              timestamp: '2026-12-07T06:03:00Z',
            },
          }),
        });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ status: 'success', data: [] }) });
    }) as jest.Mock;

    render(<MessageThread conversationId="conv_1" conversation={sampleConv} />);

    await waitFor(() => {
      expect(screen.getByText('Also is there a discount?')).toBeInTheDocument();
    });

    // Quoted preview renders inside inbound bubble; clicking scrolls to original message
    const quotedCards = screen.getAllByRole('button', { name: /jump to quoted message/i });
    expect(quotedCards).toHaveLength(1);
    (window.HTMLElement.prototype.scrollIntoView as jest.Mock).mockClear();
    fireEvent.click(quotedCards[0]);
    expect(window.HTMLElement.prototype.scrollIntoView).toHaveBeenCalled();

    // Reply buttons exist for regular messages (2), NOT for INTERNAL_NOTE
    const replyButtons = screen.getAllByRole('button', { name: /reply to message/i });
    expect(replyButtons).toHaveLength(2);

    // Click Reply on first message -> shows banner above composer
    fireEvent.click(replyButtons[0]);
    expect(screen.getByText(/Replying to Rahul Sharma/i)).toBeInTheDocument();

    // Send reply -> sends reply_to_message_id and clears banner
    const textarea = screen.getByPlaceholderText(/^Message$/i);
    fireEvent.change(textarea, { target: { value: 'It is 5000 INR.' } });
    fireEvent.click(screen.getByRole('button', { name: /send message/i }));

    await waitFor(() => {
      expect(screen.getByText('It is 5000 INR.')).toBeInTheDocument();
    });

    const postCall = (global.fetch as jest.Mock).mock.calls.find(
      (c) => typeof c[0] === 'string' && c[0].endsWith('/api/conversations/conv_1/messages') && c[1]?.method === 'POST'
    );
    expect(postCall).toBeDefined();
    expect(JSON.parse(postCall[1].body)).toEqual({
      text: 'It is 5000 INR.',
      reply_to_message_id: 'm_orig',
    });
    expect(screen.queryByText(/Replying to Rahul Sharma/i)).not.toBeInTheDocument();
  });
});
