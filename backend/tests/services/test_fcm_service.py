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
