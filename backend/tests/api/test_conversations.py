import pytest
from app.models.customer import Customer
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.user import User
from app.core.security import encrypt_phone, hash_phone, hash_password

def test_get_conversations_requires_auth(client):
    response = client.get('/api/conversations')
    assert response.status_code == 401

def test_get_conversations_returns_masked_data(client, mock_db_client):
    c = Customer(
        phone_hash=hash_phone("1112223333"),
        real_phone_number_encrypted=encrypt_phone("1112223333"),
        masked_id="Lead-5A8F",
        whatsapp_name="John"
    )
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())

    conv = Conversation(customer_id=c.id, status="OPEN", unread_count=2, last_message_preview="Hello!")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    admin = User(email="admin@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())

    client.post('/api/auth/login', json={
        "email": "admin@example.com",
        "password": "password"
    })

    response = client.get('/api/conversations')
    assert response.status_code == 200
    body = response.json
    assert body['status'] == 'success'
    data = body['data']

    assert len(data) == 1
    assert data[0]['masked_id'] == "Lead-5A8F"
    assert data[0]['whatsapp_name'] == "John"
    assert data[0]['unread_count'] == 2
    assert data[0]['last_message_preview'] == "Hello!"
    # CRITICAL: Ensure real phone numbers are NOT returned
    assert 'real_phone_number_encrypted' not in data[0]
    assert 'phone_hash' not in data[0]
    assert '1112223333' not in str(data[0])

def test_get_conversations_returns_null_not_string_none_for_missing_last_message_at(client, mock_db_client):
    """
    Firestore is schemaless -- a conversation document can be missing
    last_message_at entirely (e.g. legacy/partial data). The API must return
    JSON null for it, not the literal string "None", which would otherwise
    render as "Invalid Date" in the inbox.
    """
    c = Customer(
        phone_hash=hash_phone("7778889999"),
        real_phone_number_encrypted=encrypt_phone("7778889999"),
        masked_id="Lead-NULL",
        whatsapp_name="No Messages Yet"
    )
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())

    # Bypass the Conversation dataclass (whose default backfills a datetime)
    # to simulate a document that genuinely has no last_message_at.
    mock_db_client.collection("conversations").document("conv_no_msgs").set({
        "id": "conv_no_msgs",
        "customer_id": c.id,
        "status": "OPEN",
        "unread_count": 0,
        "last_message_preview": None,
        "last_message_at": None,
        "whatsapp_window_expires_at": None,
        "tags": [],
        "assigned_agent_id": None,
    })

    admin = User(email="nullcheck@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "nullcheck@example.com", "password": "password"})

    response = client.get('/api/conversations')
    assert response.status_code == 200
    data = response.json['data']

    assert len(data) == 1
    assert data[0]['last_message_at'] is None

def test_get_conversations_resolves_assigned_agent_name(client, mock_db_client):
    c = Customer(
        phone_hash=hash_phone("2223334444"),
        real_phone_number_encrypted=encrypt_phone("2223334444"),
        masked_id="Lead-ASSIGN"
    )
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())

    agent = User(email="jane@example.com", full_name="Jane Doe", password_hash=hash_password("password"), role="AGENT")
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())

    conv = Conversation(customer_id=c.id, assigned_agent_id=agent.id)
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    admin = User(email="admin2@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "admin2@example.com", "password": "password"})

    response = client.get('/api/conversations')
    assert response.status_code == 200
    data = response.json['data']

    assert len(data) == 1
    assert data[0]['assigned_agent_id'] == agent.id
    assert data[0]['assigned_agent_name'] == "Jane Doe"

def test_get_conversations_assigned_agent_name_null_when_unassigned(client, mock_db_client):
    c = Customer(
        phone_hash=hash_phone("3334445555"),
        real_phone_number_encrypted=encrypt_phone("3334445555"),
        masked_id="Lead-UNASSIGNED"
    )
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())

    conv = Conversation(customer_id=c.id, assigned_agent_id=None)
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    admin = User(email="admin3@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "admin3@example.com", "password": "password"})

    response = client.get('/api/conversations')
    data = response.json['data']

    assert data[0]['assigned_agent_name'] is None

def test_get_conversations_assigned_agent_name_null_when_agent_missing(client, mock_db_client):
    """
    assigned_agent_id can reference a user doc that no longer resolves (e.g.
    data inconsistency) -- this must degrade gracefully, not 500.
    """
    c = Customer(
        phone_hash=hash_phone("4445556666"),
        real_phone_number_encrypted=encrypt_phone("4445556666"),
        masked_id="Lead-GHOST"
    )
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())

    conv = Conversation(customer_id=c.id, assigned_agent_id="nonexistent-agent-id")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    admin = User(email="admin4@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "admin4@example.com", "password": "password"})

    response = client.get('/api/conversations')
    assert response.status_code == 200
    data = response.json['data']

    assert data[0]['assigned_agent_name'] is None

def test_get_conversations_resolves_same_agent_across_multiple_conversations(client, mock_db_client):
    """
    Round robin means the same agent ends up assigned to many conversations
    in a row -- the name must resolve correctly for every one of them, not
    just the first (a per-request cache keyed wrong would blank out repeats).
    """
    c1 = Customer(phone_hash=hash_phone("5556667777"), real_phone_number_encrypted=encrypt_phone("5556667777"), masked_id="Lead-A")
    c2 = Customer(phone_hash=hash_phone("6667778888"), real_phone_number_encrypted=encrypt_phone("6667778888"), masked_id="Lead-B")
    mock_db_client.collection("customers").document(c1.id).set(c1.to_dict())
    mock_db_client.collection("customers").document(c2.id).set(c2.to_dict())

    agent = User(email="busy@example.com", full_name="Busy Agent", password_hash=hash_password("password"), role="AGENT")
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())

    conv1 = Conversation(customer_id=c1.id, assigned_agent_id=agent.id)
    conv2 = Conversation(customer_id=c2.id, assigned_agent_id=agent.id)
    mock_db_client.collection("conversations").document(conv1.id).set(conv1.to_dict())
    mock_db_client.collection("conversations").document(conv2.id).set(conv2.to_dict())

    admin = User(email="admin5@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "admin5@example.com", "password": "password"})

    response = client.get('/api/conversations')
    assert response.status_code == 200
    names = [row['assigned_agent_name'] for row in response.json['data']]
    assert names == ["Busy Agent", "Busy Agent"]

def test_manager_can_view_conversations(client, mock_db_client):
    manager = User(email="manager@example.com", full_name="Manager", password_hash=hash_password("password"), role="MANAGER", known_ips=["127.0.0.1"])
    mock_db_client.collection("users").document(manager.id).set(manager.to_dict())

    client.post('/api/auth/login', json={"email": "manager@example.com", "password": "password"})
    response = client.get('/api/conversations')
    assert response.status_code == 200
    assert response.json['status'] == 'success'

def test_get_messages_for_conversation(client, mock_db_client):
    c = Customer(
        phone_hash=hash_phone("4445556666"),
        real_phone_number_encrypted=encrypt_phone("4445556666"),
        masked_id="Lead-Msg"
    )
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())

    conv = Conversation(customer_id=c.id)
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    m1 = Message(conversation_id=conv.id, direction="INBOUND", text_body="Hi", sender_type="CUSTOMER", message_type="TEXT", delivery_status="DELIVERED")
    m2 = Message(conversation_id=conv.id, direction="OUTBOUND", text_body="Hello", sender_type="AGENT", message_type="TEXT", delivery_status="SENT")
    mock_db_client.collection("messages").document(m1.id).set(m1.to_dict())
    mock_db_client.collection("messages").document(m2.id).set(m2.to_dict())

    admin = User(email="admin@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())

    client.post('/api/auth/login', json={
        "email": "admin@example.com",
        "password": "password"
    })

    response = client.get(f'/api/conversations/{conv.id}/messages')
    assert response.status_code == 200
    body = response.json
    assert body['status'] == 'success'
    data = body['data']

    assert len(data) == 2
    assert data[0]['direction'] == "INBOUND"
    assert data[1]['direction'] == "OUTBOUND"

def test_get_messages_includes_media_fields_for_documents(client, mock_db_client):
    """
    The live WebSocket 'new_message' event includes media_url/media_mime_type,
    but this history endpoint is what runs on every page load and conversation
    switch -- if it silently drops those fields, a document/image message
    shows its attachment link only until the next refresh, then it vanishes.
    """
    c = Customer(
        phone_hash=hash_phone("7778889999"),
        real_phone_number_encrypted=encrypt_phone("7778889999"),
        masked_id="Lead-Doc"
    )
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())

    conv = Conversation(customer_id=c.id)
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    doc_msg = Message(
        conversation_id=conv.id, direction="INBOUND", sender_type="CUSTOMER",
        message_type="DOCUMENT", text_body="Here's the invoice",
        media_url="/api/media/DEMO_MEDIA_ID_001", media_mime_type="application/pdf",
        delivery_status="DELIVERED"
    )
    mock_db_client.collection("messages").document(doc_msg.id).set(doc_msg.to_dict())

    admin = User(email="docadmin@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "docadmin@example.com", "password": "password"})

    response = client.get(f'/api/conversations/{conv.id}/messages')
    assert response.status_code == 200
    data = response.json['data']

    assert len(data) == 1
    assert data[0]['media_url'] == "/api/media/DEMO_MEDIA_ID_001"
    assert data[0]['media_mime_type'] == "application/pdf"

def test_mark_read_resets_unread_count(client, mock_db_client):
    c = Customer(
        phone_hash=hash_phone("7778889999"),
        real_phone_number_encrypted=encrypt_phone("7778889999"),
        masked_id="Lead-Unread"
    )
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())

    conv = Conversation(customer_id=c.id, unread_count=3)
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    admin = User(email="admin@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())

    client.post('/api/auth/login', json={"email": "admin@example.com", "password": "password"})
    response = client.patch(f'/api/conversations/{conv.id}/mark-read')
    assert response.status_code == 200

    refreshed = mock_db_client.collection("conversations").document(conv.id).get().to_dict()
    assert refreshed["unread_count"] == 0


def test_mark_read_sends_meta_read_receipt_for_latest_inbound(client, mock_db_client, mocker):
    from datetime import datetime, timezone, timedelta
    c = Customer(
        phone_hash=hash_phone("7778889900"),
        real_phone_number_encrypted=encrypt_phone("7778889900"),
        masked_id="MRK1001"
    )
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())

    conv = Conversation(customer_id=c.id, unread_count=2)
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    t0 = datetime.now(timezone.utc) - timedelta(minutes=5)
    m_old = Message(
        conversation_id=conv.id,
        meta_message_id="wamid.in.old",
        sender_type="CUSTOMER",
        message_type="TEXT",
        text_body="First",
        direction="INBOUND",
        delivery_status="DELIVERED",
        timestamp=t0,
    )
    m_new = Message(
        conversation_id=conv.id,
        meta_message_id="wamid.in.latest",
        sender_type="CUSTOMER",
        message_type="TEXT",
        text_body="Latest",
        direction="INBOUND",
        delivery_status="DELIVERED",
        timestamp=t0 + timedelta(minutes=1),
    )
    m_out = Message(
        conversation_id=conv.id,
        meta_message_id="wamid.out.latest",
        sender_type="AGENT",
        message_type="TEXT",
        text_body="Reply",
        direction="OUTBOUND",
        delivery_status="SENT",
        timestamp=t0 + timedelta(minutes=2),
    )
    for m in (m_old, m_new, m_out):
        mock_db_client.collection("messages").document(m.id).set(m.to_dict())

    admin = User(email="markadmin@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "markadmin@example.com", "password": "password"})

    mocker.patch("app.services.whatsapp_service.WHATSAPP_ACCESS_TOKEN", "real_token")
    mocker.patch("app.services.whatsapp_service.WHATSAPP_PHONE_NUMBER_ID", "123456789")
    mock_post = mocker.patch("app.services.whatsapp_service.requests.post")
    mock_post.return_value.status_code = 200
    mock_post.return_value.raise_for_status.return_value = None

    response = client.patch(f'/api/conversations/{conv.id}/mark-read')
    assert response.status_code == 200
    mock_post.assert_called_once()
    assert mock_post.call_args[1]["json"] == {
        "messaging_product": "whatsapp",
        "status": "read",
        "message_id": "wamid.in.latest",
    }
    refreshed = mock_db_client.collection("conversations").document(conv.id).get().to_dict()
    assert refreshed["unread_count"] == 0


def test_mark_read_resets_unread_even_if_meta_read_receipt_fails(client, mock_db_client, mocker):
    import requests as req_lib
    c = Customer(
        phone_hash=hash_phone("7778889901"),
        real_phone_number_encrypted=encrypt_phone("7778889901"),
        masked_id="MRK1002"
    )
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())

    conv = Conversation(customer_id=c.id, unread_count=1)
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    m_in = Message(
        conversation_id=conv.id,
        meta_message_id="wamid.dummy.fail",
        sender_type="CUSTOMER",
        message_type="TEXT",
        text_body="Hi",
        direction="INBOUND",
        delivery_status="DELIVERED",
    )
    mock_db_client.collection("messages").document(m_in.id).set(m_in.to_dict())

    admin = User(email="markadmin2@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "markadmin2@example.com", "password": "password"})

    mocker.patch("app.services.whatsapp_service.WHATSAPP_ACCESS_TOKEN", "real_token")
    mocker.patch("app.services.whatsapp_service.WHATSAPP_PHONE_NUMBER_ID", "123456789")
    mocker.patch(
        "app.services.whatsapp_service.requests.post",
        side_effect=req_lib.exceptions.RequestException("dummy wamid rejected"),
    )

    response = client.patch(f'/api/conversations/{conv.id}/mark-read')
    assert response.status_code == 200
    refreshed = mock_db_client.collection("conversations").document(conv.id).get().to_dict()
    assert refreshed["unread_count"] == 0

def test_send_message_to_conversation_success(client, mock_db_client, mocker):
    class MockResponse:
        def __init__(self, json_data, status_code):
            self.json_data = json_data
            self.status_code = status_code
        def json(self):
            return self.json_data
        def raise_for_status(self):
            pass
    mocker.patch('requests.post', return_value=MockResponse({"messages": [{"id": "wamid_123"}]}, 200))

    admin = User(id="usr_admin", email="admin@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    customer = Customer(id="cust_1", phone_hash="hash1", real_phone_number_encrypted=encrypt_phone("1234567890"), masked_id="Lead-1234")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    mock_db_client.collection("customers").document(customer.id).set(customer.to_dict())

    conv = Conversation(id="conv_1", customer_id=customer.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    client.post('/api/auth/login', json={"email": "admin@test.com", "password": "password"})
    response = client.post('/api/conversations/conv_1/messages', json={"text": "Hello customer"})

    assert response.status_code == 200
    body = response.get_json()
    assert body['status'] == 'success'
    data = body['data']
    assert data["text_body"] == "Hello customer"
    assert data["direction"] == "OUTBOUND"
    assert data["sender_type"] == "AGENT"

    saved_docs = list(mock_db_client.collection("messages")
                       .where("conversation_id", "==", "conv_1")
                       .where("direction", "==", "OUTBOUND").stream())
    assert len(saved_docs) == 1
    assert saved_docs[0].to_dict()["sender_id"] == "usr_admin"

def test_send_message_fails_gracefully(client, mock_db_client, mocker):
    import requests
    class MockFailedResponse:
        status_code = 500
    mock_err = requests.exceptions.HTTPError()
    mock_err.response = MockFailedResponse()
    mocker.patch('requests.post', side_effect=mock_err)

    admin = User(id="usr_admin2", email="admin@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    customer = Customer(id="cust_2", phone_hash="hash2", real_phone_number_encrypted=encrypt_phone("12345"), masked_id="Lead-5678")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    mock_db_client.collection("customers").document(customer.id).set(customer.to_dict())

    conv = Conversation(id="conv_2", customer_id=customer.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    client.post('/api/auth/login', json={"email": "admin@test.com", "password": "password"})
    response = client.post('/api/conversations/conv_2/messages', json={"text": "Fail test"})

    assert response.status_code == 400
    body = response.get_json()
    assert body['status'] == 'error'
    # The raw Meta response body must not be echoed back to the client.
    assert body["message"] == "Failed to send message: Meta API returned HTTP 500"

def test_add_note_does_not_use_inbound_direction(client, mock_db_client):
    """
    Internal notes are never sent over WhatsApp, so they aren't "from the
    customer" -- storing them with direction="INBOUND" (the same value used
    for real customer messages) is a latent trap for any future code that
    filters on direction to mean "customer message" (e.g. 24h-window logic).
    """
    admin = User(id="usr_admin4", email="admin4@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    customer = Customer(id="cust_4", phone_hash="hash4", real_phone_number_encrypted=encrypt_phone("444"), masked_id="Lead-4444")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    mock_db_client.collection("customers").document(customer.id).set(customer.to_dict())

    conv = Conversation(id="conv_4", customer_id=customer.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    client.post('/api/auth/login', json={"email": "admin4@test.com", "password": "password"})
    response = client.post('/api/conversations/conv_4/notes', json={"text": "Customer seems upset"})

    assert response.status_code == 200
    assert response.get_json()["data"]["direction"] is None

    saved = list(mock_db_client.collection("messages").where("conversation_id", "==", "conv_4").stream())
    assert len(saved) == 1
    assert saved[0].to_dict()["direction"] is None

def test_update_status_to_resolved(client, mock_db_client):
    c = Customer(phone_hash=hash_phone("1112223333"), real_phone_number_encrypted=encrypt_phone("1112223333"), masked_id="Lead-St1")
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())
    conv = Conversation(id="conv_status_1", customer_id=c.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    admin = User(email="statusadmin@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "statusadmin@test.com", "password": "password"})

    response = client.patch('/api/conversations/conv_status_1/status', json={"status": "RESOLVED"})

    assert response.status_code == 200
    assert response.json['data']['status'] == "RESOLVED"

    updated = mock_db_client.collection("conversations").document("conv_status_1").get().to_dict()
    assert updated["status"] == "RESOLVED"

def test_update_status_rejects_invalid_value(client, mock_db_client):
    c = Customer(phone_hash=hash_phone("2223334444"), real_phone_number_encrypted=encrypt_phone("2223334444"), masked_id="Lead-St2")
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())
    conv = Conversation(id="conv_status_2", customer_id=c.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    admin = User(email="statusadmin2@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "statusadmin2@test.com", "password": "password"})

    response = client.patch('/api/conversations/conv_status_2/status', json={"status": "DELETED_FOREVER"})

    assert response.status_code == 400
    assert response.json['status'] == 'error'

    unchanged = mock_db_client.collection("conversations").document("conv_status_2").get().to_dict()
    assert unchanged["status"] == "OPEN"

def test_update_status_missing_field(client, mock_db_client):
    admin = User(email="statusadmin3@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "statusadmin3@test.com", "password": "password"})

    response = client.patch('/api/conversations/conv_status_3/status', json={})

    assert response.status_code == 400

def test_update_status_nonexistent_conversation(client, mock_db_client):
    admin = User(email="statusadmin4@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "statusadmin4@test.com", "password": "password"})

    response = client.patch('/api/conversations/does-not-exist/status', json={"status": "RESOLVED"})

    assert response.status_code == 404

def test_send_message_rejects_oversized_upload(client, app, mock_db_client):
    """
    The spec's 'enforce size limits in JS' is a UX nicety, not a security
    boundary -- the server must independently cap upload size so a direct
    POST (bypassing the browser) can't exhaust memory.
    """
    import io

    admin = User(id="usr_admin3", email="admin3@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    customer = Customer(id="cust_3", phone_hash="hash3", real_phone_number_encrypted=encrypt_phone("555"), masked_id="Lead-9999")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    mock_db_client.collection("customers").document(customer.id).set(customer.to_dict())

    conv = Conversation(id="conv_3", customer_id=customer.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    client.post('/api/auth/login', json={"email": "admin3@test.com", "password": "password"})

    app.config['MAX_CONTENT_LENGTH'] = 10  # bytes, for a fast/deterministic test

    response = client.post(
        '/api/conversations/conv_3/messages',
        data={"file": (io.BytesIO(b"x" * 1000), "big.txt")},
        content_type='multipart/form-data'
    )

    assert response.status_code == 413
    body = response.get_json()
    assert body['status'] == 'error'

def test_send_message_missing_customer_returns_404_not_400(client, mock_db_client):
    """
    The route's own upfront check only confirms the conversation exists; it
    can't also catch a dangling customer_id. Whatever decides the final HTTP
    status must recognize "customer not found" as a 404, not fall through to
    a generic 400 because it isn't the literal string "Conversation not
    found" (the previous string-matching implementation's bug).
    """
    admin = User(email="admin5@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())

    # customer_id points at a customer document that was never created.
    conv = Conversation(id="conv_5", customer_id="ghost_customer", status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    client.post('/api/auth/login', json={"email": "admin5@test.com", "password": "password"})
    response = client.post('/api/conversations/conv_5/messages', json={"text": "Hello?"})

    assert response.status_code == 404
    assert response.get_json()["status"] == "error"

def test_send_message_invalid_conversation(client, mock_db_client):
    admin = User(email="admin@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())

    client.post('/api/auth/login', json={"email": "admin@test.com", "password": "password"})
    response = client.post('/api/conversations/invalid_id/messages', json={"text": "Fail test"})

    assert response.status_code == 404

def test_get_messages_nonexistent_conversation_returns_404(client, mock_db_client):
    admin = User(email="admin@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())

    client.post('/api/auth/login', json={"email": "admin@example.com", "password": "password"})

    response = client.get('/api/conversations/invalid-id/messages')
    assert response.status_code == 404

def test_get_messages_empty_history_returns_empty_list(client, mock_db_client):
    c = Customer(phone_hash=hash_phone("empty"), real_phone_number_encrypted=encrypt_phone("empty"), masked_id="Lead-Empty")
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())

    conv = Conversation(customer_id=c.id)
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    admin = User(email="admin@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())

    client.post('/api/auth/login', json={"email": "admin@example.com", "password": "password"})
    response = client.get(f'/api/conversations/{conv.id}/messages')
    assert response.status_code == 200
    assert response.json == {"status": "success", "data": []}

def test_api_rejects_unauthorized_roles(client, mock_db_client):
    unauth = User(email="unauth@example.com", full_name="Unauth", password_hash=hash_password("password"), role="SYSTEM")
    mock_db_client.collection("users").document(unauth.id).set(unauth.to_dict())

    client.post('/api/auth/login', json={"email": "unauth@example.com", "password": "password"})
    response = client.get('/api/conversations')
    assert response.status_code == 403

def test_assign_conversation(client, mock_db_client):
    from unittest.mock import patch
    admin = User(email="admin_assign@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    agent = User(email="agent_assign@test.com", full_name="Agent", password_hash=hash_password("password"), role="AGENT")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())

    c = Customer(phone_hash=hash_phone("assign"), real_phone_number_encrypted=encrypt_phone("assign"), masked_id="Lead-Assign")
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())
    conv = Conversation(customer_id=c.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    client.post('/api/auth/login', json={"email": "admin_assign@test.com", "password": "password"})
    
    with patch("app.core.socket_events.socketio.emit") as mock_emit:
        response = client.patch(f'/api/conversations/{conv.id}/assign', json={"assigned_agent_id": agent.id})

    assert response.status_code == 200
    assert response.json["status"] == "success"
    assert response.json["data"]["assigned_agent_id"] == agent.id
    
    updated_conv = mock_db_client.collection("conversations").document(conv.id).get().to_dict()
    assert updated_conv["assigned_agent_id"] == agent.id
    
    mock_emit.assert_called_once()
    call_args = mock_emit.call_args
    assert call_args[0][0] == "conversation_assigned"
    assert call_args[0][1]["conversation_id"] == conv.id
    assert call_args[0][1]["assigned_agent_id"] == agent.id

    # Test Unassign
    response2 = client.patch(f'/api/conversations/{conv.id}/assign', json={"assigned_agent_id": None})
    assert response2.status_code == 200
    assert response2.json["data"]["assigned_agent_id"] is None



def test_block_and_unblock_conversation_api(client, mock_db_client, mocker):
    mocker.patch("requests.post")
    mocker.patch("requests.delete")
    mocker.patch("app.core.socket_events.socketio.emit")

    admin = User(email="blockadmin@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())

    c = Customer(phone_hash=hash_phone("block123"), real_phone_number_encrypted=encrypt_phone("block123"), masked_id="Lead-Blk")
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())
    conv = Conversation(customer_id=c.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    client.post('/api/auth/login', json={"email": "blockadmin@test.com", "password": "password"})

    # Block
    block_res = client.post(f'/api/conversations/{conv.id}/block')
    assert block_res.status_code == 200
    assert block_res.json["status"] == "success"

    # Attempt to send message to blocked conversation
    send_res = client.post(f'/api/conversations/{conv.id}/messages', json={"text": "Hello"})
    assert send_res.status_code == 403
    assert "blocked" in send_res.json["message"].lower()

    # Unblock
    unblock_res = client.post(f'/api/conversations/{conv.id}/unblock')
    assert unblock_res.status_code == 200
    assert unblock_res.json["status"] == "success"


def test_get_conversations_server_search_finds_older_chats_and_ranks(client, mock_db_client):
    from datetime import datetime, timezone, timedelta

    admin = User(email="searchadmin@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "searchadmin@test.com", "password": "password"})

    now = datetime.now(timezone.utc)
    # Create 25 recent dummy conversations so target conversations fall outside default page limit=20
    for i in range(25):
        c_dummy = Customer(
            id=f"cust_dummy_{i}",
            phone_hash=hash_phone(f"90000{i:05d}"),
            real_phone_number_encrypted=encrypt_phone(f"90000{i:05d}"),
            masked_id=f"ZZZ{1000 + i}",
            whatsapp_name=f"Other Lead {i}",
        )
        mock_db_client.collection("customers").document(c_dummy.id).set(c_dummy.to_dict())
        conv_dummy = Conversation(
            id=f"conv_dummy_{i}",
            customer_id=c_dummy.id,
            status="OPEN",
            last_message_at=now - timedelta(minutes=i),
        )
        mock_db_client.collection("conversations").document(conv_dummy.id).set(conv_dummy.to_dict())

    # Old target customers beyond page 1
    c_target = Customer(
        id="cust_target",
        phone_hash=hash_phone("919876543210"),
        real_phone_number_encrypted=encrypt_phone("919876543210"),
        masked_id="ABF3030",
        whatsapp_name="Rahul Sharma",
    )
    c_sub = Customer(
        id="cust_sub",
        phone_hash=hash_phone("919876543211"),
        real_phone_number_encrypted=encrypt_phone("919876543211"),
        masked_id="QWF3099",
        whatsapp_name="Karan",
    )
    for c in (c_target, c_sub):
        mock_db_client.collection("customers").document(c.id).set(c.to_dict())

    conv_target = Conversation(
        id="conv_target",
        customer_id=c_target.id,
        status="OPEN",
        last_message_at=now - timedelta(days=30),
    )
    conv_sub = Conversation(
        id="conv_sub",
        customer_id=c_sub.id,
        status="OPEN",
        last_message_at=now - timedelta(days=20),
    )
    for conv in (conv_target, conv_sub):
        mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    # Exact code match
    res_exact = client.get('/api/conversations?search=ABF3030')
    assert res_exact.status_code == 200
    assert [c["id"] for c in res_exact.json["data"]] == ["conv_target"]
    assert "919876543210" not in str(res_exact.json["data"])

    # Code substring match (F30)
    res_sub = client.get('/api/conversations?search=F30')
    assert res_sub.status_code == 200
    assert {c["id"] for c in res_sub.json["data"]} == {"conv_target", "conv_sub"}

    # Name prefix + fuzzy typo match
    res_name = client.get('/api/conversations?search=Rah')
    assert [c["id"] for c in res_name.json["data"]] == ["conv_target"]
    res_fuzzy = client.get('/api/conversations?search=Rhaul')
    assert [c["id"] for c in res_fuzzy.json["data"]] == ["conv_target"]

    # Blank search falls back to normal paginated listing (limit=20)
    res_blank = client.get('/api/conversations?search=%20%20')
    assert res_blank.status_code == 200
    assert len(res_blank.json["data"]) == 20


def test_send_quoted_reply_text_and_media_and_guardrails(client, mock_db_client, mocker, monkeypatch):
    monkeypatch.setattr("app.services.whatsapp_service.WHATSAPP_ACCESS_TOKEN", "fake_token")
    monkeypatch.setattr("app.services.whatsapp_service.WHATSAPP_PHONE_NUMBER_ID", "12345")
    mock_emit = mocker.patch("app.core.socket_events.socketio.emit")

    agent = User(email="replyagent@test.com", full_name="Anita Agent", password_hash=hash_password("password"), role="AGENT", known_ips=["127.0.0.1"])
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())

    c = Customer(
        id="cust_reply",
        phone_hash=hash_phone("919900112233"),
        real_phone_number_encrypted=encrypt_phone("919900112233"),
        masked_id="REP1001",
        whatsapp_name="Student Priya",
    )
    mock_db_client.collection("customers").document(c.id).set(c.to_dict())

    conv = Conversation(id="conv_reply", customer_id=c.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    orig_msg = Message(
        id="msg_orig_1",
        conversation_id=conv.id,
        meta_message_id="wamid.orig.100",
        sender_type="CUSTOMER",
        message_type="TEXT",
        text_body="What is the fee for Grade 10?",
        direction="INBOUND",
        delivery_status="DELIVERED",
    )
    note_msg = Message(
        id="msg_note_1",
        conversation_id=conv.id,
        sender_type="INTERNAL_NOTE",
        sender_id=agent.id,
        message_type="TEXT",
        text_body="Internal handoff note",
        direction=None,
        delivery_status="DELIVERED",
    )
    other_conv_msg = Message(
        id="msg_other_conv",
        conversation_id="conv_unrelated",
        meta_message_id="wamid.other.999",
        sender_type="CUSTOMER",
        message_type="TEXT",
        text_body="Wrong thread",
        direction="INBOUND",
        delivery_status="DELIVERED",
    )
    for m in (orig_msg, note_msg, other_conv_msg):
        mock_db_client.collection("messages").document(m.id).set(m.to_dict())

    client.post('/api/auth/login', json={"email": "replyagent@test.com", "password": "password"})

    # Guardrail: cannot reply to internal note
    bad_note = client.post(f'/api/conversations/{conv.id}/messages', json={
        "text": "Replying to note",
        "reply_to_message_id": note_msg.id,
    })
    assert bad_note.status_code == 400

    # Guardrail: cannot reply to message in another conversation or missing message
    bad_other = client.post(f'/api/conversations/{conv.id}/messages', json={
        "text": "Replying across convs",
        "reply_to_message_id": other_conv_msg.id,
    })
    assert bad_other.status_code == 400

    # Happy path: text quoted reply sends Meta context.message_id and stores reply_to_*
    send_resp = mocker.Mock(status_code=200)
    send_resp.json.return_value = {"messages": [{"id": "wamid.out.reply1"}]}
    send_resp.raise_for_status.return_value = None
    mock_post = mocker.patch("requests.post", return_value=send_resp)

    res = client.post(f'/api/conversations/{conv.id}/messages', json={
        "text": "It is 5000 INR/month.",
        "reply_to_message_id": orig_msg.id,
    })
    assert res.status_code == 200
    data = res.json["data"]
    assert data["reply_to_message_id"] == orig_msg.id
    assert data["reply_to_preview"]["sender_label"] == "Student Priya"
    assert "What is the fee for Grade 10?" in data["reply_to_preview"]["text_snippet"]
    assert "919900112233" not in str(data["reply_to_preview"])

    sent_payload = mock_post.call_args.kwargs["json"]
    assert sent_payload["context"] == {"message_id": "wamid.orig.100"}

    # Verify Socket.IO emission includes reply_to_*
    emit_payload = mock_emit.call_args[0][1]
    assert emit_payload["message"]["reply_to_message_id"] == orig_msg.id
    assert emit_payload["message"]["reply_to_preview"]["text_snippet"] == data["reply_to_preview"]["text_snippet"]

    # Verify GET /messages returns reply_to_*
    list_res = client.get(f'/api/conversations/{conv.id}/messages')
    assert list_res.status_code == 200
    replied_item = next(m for m in list_res.json["data"] if m["id"] == data["id"])
    assert replied_item["reply_to_message_id"] == orig_msg.id
    assert replied_item["reply_to_preview"] == data["reply_to_preview"]

    # Happy path: multipart media quoted reply also forwards context.message_id
    upload_resp = mocker.Mock(status_code=200)
    upload_resp.json.return_value = {"id": "media_999"}
    upload_resp.raise_for_status.return_value = None
    media_send_resp = mocker.Mock(status_code=200)
    media_send_resp.json.return_value = {"messages": [{"id": "wamid.out.mediareply1"}]}
    media_send_resp.raise_for_status.return_value = None
    mock_post_media = mocker.patch("requests.post", side_effect=[upload_resp, media_send_resp])

    import io
    media_res = client.post(
        f'/api/conversations/{conv.id}/messages',
        data={
            "file": (io.BytesIO(b"%PDF-1.4"), "brochure.pdf", "application/pdf"),
            "text": "Here is the fee PDF",
            "reply_to_message_id": orig_msg.id,
        },
        content_type='multipart/form-data',
    )
    assert media_res.status_code == 200
    assert media_res.json["data"]["reply_to_message_id"] == orig_msg.id
    assert mock_post_media.call_args_list[1].kwargs["json"]["context"] == {"message_id": "wamid.orig.100"}

    # Legacy CRM message without meta_message_id: saves reply_to_* locally and omits Meta context
    legacy_msg = Message(
        id="msg_legacy_no_wamid",
        conversation_id=conv.id,
        meta_message_id=None,
        sender_type="AGENT",
        sender_id=agent.id,
        message_type="TEXT",
        text_body="Legacy message",
        direction="OUTBOUND",
        delivery_status="SENT",
    )
    mock_db_client.collection("messages").document(legacy_msg.id).set(legacy_msg.to_dict())
    mock_post_legacy = mocker.patch("requests.post", return_value=send_resp)
    legacy_res = client.post(f'/api/conversations/{conv.id}/messages', json={
        "text": "Following up on legacy",
        "reply_to_message_id": legacy_msg.id,
    })
    assert legacy_res.status_code == 200
    assert legacy_res.json["data"]["reply_to_message_id"] == legacy_msg.id
    assert "context" not in mock_post_legacy.call_args.kwargs["json"]


def test_get_conversations_server_search_supports_cursor_pagination(client, mock_db_client):
    from datetime import datetime, timezone, timedelta

    admin = User(email="searchpage@test.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "searchpage@test.com", "password": "password"})

    now = datetime.now(timezone.utc)
    for i in range(25):
        c = Customer(
            id=f"cust_page_{i:02d}",
            phone_hash=hash_phone(f"98000{i:05d}"),
            real_phone_number_encrypted=encrypt_phone(f"98000{i:05d}"),
            masked_id=f"PAG{1000 + i}",
            whatsapp_name=f"Demo Lead {i:02d}",
        )
        mock_db_client.collection("customers").document(c.id).set(c.to_dict())
        conv = Conversation(
            id=f"conv_page_{i:02d}",
            customer_id=c.id,
            status="OPEN",
            last_message_at=now - timedelta(minutes=i),
        )
        mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    page1 = client.get('/api/conversations?search=Demo&limit=20')
    assert page1.status_code == 200
    assert len(page1.json["data"]) == 20
    assert page1.json["has_more"] is True

    last_id = page1.json["data"][-1]["id"]
    page2 = client.get(f'/api/conversations?search=Demo&limit=20&cursor={last_id}')
    assert page2.status_code == 200
    assert len(page2.json["data"]) == 5
    assert page2.json["has_more"] is False

    ids_page1 = {c["id"] for c in page1.json["data"]}
    ids_page2 = {c["id"] for c in page2.json["data"]}
    assert ids_page1.isdisjoint(ids_page2)
    assert len(ids_page1 | ids_page2) == 25

    missing_cursor = client.get('/api/conversations?search=Demo&limit=20&cursor=nonexistent_conv')
    assert missing_cursor.status_code == 200
    assert missing_cursor.json["data"] == []
    assert missing_cursor.json["has_more"] is False


def test_search_messages_finds_filename_and_text_without_exposing_phone_numbers(client, mock_db_client):
    from datetime import datetime, timedelta, timezone

    assert client.get('/api/conversations/search-messages?q=Assignment').status_code == 401

    agent = User(
        email="agent_search@example.com",
        full_name="Search Agent",
        password_hash=hash_password("password"),
        role="AGENT",
        known_ips=["127.0.0.1"],
    )
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())
    client.post('/api/auth/login', json={"email": "agent_search@example.com", "password": "password"})

    c1 = Customer(
        phone_hash=hash_phone("919876500001"),
        real_phone_number_encrypted=encrypt_phone("919876500001"),
        masked_id="SRH1001",
        whatsapp_name="Aarav Mehta",
        country_code="IN",
        country_name="India",
    )
    c2 = Customer(
        phone_hash=hash_phone("14155550002"),
        real_phone_number_encrypted=encrypt_phone("14155550002"),
        masked_id="SRH1002",
        whatsapp_name="Maya Lin",
        country_code="US",
        country_name="United States",
    )
    mock_db_client.collection("customers").document(c1.id).set(c1.to_dict())
    mock_db_client.collection("customers").document(c2.id).set(c2.to_dict())

    conv1 = Conversation(customer_id=c1.id, status="OPEN")
    conv2 = Conversation(customer_id=c2.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv1.id).set(conv1.to_dict())
    mock_db_client.collection("conversations").document(conv2.id).set(conv2.to_dict())

    now = datetime.now(timezone.utc)
    m_text = Message(
        conversation_id=conv1.id,
        sender_type="CUSTOMER",
        message_type="TEXT",
        direction="INBOUND",
        delivery_status="DELIVERED",
        text_body="I submitted Assignment 2 yesterday evening",
        timestamp=now - timedelta(minutes=5),
    )
    m_file = Message(
        conversation_id=conv2.id,
        sender_type="AGENT",
        sender_id=agent.id,
        message_type="DOCUMENT",
        direction="OUTBOUND",
        delivery_status="SENT",
        text_body="Attached worksheet",
        media_filename="Assignment_2_Final.pdf",
        timestamp=now - timedelta(minutes=10),
    )
    m_other = Message(
        conversation_id=conv1.id,
        sender_type="CUSTOMER",
        message_type="TEXT",
        direction="INBOUND",
        delivery_status="DELIVERED",
        text_body="Good morning!",
        timestamp=now,
    )
    for m in (m_text, m_file, m_other):
        mock_db_client.collection("messages").document(m.id).set(m.to_dict())

    res = client.get('/api/conversations/search-messages?q=Assignment%202')
    assert res.status_code == 200
    hits = res.json["data"]
    assert len(hits) == 2
    # Filename match ranks ahead of body text match
    assert hits[0]["message_id"] == m_file.id
    assert hits[0]["masked_id"] == "SRH1002"
    assert hits[0]["media_filename"] == "Assignment_2_Final.pdf"
    assert hits[1]["message_id"] == m_text.id
    assert hits[1]["whatsapp_name"] == "Aarav Mehta"
    assert "Assignment 2" in hits[1]["snippet"]
    # PII & internal index fields must never leak
    raw_str = str(hits)
    assert "919876500001" not in raw_str
    assert "14155550002" not in raw_str
    assert "search_tokens" not in raw_str

    # Short 1-char query returns empty safely
    short_res = client.get('/api/conversations/search-messages?q=a')
    assert short_res.status_code == 200
    assert short_res.json["data"] == []


def test_get_messages_around_target_returns_centered_window(client, mock_db_client):
    from datetime import datetime, timedelta, timezone

    admin = User(email="admin_around@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "admin_around@example.com", "password": "password"})

    cust = Customer(
        phone_hash=hash_phone("919876500099"),
        real_phone_number_encrypted=encrypt_phone("919876500099"),
        masked_id="WIN1001",
        whatsapp_name="Window Lead",
    )
    mock_db_client.collection("customers").document(cust.id).set(cust.to_dict())
    conv = Conversation(customer_id=cust.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    base = datetime.now(timezone.utc) - timedelta(hours=2)
    ids = []
    for i in range(15):
        m = Message(
            conversation_id=conv.id,
            sender_type="CUSTOMER",
            message_type="TEXT",
            direction="INBOUND",
            delivery_status="DELIVERED",
            text_body=f"Message #{i}",
            timestamp=base + timedelta(minutes=i),
        )
        mock_db_client.collection("messages").document(m.id).set(m.to_dict())
        ids.append(m.id)

    res = client.get(f'/api/conversations/{conv.id}/messages?around={ids[3]}&limit=5')
    assert res.status_code == 200
    returned_ids = [item["id"] for item in res.json["data"]]
    assert returned_ids == ids[1:6]
    assert "search_tokens" not in str(res.json["data"])


def test_assign_conversation_dispatches_fcm_push_for_target_agent(client, mock_db_client):
    from unittest.mock import patch

    admin = User(email="admin_fcm@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    agent = User(
        email="agent_fcm@example.com",
        full_name="Target Agent",
        password_hash=hash_password("password"),
        role="AGENT",
        fcm_tokens=["target-fcm-tok"],
    )
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())
    client.post('/api/auth/login', json={"email": "admin_fcm@example.com", "password": "password"})

    cust = Customer(
        phone_hash=hash_phone("919876500111"),
        real_phone_number_encrypted=encrypt_phone("919876500111"),
        masked_id="ASN1001",
        whatsapp_name="Assigned Lead",
    )
    mock_db_client.collection("customers").document(cust.id).set(cust.to_dict())
    conv = Conversation(customer_id=cust.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    with patch("app.services.fcm_service.FcmService.notify_chat_assigned") as mock_push:
        res = client.patch(f'/api/conversations/{conv.id}/assign', json={"assigned_agent_id": agent.id})

    assert res.status_code == 200
    mock_push.assert_called_once_with(
        conversation_id=conv.id,
        assigned_agent_id=agent.id,
        masked_id="ASN1001",
        whatsapp_name="Assigned Lead",
    )

    # Self-claim must NOT trigger an FCM push to the same user
    with patch("app.services.fcm_service.FcmService.notify_chat_assigned") as mock_self_push:
        self_res = client.patch(f'/api/conversations/{conv.id}/assign', json={"assigned_agent_id": admin.id})
    assert self_res.status_code == 200
    mock_self_push.assert_not_called()


def test_get_conversation_by_id_returns_masked_metadata_and_404_when_missing(client, mock_db_client):
    admin = User(email="admin_single@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "admin_single@example.com", "password": "password"})

    assert client.get('/api/conversations/nonexistent-conv').status_code == 404

    cust = Customer(
        phone_hash=hash_phone("919876500222"),
        real_phone_number_encrypted=encrypt_phone("919876500222"),
        masked_id="SGL1001",
        whatsapp_name="Single Lead",
        country_code="IN",
        country_name="India",
    )
    mock_db_client.collection("customers").document(cust.id).set(cust.to_dict())
    conv = Conversation(customer_id=cust.id, status="OPEN", assigned_agent_id=admin.id)
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    res = client.get(f'/api/conversations/{conv.id}')
    assert res.status_code == 200
    data = res.json["data"]
    assert data["id"] == conv.id
    assert data["masked_id"] == "SGL1001"
    assert data["whatsapp_name"] == "Single Lead"
    assert data["country_code"] == "IN"
    assert data["assigned_agent_name"] == "Admin"
    assert "919876500222" not in str(data)


def test_search_messages_skips_orphaned_records_and_finds_internal_notes(client, mock_db_client):
    admin = User(email="admin_note_srh@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "admin_note_srh@example.com", "password": "password"})

    cust = Customer(
        phone_hash=hash_phone("919876500333"),
        real_phone_number_encrypted=encrypt_phone("919876500333"),
        masked_id="NTE1001",
        whatsapp_name="Note Lead",
    )
    mock_db_client.collection("customers").document(cust.id).set(cust.to_dict())
    conv = Conversation(customer_id=cust.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    note = Message(
        conversation_id=conv.id,
        sender_type="INTERNAL_NOTE",
        sender_id=admin.id,
        message_type="TEXT",
        direction=None,
        delivery_status="DELIVERED",
        text_body="Scholarship deadline Friday",
    )
    orphan = Message(
        conversation_id="missing-conv-id",
        sender_type="CUSTOMER",
        message_type="TEXT",
        direction="INBOUND",
        delivery_status="DELIVERED",
        text_body="Scholarship orphaned message",
    )
    mock_db_client.collection("messages").document(note.id).set(note.to_dict())
    mock_db_client.collection("messages").document(orphan.id).set(orphan.to_dict())

    res = client.get('/api/conversations/search-messages?q=Scholarship')
    assert res.status_code == 200
    assert [h["message_id"] for h in res.json["data"]] == [note.id]
    assert res.json["data"][0]["sender_type"] == "INTERNAL_NOTE"


def test_get_messages_around_always_includes_target_on_timestamp_ties(client, mock_db_client):
    """Four messages sharing the exact same timestamp must never displace the requested target."""
    from datetime import datetime, timezone

    admin = User(
        full_name="Tie Admin",
        email="tieadmin@test.com",
        password_hash=hash_password("pw"),
        role="ADMIN",
        system_status="ACTIVE",
    )
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    client.post('/api/auth/login', json={"email": "tieadmin@test.com", "password": "pw"})

    cust = Customer(
        phone_hash=hash_phone("919876500444"),
        real_phone_number_encrypted=encrypt_phone("919876500444"),
        masked_id="TIE1001",
        whatsapp_name="Tie Lead",
    )
    mock_db_client.collection("customers").document(cust.id).set(cust.to_dict())
    conv = Conversation(customer_id=cust.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    same_ts = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
    ids = ["m-tie-1", "m-tie-2", "m-tie-3", "m-tie-4"]
    for mid in ids:
        msg = Message(
            id=mid,
            conversation_id=conv.id,
            sender_type="CUSTOMER",
            message_type="TEXT",
            direction="INBOUND",
            delivery_status="DELIVERED",
            text_body=f"Same timestamp {mid}",
            timestamp=same_ts,
        )
        mock_db_client.collection("messages").document(mid).set(msg.to_dict())

    res = client.get(f"/api/conversations/{conv.id}/messages?around=m-tie-3&limit=2")
    assert res.status_code == 200
    returned_ids = [m["id"] for m in res.json["data"]]
    assert "m-tie-3" in returned_ids
    assert len(returned_ids) <= 2
    assert res.json["meta"]["windowed"] is True



