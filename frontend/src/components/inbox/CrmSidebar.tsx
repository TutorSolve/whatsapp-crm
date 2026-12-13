import React, { useState, useEffect } from 'react';
import { Info, User, Clock, Copy, Check, ChevronDown, Circle, Ban } from 'lucide-react';
import type { Conversation } from '@/types/inbox';
import type { CurrentUser } from '@/types/auth';
import { ConfirmModal } from '@/components/ui/ConfirmModal';

interface CrmSidebarProps {
  conversation: Conversation | null | undefined;
  currentUser: CurrentUser;
  onAddNote?: () => void;
  onStatusChange?: (conversationId: string, newStatus: Conversation['status']) => void;
  onTagsChange?: (conversationId: string, tags: string[]) => void;
  onAssignChange?: (conversationId: string, agentId: string | null, agentName: string | null) => void;
}

import { API_URL } from '@/lib/config';
import { getCountryBadge } from '@/lib/country';

interface MasterTag {
  id: string;
  name: string;
  color_hex: string;
}

export default function CrmSidebar(props: CrmSidebarProps) {
  const [masterTags, setMasterTags] = useState<MasterTag[]>([]);
  const [assignableUsers, setAssignableUsers] = useState<CurrentUser[]>([]);

  useEffect(() => {
    const fetchMasterTags = async () => {
      try {
        const res = await fetch(`${API_URL}/api/admin/tags`, { credentials: 'include' });
        if (res.ok) {
          const body = await res.json();
          if (Array.isArray(body.data)) {
            setMasterTags(body.data);
          }
        }
      } catch (err) {
        console.error('Failed to fetch tags', err);
      }
    };

    const fetchAssignableUsers = async () => {
      try {
        const res = await fetch(`${API_URL}/api/users/assignable`, { credentials: 'include' });
        if (res.ok) {
          const body = await res.json();
          if (Array.isArray(body.data)) {
            setAssignableUsers(body.data);
          }
        }
      } catch (err) {
        console.error('Failed to fetch assignable users', err);
      }
    };

    fetchMasterTags();
    fetchAssignableUsers();
  }, []);

  return (
    <ConversationSidebar
      key={props.conversation?.id}
      {...props}
      masterTags={masterTags}
      assignableUsers={assignableUsers}
    />
  );
}

function ConversationSidebar({
  conversation, currentUser, onAddNote, onStatusChange, onTagsChange, onAssignChange,
  masterTags, assignableUsers,
}: CrmSidebarProps & { masterTags: MasterTag[]; assignableUsers: CurrentUser[] }) {
  const [copied, setCopied] = useState(false);
  const [isAddingTag, setIsAddingTag] = useState(false);
  const [tagEdits, setTagEdits] = useState<{ source?: string[]; tags: string[] } | null>(null);
  const conversationTags = conversation?.tags;
  const localTags = tagEdits && tagEdits.source === conversationTags ? tagEdits.tags : conversationTags ?? [];
  const [isUpdating, setIsUpdating] = useState(false);
  const [isAssigning, setIsAssigning] = useState(false);
  const [showAssignDropdown, setShowAssignDropdown] = useState(false);

  const [revealedNumber, setRevealedNumber] = useState<string | null>(null);
  const [isRevealing, setIsRevealing] = useState(false);
  const [revealError, setRevealError] = useState('');
  const [isMarkingResolved, setIsMarkingResolved] = useState(false);
  const [resolveError, setResolveError] = useState('');
  const [showResolveConfirm, setShowResolveConfirm] = useState(false);
  const [isBlocking, setIsBlocking] = useState(false);
  const [blockError, setBlockError] = useState('');
  const [showBlockConfirm, setShowBlockConfirm] = useState(false);
  const [showUnblockConfirm, setShowUnblockConfirm] = useState(false);

  const handleAssign = async (agentId: string | null, agentName: string | null = null) => {
    if (!conversation) return;
    setIsAssigning(true);
    try {
      const res = await fetch(`${API_URL}/api/conversations/${conversation.id}/assign`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ assigned_agent_id: agentId })
      });
      if (res.ok) {
        onAssignChange?.(conversation.id, agentId, agentName);
      } else {
        console.error("Failed to assign agent");
      }
    } catch (err) {
      console.error('Failed to assign agent', err);
    } finally {
      setIsAssigning(false);
    }
  };

  const handleUpdateTags = async (updatedTags: string[]) => {
    if (!conversation) return;
    setIsUpdating(true);
    try {
      const res = await fetch(`${API_URL}/api/conversations/${conversation.id}/tags`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ tags: updatedTags })
      });
      if (res.ok) {
        setTagEdits({ source: conversationTags, tags: updatedTags });
        onTagsChange?.(conversation.id, updatedTags);
      }
    } catch (err) {
      console.error('Failed to update tags', err);
    } finally {
      setIsUpdating(false);
    }
  };

  const handlePickTag = (tagName: string) => {
    if (!localTags.includes(tagName)) {
      handleUpdateTags([...localTags, tagName]);
    }
    setIsAddingTag(false);
  };

  const handleRemoveTag = (tagToRemove: string) => {
    handleUpdateTags(localTags.filter(t => t !== tagToRemove));
  };

  if (!conversation) {
    return (
      <div className="flex h-full items-center justify-center bg-[var(--color-bg-surface)] border-l border-[var(--color-border-subtle)]">
        <p className="text-[var(--color-text-muted)] flex items-center gap-2">
          <Info size={16} /> CRM Context
        </p>
      </div>
    );
  }

  const handleCopyAlias = () => {
    if (revealedNumber) {
      navigator.clipboard.writeText(revealedNumber);
    } else if (conversation.masked_id) {
      navigator.clipboard.writeText(conversation.masked_id);
    }
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleMarkResolved = async () => {
    if (!conversation) return;
    setShowResolveConfirm(false);
    setIsMarkingResolved(true);
    setResolveError('');
    try {
      const res = await fetch(`${API_URL}/api/conversations/${conversation.id}/status`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ status: 'RESOLVED' })
      });
      if (res.ok) {
        onStatusChange?.(conversation.id, 'RESOLVED');
      } else {
        const data = await res.json().catch(() => null);
        setResolveError(data?.message || 'Failed to mark resolved');
      }
    } catch (err) {
      setResolveError('Network error');
    } finally {
      setIsMarkingResolved(false);
    }
  };

  const handleReopenChat = async () => {
    if (!conversation) return;
    try {
      const res = await fetch(`${API_URL}/api/conversations/${conversation.id}/status`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ status: 'OPEN' })
      });
      if (res.ok) {
        onStatusChange?.(conversation.id, 'OPEN');
      } else {
        console.error('Failed to reopen chat');
      }
    } catch (err) {
      console.error('Network error', err);
    }
  };

  const handleBlockCustomer = async () => {
    if (!conversation) return;
    setShowBlockConfirm(false);
    setIsBlocking(true);
    setBlockError('');
    try {
      const res = await fetch(`${API_URL}/api/conversations/${conversation.id}/block`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include'
      });
      if (res.ok) {
        onStatusChange?.(conversation.id, 'BLOCKED');
      } else {
        const data = await res.json().catch(() => null);
        setBlockError(data?.message || 'Failed to block customer');
      }
    } catch (err) {
      setBlockError('Network error');
    } finally {
      setIsBlocking(false);
    }
  };

  const handleUnblockCustomer = async () => {
    if (!conversation) return;
    setShowUnblockConfirm(false);
    setIsBlocking(true);
    setBlockError('');
    try {
      const res = await fetch(`${API_URL}/api/conversations/${conversation.id}/unblock`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include'
      });
      if (res.ok) {
        onStatusChange?.(conversation.id, 'OPEN');
      } else {
        const data = await res.json().catch(() => null);
        setBlockError(data?.message || 'Failed to unblock customer');
      }
    } catch (err) {
      setBlockError('Network error');
    } finally {
      setIsBlocking(false);
    }
  };

  const handleRevealNumber = async () => {
    setIsRevealing(true);
    setRevealError('');
    try {
      const res = await fetch(`${API_URL}/api/admin/reveal-number`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ conversation_id: conversation.id })
      });
      const data = await res.json();
      if (res.ok) {
        setRevealedNumber(data.data.real_phone_number);
      } else {
        setRevealError(data.message || 'Failed to reveal number');
      }
    } catch (err) {
      setRevealError('Network error');
    } finally {
      setIsRevealing(false);
    }
  };

  return (
    <div className="h-full bg-[var(--color-bg-surface)] border-l border-[var(--color-border-subtle)] p-6 overflow-y-auto shadow-[-4px_0_15px_-3px_rgba(0,0,0,0.02)]">
      <h3 className="text-lg font-bold text-[var(--color-text-primary)] mb-8 flex items-center gap-2 border-b border-[var(--color-border-subtle)] pb-4">
        <Info size={20} className="text-[var(--color-brand-primary)]" />
        CRM Details
      </h3>

      <div className="space-y-8">
        {/* Profile Card */}
        <div className="flex flex-col items-center gap-4 bg-gradient-to-b from-emerald-50/50 to-transparent p-6 rounded-2xl border border-emerald-100/50">
          <div className="w-16 h-16 rounded-full bg-emerald-100 flex items-center justify-center text-[var(--color-brand-active)] shadow-inner">
            <User size={32} />
          </div>
          <div className="text-center">
            <p className="text-lg font-bold text-[var(--color-text-primary)]">{conversation.whatsapp_name || "Unknown Customer"}</p>
            <div className="flex items-center justify-center gap-2 mt-2">
              <p className="text-xs font-mono font-semibold text-slate-700 bg-slate-100 border border-slate-200 px-2.5 py-1 rounded-md shadow-sm">
                {revealedNumber ? revealedNumber : conversation.masked_id}
              </p>
              <button
                onClick={handleCopyAlias}
                className="text-[var(--color-text-muted)] hover:text-[var(--color-brand-primary)] transition-colors p-1"
                title="Copy Number"
              >
                {copied ? <Check size={14} className="text-[var(--color-status-success)]" /> : <Copy size={14} />}
              </button>
            </div>
            {(() => {
              const badge = getCountryBadge(conversation.country_code, conversation.country_name);
              return badge ? (
                <p className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-emerald-700 bg-emerald-50 border border-emerald-200 px-2.5 py-0.5 rounded-full">
                  {badge.flag ? <span>{badge.flag}</span> : null}
                  <span>{badge.label}</span>
                </p>
              ) : null;
            })()}
            {!revealedNumber && currentUser.role === 'ADMIN' && (
              <div className="mt-3">
                <button
                  onClick={handleRevealNumber}
                  disabled={isRevealing}
                  className="text-[10px] uppercase font-bold tracking-wider px-3 py-1.5 rounded-full border border-red-200 text-red-600 hover:bg-red-50 hover:border-red-300 transition-colors shadow-sm bg-[var(--color-bg-surface)]"
                  title="Reveal Masked Number"
                >
                  {isRevealing ? 'Revealing...' : 'Reveal Number'}
                </button>
                {revealError && <p className="text-[var(--color-status-error)] text-xs mt-1">{revealError}</p>}
              </div>
            )}
          </div>
        </div>

        {/* Quick Actions */}
        <div>
          <h4 className="text-xs font-bold text-[var(--color-text-muted)] uppercase tracking-wider mb-3">Quick Actions</h4>
          <div className="grid grid-cols-2 gap-2">
            <button
              onClick={onAddNote}
              disabled={!onAddNote || conversation.status === 'BLOCKED'}
              title={onAddNote ? 'Add an internal note' : 'Not available here'}
              className="py-2 px-3 text-xs font-semibold bg-[var(--color-bg-base)] border border-[var(--color-border-subtle)] rounded-lg text-[var(--color-text-primary)] hover:border-[var(--color-brand-primary)] hover:text-[var(--color-brand-primary)] transition-colors disabled:text-[var(--color-text-muted)] disabled:cursor-not-allowed disabled:hover:border-[var(--color-border-subtle)] disabled:hover:text-[var(--color-text-muted)]"
            >
              Add Note
            </button>
            <button
              onClick={() => setShowResolveConfirm(true)}
              disabled={isMarkingResolved || conversation.status === 'RESOLVED' || conversation.status === 'BLOCKED'}
              title={conversation.status === 'RESOLVED' ? 'Already resolved' : 'Mark this conversation resolved'}
              className="py-2 px-3 text-xs font-semibold bg-[var(--color-bg-base)] border border-[var(--color-border-subtle)] rounded-lg text-[var(--color-text-primary)] hover:border-[var(--color-brand-primary)] hover:text-[var(--color-brand-primary)] transition-colors disabled:text-[var(--color-text-muted)] disabled:cursor-not-allowed disabled:hover:border-[var(--color-border-subtle)] disabled:hover:text-[var(--color-text-muted)]"
            >
              {isMarkingResolved ? 'Marking...' : 'Mark Resolved'}
            </button>
          </div>
          <div className="mt-2">
            {conversation.status === 'BLOCKED' ? (
              <button
                onClick={() => setShowUnblockConfirm(true)}
                disabled={isBlocking}
                className="w-full py-2 px-3 text-xs font-semibold bg-emerald-50 border border-emerald-300 rounded-lg text-emerald-800 hover:bg-emerald-100 hover:border-emerald-400 transition-colors disabled:opacity-50 flex items-center justify-center gap-1.5 shadow-sm"
              >
                {isBlocking ? 'Unblocking...' : 'Unblock Contact'}
              </button>
            ) : (
              <button
                onClick={() => setShowBlockConfirm(true)}
                disabled={isBlocking}
                className="w-full py-2 px-3 text-xs font-semibold bg-[var(--color-bg-surface)] border border-red-200 rounded-lg text-red-600 hover:bg-red-50 hover:border-red-300 transition-colors disabled:opacity-50 flex items-center justify-center gap-1.5 shadow-sm"
              >
                <Ban size={13} className="text-red-500" />
                {isBlocking ? 'Blocking...' : 'Block Contact'}
              </button>
            )}
            {blockError && <p className="text-[var(--color-status-error)] text-xs mt-2">{blockError}</p>}
          </div>
          {resolveError && <p className="text-[var(--color-status-error)] text-xs mt-2">{resolveError}</p>}
        </div>

        {showResolveConfirm && (
          <ConfirmModal
            title="Mark this conversation as resolved?"
            description="The customer's chat will be marked resolved. You (or anyone else) can still reopen it later by messaging again, but this isn't something to click by accident."
            confirmLabel="Yes, Mark Resolved"
            onConfirm={handleMarkResolved}
            onCancel={() => setShowResolveConfirm(false)}
          />
        )}

        {showBlockConfirm && (
          <ConfirmModal
            title="Block this customer?"
            description="This customer will be blocked on WhatsApp. Any further incoming messages from them will be dropped, and agents will not be able to send messages until unblocked."
            confirmLabel="Yes"
            onConfirm={handleBlockCustomer}
            onCancel={() => setShowBlockConfirm(false)}
          />
        )}

        {showUnblockConfirm && (
          <ConfirmModal
            title="Unblock this customer?"
            description="This customer will be unblocked on WhatsApp and will be able to message your business again."
            confirmLabel="Yes"
            onConfirm={handleUnblockCustomer}
            onCancel={() => setShowUnblockConfirm(false)}
          />
        )}

        {/* Tags */}
        <div>
          <h4 className="text-xs font-bold text-[var(--color-text-muted)] uppercase tracking-wider mb-3 flex items-center justify-between">
            Tags
            <button 
              onClick={() => setIsAddingTag(!isAddingTag)} 
              className="text-[var(--color-brand-primary)] hover:bg-emerald-50 p-1 rounded transition-colors"
            >
              <Check size={14} className="hidden" /> + Add
            </button>
          </h4>
          <div className="flex flex-wrap gap-2">
            {localTags.map(tag => {
              const color = masterTags.find(t => t.name === tag)?.color_hex ?? '#3B82F6';
              return (
                <span
                  key={tag}
                  className="pl-2 pr-1.5 py-1 rounded-full text-xs font-semibold bg-[var(--color-bg-base)] border border-[var(--color-border-subtle)] text-[var(--color-text-primary)] flex items-center gap-1.5 group"
                >
                  <span className="w-2 h-2 rounded-full flex-shrink-0" style={{ backgroundColor: color }} />
                  {tag}
                  <button
                    onClick={() => handleRemoveTag(tag)}
                    disabled={isUpdating}
                    title={`Remove tag "${tag}"`}
                    aria-label={`Remove tag "${tag}"`}
                    className="opacity-0 group-hover:opacity-100 text-[var(--color-text-muted)] hover:text-[var(--color-status-error)] transition-opacity"
                  >
                    &times;
                  </button>
                </span>
              );
            })}
            {localTags.length === 0 && !isAddingTag && (
              <span className="text-xs text-[var(--color-text-muted)] italic">No tags assigned</span>
            )}
          </div>
          {isAddingTag && (
            <div className="mt-2 p-2 bg-[var(--color-bg-base)] border border-[var(--color-border-subtle)] rounded-lg flex flex-wrap gap-2">
              {(() => {
                const availableTags = masterTags.filter(t => !localTags.includes(t.name));
                if (masterTags.length === 0) {
                  return <span className="text-xs text-[var(--color-text-muted)] italic">No tags configured yet.</span>;
                }
                if (availableTags.length === 0) {
                  return <span className="text-xs text-[var(--color-text-muted)] italic">All available tags are already applied.</span>;
                }
                return availableTags.map(t => (
                  <button
                    key={t.id}
                    onClick={() => handlePickTag(t.name)}
                    disabled={isUpdating}
                    className="flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-[var(--color-bg-surface)] border border-[var(--color-border-subtle)] text-[var(--color-text-primary)] hover:border-[var(--color-brand-primary)] transition-colors disabled:opacity-50"
                  >
                    <span className="w-2 h-2 rounded-full flex-shrink-0" style={{ backgroundColor: t.color_hex }} />
                    {t.name}
                  </button>
                ));
              })()}
            </div>
          )}
        </div>

        {/* Status */}
        <div>
          <h4 className="text-xs font-bold text-[var(--color-text-muted)] uppercase tracking-wider mb-3">Conversation Status</h4>
          <div className="flex items-center gap-2">
            <span className={`px-4 py-1.5 rounded-full text-xs font-extrabold tracking-wide ${
              conversation.status === 'BLOCKED' ? 'bg-red-100 text-red-700 border border-red-200' :
              conversation.status === 'OPEN' ? 'bg-green-100 text-green-700 border border-green-200' :
              conversation.status === 'PENDING' ? 'bg-yellow-100 text-yellow-700 border border-yellow-200' :
              'bg-[var(--color-bg-base)] text-[var(--color-text-secondary)] border border-[var(--color-border-subtle)]'
            }`}>
              {conversation.status}
            </span>
            {conversation.status === 'BLOCKED' && (
              <button
                onClick={() => setShowUnblockConfirm(true)}
                disabled={isBlocking}
                className="px-3 py-1.5 rounded-full text-xs font-bold bg-white border border-emerald-500 text-emerald-700 hover:bg-emerald-50 transition-colors ml-auto shadow-sm"
                title="Unblock Chat"
              >
                {isBlocking ? 'Unblocking...' : 'Unblock'}
              </button>
            )}
            {conversation.status === 'RESOLVED' && ['ADMIN', 'MANAGER'].includes(currentUser.role) && (
              <button
                onClick={handleReopenChat}
                className="px-3 py-1.5 rounded-full text-xs font-bold bg-white border border-[var(--color-brand-primary)] text-[var(--color-brand-primary)] hover:bg-emerald-50 transition-colors ml-auto"
                title="Reopen Chat"
              >
                Reopen
              </button>
            )}
          </div>
        </div>

        {/* Assigned Agent */}
        <div>
          <h4 className="text-xs font-bold text-[var(--color-text-muted)] uppercase tracking-wider mb-3">Assigned Agent</h4>
          
          <div className="relative">
            {currentUser.role !== 'AGENT' && conversation.status !== 'RESOLVED' && conversation.status !== 'BLOCKED' ? (
              <button 
                onClick={() => setShowAssignDropdown(!showAssignDropdown)}
                disabled={isAssigning}
                className="w-full flex items-center justify-between text-sm font-medium bg-[var(--color-bg-base)] p-3 rounded-xl border border-[var(--color-border-subtle)] hover:border-[var(--color-brand-primary)] transition-colors disabled:opacity-50"
              >
                <div className="flex items-center gap-2">
                  <User size={16} className="text-[var(--color-text-muted)]" />
                  {conversation.assigned_agent_name ? (
                    <span className="text-[var(--color-text-primary)]">{conversation.assigned_agent_name}</span>
                  ) : (
                    <span className="text-[var(--color-text-muted)] italic">Unassigned</span>
                  )}
                </div>
                <ChevronDown size={16} className={`text-[var(--color-text-muted)] transition-transform ${showAssignDropdown ? 'rotate-180' : ''}`} />
              </button>
            ) : (
              <div className={`w-full flex items-center justify-between text-sm font-medium bg-[var(--color-bg-base)] p-3 rounded-xl border border-[var(--color-border-subtle)] ${conversation.status === 'RESOLVED' || conversation.status === 'BLOCKED' ? 'opacity-60 cursor-not-allowed' : ''}`}>
                <div className="flex items-center gap-2">
                  <User size={16} className="text-[var(--color-text-muted)]" />
                  {conversation.assigned_agent_name ? (
                    <span className="text-[var(--color-text-primary)]">{conversation.assigned_agent_name}</span>
                  ) : (
                    <span className="text-[var(--color-text-muted)] italic">Unassigned</span>
                  )}
                </div>
              </div>
            )}

            {showAssignDropdown && currentUser.role !== 'AGENT' && conversation.status !== 'RESOLVED' && (
              <div className="absolute top-full left-0 right-0 mt-2 bg-white border border-[var(--color-border-subtle)] shadow-xl rounded-xl p-2 flex flex-col gap-1 z-50 max-h-48 overflow-y-auto">
                <button 
                  onClick={() => {
                    handleAssign(null, null);
                    setShowAssignDropdown(false);
                  }}
                  className="flex items-center gap-2 px-3 py-2 text-sm text-gray-700 hover:bg-gray-50 rounded-lg text-left transition-colors"
                >
                  <span className="italic text-gray-500">Unassign</span>
                </button>
                <div className="h-px bg-gray-100 my-1"></div>
                {assignableUsers
                  .filter(u => {
                    if ((currentUser.role === 'ADMIN' || currentUser.role === 'MANAGER') && u.id === currentUser.id) return false;
                    if (currentUser.role === 'MANAGER' && u.role !== 'AGENT') return false;
                    return true;
                  })
                  .map(u => (
                  <button 
                    key={u.id}
                    onClick={() => {
                      handleAssign(u.id, u.full_name);
                      setShowAssignDropdown(false);
                    }}
                    className={`flex items-center gap-2 px-3 py-2 text-sm rounded-lg text-left transition-colors ${
                      conversation.assigned_agent_id === u.id ? 'bg-emerald-50 text-[var(--color-brand-primary)]' : 'text-gray-700 hover:bg-gray-50'
                    }`}
                  >
                    <Circle size={8} className={`${u.agent_status === 'ONLINE' ? 'fill-emerald-500 text-emerald-500' : u.agent_status === 'BUSY' ? 'fill-orange-500 text-orange-500' : 'fill-gray-400 text-gray-400'}`} />
                    <div className="flex flex-col">
                      <span>{u.full_name}</span>
                      <span className="text-[10px] text-gray-500 font-mono">{u.email}</span>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>
          
          {!conversation.assigned_agent_id && conversation.status !== 'BLOCKED' && (
            <button
              onClick={() => handleAssign(currentUser.id, currentUser.full_name)}
              disabled={isAssigning}
              className="mt-2 w-full py-2 bg-[var(--color-brand-primary)] text-white rounded-lg text-sm font-semibold hover:bg-[var(--color-brand-hover)] transition-colors disabled:opacity-50"
            >
              Claim Chat
            </button>
          )}
        </div>

        {/* Activity */}
        <div>
          <h4 className="text-xs font-bold text-[var(--color-text-muted)] uppercase tracking-wider mb-3">Last Activity</h4>
          <div className="flex items-center gap-2 text-sm font-medium text-[var(--color-text-primary)] bg-[var(--color-bg-base)] p-3 rounded-xl border border-[var(--color-border-subtle)]">
            <Clock size={16} className="text-[var(--color-text-muted)]" />
            {conversation.last_message_at ? `${formatWhatsAppTime(conversation.last_message_at)}` : 'Never'}
          </div>
        </div>
      </div>
    </div>
  );
}

function formatWhatsAppTime(dateString: string): string {
  const date = new Date(dateString);
  const now = new Date();
  const diffInSeconds = Math.floor((now.getTime() - date.getTime()) / 1000);

  if (diffInSeconds < 60) return 'Active just now';
  
  if (diffInSeconds < 3600) {
    const mins = Math.floor(diffInSeconds / 60);
    return `Active ${mins} minute${mins !== 1 ? 's' : ''} ago`;
  }
  if (diffInSeconds < 86400) {
    const hours = Math.floor(diffInSeconds / 3600);
    return `Active ${hours} hour${hours !== 1 ? 's' : ''} ago`;
  }
  if (diffInSeconds < 604800) {
    const days = Math.floor(diffInSeconds / 86400);
    return `Active ${days} day${days !== 1 ? 's' : ''} ago`;
  }
  
  return date.toLocaleDateString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}
