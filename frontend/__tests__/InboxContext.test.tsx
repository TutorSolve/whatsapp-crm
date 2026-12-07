import React from 'react';
import { renderHook, waitFor, act } from '@testing-library/react';
import { io } from 'socket.io-client';
import { InboxProvider, useInbox } from '../src/context/InboxContext';

jest.mock('socket.io-client', () => {
  const mSocket = {
    on: jest.fn(),
    off: jest.fn(),
    emit: jest.fn(),
    disconnect: jest.fn(),
  };
  return {
    io: jest.fn(() => mSocket),
  };
});

describe('InboxProvider - resync after socket reconnect', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: [] }),
    }) as jest.Mock;
  });

  it('refetches conversations when the socket reconnects after a disconnect, but not on the initial connect', async () => {
    const { result } = renderHook(() => useInbox(), {
      wrapper: ({ children }) => <InboxProvider>{children}</InboxProvider>,
    });

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false);
    });
    expect(global.fetch).toHaveBeenCalledTimes(1);

    const mockSocket = (io as jest.Mock).mock.results[0].value;
    const connectCallback = mockSocket.on.mock.calls.find((c: unknown[]) => c[0] === 'connect')[1];
    const disconnectCallback = mockSocket.on.mock.calls.find((c: unknown[]) => c[0] === 'disconnect')[1];

    // The very first connect is not a "reconnect" -- the mount effect already fetched.
    act(() => {
      connectCallback();
    });
    expect(global.fetch).toHaveBeenCalledTimes(1);

    // A real reconnect (disconnect, then connect again) must resync state,
    // since events emitted during the disconnect window would otherwise be
    // permanently missed.
    act(() => {
      disconnectCallback();
    });
    act(() => {
      connectCallback();
    });

    await waitFor(() => {
      expect(global.fetch).toHaveBeenCalledTimes(2);
    });
  });
});

describe('InboxProvider - message status updates', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: [] }),
    }) as jest.Mock;
  });

  it('exposes the latest message_status_updated payload from the socket', async () => {
    const { result } = renderHook(() => useInbox(), {
      wrapper: ({ children }) => <InboxProvider>{children}</InboxProvider>,
    });

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false);
    });

    expect(result.current.messageStatusUpdate).toBeNull();

    const mockSocket = (io as jest.Mock).mock.results[0].value;
    const statusCallback = mockSocket.on.mock.calls.find(
      (c: unknown[]) => c[0] === 'message_status_updated'
    )[1];

    const payload = { conversation_id: 'conv_1', message_id: 'msg_1', delivery_status: 'READ' };
    act(() => {
      statusCallback(payload);
    });

    expect(result.current.messageStatusUpdate).toEqual(payload);
  });
});

describe('InboxProvider - server search', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ status: 'success', data: [], has_more: false }),
    }) as jest.Mock;
  });

  it('queries /api/conversations?search=... when searchQuery updates and restores pagination when cleared', async () => {
    const { result } = renderHook(() => useInbox(), {
      wrapper: ({ children }) => <InboxProvider>{children}</InboxProvider>,
    });

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false);
    });

    await act(async () => {
      result.current.setSearchQuery('ABF3030');
    });

    await waitFor(() => {
      expect(global.fetch).toHaveBeenCalledWith(
        expect.stringContaining('/api/conversations?limit=20&search=ABF3030'),
        expect.any(Object)
      );
    });

    await act(async () => {
      result.current.setSearchQuery('');
    });

    await waitFor(() => {
      const lastUrl = (global.fetch as jest.Mock).mock.calls.at(-1)[0] as string;
      expect(lastUrl).toMatch(/\/api\/conversations\?limit=20$/);
    });
  });
});

describe('InboxProvider - real-time new_message updates under StrictMode', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('fetches conversations when new_message arrives for an unseen conversation and updates existing ones', async () => {
    let fetchCount = 0;
    global.fetch = jest.fn().mockImplementation(() => {
      fetchCount += 1;
      const convs = fetchCount === 1
        ? []
        : [{
            id: 'conv_new',
            status: 'OPEN',
            unread_count: 1,
            last_message_preview: 'Hello from webhook',
            last_message_at: '2026-12-07T10:00:00Z',
            assigned_agent_id: null,
            masked_id: 'ABF3030',
            whatsapp_name: 'Rahul Sharma',
            profile_photo_url: null,
          }];
      return Promise.resolve({
        ok: true,
        json: async () => ({ status: 'success', data: convs, has_more: false, total_unread: convs.length }),
      });
    }) as jest.Mock;

    const { result } = renderHook(() => useInbox(), {
      wrapper: ({ children }) => (
        <React.StrictMode>
          <InboxProvider>{children}</InboxProvider>
        </React.StrictMode>
      ),
    });

    await waitFor(() => {
      expect(result.current.isLoading).toBe(false);
    });
    expect(result.current.conversations).toEqual([]);

    const mockSocket = (io as jest.Mock).mock.results.at(-1)!.value;
    const newMsgCalls = mockSocket.on.mock.calls.filter((c: unknown[]) => c[0] === 'new_message');
    const newMsgCallback = newMsgCalls.at(-1)![1];

    await act(async () => {
      newMsgCallback({
        conversation_id: 'conv_new',
        message: {
          id: 'm1',
          text_body: 'Hello from webhook',
          preview: 'Hello from webhook',
          direction: 'INBOUND',
          sender_type: 'CUSTOMER',
          message_type: 'TEXT',
          delivery_status: 'DELIVERED',
          timestamp: '2026-12-07T10:00:00Z',
        },
      });
    });

    await waitFor(() => {
      expect(result.current.conversations).toHaveLength(1);
    });
    expect(result.current.conversations[0].masked_id).toBe('ABF3030');

    // Second message on same conversation updates preview & unread_count in-place
    await act(async () => {
      newMsgCallback({
        conversation_id: 'conv_new',
        message: {
          id: 'm2',
          text_body: 'Second message',
          preview: 'Second message',
          direction: 'INBOUND',
          sender_type: 'CUSTOMER',
          message_type: 'TEXT',
          delivery_status: 'DELIVERED',
          timestamp: '2026-12-07T10:01:00Z',
        },
      });
    });

    expect(result.current.conversations[0].last_message_preview).toBe('Second message');
    expect(result.current.conversations[0].unread_count).toBe(2);
  });

  it('sends cursor when paginating search results via fetchNextPage and appends page 2', async () => {
    const convPage1 = {
      id: 'conv_s1',
      status: 'OPEN',
      unread_count: 0,
      last_message_preview: 'First match',
      last_message_at: '2026-12-07T10:00:00Z',
      assigned_agent_id: null,
      masked_id: 'DEM1001',
      whatsapp_name: 'Demo 1',
      profile_photo_url: null,
    };
    const convPage2 = {
      ...convPage1,
      id: 'conv_s2',
      masked_id: 'DEM1002',
      whatsapp_name: 'Demo 2',
    };

    global.fetch = jest.fn().mockImplementation((url: string) => {
      if (url.includes('search=Demo') && url.includes('cursor=conv_s1')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({ status: 'success', data: [convPage2], has_more: false }),
        });
      }
      if (url.includes('search=Demo')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({ status: 'success', data: [convPage1], has_more: true }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({ status: 'success', data: [], has_more: false }),
      });
    }) as jest.Mock;

    const { result } = renderHook(() => useInbox(), {
      wrapper: ({ children }) => <InboxProvider>{children}</InboxProvider>,
    });

    await waitFor(() => expect(result.current.isLoading).toBe(false));

    await act(async () => {
      result.current.setSearchQuery('Demo');
    });

    await waitFor(() => {
      expect(result.current.conversations).toHaveLength(1);
      expect(result.current.hasMore).toBe(true);
    });

    await act(async () => {
      await result.current.fetchNextPage();
    });

    await waitFor(() => {
      expect(result.current.conversations).toHaveLength(2);
    });
    expect(result.current.conversations.map((c) => c.id)).toEqual(['conv_s1', 'conv_s2']);
    expect(result.current.hasMore).toBe(false);
    expect(global.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/api/conversations?limit=20&search=Demo&cursor=conv_s1'),
      expect.any(Object)
    );
  });

  it('preserves search relevance order and cursor across live new_message updates during pagination', async () => {
    // Top-ranked match is OLDER than second match (which happens whenever code/name rank beats recency).
    const topMatch = {
      id: 'conv_top_older',
      status: 'OPEN',
      unread_count: 0,
      last_message_preview: 'Old exact match',
      last_message_at: '2026-12-01T10:00:00Z',
      assigned_agent_id: null,
      masked_id: 'DEM0001',
      whatsapp_name: 'Demo Exact',
      profile_photo_url: null,
    };
    const secondMatch = {
      id: 'conv_second_newer',
      status: 'OPEN',
      unread_count: 0,
      last_message_preview: 'Newer partial match',
      last_message_at: '2026-12-07T09:00:00Z',
      assigned_agent_id: null,
      masked_id: 'XYZ9999',
      whatsapp_name: 'Other Demo',
      profile_photo_url: null,
    };
    const page2Match = {
      id: 'conv_page2',
      status: 'OPEN',
      unread_count: 0,
      last_message_preview: 'Page 2 match',
      last_message_at: '2026-12-02T10:00:00Z',
      assigned_agent_id: null,
      masked_id: 'DEM0003',
      whatsapp_name: 'Demo Three',
      profile_photo_url: null,
    };

    global.fetch = jest.fn().mockImplementation((url: string) => {
      if (url.includes('search=Demo') && url.includes('cursor=conv_second_newer')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({ status: 'success', data: [page2Match], has_more: false }),
        });
      }
      if (url.includes('search=Demo') && !url.includes('cursor=')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({ status: 'success', data: [topMatch, secondMatch], has_more: true }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({ status: 'success', data: [], has_more: false }),
      });
    }) as jest.Mock;

    const { result } = renderHook(() => useInbox(), {
      wrapper: ({ children }) => <InboxProvider>{children}</InboxProvider>,
    });

    await waitFor(() => expect(result.current.isLoading).toBe(false));

    await act(async () => {
      result.current.setSearchQuery('Demo');
    });

    await waitFor(() => {
      expect(result.current.conversations.map((c) => c.id)).toEqual(['conv_top_older', 'conv_second_newer']);
    });

    // Live message arrives on the second (newer) match while search is active
    const mockSocket = (io as jest.Mock).mock.results.at(-1)!.value;
    const newMsgCallback = mockSocket.on.mock.calls.find((c: unknown[]) => c[0] === 'new_message')![1];

    await act(async () => {
      newMsgCallback({
        conversation_id: 'conv_second_newer',
        message: {
          id: 'm_live',
          text_body: 'Live update on second',
          preview: 'Live update on second',
          direction: 'INBOUND',
          sender_type: 'CUSTOMER',
          message_type: 'TEXT',
          delivery_status: 'DELIVERED',
          timestamp: '2026-12-07T12:00:00Z',
        },
      });
    });

    // Relevance order must remain intact and cursor must still advance past conv_second_newer
    expect(result.current.conversations.map((c) => c.id)).toEqual(['conv_top_older', 'conv_second_newer']);
    expect(result.current.conversations[1].last_message_preview).toBe('Live update on second');

    await act(async () => {
      await result.current.fetchNextPage();
    });

    await waitFor(() => {
      expect(result.current.conversations.map((c) => c.id)).toEqual([
        'conv_top_older',
        'conv_second_newer',
        'conv_page2',
      ]);
    });
    expect(global.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/api/conversations?limit=20&search=Demo&cursor=conv_second_newer'),
      expect.any(Object)
    );
  });
});
