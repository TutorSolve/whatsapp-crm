import React, { useEffect, useState, useRef } from 'react';
import { MessageSquare, Send, AlertCircle, ChevronLeft, Paperclip, X, Zap, CheckCheck, FileText, Ban, Download, ExternalLink, Reply } from 'lucide-react';
import { API_URL } from '@/lib/config';
import { getCountryBadge } from '@/lib/country';
import Linkify from '@/components/ui/Linkify';
import MessageStatusTicks from '@/components/inbox/MessageStatusTicks';
import type { Message, NewMessagePayload, Conversation } from '@/types/inbox';
import type { MessageStatusUpdatePayload } from '@/context/InboxContext';
import { useInbox } from '@/context/InboxContext';

interface MessageThreadProps {
  conversationId: string | null;
  conversation?: Conversation | null;
  newMessage?: NewMessagePayload | null;
  messageStatusUpdate?: MessageStatusUpdatePayload | null;
  onBack?: () => void;
  // Optional controlled note-mode pair, so a sibling component (e.g. the CRM
  // sidebar's "Add Note" quick action) can trigger note mode from outside.
  // Falls back to internal state when not provided, so standalone usage
  // (including existing tests) is unaffected.
  isNoteMode?: boolean;
  onNoteModeChange?: (value: boolean) => void;
  targetMessageId?: string | null;
  onJumpHandled?: () => void;
}

const NEAR_BOTTOM_THRESHOLD_PX = 150;

function formatTimeRemaining(msRemaining: number): string {
  const totalMinutes = Math.floor(msRemaining / 60000);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  return hours > 0 ? `${hours}h ${minutes}m left` : `${minutes}m left`;
}

// File size caps matching Meta WhatsApp Cloud API specifications
const MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024;       // 5 MB for images
const MAX_MEDIA_SIZE_BYTES = 16 * 1024 * 1024;      // 16 MB for video/audio
const MAX_DOCUMENT_SIZE_BYTES = 100 * 1024 * 1024;  // 100 MB for documents

// Strictly blocked dangerous executable files
const FORBIDDEN_EXTENSIONS = new Set([
  '.exe', '.apk', '.bat', '.cmd', '.msi', '.dmg', '.sh', '.vbs', '.bin', '.com', '.scr', '.pif'
]);

// Archive files blocked by Meta WhatsApp Cloud API server
const ARCHIVE_EXTENSIONS = new Set([
  '.zip', '.rar', '.7z', '.tar', '.gz', '.bz2', '.7zip', '.tgz', '.xz'
]);

// Whitelisted file extensions supported by Meta WhatsApp Cloud API
const ALLOWED_EXTENSIONS = new Set([
  // Documents & Office
  '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.csv', '.ppt', '.pptx', '.txt', '.rtf',
  // Images
  '.jpg', '.jpeg', '.png',
  // Audio & Video
  '.mp4', '.3gp', '.mp3', '.m4a', '.aac', '.amr', '.ogg'
]);

const ALLOWED_MIME_PREFIXES = ['image/', 'video/', 'audio/'];
const ALLOWED_DOCUMENT_MIME_TYPES = new Set([
  'application/pdf',
  'application/msword',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'application/vnd.ms-excel',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'application/vnd.ms-powerpoint',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  'text/plain',
  'text/csv',
  'application/csv'
]);

const ATTACHMENT_ACCEPT = [
  ...Array.from(ALLOWED_EXTENSIONS),
  'image/jpeg', 'image/png', 'video/mp4', 'audio/*',
  'application/pdf', 'application/msword',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'application/vnd.ms-excel',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'application/vnd.ms-powerpoint',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  'text/plain', 'text/csv'
].join(',');

function getFileBadgeInfo(fileName?: string | null, mimeType?: string | null) {
  const ext = (fileName?.split('.').pop() || '').toLowerCase();
  if (ext === 'pdf' || mimeType?.includes('pdf')) {
    return { label: 'PDF', color: 'bg-red-500/15 text-red-700 dark:text-red-300 border-red-300/40' };
  }
  if (['xls', 'xlsx', 'csv'].includes(ext) || mimeType?.includes('spreadsheet') || mimeType?.includes('excel') || mimeType?.includes('csv')) {
    return { label: ext ? ext.toUpperCase() : 'XLS', color: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-300/40' };
  }
  if (['doc', 'docx'].includes(ext) || mimeType?.includes('word')) {
    return { label: ext ? ext.toUpperCase() : 'DOC', color: 'bg-blue-500/15 text-blue-700 dark:text-blue-300 border-blue-300/40' };
  }
  if (['ppt', 'pptx'].includes(ext) || mimeType?.includes('presentation') || mimeType?.includes('powerpoint')) {
    return { label: ext ? ext.toUpperCase() : 'PPT', color: 'bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-300/40' };
  }
  if (['zip', 'rar', '7z', 'tar', 'gz'].includes(ext) || mimeType?.includes('zip') || mimeType?.includes('compressed')) {
    return { label: ext ? ext.toUpperCase() : 'ZIP', color: 'bg-purple-500/15 text-purple-700 dark:text-purple-300 border-purple-300/40' };
  }
  if (['txt', 'rtf'].includes(ext) || mimeType?.includes('text')) {
    return { label: ext ? ext.toUpperCase() : 'TXT', color: 'bg-slate-500/15 text-slate-700 dark:text-slate-300 border-slate-300/40' };
  }
  return { label: ext ? ext.toUpperCase().slice(0, 4) : 'FILE', color: 'bg-slate-500/15 text-slate-700 dark:text-slate-300 border-slate-300/40' };
}

export default function MessageThread({ conversationId, conversation, newMessage, messageStatusUpdate, onBack, isNoteMode: controlledNoteMode, onNoteModeChange, targetMessageId, onJumpHandled }: MessageThreadProps) {
  const { markAsRead, isConnected } = useInbox();
  const [messages, setMessages] = useState<Message[]>([]);
  const [inputText, setInputText] = useState('');
  const [isSending, setIsSending] = useState(false);
  const [isLoadingMessages, setIsLoadingMessages] = useState(false);
  const [sendError, setSendError] = useState('');
  const endOfMessagesRef = useRef<HTMLDivElement>(null);
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const isNearBottomRef = useRef(true);
  const forceScrollRef = useRef(false);
  const [internalNoteMode, setInternalNoteMode] = useState(false);
  const isNoteMode = controlledNoteMode ?? internalNoteMode;
  const setIsNoteMode = onNoteModeChange ?? setInternalNoteMode;
  const [attachment, setAttachment] = useState<File | null>(null);
  const [attachmentError, setAttachmentError] = useState('');
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [clock, setClock] = useState(Date.now);
  const [isTemplateMode, setIsTemplateMode] = useState(false);
  const [quickReplies, setQuickReplies] = useState<{ id: string, shortcut: string, message: string }[]>([]);
  const [templates, setTemplates] = useState<{ id: string, template_name: string, language_code?: string, body?: string }[]>([]);
  const [templateName, setTemplateName] = useState('');
  const [parameterValues, setParameterValues] = useState<string[]>([]);
  const selectedTemplate = templateName || templates[0]?.template_name || '';
  const selectedBody = templates.find((template) => template.template_name === selectedTemplate)?.body;
  const variableCount = new Set(selectedBody?.match(/\{\{\d+\}\}/g)).size;
  const templateParameters = Array.from({ length: variableCount }, (_, index) => parameterValues[index] ?? '');
  const expiry = conversation?.whatsapp_window_expires_at;
  const remainingMs = expiry ? Date.parse(expiry) - clock : 0;
  const isWindowClosed = Boolean(expiry) && !(remainingMs > 0);
  const timeRemainingLabel = remainingMs > 0 ? formatTimeRemaining(remainingMs) : null;
  const [maximizedImage, setMaximizedImage] = useState<string | null>(null);
  const [replyingTo, setReplyingTo] = useState<Message | null>(null);
  const [highlightedMessageId, setHighlightedMessageId] = useState<string | null>(null);
  const [isWindowed, setIsWindowed] = useState(false);
  const messageRefs = useRef<Record<string, HTMLDivElement | null>>({});

  const getReplySenderLabel = (msg: Message) => {
    if (msg.sender_type === 'CUSTOMER') {
      return conversation?.whatsapp_name || conversation?.masked_id || 'Customer';
    }
    if (msg.sender_type === 'SYSTEM') return 'System';
    return msg.sender_name || 'Agent';
  };

  const getReplySnippet = (msg: Message) => {
    const body = (msg.text_body || '').trim();
    if (body) return body;
    if (msg.media_filename) return msg.media_filename;
    return msg.message_type || 'Message';
  };

  const scrollToMessage = (targetId?: string | null) => {
    if (!targetId) return;
    const el = messageRefs.current[targetId];
    if (!el) return;
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    setHighlightedMessageId(targetId);
  };

  const handleReturnToLatest = async () => {
    if (!conversationId) return;
    setIsWindowed(false);
    setHighlightedMessageId(null);
    setIsLoadingMessages(true);
    try {
      const res = await fetch(`${API_URL}/api/conversations/${conversationId}/messages`, {
        credentials: 'include',
      });
      if (res.ok) {
        const body = await res.json();
        setMessages(body.data);
        requestAnimationFrame(() => {
          endOfMessagesRef.current?.scrollIntoView({ behavior: 'smooth' });
        });
      }
    } catch (err) {
      console.error('Failed to reload latest messages', err);
    } finally {
      setIsLoadingMessages(false);
    }
  };

  const renderReplyButton = (msg: Message) => (
    <button
      type="button"
      onClick={() => {
        if (isNoteMode) setIsNoteMode(false);
        setIsTemplateMode(false);
        setReplyingTo(msg);
      }}
      className="opacity-70 lg:opacity-0 lg:group-hover:opacity-100 focus:opacity-100 p-1.5 rounded-full text-[var(--color-text-muted)] hover:text-[var(--color-brand-primary)] hover:bg-emerald-50 transition-all shrink-0"
      title="Reply"
      aria-label="Reply to message"
    >
      <Reply size={15} />
    </button>
  );

  useEffect(() => {
    const fetchTemplates = async () => {
      try {
        const res = await fetch(`${API_URL}/api/admin/meta-templates`, { credentials: 'include' });
        if (res.ok) {
          const body = await res.json();
          setTemplates(body.data);
        }
      } catch (err) {
        console.error('Failed to fetch templates', err);
      }
    };
    fetchTemplates();
  }, []);

  useEffect(() => {
    const fetchQuickReplies = async () => {
      try {
        const res = await fetch(`${API_URL}/api/admin/quick-replies`, { credentials: 'include' });
        if (res.ok) {
          const body = await res.json();
          setQuickReplies(body.data);
        }
      } catch (err) {
        console.error('Failed to fetch quick replies', err);
      }
    };
    fetchQuickReplies();
  }, []);

  useEffect(() => {
    if (!expiry) return;
    const syncClock = () => setClock(Date.now());
    const initialCheck = setTimeout(syncClock, 0);
    const interval = setInterval(syncClock, 60_000);
    return () => {
      clearTimeout(initialCheck);
      clearInterval(interval);
    };
  }, [expiry]);

  const lastFetchedConvRef = useRef<string | null>(null);
  useEffect(() => {
    if (!conversationId) return;
    if (lastFetchedConvRef.current === conversationId && !targetMessageId) {
      return;
    }
    lastFetchedConvRef.current = conversationId;

    const fetchMessages = async () => {
      setIsLoadingMessages(true);
      try {
        const aroundParam = targetMessageId ? `?around=${encodeURIComponent(targetMessageId)}&limit=50` : '';
        const res = await fetch(`${API_URL}/api/conversations/${conversationId}/messages${aroundParam}`, {
          credentials: 'include'
        });
        if (res.ok) {
          const body = await res.json();
          setMessages(body.data);
          setIsWindowed(Boolean(aroundParam && body?.meta?.windowed !== false));
        }
      } catch (err) {
        console.error('Failed to fetch messages', err);
      } finally {
        setIsLoadingMessages(false);
      }
    };

    fetchMessages();
  }, [conversationId, targetMessageId]);

  // Refetch active thread messages if the socket reconnects after a drop,
  // since events emitted while disconnected are not replayed by the server.
  const hasConnectedOnceRef = useRef(Boolean(isConnected));
  const needsThreadResyncRef = useRef(false);
  useEffect(() => {
    if (isConnected === undefined) return;
    if (!isConnected) {
      if (hasConnectedOnceRef.current) {
        needsThreadResyncRef.current = true;
      }
      return;
    }
    if (!hasConnectedOnceRef.current) {
      hasConnectedOnceRef.current = true;
      return;
    }
    if (!needsThreadResyncRef.current || !conversationId) return;
    needsThreadResyncRef.current = false;

    let cancelled = false;
    fetch(`${API_URL}/api/conversations/${conversationId}/messages`, { credentials: 'include' })
      .then((res) => (res.ok ? res.json() : null))
      .then((body) => {
        if (!cancelled && body?.data) {
          setMessages(body.data);
        }
      })
      .catch((err) => console.error('Failed to resync messages on reconnect', err));

    return () => {
      cancelled = true;
    };
  }, [isConnected, conversationId]);

  // Reset per-conversation UI state during render (guarded by the
  // lastConversationId comparison) rather than in an effect, since this is
  // reacting to a prop change, not synchronizing with an external system.
  const [lastConversationId, setLastConversationId] = useState<string | null>(null);
  if (conversationId !== lastConversationId) {
    setLastConversationId(conversationId);
    setSendError('');
    setAttachment(null);
    setAttachmentError('');
    setReplyingTo(null);
  }

  // Handle incoming real-time messages. Applied during render (guarded by the
  // lastAppliedMessage comparison) rather than in an effect, since this is
  // reacting to a prop change, not synchronizing with an external system.
  const [lastAppliedMessage, setLastAppliedMessage] = useState<NewMessagePayload | null | undefined>(undefined);
  if (newMessage !== lastAppliedMessage) {
    setLastAppliedMessage(newMessage);
    if (newMessage && newMessage.conversation_id === conversationId) {
      setMessages(prev => {
        // Prevent duplicates in case of fast double-fires
        if (prev.find(m => m.id === newMessage.message.id)) return prev;
        return [...prev, newMessage.message];
      });
    }
  }

  // Apply live delivery/read-receipt updates during render (same pattern as
  // the newMessage handling above), guarded so a given status payload is
  // only ever applied once even though the prop reference stays stable
  // across unrelated re-renders.
  const [lastAppliedStatusUpdate, setLastAppliedStatusUpdate] = useState<MessageStatusUpdatePayload | null | undefined>(undefined);
  if (messageStatusUpdate !== lastAppliedStatusUpdate) {
    setLastAppliedStatusUpdate(messageStatusUpdate);
    if (messageStatusUpdate && messageStatusUpdate.conversation_id === conversationId) {
      setMessages(prev => prev.map(m =>
        m.id === messageStatusUpdate.message_id
          ? { ...m, delivery_status: messageStatusUpdate.delivery_status }
          : m
      ));
    }
  }

  useEffect(() => {
    if (!highlightedMessageId) return;
    const clearTimer = setTimeout(() => {
      setHighlightedMessageId(null);
    }, 1600);
    return () => clearTimeout(clearTimer);
  }, [highlightedMessageId]);

  const prevConversationIdRef = useRef<string | null | undefined>(undefined);
  const skipBottomScrollForJumpRef = useRef(false);
  useEffect(() => {
    if (!targetMessageId || isLoadingMessages) return;
    if (!messages.some((m) => m.id === targetMessageId)) return;

    skipBottomScrollForJumpRef.current = true;
    const el = messageRefs.current[targetMessageId];
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    const showTimer = setTimeout(() => {
      setHighlightedMessageId(targetMessageId);
      onJumpHandled?.();
    }, 0);
    return () => {
      clearTimeout(showTimer);
    };
  }, [targetMessageId, isLoadingMessages, messages, onJumpHandled]);

  useEffect(() => {
    // Only yank the view to the newest message if the agent was already near
    // the bottom, just switched conversations, or just sent a message themselves
    // -- otherwise an incoming message would rip them away from history they're reading.
    const switchedConversation = prevConversationIdRef.current !== conversationId;
    prevConversationIdRef.current = conversationId;

    if (targetMessageId || skipBottomScrollForJumpRef.current) {
      skipBottomScrollForJumpRef.current = false;
      return;
    }

    if (switchedConversation || isNearBottomRef.current || forceScrollRef.current) {
      endOfMessagesRef.current?.scrollIntoView({ behavior: (switchedConversation || forceScrollRef.current) ? 'auto' : 'smooth' });
      forceScrollRef.current = false;
    }
  }, [messages, conversationId, targetMessageId]);

  const handleScroll = () => {
    const el = scrollContainerRef.current;
    if (!el) return;
    isNearBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM_THRESHOLD_PX;
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0] || null;
    setAttachmentError('');
    setAttachment(null);
    if (!file) return;

    const extMatch = file.name.match(/\.[^.]+$/);
    const ext = extMatch ? extMatch[0].toLowerCase() : '';

    if (FORBIDDEN_EXTENSIONS.has(ext)) {
      setAttachmentError('WhatsApp does not permit sending executable files (.exe, .apk) for security. Please share a cloud link instead.');
      e.target.value = '';
      return;
    }

    if (ARCHIVE_EXTENSIONS.has(ext) || file.type.includes('zip') || file.type.includes('compressed') || file.type.includes('archive') || file.type.includes('tar')) {
      setAttachmentError('WhatsApp Cloud API does not support sending .zip or archive files. Please share the files individually (.pdf, .docx, .xlsx, .pptx) or send a Google Drive / OneDrive cloud link.');
      e.target.value = '';
      return;
    }

    const isImage = file.type.startsWith('image/') || ext === '.jpg' || ext === '.jpeg' || ext === '.png';
    const isMedia = file.type.startsWith('video/') || file.type.startsWith('audio/') || ['.mp4', '.3gp', '.mp3', '.m4a', '.aac', '.ogg', '.wav'].includes(ext);

    if (isImage) {
      if (file.type && !['image/jpeg', 'image/png', 'image/jpg', 'image/pjpeg'].includes(file.type) && !['.jpg', '.jpeg', '.png'].includes(ext)) {
        setAttachmentError('WhatsApp only supports JPG and PNG image files. Please convert or send as a document.');
        e.target.value = '';
        return;
      }
      if (file.size > MAX_IMAGE_SIZE_BYTES) {
        const sizeMb = (file.size / (1024 * 1024)).toFixed(1);
        setAttachmentError(`Image is too large (${sizeMb}MB). WhatsApp allows images up to 5MB.`);
        e.target.value = '';
        return;
      }
    } else if (isMedia) {
      if (file.size > MAX_MEDIA_SIZE_BYTES) {
        setAttachmentError(`Media file is too large (${(file.size / (1024 * 1024)).toFixed(1)}MB). Max size is 16MB.`);
        e.target.value = '';
        return;
      }
    } else {
      if (file.size > MAX_DOCUMENT_SIZE_BYTES) {
        setAttachmentError(`File is too large (${(file.size / (1024 * 1024)).toFixed(1)}MB). Max document size is 100MB.`);
        e.target.value = '';
        return;
      }
    }

    const isSupported = ALLOWED_EXTENSIONS.has(ext)
      || ALLOWED_MIME_PREFIXES.some(prefix => file.type.startsWith(prefix))
      || ALLOWED_DOCUMENT_MIME_TYPES.has(file.type);

    if (!isSupported) {
      setAttachmentError(`Unsupported file format "${ext || file.type}". Supported: PDF, Word, Excel, PPT, CSV, TXT, images, audio & video.`);
      e.target.value = '';
      return;
    }

    setAttachment(file);
  };

  const handleSend = async () => {
    if ((!inputText.trim() && !attachment) || isSending || !conversationId) return;
    setIsSending(true);
    setSendError('');

    const endpoint = isNoteMode
      ? `${API_URL}/api/conversations/${conversationId}/notes`
      : `${API_URL}/api/conversations/${conversationId}/messages`;

    const isMultipart = !!attachment && !isNoteMode;
    let bodyPayload: string | FormData;

    if (isMultipart) {
      const formData = new FormData();
      formData.append('file', attachment);
      formData.append('text', inputText);
      if (replyingTo) {
        formData.append('reply_to_message_id', replyingTo.id);
      }
      bodyPayload = formData;
    } else {
      bodyPayload = JSON.stringify({
        text: inputText,
        ...(!isNoteMode && replyingTo ? { reply_to_message_id: replyingTo.id } : {}),
      });
    }

    try {
      const res = await fetch(endpoint, {
        method: 'POST',
        headers: isMultipart ? undefined : { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: bodyPayload
      });

      if (res.ok) {
        const body = await res.json();
        forceScrollRef.current = true;
        // The server's socketio.emit fires before this response returns and
        // is broadcast to the sender too, so the echo can beat this response
        // back to the browser -- don't add the same message twice.
        setMessages(prev => prev.find(m => m.id === body.data.id) ? prev : [...prev, body.data]);
        setInputText('');
        setAttachment(null);
        setReplyingTo(null);
        if (isNoteMode) setIsNoteMode(false);
      } else {
        const body = await res.json().catch(() => null);
        setSendError(body?.message || 'Message failed to send. Please try again.');
      }
    } catch (err) {
      console.error('Failed to send message', err);
      setSendError('Message failed to send. Check your connection and try again.');
    } finally {
      setIsSending(false);
    }
  };

  const handleSendTemplate = async () => {
    if (isSending || !conversationId || !selectedTemplate) return;
    setIsSending(true);
    setSendError('');

    try {
      const selectedTmpl = templates.find(t => t.template_name === selectedTemplate);
      const language_code = selectedTmpl?.language_code || 'en_US';

      const res = await fetch(`${API_URL}/api/conversations/${conversationId}/messages/template`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({
          template_name: selectedTemplate,
          language_code,
          template_parameters: templateParameters
        })
      });

      if (res.ok) {
        const body = await res.json();
        forceScrollRef.current = true;
        setMessages(prev => prev.find(m => m.id === body.data.id) ? prev : [...prev, body.data]);
        setIsTemplateMode(false);
      } else {
        const body = await res.json().catch(() => null);
        setSendError(body?.message || 'Failed to send template.');
      }
    } catch (err) {
      console.error('Failed to send template', err);
      setSendError('Failed to send template. Check your connection.');
    } finally {
      setIsSending(false);
    }
  };

  if (!conversationId) {
    return (
      <div className="flex flex-col h-full items-center justify-center bg-[var(--color-bg-base)]">
        <div className="text-center text-[var(--color-text-secondary)]">
          <MessageSquare className="mx-auto mb-4 opacity-30 text-[var(--color-text-muted)]" size={56} />
          <p className="text-xl font-semibold text-[var(--color-text-primary)]">Select a conversation</p>
          <p className="text-sm text-[var(--color-text-muted)] mt-2">Message History will appear here</p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full bg-[var(--color-bg-surface)] relative">
      {/* Header */}
      <div className="p-4 border-b border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)]/80 backdrop-blur-md sticky top-0 z-10 shadow-sm flex items-center gap-2">
        {onBack && (
          <button
            onClick={onBack}
            className="lg:hidden -ml-2 p-2 rounded-full text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-base)] hover:text-[var(--color-text-primary)] transition-colors flex-shrink-0"
            title="Back to conversations"
          >
            <ChevronLeft size={20} />
          </button>
        )}
        {conversation ? (
          <div className="flex items-center gap-2 min-w-0">
            <h3 className="font-semibold text-[var(--color-text-primary)] text-lg truncate">
              {conversation.whatsapp_name || conversation.masked_id}
            </h3>
            {conversation.whatsapp_name && conversation.masked_id && (
              <span className="shrink-0 font-mono text-xs font-semibold px-2 py-0.5 rounded-md bg-slate-100 text-slate-700 border border-slate-200">
                {conversation.masked_id}
              </span>
            )}
            {(() => {
              const badge = getCountryBadge(conversation.country_code, conversation.country_name);
              return badge ? (
                <span className="shrink-0 text-xs font-medium px-2 py-0.5 rounded-md bg-emerald-50 text-emerald-700 border border-emerald-200">
                  {badge.flag ? `${badge.flag} ` : ''}{badge.label}
                </span>
              ) : null;
            })()}
          </div>
        ) : (
          <h3 className="font-semibold text-[var(--color-text-primary)] text-lg">Message History</h3>
        )}
        <div className="mr-auto flex items-center gap-2">
          {timeRemainingLabel && (
            <span
              className="text-xs font-medium text-[var(--color-text-muted)] bg-[var(--color-bg-base)] px-2.5 py-1 rounded-full flex-shrink-0"
              title="Time remaining in the 24-hour WhatsApp reply window"
            >
              {timeRemainingLabel}
            </span>
          )}
          {(conversation?.unread_count || 0) > 0 && (
            <button
              onClick={async () => {
                try {
                  await fetch(`${API_URL}/api/conversations/${conversationId}/mark-read`, {
                    method: 'PATCH',
                    credentials: 'include'
                  });
                  markAsRead(conversationId!);
                } catch (e) {
                  console.error(e);
                }
              }}
              className="text-xs font-semibold bg-emerald-100 text-emerald-700 px-3 py-1 rounded-full hover:bg-emerald-200 transition-colors flex items-center gap-1"
            >
              <CheckCheck size={14} /> Mark as read
            </button>
          )}
        </div>
      </div>

      {/* Thread */}
      <div ref={scrollContainerRef} onScroll={handleScroll} className="flex-1 overflow-y-auto p-6 bg-[var(--color-bg-base)]">
        <div className="text-center text-xs font-semibold uppercase tracking-widest text-[var(--color-text-muted)] my-6">
          <span className="bg-[var(--color-bg-surface)] px-3 py-1 rounded-full border border-[var(--color-border-subtle)] shadow-sm">
            Chat Started
          </span>
        </div>

        <div className="flex flex-col space-y-4">
          {isLoadingMessages ? (
            <div className="animate-pulse space-y-6 flex flex-col">
              {[...Array(4)].map((_, i) => (
                <div key={i} className={`flex ${i % 2 === 0 ? 'justify-end' : 'justify-start'}`}>
                  <div className={`w-2/3 h-16 rounded-2xl ${i % 2 === 0 ? 'bg-emerald-100 rounded-br-none' : 'bg-gray-200 rounded-bl-none'}`}></div>
                </div>
              ))}
            </div>
          ) : (
            <>
              {messages.map((msg, index) => {
                const isAgentOrSystem = msg.sender_type === 'AGENT' || msg.sender_type === 'SYSTEM';
                const isSystem = msg.sender_type === 'SYSTEM';
                const msgDate = new Date(msg.timestamp);
                const prevMsgDate = index > 0 ? new Date(messages[index - 1].timestamp) : null;
                const showDateSeparator = !prevMsgDate || msgDate.toDateString() !== prevMsgDate.toDateString();

                const isNote = msg.sender_type === 'INTERNAL_NOTE';

                return (
                  <React.Fragment key={msg.id}>
                    {showDateSeparator && (
                      <div className="flex justify-center my-4">
                        <span className="bg-[var(--color-bg-surface)] px-3 py-1 rounded-full border border-[var(--color-border-subtle)] shadow-sm text-xs font-semibold uppercase tracking-widest text-[var(--color-text-muted)]">
                          {msgDate.toLocaleDateString([], { weekday: 'long', month: 'short', day: 'numeric' })}
                        </span>
                      </div>
                    )}
                    <div
                      ref={(el) => {
                        messageRefs.current[msg.id] = el;
                      }}
                      className={`group flex items-center gap-1.5 ${isNote ? 'justify-center' : isAgentOrSystem ? 'justify-end' : 'justify-start'}`}
                    >
                      {!isNote && isAgentOrSystem && conversation?.status !== 'BLOCKED' && renderReplyButton(msg)}
                      <div className={`max-w-[70%] rounded-xl px-4 py-3 shadow-sm transition-all ${
                        highlightedMessageId === msg.id ? 'ring-2 ring-amber-400 ring-offset-2' : ''
                      } ${isNote ? 'bg-yellow-100 border border-yellow-200 text-yellow-900' :
                        isAgentOrSystem ? 'bg-[var(--color-brand-primary)] text-white rounded-br-none' : 'bg-[var(--color-bg-surface)] border border-[var(--color-border-subtle)] text-[var(--color-text-primary)] rounded-bl-none'
                        }`}>
                        {msg.reply_to_preview && (
                          <button
                            type="button"
                            onClick={() => scrollToMessage(msg.reply_to_message_id)}
                            aria-label="Jump to quoted message"
                            className={`w-full text-left mb-2 px-2.5 py-1.5 rounded-lg border-l-4 transition-colors ${
                              isAgentOrSystem
                                ? 'bg-black/15 border-emerald-200 text-white hover:bg-black/25'
                                : 'bg-slate-100 border-[var(--color-brand-primary)] text-slate-800 hover:bg-slate-200/70'
                            } ${msg.reply_to_message_id ? 'cursor-pointer' : 'cursor-default'}`}
                          >
                            <div className={`text-[11px] font-bold truncate ${isAgentOrSystem ? 'text-emerald-100' : 'text-[var(--color-brand-hover)]'}`}>
                              {msg.reply_to_preview.sender_label}
                            </div>
                            <div className={`text-xs truncate ${isAgentOrSystem ? 'text-white/90' : 'text-[var(--color-text-secondary)]'}`}>
                              {msg.reply_to_preview.text_snippet}
                            </div>
                          </button>
                        )}
                        {isSystem && (
                          <div className="flex items-center gap-1 text-[10px] uppercase font-bold text-emerald-200 mb-1 bg-black/10 w-fit px-2 py-0.5 rounded-full">
                            <span>🤖 System Auto-Reply</span>
                          </div>
                        )}
                        {(() => {
                          const isDoc = msg.message_type === 'DOCUMENT' || (!['IMAGE', 'VIDEO', 'AUDIO', 'VOICE'].includes(msg.message_type || '') && Boolean(msg.media_url));
                          const isAudio = msg.message_type === 'AUDIO' || msg.message_type === 'VOICE';
                          const displayFileName = msg.media_filename || (isDoc && msg.text_body && /\.[a-z0-9]{2,4}$/i.test(msg.text_body.trim()) ? msg.text_body.trim() : null) || 'Attachment';
                          const showTextBody = msg.text_body && (!isDoc || msg.text_body.trim().toLowerCase() !== displayFileName.trim().toLowerCase());

                          return (
                            <>
                              {showTextBody && (
                                <p className={`text-sm whitespace-pre-wrap ${isNote ? 'italic' : ''}`}>
                                  <Linkify text={msg.text_body!} isOnColoredBackground={isAgentOrSystem} />
                                </p>
                              )}

                              {msg.media_url && msg.message_type === 'IMAGE' && (
                                <img 
                                  src={`${API_URL}${msg.media_url}`} 
                                  alt="Media" 
                                  className="mt-2 rounded-lg max-w-full max-h-64 object-contain shadow-sm border border-black/5 cursor-pointer hover:opacity-90 transition-opacity" 
                                  onClick={() => setMaximizedImage(`${API_URL}${msg.media_url}`)}
                                />
                              )}
                              {msg.media_url && msg.message_type === 'VIDEO' && (
                                <video src={`${API_URL}${msg.media_url}`} controls className="mt-2 rounded-lg max-w-full max-h-64 shadow-sm border border-black/5" />
                              )}
                              {msg.media_url && isAudio && (
                                <div className="mt-2">
                                  <audio controls src={`${API_URL}${msg.media_url}`} className="max-w-full h-8" />
                                </div>
                              )}
                              {msg.media_url && isDoc && (() => {
                                const badge = getFileBadgeInfo(displayFileName, msg.media_mime_type);
                                const isPdf = badge.label === 'PDF';
                                const downloadUrl = `${API_URL}${msg.media_url}?filename=${encodeURIComponent(displayFileName)}&download=1`;
                                const viewUrl = `${API_URL}${msg.media_url}?filename=${encodeURIComponent(displayFileName)}`;

                                return (
                                  <div className={`mt-2 rounded-lg p-2.5 flex flex-col gap-2 border ${
                                    isAgentOrSystem 
                                      ? 'bg-black/15 border-white/20 text-white' 
                                      : 'bg-gray-50/90 border-gray-200 text-gray-800'
                                  }`}>
                                    <div className="flex items-center gap-2 min-w-0">
                                      <span className={`px-1.5 py-0.5 rounded text-[10px] font-bold tracking-wider uppercase border shrink-0 ${
                                        isAgentOrSystem ? 'bg-white/20 text-white border-white/30' : badge.color
                                      }`}>
                                        {badge.label}
                                      </span>
                                      <span className="text-xs font-medium truncate flex-1" title={displayFileName}>
                                        {displayFileName}
                                      </span>
                                    </div>
                                    <div className="flex items-center gap-2 pt-1 border-t border-black/5">
                                      {isPdf && (
                                        <a
                                          href={viewUrl}
                                          target="_blank"
                                          rel="noopener noreferrer"
                                          className={`text-xs font-semibold px-2 py-1 rounded inline-flex items-center gap-1 transition-colors ${
                                            isAgentOrSystem
                                              ? 'bg-white/20 hover:bg-white/30 text-white'
                                              : 'bg-gray-200/80 hover:bg-gray-300 text-gray-700'
                                          }`}
                                        >
                                          <ExternalLink size={12} /> View
                                        </a>
                                      )}
                                      <a
                                        href={downloadUrl}
                                        download={displayFileName}
                                        className={`text-xs font-semibold px-2.5 py-1 rounded inline-flex items-center gap-1 transition-colors ${
                                          isAgentOrSystem
                                            ? 'bg-white text-emerald-800 hover:bg-emerald-50 shadow-sm'
                                            : 'bg-emerald-600 hover:bg-emerald-700 text-white shadow-sm'
                                        }`}
                                      >
                                        <Download size={12} /> Download
                                      </a>
                                    </div>
                                  </div>
                                );
                              })()}
                            </>
                          );
                        })()}

                        <div className={`text-[10px] mt-1 flex items-center justify-end gap-1 ${isNote ? 'text-yellow-600' : isAgentOrSystem ? 'text-emerald-100' : 'text-[var(--color-text-muted)]'}`}>
                          {isNote && (
                            <span className="mr-auto flex items-center gap-1 font-medium">
                              <AlertCircle size={10} />
                              Added by {msg.sender_name || 'System'}
                            </span>
                          )}
                          {msgDate.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                          {isAgentOrSystem && msg.direction === 'OUTBOUND' && (
                            <MessageStatusTicks status={msg.delivery_status} />
                          )}
                        </div>
                      </div>
                      {!isNote && !isAgentOrSystem && conversation?.status !== 'BLOCKED' && renderReplyButton(msg)}
                    </div>
                  </React.Fragment>
                );
              })}
              <div ref={endOfMessagesRef} />
            </>
          )}
        </div>
      </div>

      {/* Input */}
      {conversation?.status === 'BLOCKED' ? (
        <div className="p-4 border-t border-red-200 bg-red-50/70 flex items-center gap-2 text-sm text-red-700 font-medium">
          <Ban size={18} className="text-red-500 shrink-0" />
          <span>This customer is blocked. Outbound messaging is disabled.</span>
        </div>
      ) : (
        <div className="p-2 sm:p-4 border-t border-[var(--color-border-subtle)] bg-[var(--color-bg-surface)]">
        {sendError && (
          <div className="mb-2 flex items-center gap-2 text-xs text-[var(--color-status-error)] bg-red-50 border border-red-200 rounded-lg px-3 py-2">
            <AlertCircle size={14} className="flex-shrink-0" />
            {sendError}
          </div>
        )}

        {attachmentError && (
          <div className="mb-2 flex items-center gap-2 text-xs text-[var(--color-status-error)] bg-red-50 border border-red-200 rounded-lg px-3 py-2">
            <AlertCircle size={14} className="flex-shrink-0" />
            {attachmentError}
          </div>
        )}

        {isWindowed && (
          <div className="mb-2 flex justify-center">
            <button
              type="button"
              onClick={() => void handleReturnToLatest()}
              className="px-3.5 py-1.5 rounded-full text-xs font-semibold bg-emerald-50 text-[var(--color-brand-active)] border border-emerald-200 hover:bg-emerald-100 shadow-sm transition-colors"
            >
              Viewing older messages · Jump to latest
            </button>
          </div>
        )}

        {replyingTo && !isNoteMode && !isWindowClosed && !isTemplateMode && (
          <div className="mb-2 p-2.5 bg-emerald-50/80 border border-emerald-200 border-l-4 border-l-[var(--color-brand-primary)] rounded-lg flex items-center justify-between gap-2 shadow-sm">
            <div className="min-w-0">
              <div className="text-xs font-bold text-[var(--color-brand-hover)] truncate">
                Replying to {getReplySenderLabel(replyingTo)}
              </div>
              <div className="text-xs text-[var(--color-text-secondary)] truncate">
                {getReplySnippet(replyingTo)}
              </div>
            </div>
            <button
              type="button"
              onClick={() => setReplyingTo(null)}
              aria-label="Cancel reply"
              className="p-1 text-emerald-600 hover:text-emerald-800 hover:bg-emerald-100 rounded-full transition-colors shrink-0"
            >
              <X size={16} />
            </button>
          </div>
        )}

        {attachment && (
          <div className="mb-2 p-2 bg-blue-50 border border-blue-100 rounded-lg flex items-center justify-between shadow-sm">
            <div className="flex items-center gap-2 text-sm text-blue-700 truncate font-medium">
              <Paperclip size={16} />
              <span className="truncate">{attachment.name}</span>
            </div>
            <button onClick={() => setAttachment(null)} className="p-1 text-blue-400 hover:text-blue-700 hover:bg-blue-100 rounded-full transition-colors">
              <X size={16} />
            </button>
          </div>
        )}

        {/* Quick Replies Popover */}
        {inputText.startsWith('/') && quickReplies.length > 0 && !isNoteMode && !isWindowClosed && (
          <div className="mb-2 bg-[var(--color-bg-surface)] border border-[var(--color-border-subtle)] rounded-xl shadow-xl overflow-hidden max-h-48 overflow-y-auto animate-in slide-in-from-bottom-2 fade-in">
            {quickReplies
              .filter(r => `/${r.shortcut}`.startsWith(inputText.toLowerCase()))
              .map(reply => (
                <button
                  key={reply.id}
                  onClick={() => setInputText(reply.message)}
                  className="w-full text-left px-4 py-3 border-b border-[var(--color-border-subtle)] last:border-b-0 hover:bg-[var(--color-bg-base)] focus:bg-[var(--color-bg-base)] transition-colors flex flex-col gap-1 focus:outline-none"
                >
                  <span className="font-mono text-xs font-bold text-[var(--color-brand-hover)] bg-emerald-50 px-2 py-0.5 rounded self-start">/{reply.shortcut}</span>
                  <span className="text-sm text-[var(--color-text-secondary)] truncate">{reply.message}</span>
                </button>
              ))}
            {quickReplies.filter(r => `/${r.shortcut}`.startsWith(inputText.toLowerCase())).length === 0 && (
              <div className="p-4 text-sm text-[var(--color-text-secondary)] text-center">No quick replies found.</div>
            )}
          </div>
        )}

        <div className="flex items-end gap-2">

          <input
            type="file"
            ref={fileInputRef}
            className="hidden"
            accept={ATTACHMENT_ACCEPT}
            onChange={handleFileChange}
            disabled={isWindowClosed && !isNoteMode}
          />

          {/* Input Pill */}
          <div className={`flex-1 flex items-end bg-[var(--color-bg-base)] border border-[var(--color-border-subtle)] rounded-3xl overflow-hidden focus-within:ring-2 focus-within:ring-emerald-100 focus-within:border-emerald-400 transition-all shadow-sm min-w-0 ${isNoteMode ? 'bg-yellow-50 border-yellow-200 focus-within:border-yellow-400 focus-within:ring-yellow-100' : ''}`}>

            <button
              onClick={() => {
                if (!isNoteMode) setIsTemplateMode(false);
                setIsNoteMode(!isNoteMode);
              }}
              className={`p-2.5 sm:p-3 shrink-0 transition-colors ${isNoteMode ? 'text-yellow-600 hover:bg-yellow-100' : 'text-[var(--color-text-secondary)] hover:bg-gray-100'}`}
              title="Toggle Internal Note"
            >
              <AlertCircle size={20} className="w-5 h-5 sm:w-6 sm:h-6" />
            </button>

            {((isWindowClosed || isTemplateMode) && !isNoteMode) ? (
              <div className="flex-1 min-w-0 flex flex-col gap-2 p-2 bg-[var(--color-bg-base)]">
                <div className="flex items-center gap-2 overflow-hidden">
                  {isWindowClosed ? (
                    <>
                      <AlertCircle size={16} className="text-red-400 shrink-0 hidden sm:block" />
                      <span className="truncate text-xs sm:text-sm text-[var(--color-text-secondary)] shrink-0">Closed:</span>
                    </>
                  ) : (
                    <>
                      <FileText size={16} className="text-emerald-600 shrink-0 hidden sm:block" />
                      <span className="truncate text-xs sm:text-sm font-medium text-emerald-700 shrink-0">Template:</span>
                    </>
                  )}
                  <select
                    className="bg-[var(--color-bg-surface)] border border-[var(--color-border-subtle)] rounded px-1.5 py-1 text-xs sm:text-sm focus:outline-none focus:ring-1 focus:ring-emerald-500 w-full min-w-0 flex-1 truncate"
                    value={selectedTemplate}
                    onChange={(e) => {
                      setTemplateName(e.target.value);
                      setParameterValues([]);
                    }}
                    disabled={templates.length === 0}
                  >
                    {templates.length === 0 ? (
                      <option value="">No templates</option>
                    ) : (
                      templates.map((t) => <option key={t.id} value={t.template_name}>{t.template_name}</option>)
                    )}
                  </select>
                  {isTemplateMode && !isWindowClosed && (
                    <button
                      type="button"
                      onClick={() => setIsTemplateMode(false)}
                      className="p-1 text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-gray-100 rounded transition-colors shrink-0"
                      title="Cancel template mode"
                    >
                      <X size={16} />
                    </button>
                  )}
                </div>
                {templateParameters.length > 0 && (
                  <div className="flex flex-col gap-1.5 px-2 pb-1">
                    {templateParameters.map((val, idx) => (
                      <div key={idx} className="flex items-center gap-2">
                        <span className="text-xs text-[var(--color-text-muted)] w-8 font-mono">{`{{${idx + 1}}}`}</span>
                        <input
                          type="text"
                          className="flex-1 bg-[var(--color-bg-surface)] border border-[var(--color-border-subtle)] rounded px-2 py-1 text-xs focus:outline-none focus:border-emerald-400"
                          placeholder={`Variable ${idx + 1}`}
                          value={val}
                          onChange={(e) => {
                            const newParams = [...templateParameters];
                            newParams[idx] = e.target.value;
                            setParameterValues(newParams);
                          }}
                        />
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ) : (
              <textarea
                placeholder={isNoteMode ? "Note..." : "Message"}
                value={inputText}
                onChange={(e) => {
                  setInputText(e.target.value);
                  e.target.style.height = 'auto';
                  e.target.style.height = Math.min(e.target.scrollHeight, 120) + 'px';
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    handleSend();
                    e.currentTarget.style.height = 'auto';
                  }
                }}
                className="flex-1 min-w-0 py-2.5 sm:py-3 bg-transparent resize-none focus:outline-none text-sm sm:text-base min-h-[40px] sm:min-h-[44px] max-h-[120px] overflow-y-auto leading-relaxed [&::-webkit-scrollbar]:hidden"
                style={{ scrollbarWidth: 'none', msOverflowStyle: 'none' }}
                rows={1}
              />
            )}

            {!isNoteMode && !isWindowClosed && (
              <button
                type="button"
                onClick={() => setIsTemplateMode(!isTemplateMode)}
                className={`p-2.5 sm:p-3 shrink-0 transition-colors ${isTemplateMode ? 'text-emerald-600 hover:bg-emerald-50' : 'text-[var(--color-text-secondary)] hover:bg-gray-100 hover:text-[var(--color-text-primary)]'}`}
                title={isTemplateMode ? "Switch to Text Message" : "Choose Template"}
                aria-label={isTemplateMode ? "Switch to Text Message" : "Choose Template"}
              >
                <FileText size={20} className="w-5 h-5 sm:w-6 sm:h-6" />
              </button>
            )}

            {!isNoteMode && (
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={isWindowClosed || isTemplateMode}
                className={`p-2.5 sm:p-3 shrink-0 transition-colors ${isWindowClosed || isTemplateMode ? 'text-[var(--color-text-muted)]' : 'text-[var(--color-text-secondary)] hover:bg-gray-100 hover:text-[var(--color-text-primary)]'}`}
                title="Attach File"
              >
                <Paperclip size={20} className="w-5 h-5 sm:w-6 sm:h-6" />
              </button>
            )}
          </div>

          <button
            onClick={((isWindowClosed || isTemplateMode) && !isNoteMode) ? handleSendTemplate : handleSend}
            disabled={
              ((!inputText.trim() && !attachment) && !((isWindowClosed || isTemplateMode) && !isNoteMode)) || 
              isSending || 
              (((isWindowClosed || isTemplateMode) && !isNoteMode) && !selectedTemplate)
            }
            title={isNoteMode ? 'Save note' : ((isWindowClosed || isTemplateMode) && !isNoteMode) ? 'Send template' : 'Send message'}
            aria-label={isNoteMode ? 'Save note' : ((isWindowClosed || isTemplateMode) && !isNoteMode) ? 'Send template' : 'Send message'}
            className={`p-2.5 sm:p-3 rounded-full text-white shrink-0 shadow-md transition-transform hover:scale-105 active:scale-95 disabled:opacity-50 disabled:hover:scale-100 ${isNoteMode ? 'bg-yellow-500 hover:bg-yellow-600' : 'bg-[var(--color-brand-primary)] hover:bg-[var(--color-brand-hover)]'}`}
          >
            <Send size={20} className="w-5 h-5 sm:w-6 sm:h-6 ml-0.5" />
          </button>
        </div>
      </div>
      )}

      {/* Maximized Image Modal */}
      {maximizedImage && (
        <div 
          className="fixed inset-0 z-[100] flex items-center justify-center bg-black/80 backdrop-blur-sm p-4"
          onClick={() => setMaximizedImage(null)}
        >
          <button 
            className="absolute top-4 right-4 text-white hover:bg-white/20 p-2 rounded-full transition-colors"
            onClick={(e) => { e.stopPropagation(); setMaximizedImage(null); }}
          >
            <X size={24} />
          </button>
          <img 
            src={maximizedImage} 
            alt="Maximized Media" 
            className="max-w-full max-h-full object-contain select-none shadow-2xl rounded"
            onClick={(e) => e.stopPropagation()}
          />
        </div>
      )}
    </div>
  );
}
