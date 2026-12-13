import { create } from 'zustand';
import { API_URL } from '@/lib/config';

// Audit logs are time-sensitive; use a shorter TTL
const TTL_MS = 15_000;
const PAGE_LIMIT = 25;

export interface AuditLogEntry {
  id: string;
  action: string;
  action_label?: string;
  category?: string;
  severity?: 'info' | 'warning' | 'critical';
  summary?: string;
  entity_type: string;
  entity_id: string | null;
  entity_label?: string | null;
  entity_sublabel?: string | null;
  ip_address: string | null;
  details?: Record<string, unknown> | null;
  timestamp: string;
  user: { full_name: string; email: string | null };
}

export interface AuditLogFilters {
  category?: string;
  action?: string;
  search?: string;
  force?: boolean;
}

interface AuditLogsStore {
  entries: AuditLogEntry[];
  isLoading: boolean;
  isLoadingMore: boolean;
  hasMore: boolean;
  nextCursor: string | null;
  category: string;
  action: string;
  search: string;
  error: string;
  lastFetchedAt: number;
  fetch: (options?: AuditLogFilters) => Promise<void>;
  fetchMore: () => Promise<void>;
  invalidate: () => void;
}

let requestSeq = 0;

function buildQueryUrl(params: {
  category: string;
  action: string;
  search: string;
  cursor?: string | null;
}): string {
  const qs = new URLSearchParams({ limit: String(PAGE_LIMIT) });
  if (params.category) qs.set('category', params.category);
  if (params.action) qs.set('action', params.action);
  if (params.search.trim()) qs.set('search', params.search.trim());
  if (params.cursor) qs.set('cursor', params.cursor);
  return `${API_URL}/api/admin/audit-logs?${qs.toString()}`;
}

export const useAuditLogsStore = create<AuditLogsStore>((set, get) => ({
  entries: [],
  isLoading: false,
  isLoadingMore: false,
  hasMore: false,
  nextCursor: null,
  category: '',
  action: '',
  search: '',
  error: '',
  lastFetchedAt: 0,

  fetch: async (options = {}) => {
    const state = get();
    const nextCategory = options.category !== undefined ? options.category : state.category;
    const nextAction = options.action !== undefined ? options.action : state.action;
    const nextSearch = options.search !== undefined ? options.search : state.search;
    const filterChanged =
      nextCategory !== state.category || nextAction !== state.action || nextSearch !== state.search;

    if (
      !options.force &&
      !filterChanged &&
      state.lastFetchedAt > 0 &&
      Date.now() - state.lastFetchedAt < TTL_MS
    ) {
      return;
    }

    const seq = ++requestSeq;
    set({
      isLoading: true,
      error: '',
      category: nextCategory,
      action: nextAction,
      search: nextSearch,
    });

    try {
      const url = buildQueryUrl({
        category: nextCategory,
        action: nextAction,
        search: nextSearch,
      });
      const res = await fetch(url, { credentials: 'include' });
      const payload = await res.json();
      if (seq !== requestSeq) return;
      if (res.ok) {
        const pagination = payload.pagination || {};
        set({
          entries: Array.isArray(payload.data) ? payload.data : [],
          hasMore: Boolean(pagination.has_more),
          nextCursor: pagination.next_cursor || null,
          lastFetchedAt: Date.now(),
        });
      } else {
        set({ error: payload.message || 'Failed to load audit logs.' });
      }
    } catch {
      if (seq !== requestSeq) return;
      set({ error: 'An unexpected error occurred.' });
    } finally {
      if (seq === requestSeq) {
        set({ isLoading: false });
      }
    }
  },

  fetchMore: async () => {
    const { isLoading, isLoadingMore, hasMore, nextCursor, category, action, search } = get();
    if (isLoading || isLoadingMore || !hasMore || !nextCursor) return;

    const seq = ++requestSeq;
    set({ isLoadingMore: true, error: '' });

    try {
      const url = buildQueryUrl({ category, action, search, cursor: nextCursor });
      const res = await fetch(url, { credentials: 'include' });
      const payload = await res.json();
      if (seq !== requestSeq) return;
      if (res.ok) {
        const incoming: AuditLogEntry[] = Array.isArray(payload.data) ? payload.data : [];
        const pagination = payload.pagination || {};
        set((prev) => ({
          entries: [
            ...prev.entries,
            ...incoming.filter((item) => !prev.entries.some((existing) => existing.id === item.id)),
          ],
          hasMore: Boolean(pagination.has_more),
          nextCursor: pagination.next_cursor || null,
        }));
      } else {
        set({ error: payload.message || 'Failed to load more audit logs.' });
      }
    } catch {
      if (seq !== requestSeq) return;
      set({ error: 'An unexpected error occurred.' });
    } finally {
      if (seq === requestSeq) {
        set({ isLoadingMore: false });
      }
    }
  },

  invalidate: () => set({ lastFetchedAt: 0 }),
}));
