'use client';

import React, { createContext, useContext, useEffect, useRef, useState, useCallback } from 'react';
import { API_URL } from '@/lib/config';
import { useSocket } from '@/hooks/useSocket';
import { notificationSound } from '@/utils/notificationSound';
import type { Conversation, MessageSearchResult, NewMessagePayload } from '@/types/inbox';

export interface MessageStatusUpdatePayload {
  conversation_id: string;
  message_id: string;
  delivery_status: string;
}

interface InboxContextType {
  conversations: Conversation[];
  setConversations: React.Dispatch<React.SetStateAction<Conversation[]>>;
  loadError: string;
  newMessage: NewMessagePayload | null;
  messageStatusUpdate: MessageStatusUpdatePayload | null;
  totalUnreadCount: number;
  markAsRead: (conversationId: string) => void;
  isConnected: boolean;
  isLoading: boolean;
  isFetchingMore: boolean;
  hasMore: boolean;
  fetchNextPage: () => Promise<void>;
  activeConversationId: string | null;
  setActiveConversationId: (id: string | null) => void;
  searchQuery: string;
  setSearchQuery: (query: string) => void;
  messageSearchResults: MessageSearchResult[];
  isSearchingMessages: boolean;
  jumpTarget: { conversationId: string; messageId: string } | null;
  jumpedConversation: Conversation | null;
  jumpToMessage: (conversationId: string, messageId: string) => void;
  clearJumpTarget: () => void;
}

const InboxContext = createContext<InboxContextType | undefined>(undefined);

export function InboxProvider({ children }: { children: React.ReactNode }) {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [loadError, setLoadError] = useState('');
  const [newMessage, setNewMessage] = useState<NewMessagePayload | null>(null);
  const [messageStatusUpdate, setMessageStatusUpdate] = useState<MessageStatusUpdatePayload | null>(null);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const activeConversationIdRef = useRef<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isFetchingMore, setIsFetchingMore] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [totalUnreadCount, setTotalUnreadCount] = useState(0);
  const [searchQuery, setSearchQueryState] = useState('');
  const [messageSearchResults, setMessageSearchResults] = useState<MessageSearchResult[]>([]);
  const [isSearchingMessages, setIsSearchingMessages] = useState(false);
  const [jumpTarget, setJumpTarget] = useState<{ conversationId: string; messageId: string } | null>(null);
  const [jumpedConversation, setJumpedConversation] = useState<Conversation | null>(null);
  const searchQueryRef = useRef('');
  const conversationsRef = useRef<Conversation[]>([]);
  const nextCursorRef = useRef<string | null>(null);
  const isFetchingRef = useRef(false);
  const fetchSeqRef = useRef(0);
  const msgSearchSeqRef = useRef(0);

  useEffect(() => {
    conversationsRef.current = conversations;
  }, [conversations]);

  useEffect(() => {
    activeConversationIdRef.current = activeConversationId;
  }, [activeConversationId]);

  const { on, off, isConnected } = useSocket();

  const fetchConversations = useCallback(async (reset = true, cursor?: string, searchOverride?: string) => {
    const effectiveSearch = (searchOverride !== undefined ? searchOverride : searchQueryRef.current).trim();
    if (!reset && isFetchingRef.current) return;
    isFetchingRef.current = true;
    const reqSeq = ++fetchSeqRef.current;
    
    if (reset) {
      nextCursorRef.current = null;
      setIsLoading(true);
    } else {
      setIsFetchingMore(true);
    }

    try {
      let url = `${API_URL}/api/conversations?limit=20`;
      if (effectiveSearch) {
        url += `&search=${encodeURIComponent(effectiveSearch)}`;
      }
      if (!reset && cursor) {
        url += `&cursor=${encodeURIComponent(cursor)}`;
      }

      const res = await fetch(url, { credentials: 'include' });
      if (reqSeq !== fetchSeqRef.current) return;
      if (res.ok) {
        const body = await res.json();
        
        if (reset) {
          setConversations(body.data);
          if (body.total_unread !== undefined) {
            setTotalUnreadCount(body.total_unread);
          }
          nextCursorRef.current = body.data.length > 0 ? body.data[body.data.length - 1].id : null;
        } else {
          setConversations(prev => {
            const newConvs = body.data.filter((newC: Conversation) => !prev.find(p => p.id === newC.id));
            return [...prev, ...newConvs];
          });
          if (body.data.length > 0) {
            nextCursorRef.current = body.data[body.data.length - 1].id;
          }
        }
        setHasMore(Boolean(body.has_more));
        setLoadError('');
      } else {
        setLoadError('Failed to load conversations.');
      }
    } catch (err) {
      if (reqSeq !== fetchSeqRef.current) return;
      console.error('Failed to load conversations', err);
      setLoadError('Failed to load conversations.');
    } finally {
      if (reqSeq === fetchSeqRef.current) {
        setIsLoading(false);
        setIsFetchingMore(false);
        isFetchingRef.current = false;
      }
    }
  }, []);

  const fetchMessageSearch = useCallback(async (rawQuery: string) => {
    const trimmed = rawQuery.trim();
    const seq = ++msgSearchSeqRef.current;
    if (trimmed.length < 2) {
      setMessageSearchResults([]);
      setIsSearchingMessages(false);
      return;
    }

    setIsSearchingMessages(true);
    try {
      const res = await fetch(
        `${API_URL}/api/conversations/search-messages?q=${encodeURIComponent(trimmed)}&limit=20`,
        { credentials: 'include' }
      );
      if (seq !== msgSearchSeqRef.current) return;
      if (res.ok) {
        const body = await res.json();
        setMessageSearchResults(Array.isArray(body.data) ? body.data : []);
      } else {
        setMessageSearchResults([]);
      }
    } catch (err) {
      if (seq !== msgSearchSeqRef.current) return;
      console.error('Failed to search messages', err);
      setMessageSearchResults([]);
    } finally {
      if (seq === msgSearchSeqRef.current) {
        setIsSearchingMessages(false);
      }
    }
  }, []);

  const setSearchQuery = useCallback((query: string) => {
    searchQueryRef.current = query;
    setSearchQueryState(query);
    fetchConversations(true, undefined, query);
    void fetchMessageSearch(query);
  }, [fetchConversations, fetchMessageSearch]);

  const jumpToMessage = useCallback((conversationId: string, messageId: string) => {
    activeConversationIdRef.current = conversationId;
    setActiveConversationId(conversationId);
    setJumpTarget({ conversationId, messageId });
    const existing = conversationsRef.current.find((c) => c.id === conversationId);
    if (existing) {
      setJumpedConversation(existing);
      return;
    }
    fetch(`${API_URL}/api/conversations/${encodeURIComponent(conversationId)}`, { credentials: 'include' })
      .then((res) => (res.ok ? res.json() : null))
      .then((body) => {
        if (body?.data && activeConversationIdRef.current === conversationId) {
          setJumpedConversation(body.data);
        }
      })
      .catch((err) => console.error('Failed to hydrate jumped conversation', err));
  }, []);

  const clearJumpTarget = useCallback(() => {
    setJumpTarget(null);
  }, []);

  const fetchNextPage = useCallback(async () => {
    const cursor = nextCursorRef.current;
    if (cursor && hasMore) {
      await fetchConversations(false, cursor);
    }
  }, [fetchConversations, hasMore]);

  useEffect(() => {
    let active = true;
    queueMicrotask(() => {
      if (active) void fetchConversations();
    });
    return () => {
      active = false;
    };
  }, [fetchConversations]);

  // Any new_message/conversation_updated events emitted while disconnected
  // are permanently missed (no server-side replay), so a reconnect must
  // resync state -- but skip the very first connect, since the mount effect
  // above already fetched.
  const hasConnectedBeforeRef = useRef(false);
  useEffect(() => {
    if (!isConnected) return;
    if (!hasConnectedBeforeRef.current) {
      hasConnectedBeforeRef.current = true;
      return;
    }
    fetchConversations();
  }, [isConnected, fetchConversations]);

  useEffect(() => {
    const onNewMessage = (payload: NewMessagePayload) => {
      const { conversation_id, message } = payload;
      setNewMessage(payload);

      // Play chime strictly for inbound customer messages (NEVER for AGENT/SYSTEM/greetings/outbound)
      if (message.sender_type === 'CUSTOMER') {
        const isSame = activeConversationIdRef.current === conversation_id;
        notificationSound.play({ isSameConversation: isSame });
      }

      const existingConv = conversationsRef.current.find((c) => c.id === conversation_id);
      if (existingConv) {
        // If the message is from the customer, increment unread.
        // If from an agent, keep unread as is (since agents don't increment unread for themselves).
        const isCustomer = message.sender_type === 'CUSTOMER';

        if (isCustomer && (existingConv.unread_count || 0) === 0) {
          setTotalUnreadCount((prev) => prev + 1);
        }

        setConversations((prev: Conversation[]) => {
          const updated = prev.map((c) =>
            c.id === conversation_id
              ? {
                  ...c,
                  last_message_preview: message.preview || (message.text_body ?? '').substring(0, 50),
                  unread_count: isCustomer ? (c.unread_count || 0) + 1 : c.unread_count,
                  last_message_at: message.timestamp,
                }
              : c
          );
          // Preserve server relevance order when search is active; recency-sort only in normal inbox mode.
          if (searchQueryRef.current.trim()) {
            return updated;
          }
          return updated.sort((a, b) => new Date(b.last_message_at ?? 0).getTime() - new Date(a.last_message_at ?? 0).getTime());
        });
      } else {
        // New conversation created: fetch outside state updater so React StrictMode/Compiler
        // never triggers side-effects inside a reducer.
        fetchConversations();
      }
    };

    const onConversationUpdated = (payload: {
      conversation_id: string;
      whatsapp_window_expires_at?: string;
      status?: Conversation['status'];
      is_blocked?: boolean;
      country_code?: string | null;
      country_name?: string | null;
    }) => {
      setConversations(prev => prev.map(c => 
        c.id === payload.conversation_id 
          ? { 
              ...c, 
              ...(payload.whatsapp_window_expires_at !== undefined && { whatsapp_window_expires_at: payload.whatsapp_window_expires_at }),
              ...(payload.status !== undefined && { status: payload.status }),
              ...(payload.is_blocked !== undefined && { is_blocked: payload.is_blocked }),
              ...(payload.country_code !== undefined && { country_code: payload.country_code }),
              ...(payload.country_name !== undefined && { country_name: payload.country_name }),
            }
          : c
      ));
    };

    const onMessageStatusUpdated = (payload: MessageStatusUpdatePayload) => {
      setMessageStatusUpdate(payload);
    };

    on('new_message', onNewMessage as (...args: unknown[]) => void);
    on('conversation_updated', onConversationUpdated as (...args: unknown[]) => void);
    on('message_status_updated', onMessageStatusUpdated as (...args: unknown[]) => void);

    return () => {
      off('new_message', onNewMessage as (...args: unknown[]) => void);
      off('conversation_updated', onConversationUpdated as (...args: unknown[]) => void);
      off('message_status_updated', onMessageStatusUpdated as (...args: unknown[]) => void);
    };
  }, [on, off, fetchConversations]);

  const markAsRead = useCallback((conversationId: string) => {
    setConversations((prev) => {
      const conv = prev.find(c => c.id === conversationId);
      if (conv && (conv.unread_count || 0) > 0) {
        setTotalUnreadCount(count => Math.max(0, count - 1));
      }
      return prev.map(c => c.id === conversationId ? { ...c, unread_count: 0 } : c);
    });
  }, []);

  return (
    <InboxContext.Provider value={{
      conversations,
      setConversations,
      loadError,
      newMessage,
      messageStatusUpdate,
      totalUnreadCount,
      markAsRead,
      isConnected,
      isLoading,
      isFetchingMore,
      hasMore,
      fetchNextPage,
      activeConversationId,
      setActiveConversationId,
      searchQuery,
      setSearchQuery,
      messageSearchResults,
      isSearchingMessages,
      jumpTarget,
      jumpedConversation,
      jumpToMessage,
      clearJumpTarget,
    }}>
      {children}
    </InboxContext.Provider>
  );
}

export function useInbox() {
  const context = useContext(InboxContext);
  if (context === undefined) {
    throw new Error('useInbox must be used within an InboxProvider');
  }
  return context;
}
