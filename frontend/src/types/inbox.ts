export interface Conversation {
  id: string;
  status: 'OPEN' | 'PENDING' | 'RESOLVED' | 'BLOCKED';
  unread_count: number;
  last_message_preview: string | null;
  last_message_at: string | null;
  assigned_agent_id: string | null;
  assigned_agent_name?: string | null;
  masked_id: string;
  whatsapp_name: string | null;
  country_code?: string | null;
  country_name?: string | null;
  profile_photo_url: string | null;
  tags?: string[];
  whatsapp_window_expires_at?: string | null;
  is_blocked?: boolean;
}

export interface ReplyToPreview {
  sender_label: string;
  message_type: string;
  text_snippet: string;
}

export interface Message {
  id: string;
  direction: 'INBOUND' | 'OUTBOUND' | null;
  sender_type: 'CUSTOMER' | 'AGENT' | 'SYSTEM' | 'INTERNAL_NOTE';
  message_type: string;
  text_body: string | null;
  media_url?: string | null;
  media_mime_type?: string | null;
  media_filename?: string | null;
  reply_to_message_id?: string | null;
  reply_to_preview?: ReplyToPreview | null;
  delivery_status: string;
  timestamp: string;
  sender_name?: string | null;
  preview?: string | null;
}

export interface NewMessagePayload {
  conversation_id: string;
  message: Message;
}

export interface MessageSearchResult {
  message_id: string;
  conversation_id: string;
  customer_id: string;
  whatsapp_name: string | null;
  masked_id: string | null;
  country_code?: string | null;
  country_name?: string | null;
  message_type: string;
  sender_type: string;
  direction: 'INBOUND' | 'OUTBOUND' | null;
  text_body: string | null;
  media_filename?: string | null;
  snippet: string;
  timestamp: string | null;
}
