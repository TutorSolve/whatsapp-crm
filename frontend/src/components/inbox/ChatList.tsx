import React, { useState, useEffect, useRef, useCallback } from 'react';
import { User, MessageCircle, Search, UserCheck, FileText } from 'lucide-react';
import type { Conversation, MessageSearchResult } from '@/types/inbox';
import { useAuth } from '@/context/AuthContext';
import { getCountryBadge } from '@/lib/country';

interface ChatListProps {
  conversations: Conversation[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  isSocketConnected?: boolean;
  isLoading?: boolean;
  isFetchingMore?: boolean;
  hasMore?: boolean;
  fetchNextPage?: () => Promise<void>;
  onSearchChange?: (query: string) => void;
  messageResults?: MessageSearchResult[];
  isSearchingMessages?: boolean;
  onSelectMessage?: (conversationId: string, messageId: string) => void;
}

export default function ChatList({ conversations, selectedId, onSelect, isSocketConnected, isLoading, isFetchingMore, hasMore, fetchNextPage, onSearchChange, messageResults = [], isSearchingMessages = false, onSelectMessage }: ChatListProps) {
  const [searchQuery, setSearchQuery] = useState('');
  const [showUnreadOnly, setShowUnreadOnly] = useState(false);
  const [activeTagFilter, setActiveTagFilter] = useState<string | null>(null);
  const [assignmentFilter, setAssignmentFilter] = useState<'all' | 'mine' | 'unassigned'>('all');
  const { user } = useAuth();
  const hasMountedSearchRef = useRef(false);

  useEffect(() => {
    if (!hasMountedSearchRef.current) {
      hasMountedSearchRef.current = true;
      return;
    }
    if (!onSearchChange) return;
    const timer = setTimeout(() => {
      onSearchChange(searchQuery.trim());
    }, 300);
    return () => clearTimeout(timer);
  }, [searchQuery, onSearchChange]);

  const observerTarget = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const target = observerTarget.current;
    if (!target || !fetchNextPage) return;

    const observer = new IntersectionObserver(
      entries => {
        if (entries[0].isIntersecting && hasMore && !isLoading) {
          fetchNextPage();
        }
      },
      { threshold: 0.1 }
    );

    observer.observe(target);
    return () => observer.unobserve(target);
  }, [fetchNextPage, hasMore, isLoading]);

  const allTags = Array.from(new Set(conversations.flatMap((conv) => conv.tags || []))).sort();

  // Absolute time: "5:26 PM" today, "Sep 7" this year, "Sep 7, 2024" older
  const formatTime = (isoString: string | null) => {
    if (!isoString) return '';
    const date = new Date(isoString);
    const now = new Date();
    const isToday =
      date.getDate() === now.getDate() &&
      date.getMonth() === now.getMonth() &&
      date.getFullYear() === now.getFullYear();
    const isThisYear = date.getFullYear() === now.getFullYear();

    if (isToday) {
      return date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', hour12: true });
    }
    if (isThisYear) {
      return date.toLocaleDateString([], { month: 'short', day: 'numeric' });
    }
    return date.toLocaleDateString([], { month: 'short', day: 'numeric', year: 'numeric' });
  };

  const filteredConversations = conversations.filter((conv) => {
    // When server search is active via onSearchChange, trust the backend's
    // ranked & fuzzy matches (e.g. "Rhaul" -> "Rahul") instead of dropping them locally.
    const matchesSearch = onSearchChange
      ? true
      : (conv.whatsapp_name || '').toLowerCase().includes(searchQuery.toLowerCase()) ||
        (conv.masked_id || '').toLowerCase().includes(searchQuery.toLowerCase());
    const matchesUnread = showUnreadOnly ? (conv.unread_count > 0) : true;
    const matchesTag = activeTagFilter ? (conv.tags || []).includes(activeTagFilter) : true;

    let matchesAssignment = true;
    if (assignmentFilter === 'mine') {
      matchesAssignment = conv.assigned_agent_id === user?.id;
    } else if (assignmentFilter === 'unassigned') {
      matchesAssignment = !conv.assigned_agent_id;
    }

    return matchesSearch && matchesUnread && matchesTag && matchesAssignment;
  });

  return (
    <div className="flex flex-col h-full border-r border-[var(--color-border-subtle)] bg-[var(--color-bg-base)]">
      <div className="p-4 border-b border-[var(--color-border-subtle)] space-y-4">
        <div className="flex justify-between items-center">
          <div className="flex items-center gap-2">
            <h2 className="text-xl font-extrabold text-[var(--color-text-primary)] tracking-tight">Inbox</h2>
            <span
              className={`w-2 h-2 rounded-full ${isSocketConnected ? 'bg-green-500' : 'bg-[var(--color-text-muted)]'}`}
              title={isSocketConnected ? 'Live updates connected' : 'Live updates disconnected'}
            />
          </div>
          <div className="flex bg-[var(--color-bg-base)] p-1 rounded-lg">
            <button
              onClick={() => setShowUnreadOnly(false)}
              className={`px-3 py-1 text-xs rounded-md font-medium transition-all ${!showUnreadOnly ? 'bg-[var(--color-bg-surface)] text-[var(--color-brand-primary)] shadow-sm' : 'text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]'}`}
            >
              All
            </button>
            <button
              onClick={() => setShowUnreadOnly(true)}
              className={`px-3 py-1 text-xs rounded-md font-medium transition-all ${showUnreadOnly ? 'bg-[var(--color-bg-surface)] text-[var(--color-brand-primary)] shadow-sm' : 'text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]'}`}
            >
              Unread Only
            </button>
          </div>
        </div>

        <div className="flex bg-[var(--color-bg-surface)] p-1 rounded-lg border border-[var(--color-border-subtle)]">
          <button
            onClick={() => setAssignmentFilter('all')}
            className={`flex-1 px-3 py-1.5 text-xs rounded-md font-bold transition-all ${assignmentFilter === 'all' ? 'bg-[var(--color-brand-primary)] text-white shadow-sm' : 'text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-gray-100'}`}
          >
            All Chats
          </button>
          <button
            onClick={() => setAssignmentFilter('mine')}
            className={`flex-1 px-3 py-1.5 text-xs rounded-md font-bold transition-all ${assignmentFilter === 'mine' ? 'bg-[var(--color-brand-primary)] text-white shadow-sm' : 'text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-gray-100'}`}
          >
            My Chats
          </button>
          <button
            onClick={() => setAssignmentFilter('unassigned')}
            className={`flex-1 px-3 py-1.5 text-xs rounded-md font-bold transition-all ${assignmentFilter === 'unassigned' ? 'bg-[var(--color-brand-primary)] text-white shadow-sm' : 'text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-gray-100'}`}
          >
            Unassigned
          </button>
        </div>

        <div className="relative">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-[var(--color-text-muted)]" size={16} />
          <input
            type="text"
            placeholder="Search leads, messages, or files..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="w-full pl-9 pr-4 py-2 bg-[var(--color-bg-surface)] border border-[var(--color-border-subtle)] rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-emerald-100 focus:border-[var(--color-border-focus)] transition-shadow shadow-sm"
          />
        </div>

        {allTags.length > 0 && (
          <div className="flex gap-2 overflow-x-auto pb-1 -mb-1 [scrollbar-width:thin]">
            {allTags.map((tag) => {
              const isActive = activeTagFilter === tag;
              return (
                <button
                  key={tag}
                  type="button"
                  onClick={() => setActiveTagFilter(isActive ? null : tag)}
                  className={`shrink-0 px-3 py-1 text-xs font-semibold rounded-full border transition-colors whitespace-nowrap ${isActive
                      ? 'bg-[var(--color-brand-primary)] text-white border-[var(--color-brand-primary)]'
                      : 'bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] border-[var(--color-border-subtle)] hover:border-[var(--color-brand-primary)] hover:text-[var(--color-brand-primary)]'
                    }`}
                >
                  {tag}
                </button>
              );
            })}
          </div>
        )}
      </div>

      <div className="flex-1 overflow-y-auto">
        {isLoading ? (
          <div className="animate-pulse">
            {[...Array(6)].map((_, i) => (
              <div key={`skel-${i}`} className="p-4 py-5 border-b border-[var(--color-border-subtle)] flex items-center gap-4">
                <div className="w-12 h-12 rounded-full bg-gray-200 flex-shrink-0"></div>
                <div className="flex-1 space-y-2">
                  <div className="h-4 bg-gray-200 rounded w-1/2"></div>
                  <div className="h-3 bg-gray-200 rounded w-3/4"></div>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <>
            {searchQuery.trim().length >= 2 && (filteredConversations.length > 0 || messageResults.length > 0 || isSearchingMessages) && (
              <div className="px-4 py-2 text-[11px] font-bold uppercase tracking-wider text-[var(--color-text-muted)] bg-[var(--color-bg-base)] border-b border-[var(--color-border-subtle)]">
                Chats
              </div>
            )}
            {filteredConversations.map((conv) => (
              <div
                key={conv.id}
                role="button"
                tabIndex={0}
                onClick={() => onSelect(conv.id)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onSelect(conv.id);
                  }
                }}
                className={`p-4 md:p-4 py-5 cursor-pointer border-b border-[var(--color-border-subtle)] transition-all duration-200 hover:bg-[var(--color-bg-base)] flex items-center gap-4 focus:outline-none focus-visible:bg-[var(--color-bg-base)] ${selectedId === conv.id ? 'bg-emerald-50 border-l-4 border-l-[var(--color-brand-primary)]' : 'border-l-4 border-l-transparent'}`}
              >
                <div className="w-14 h-14 md:w-12 md:h-12 rounded-full bg-emerald-100 flex items-center justify-center text-[var(--color-brand-primary)] shadow-sm flex-shrink-0">
                  <User size={20} />
                </div>
                <div className="flex-1 min-w-0">
                  <div className="flex justify-between items-center mb-1">
                    <span className="font-bold truncate text-[var(--color-text-primary)] flex items-center gap-1.5 min-w-0">
                      <span className="truncate">{conv.whatsapp_name || conv.masked_id}</span>
                      {conv.whatsapp_name && conv.masked_id && (
                        <span className="shrink-0 font-mono text-[10px] font-semibold px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 border border-slate-200">
                          {conv.masked_id}
                        </span>
                      )}
                      {(() => {
                        const badge = getCountryBadge(conv.country_code, conv.country_name);
                        return badge ? (
                          <span className="shrink-0 text-[10px] font-medium px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-700 border border-emerald-200">
                            {badge.flag ? `${badge.flag} ` : ''}{badge.label}
                          </span>
                        ) : null;
                      })()}
                      {conv.status === 'BLOCKED' && (
                        <span className="shrink-0 text-[9px] font-extrabold uppercase px-1.5 py-0.5 rounded bg-red-100 text-red-700 border border-red-200">
                          Blocked
                        </span>
                      )}
                    </span>
                    <div className="flex items-center gap-2">
                      <span className="text-[10px] font-medium text-[var(--color-text-muted)] whitespace-nowrap">
                        {formatTime(conv.last_message_at)}
                      </span>
                      {conv.unread_count > 0 && (
                        <span className="bg-red-500 text-white text-[10px] px-1.5 py-0.5 rounded-full font-bold min-w-[18px] text-center">
                          {conv.unread_count}
                        </span>
                      )}
                    </div>
                  </div>
                  <p className={`text-sm truncate ${conv.unread_count > 0 ? 'font-semibold text-[var(--color-text-primary)]' : 'text-[var(--color-text-secondary)]'}`}>
                    {conv.last_message_preview || "No messages yet"}
                  </p>
                  {conv.assigned_agent_name && (
                    <div className="flex items-center gap-1 mt-1 text-[10px] font-medium text-[var(--color-text-muted)] truncate">
                      <UserCheck size={11} className="flex-shrink-0" />
                      <span className="truncate">Assigned to {conv.assigned_agent_name}</span>
                    </div>
                  )}
                  {conv.tags && conv.tags.length > 0 && (
                    <div className="flex gap-1 mt-1.5 overflow-hidden">
                      {conv.tags.slice(0, 2).map((tag) => (
                        <span
                          key={tag}
                          className="shrink-0 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-blue-50 text-blue-700 border border-blue-200"
                        >
                          {tag}
                        </span>
                      ))}
                      {conv.tags.length > 2 && (
                        <span className="shrink-0 px-2 py-0.5 rounded-full text-[10px] font-semibold text-[var(--color-text-muted)]">
                          +{conv.tags.length - 2}
                        </span>
                      )}
                    </div>
                  )}
                </div>
              </div>
            ))}
            {searchQuery.trim().length >= 2 && (isSearchingMessages || messageResults.length > 0) && (
              <div>
                <div className="px-4 py-2 text-[11px] font-bold uppercase tracking-wider text-[var(--color-text-muted)] bg-[var(--color-bg-base)] border-b border-[var(--color-border-subtle)]">
                  Messages &amp; Files
                </div>
                {isSearchingMessages ? (
                  <div className="px-4 py-3 text-xs text-[var(--color-text-secondary)]">
                    Searching messages &amp; files...
                  </div>
                ) : (
                  messageResults.map((hit) => (
                    <div
                      key={`${hit.conversation_id}:${hit.message_id}`}
                      role="button"
                      tabIndex={0}
                      onClick={() => (onSelectMessage ? onSelectMessage(hit.conversation_id, hit.message_id) : onSelect(hit.conversation_id))}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          if (onSelectMessage) {
                            onSelectMessage(hit.conversation_id, hit.message_id);
                          } else {
                            onSelect(hit.conversation_id);
                          }
                        }
                      }}
                      className="p-4 py-3.5 cursor-pointer border-b border-[var(--color-border-subtle)] hover:bg-[var(--color-bg-base)] transition-colors flex items-start gap-3 focus:outline-none focus-visible:bg-[var(--color-bg-base)]"
                    >
                      <div className="w-9 h-9 rounded-full bg-slate-100 flex items-center justify-center text-[var(--color-text-secondary)] flex-shrink-0 mt-0.5">
                        {hit.media_filename ? <FileText size={16} /> : <MessageCircle size={16} />}
                      </div>
                      <div className="flex-1 min-w-0">
                        <div className="flex justify-between items-center gap-2 mb-0.5">
                          <span className="font-bold text-sm truncate text-[var(--color-text-primary)] flex items-center gap-1.5 min-w-0">
                            <span className="truncate">{hit.whatsapp_name || hit.masked_id || 'Customer'}</span>
                            {hit.masked_id && (
                              <span className="shrink-0 font-mono text-[10px] font-semibold px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 border border-slate-200">
                                {hit.masked_id}
                              </span>
                            )}
                          </span>
                          <span className="text-[10px] font-medium text-[var(--color-text-muted)] whitespace-nowrap">
                            {formatTime(hit.timestamp)}
                          </span>
                        </div>
                        <p className="text-xs text-[var(--color-text-secondary)] truncate">
                          {hit.snippet || hit.media_filename || hit.text_body || hit.message_type}
                        </p>
                      </div>
                    </div>
                  ))
                )}
              </div>
            )}
            {filteredConversations.length === 0 && (searchQuery.trim().length < 2 || (!isSearchingMessages && messageResults.length === 0)) && (
              <div className="p-8 text-center text-[var(--color-text-secondary)] flex flex-col items-center justify-center h-full">
                <MessageCircle className="mb-3 opacity-30 text-[var(--color-text-muted)]" size={48} />
                <p className="font-medium text-[var(--color-text-secondary)]">No conversations found</p>
              </div>
            )}

            {/* Intersection Observer Target */}
            {(hasMore || isLoading || isFetchingMore) && (
              <div ref={observerTarget} className="py-4 flex justify-center">
                {(isLoading || isFetchingMore) && (
                  <div className="animate-pulse flex space-x-2 items-center">
                    <div className="h-2 w-2 bg-emerald-400 rounded-full"></div>
                    <div className="h-2 w-2 bg-emerald-400 rounded-full"></div>
                    <div className="h-2 w-2 bg-emerald-400 rounded-full"></div>
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
