from unittest.mock import patch
from app.core.audit import log_audit_event
from app.models.user import User
from app.core.security import hash_password, create_access_token


def test_log_audit_event_persists_entry_and_tolerates_db_errors(app, mock_db_client):
    log_audit_event(
        user_id="u-1",
        action="USER_CREATED",
        entity_type="USER",
        entity_id="u-2",
        ip_address="203.0.113.10",
        details={"role": "AGENT"},
    )

    entries = [d.to_dict() for d in mock_db_client.collection("audit_logs").stream()]
    assert len(entries) == 1
    assert entries[0]["action"] == "USER_CREATED"
    assert entries[0]["entity_id"] == "u-2"
    assert entries[0]["ip_address"] == "203.0.113.10"
    assert entries[0]["details"] == {"role": "AGENT"}

    with patch("app.core.audit.db.client.collection", side_effect=RuntimeError("boom")):
        # Best-effort audit logging must never crash callers
        log_audit_event("u-1", "TEST_FAILSAFE", "SYSTEM", None, "127.0.0.1")


def test_login_and_user_management_write_audit_logs(client, mock_db_client):
    admin = User(
        full_name="Admin",
        email="audit-admin@test.com",
        password_hash=hash_password("adminpass123"),
        role="ADMIN",
    )
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())

    # Failed login
    bad = client.post("/api/auth/login", json={"email": "audit-admin@test.com", "password": "wrong"})
    assert bad.status_code == 401

    # Successful admin login
    ok = client.post("/api/auth/login", json={"email": "audit-admin@test.com", "password": "adminpass123"})
    assert ok.status_code == 200

    # Create user while logged in
    with patch("app.services.email_service.EmailService.send_welcome_email", return_value=True):
        create_res = client.post(
            "/api/users",
            headers={"Authorization": f"Bearer {create_access_token(admin.id, 'ADMIN')}"},
            json={
                "full_name": "Audit Agent",
                "email": "audit-agent@test.com",
                "password": "password123",
                "role": "AGENT",
            },
        )
        assert create_res.status_code == 201

    actions = [d.to_dict().get("action") for d in mock_db_client.collection("audit_logs").stream()]
    assert "LOGIN_FAILED" in actions
    assert "LOGIN_SUCCESS" in actions
    assert "USER_CREATED" in actions


def test_only_trusted_proxies_supply_client_ip(monkeypatch):
    from app import create_app
    from app.core.audit import get_client_ip

    monkeypatch.setenv("TRUSTED_PROXY_COUNT", "1")
    monkeypatch.setenv("TRUSTED_PROXY_NETWORKS", "192.0.2.0/24")
    test_app = create_app({"TESTING": True})
    test_app.add_url_rule("/test-ip", view_func=get_client_ip)
    client = test_app.test_client()
    headers = {"X-Forwarded-For": "203.0.113.10"}

    trusted = client.get("/test-ip", headers=headers, environ_overrides={"REMOTE_ADDR": "192.0.2.1"})
    direct = client.get("/test-ip", headers=headers, environ_overrides={"REMOTE_ADDR": "198.51.100.10"})

    assert trusted.get_data(as_text=True) == "203.0.113.10"
    assert direct.get_data(as_text=True) == "198.51.100.10"
