from types import SimpleNamespace
from unittest.mock import patch
from firebase_admin import messaging
from app.models.user import User
from app.core.security import hash_password
from app.services.fcm_service import FcmService


def test_fcm_service_skips_when_no_tokens():
    result = FcmService.send_to_tokens([], "Title", "Body")
    assert result["sent"] == 0
    assert result["skipped"] is True


def test_fcm_service_sends_and_prunes_unregistered_tokens(app, mock_db_client):
    agent = User(
        full_name="Agent One",
        email="agent1@test.com",
        password_hash=hash_password("pw"),
        role="AGENT",
        fcm_tokens=["valid-tok", "stale-tok"],
    )
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())

    fake_responses = [
        SimpleNamespace(success=True, exception=None),
        SimpleNamespace(success=False, exception=messaging.UnregisteredError("stale")),
    ]
    fake_batch = SimpleNamespace(responses=fake_responses, success_count=1, failure_count=1)

    with patch("app.services.fcm_service.messaging.send_each", return_value=fake_batch) as mock_send:
        result = FcmService.send_to_user(agent.id, "New Message", "Hi there", {"conversation_id": "c1"})

    mock_send.assert_called_once()
    assert result["sent"] == 1
    assert result["pruned"] == 1
    updated = mock_db_client.collection("users").document(agent.id).get().to_dict()
    assert updated["fcm_tokens"] == ["valid-tok"]


def test_fcm_service_notify_admins_only_targets_active_admins(app, mock_db_client):
    admin_active = User(
        full_name="Active Admin",
        email="admin1@test.com",
        password_hash=hash_password("pw"),
        role="ADMIN",
        system_status="ACTIVE",
        fcm_tokens=["admin-tok-1"],
    )
    admin_inactive = User(
        full_name="Inactive Admin",
        email="admin2@test.com",
        password_hash=hash_password("pw"),
        role="ADMIN",
        system_status="INACTIVE",
        fcm_tokens=["admin-tok-2"],
    )
    agent = User(
        full_name="Agent",
        email="agent@test.com",
        password_hash=hash_password("pw"),
        role="AGENT",
        system_status="ACTIVE",
        fcm_tokens=["agent-tok-1"],
    )
    for u in (admin_active, admin_inactive, agent):
        mock_db_client.collection("users").document(u.id).set(u.to_dict())

    fake_batch = SimpleNamespace(
        responses=[SimpleNamespace(success=True, exception=None)],
        success_count=1,
        failure_count=0,
    )
    with patch("app.services.fcm_service.messaging.send_each", return_value=fake_batch) as mock_send:
        result = FcmService.notify_admins("OTP Request", "Rahul logged in from new IP", {"type": "login_otp"})

    assert result["sent"] == 1
    sent_messages = mock_send.call_args[0][0]
    assert [m.token for m in sent_messages] == ["admin-tok-1"]


def test_fcm_notify_incoming_message_routes_to_all_admins_and_assigned_agent_only(app, mock_db_client):
    admin = User(
        full_name="Boss",
        email="boss@test.com",
        password_hash=hash_password("pw"),
        role="ADMIN",
        system_status="ACTIVE",
        fcm_tokens=["admin-tok"],
    )
    assigned_agent = User(
        full_name="Assigned",
        email="assigned@test.com",
        password_hash=hash_password("pw"),
        role="AGENT",
        system_status="ACTIVE",
        fcm_tokens=["assigned-tok"],
    )
    other_agent = User(
        full_name="Other",
        email="other@test.com",
        password_hash=hash_password("pw"),
        role="AGENT",
        system_status="ACTIVE",
        fcm_tokens=["other-tok"],
    )
    for u in (admin, assigned_agent, other_agent):
        mock_db_client.collection("users").document(u.id).set(u.to_dict())

    fake_batch = SimpleNamespace(
        responses=[SimpleNamespace(success=True, exception=None), SimpleNamespace(success=True, exception=None)],
        success_count=2,
        failure_count=0,
    )
    with patch("app.services.fcm_service.messaging.send_each", return_value=fake_batch) as mock_send:
        result = FcmService.notify_incoming_message(
            conversation_id="conv-123",
            assigned_agent_id=assigned_agent.id,
            masked_id="ABC1234",
            preview="Need help with fees",
            whatsapp_name="Priya",
        )

    assert result["sent"] == 2
    sent_messages = mock_send.call_args[0][0]
    assert {m.token for m in sent_messages} == {"admin-tok", "assigned-tok"}
    assert "other-tok" not in {m.token for m in sent_messages}
    assert sent_messages[0].data["conversation_id"] == "conv-123"
    assert sent_messages[0].data["masked_id"] == "ABC1234"
    assert sent_messages[0].data["type"] == "new_message"
    assert sent_messages[0].data["title"] == "Lead ABC1234"
    assert sent_messages[0].notification is None


def test_fcm_notify_chat_assigned_sends_masked_payload(app, mock_db_client):
    agent = User(
        full_name="Agent One",
        email="a1@test.com",
        password_hash=hash_password("pw"),
        role="AGENT",
        system_status="ACTIVE",
        fcm_tokens=["agent-tok-99"],
    )
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())

    fake_batch = SimpleNamespace(
        responses=[SimpleNamespace(success=True, exception=None)],
        success_count=1,
        failure_count=0,
    )
    with patch("app.services.fcm_service.messaging.send_each", return_value=fake_batch) as mock_send:
        result = FcmService.notify_chat_assigned(
            conversation_id="conv-77",
            assigned_agent_id=agent.id,
            masked_id="XYZ9876",
            whatsapp_name="Rohan",
        )

    assert result["sent"] == 1
    msg = mock_send.call_args[0][0][0]
    assert msg.token == "agent-tok-99"
    assert msg.notification is None
    assert msg.data["type"] == "conversation_assigned"
    assert msg.data["conversation_id"] == "conv-77"
    assert msg.data["masked_id"] == "XYZ9876"
    assert msg.data["title"] == "Chat Assigned"
    assert "XYZ9876" in msg.data["body"]
    assert "Rohan" not in msg.data["body"]


def test_fcm_notify_incoming_message_redacts_phone_numbers(app, mock_db_client):
    admin = User(
        full_name="Admin One",
        email="a_redact@test.com",
        password_hash=hash_password("pw"),
        role="ADMIN",
        system_status="ACTIVE",
        fcm_tokens=["admin-redact-tok"],
    )
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())

    fake_batch = SimpleNamespace(
        responses=[SimpleNamespace(success=True, exception=None)],
        success_count=1,
        failure_count=0,
    )
    with patch("app.services.fcm_service.messaging.send_each", return_value=fake_batch) as mock_send:
        FcmService.notify_incoming_message(
            conversation_id="conv-99",
            assigned_agent_id=None,
            masked_id="RED1001",
            preview="Call me at +91 98765 43210 please",
            whatsapp_name="Priya",
        )

    msg = mock_send.call_args[0][0][0]
    assert "98765" not in msg.data["body"]
    assert "Priya" not in msg.data["title"]
    assert "[number hidden]" in msg.data["body"]

    # Dotted phone format + truncation boundary
    with patch("app.services.fcm_service.messaging.send_each", return_value=fake_batch) as mock_send2:
        FcmService.notify_incoming_message(
            conversation_id="conv-100",
            assigned_agent_id=None,
            masked_id="RED1002",
            preview="Reach me at 987.654.3210 or " + ("a" * 120) + " +91.98765.43210",
            whatsapp_name="Priya",
        )
    msg2 = mock_send2.call_args[0][0][0]
    assert "987.654.3210" not in msg2.data["body"]
    assert "98765" not in msg2.data["body"]

    # En-dash, em-dash, and non-breaking space separators
    with patch("app.services.fcm_service.messaging.send_each", return_value=fake_batch) as mock_send3:
        FcmService.notify_incoming_message(
            conversation_id="conv-101",
            assigned_agent_id=None,
            masked_id="RED1003",
            preview="Call 987\u2013654\u20133210 or 555\u2014123\u20144567 or +91\u00a098765\u00a043210",
            whatsapp_name="Priya",
        )
    msg3 = mock_send3.call_args[0][0][0]
    assert "987" not in msg3.data["body"]
    assert "555" not in msg3.data["body"]
    assert "43210" not in msg3.data["body"]


def test_fcm_notify_incoming_message_deduplicates_when_admin_is_assigned_agent(app, mock_db_client):
    admin_agent = User(
        full_name="Admin Agent",
        email="admin_agent@test.com",
        password_hash=hash_password("pw"),
        role="ADMIN",
        system_status="ACTIVE",
        fcm_tokens=["shared-tok-1"],
    )
    mock_db_client.collection("users").document(admin_agent.id).set(admin_agent.to_dict())

    fake_batch = SimpleNamespace(
        responses=[SimpleNamespace(success=True, exception=None)],
        success_count=1,
        failure_count=0,
    )
    with patch("app.services.fcm_service.messaging.send_each", return_value=fake_batch) as mock_send:
        result = FcmService.notify_incoming_message(
            conversation_id="conv-dup",
            assigned_agent_id=admin_agent.id,
            masked_id="DUP1001",
            preview="Hello",
            whatsapp_name="Test",
        )

    assert result["sent"] == 1
    sent_messages = mock_send.call_args[0][0]
    assert [m.token for m in sent_messages] == ["shared-tok-1"]
