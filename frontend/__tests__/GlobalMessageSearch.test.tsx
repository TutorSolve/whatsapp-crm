import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import '@testing-library/jest-dom';
import ChatList from '../src/components/inbox/ChatList';
import MessageThread from '../src/components/inbox/MessageThread';
import { InboxProvider, useInbox } from '../src/context/InboxContext';
import type { Conversation, MessageSearchResult } from '../src/types/inbox';

jest.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'agent-1', role: 'AGENT' } }),
}));

jest.mock('@/hooks/useSocket', () => ({
  useSocket: () => ({ on: jest.fn(), off: jest.fn(), isConnected: true }),
}));

jest.mock('@/utils/notificationSound', () => ({
  notificationSound: { play: jest.fn() },
}));

function makeConversation(overrides: Partial<Conversation>): Conversation {
  return {
    id: 'conv_default',
    status: 'OPEN',
    unread_count: 0,
    last_message_preview: null,
    last_message_at: null,
    assigned_agent_id: null,
    masked_id: 'SRH1001',
    whatsapp_name: 'Aarav Mehta',
    profile_photo_url: null,
    tags: [],
    ...overrides,
  };
}

describe('Global Message & File Search (Web)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    Element.prototype.scrollIntoView = jest.fn();
  });

  it('renders Chats and Messages & Files sections in ChatList and handles click-to-jump', () => {
    const onSelectMessage = jest.fn();
    const convs = [makeConversation({ id: 'conv-1', whatsapp_name: 'Aarav Mehta', masked_id: 'SRH1001' })];
    const messageResults: MessageSearchResult[] = [
      {
        message_id: 'msg-file-1',
        conversation_id: 'conv-2',
        customer_id: 'cust-2',
        whatsapp_name: 'Maya Lin',
        masked_id: 'SRH1002',
        message_type: 'DOCUMENT',
        sender_type: 'AGENT',
        direction: 'OUTBOUND',
        text_body: 'Attached worksheet',
        media_filename: 'Assignment_2_Final.pdf',
        snippet: 'Assignment_2_Final.pdf',
        timestamp: '2026-12-15T10:00:00+00:00',
      },
    ];

    render(
      <ChatList
        conversations={convs}
        selectedId={null}
        onSelect={jest.fn()}
        messageResults={messageResults}
        onSelectMessage={onSelectMessage}
      />
    );

    fireEvent.change(screen.getByPlaceholderText(/search leads/i), { target: { value: 'Assignment' } });

    expect(screen.getByText('Chats')).toBeInTheDocument();
    expect(screen.getByText('Messages & Files')).toBeInTheDocument();
    expect(screen.getByText('Maya Lin')).toBeInTheDocument();
    expect(screen.getByText('SRH1002')).toBeInTheDocument();
    expect(screen.getByText('Assignment_2_Final.pdf')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Assignment_2_Final.pdf'));
    expect(onSelectMessage).toHaveBeenCalledWith('conv-2', 'msg-file-1');
  });

  it('fetches /api/conversations/search-messages in InboxContext when query >= 2 chars', async () => {
    const fetchMock = jest.fn().mockImplementation((url: string) => {
      if (url.includes('/api/conversations/search-messages')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            status: 'success',
            data: [
              {
                message_id: 'msg-99',
                conversation_id: 'conv-99',
                customer_id: 'cust-99',
                whatsapp_name: 'Riya Kapoor',
                masked_id: 'SRH1099',
                message_type: 'TEXT',
                sender_type: 'CUSTOMER',
                direction: 'INBOUND',
                text_body: 'Need Assignment 2',
                media_filename: null,
                snippet: 'Need Assignment 2',
                timestamp: '2026-12-15T10:00:00+00:00',
              },
            ],
          }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({ status: 'success', data: [], has_more: false, total_unread: 0 }),
      });
    });
    global.fetch = fetchMock as jest.Mock;

    function Probe() {
      const { setSearchQuery, messageSearchResults } = useInbox();
      return (
        <div>
          <button onClick={() => setSearchQuery('Assignment')}>RunSearch</button>
          <span data-testid="hit-count">{messageSearchResults.length}</span>
        </div>
      );
    }

    render(
      <InboxProvider>
        <Probe />
      </InboxProvider>
    );

    await act(async () => {
      fireEvent.click(screen.getByText('RunSearch'));
    });

    await waitFor(() => {
      expect(screen.getByTestId('hit-count')).toHaveTextContent('1');
    });
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/api/conversations/search-messages?q=Assignment'),
      expect.objectContaining({ credentials: 'include' })
    );
  });

  it('loads ?around= window in MessageThread and highlights target message on jump', async () => {
    const onJumpHandled = jest.fn();
    const fetchMock = jest.fn().mockImplementation((url: string) => {
      if (url.includes('/messages')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            status: 'success',
            data: [
              {
                id: 'msg-target-42',
                direction: 'INBOUND',
                sender_type: 'CUSTOMER',
                message_type: 'TEXT',
                text_body: 'Assignment 2 question',
                delivery_status: 'DELIVERED',
                timestamp: '2026-12-15T10:00:00+00:00',
              },
            ],
          }),
        });
      }
      return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: [] }) });
    });
    global.fetch = fetchMock as jest.Mock;

    render(
      <InboxProvider>
        <MessageThread
          conversationId="conv-42"
          conversation={makeConversation({ id: 'conv-42' })}
          newMessage={null}
          targetMessageId="msg-target-42"
          onJumpHandled={onJumpHandled}
        />
      </InboxProvider>
    );

    await waitFor(() => {
      expect(screen.getByText('Assignment 2 question')).toBeInTheDocument();
    });
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/api/conversations/conv-42/messages?around=msg-target-42'),
      expect.objectContaining({ credentials: 'include' })
    );
    await waitFor(() => {
      expect(onJumpHandled).toHaveBeenCalled();
    });
    const highlightedBubble = screen.getByText('Assignment 2 question').closest('div.rounded-xl');
    expect(highlightedBubble).toHaveClass('ring-amber-400');
  });

  it('does not re-fetch messages without ?around= when targetMessageId clears after onJumpHandled', async () => {
    const fetchMock = jest.fn().mockImplementation((url: string) => {
      if (url.includes('/messages')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            status: 'success',
            data: [
              {
                id: 'msg-target-42',
                direction: 'INBOUND',
                sender_type: 'CUSTOMER',
                message_type: 'TEXT',
                text_body: 'Pinned jump message',
                delivery_status: 'DELIVERED',
                timestamp: '2026-12-15T10:00:00+00:00',
              },
            ],
          }),
        });
      }
      return Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: [] }) });
    });
    global.fetch = fetchMock as jest.Mock;

    function JumpHost() {
      const [target, setTarget] = React.useState<string | null>('msg-target-42');
      return (
        <InboxProvider>
          <MessageThread
            conversationId="conv-42"
            conversation={makeConversation({ id: 'conv-42' })}
            newMessage={null}
            targetMessageId={target}
            onJumpHandled={() => setTarget(null)}
          />
        </InboxProvider>
      );
    }

    render(<JumpHost />);
    await waitFor(() => {
      expect(screen.getByText('Pinned jump message')).toBeInTheDocument();
    });

    const messageCalls = fetchMock.mock.calls.filter(([u]: [string]) => u.includes('/api/conversations/conv-42/messages'));
    expect(messageCalls).toHaveLength(1);
    expect(messageCalls[0][0]).toContain('?around=msg-target-42');
  });

  it('ignores stale out-of-order search-messages responses and hydrates jumped conversation if missing', async () => {
    let resolveSlowSearch!: (val: unknown) => void;
    const fetchMock = jest.fn().mockImplementation((url: string) => {
      if (url.includes('/api/conversations/search-messages?q=Assignment')) {
        return new Promise((resolve) => {
          resolveSlowSearch = resolve;
        });
      }
      if (url.includes('/api/conversations/conv-old-99')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            status: 'success',
            data: makeConversation({ id: 'conv-old-99', whatsapp_name: 'Old Lead', masked_id: 'OLD9999' }),
          }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({ status: 'success', data: [], has_more: false, total_unread: 0 }),
      });
    });
    global.fetch = fetchMock as jest.Mock;

    function Probe() {
      const { setSearchQuery, messageSearchResults, jumpToMessage, jumpedConversation } = useInbox();
      return (
        <div>
          <button onClick={() => setSearchQuery('Assignment')}>StartSearch</button>
          <button onClick={() => setSearchQuery('')}>ClearSearch</button>
          <button onClick={() => jumpToMessage('conv-old-99', 'msg-old-1')}>JumpOld</button>
          <span data-testid="count">{messageSearchResults.length}</span>
          <span data-testid="jumped-name">{jumpedConversation?.whatsapp_name || ''}</span>
        </div>
      );
    }

    render(
      <InboxProvider>
        <Probe />
      </InboxProvider>
    );

    await act(async () => {
      fireEvent.click(screen.getByText('StartSearch'));
      fireEvent.click(screen.getByText('ClearSearch'));
    });

    await act(async () => {
      resolveSlowSearch({
        ok: true,
        json: async () => ({ status: 'success', data: [{ message_id: 'stale', conversation_id: 'c1' }] }),
      });
    });
    expect(screen.getByTestId('count')).toHaveTextContent('0');

    await act(async () => {
      fireEvent.click(screen.getByText('JumpOld'));
    });
    await waitFor(() => {
      expect(screen.getByTestId('jumped-name')).toHaveTextContent('Old Lead');
    });
  });
});
