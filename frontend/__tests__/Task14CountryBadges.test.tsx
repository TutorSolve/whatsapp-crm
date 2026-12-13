import '@testing-library/jest-dom';
import React from 'react';
import { render, screen } from '@testing-library/react';
import ChatList from '../src/components/inbox/ChatList';
import MessageThread from '../src/components/inbox/MessageThread';
import CrmSidebar from '../src/components/inbox/CrmSidebar';
import type { Conversation } from '../src/types/inbox';
import type { CurrentUser } from '../src/types/auth';

jest.mock('@/context/AuthContext', () => ({
  useAuth: () => ({
    user: { id: 'agent-1', email: 'agent@crm.com', full_name: 'Anita Agent', role: 'AGENT' },
  }),
}));

jest.mock('@/context/InboxContext', () => ({
  useInbox: () => ({
    markAsRead: jest.fn(),
  }),
}));

window.HTMLElement.prototype.scrollIntoView = jest.fn();

const convWithCountry: Conversation = {
  id: 'conv_in',
  status: 'OPEN',
  unread_count: 0,
  last_message_preview: 'Hi there',
  last_message_at: '2026-12-08T06:00:00Z',
  assigned_agent_id: 'agent-1',
  assigned_agent_name: 'Anita Agent',
  masked_id: 'ABF3030',
  whatsapp_name: 'Rahul Sharma',
  country_code: 'IN',
  country_name: 'India',
  profile_photo_url: null,
  tags: [],
  whatsapp_window_expires_at: new Date(Date.now() + 3600 * 1000).toISOString(),
};

const agentUser: CurrentUser = {
  id: 'agent-1',
  email: 'agent@crm.com',
  full_name: 'Anita Agent',
  role: 'AGENT',
};

describe('Task 1.4 - Customer Country Badges Without Phone/Dial-Code Exposure', () => {
  beforeEach(() => {
    global.fetch = jest.fn(() =>
      Promise.resolve({ ok: true, json: async () => ({ status: 'success', data: [] }) })
    ) as jest.Mock;
  });

  it('shows country badge in ChatList, MessageThread header, and CrmSidebar', () => {
    render(
      <>
        <ChatList conversations={[convWithCountry]} selectedId="conv_in" onSelect={jest.fn()} />
        <MessageThread
          conversationId={convWithCountry.id}
          conversation={convWithCountry}
        />
        <CrmSidebar
          conversation={convWithCountry}
          currentUser={agentUser}
        />
      </>
    );

    expect(screen.getAllByText(/India/).length).toBeGreaterThanOrEqual(3);
    expect(document.body.textContent).not.toContain('+91');
  });
});
