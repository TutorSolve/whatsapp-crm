import pytest
from flask import request
from app.models.user import User
from app.core.security import hash_password, create_access_token


@pytest.fixture
def mobile_agent(app, mock_db_client):
    user = User(
        full_name="Mobile Agent",
        email="mobile@test.com",
        password_hash=hash_password("mobilepass123"),
        role="AGENT",
        fcm_tokens=["existing-token"],
        known_ips=["127.0.0.1"],
    )
    mock_db_client.collection("users").document(user.id).set(user.to_dict())
    return user


def test_require_role_accepts_bearer_token_when_no_cookie(client, mobile_agent):
    token = create_access_token(user_id=mobile_agent.id, role=mobile_agent.role)
    response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json["data"]["email"] == "mobile@test.com"


def test_require_role_prefers_cookie_over_invalid_bearer(client, mobile_agent):
    token = create_access_token(user_id=mobile_agent.id, role=mobile_agent.role)
    client.set_cookie("access_token", token)
    response = client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer malformed.token"},
    )

    assert response.status_code == 200
    assert response.json["data"]["email"] == "mobile@test.com"


def test_require_role_rejects_malformed_bearer_token(client):
    response = client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer not-a-jwt"},
    )
    assert response.status_code == 401


def test_mobile_login_returns_access_and_refresh_tokens_in_json(client, mobile_agent):
    response = client.post(
        "/api/auth/login",
        headers={"X-Client-Type": "mobile"},
        json={"email": "mobile@test.com", "password": "mobilepass123"},
    )

    assert response.status_code == 200
    data = response.json["data"]
    assert "access_token" in data and data["access_token"]
    assert "refresh_token" in data and data["refresh_token"]
    assert data["user"]["email"] == "mobile@test.com"


def test_web_login_does_not_expose_tokens_in_json(client, mobile_agent):
    response = client.post(
        "/api/auth/login",
        json={"email": "mobile@test.com", "password": "mobilepass123"},
    )

    assert response.status_code == 200
    data = response.json["data"]
    assert "access_token" not in data
    assert "refresh_token" not in data
    assert "token" not in data


def test_mobile_refresh_accepts_json_body_and_returns_access_token(client, mobile_agent):
    login_resp = client.post(
        "/api/auth/login",
        headers={"X-Client-Type": "mobile"},
        json={"email": "mobile@test.com", "password": "mobilepass123"},
    )
    refresh_token = login_resp.json["data"]["refresh_token"]

    # Clear cookies to prove JSON-body refresh works without cookies
    client.delete_cookie("access_token")
    client.delete_cookie("refresh_token")

    refresh_resp = client.post(
        "/api/auth/refresh",
        headers={"X-Client-Type": "mobile"},
        json={"refresh_token": refresh_token},
    )

    assert refresh_resp.status_code == 200
    assert refresh_resp.json["status"] == "success"
    assert refresh_resp.json["data"]["access_token"]


def test_mobile_logout_accepts_bearer_and_removes_only_matching_fcm_token(client, mock_db_client, mobile_agent):
    mock_db_client.collection("users").document(mobile_agent.id).update({
        "agent_status": "ONLINE",
        "fcm_tokens": ["device-a", "device-b"],
    })
    token = create_access_token(user_id=mobile_agent.id, role=mobile_agent.role)

    resp = client.post(
        "/api/auth/logout",
        headers={"Authorization": f"Bearer {token}"},
        json={"fcm_token": "device-a"},
    )

    assert resp.status_code == 200
    updated = mock_db_client.collection("users").document(mobile_agent.id).get().to_dict()
    assert updated["agent_status"] == "OFFLINE"
    assert updated["fcm_tokens"] == ["device-b"]


def test_register_fcm_token_deduplicates_and_validates(client, mock_db_client, mobile_agent):
    token = create_access_token(user_id=mobile_agent.id, role=mobile_agent.role)
    headers = {"Authorization": f"Bearer {token}"}

    bad = client.post("/api/users/fcm-token", headers=headers, json={"fcm_token": ""})
    assert bad.status_code == 400

    res1 = client.post("/api/users/fcm-token", headers=headers, json={"fcm_token": "fcm-new-123"})
    assert res1.status_code == 200

    res2 = client.post("/api/users/fcm-token", headers=headers, json={"fcm_token": "fcm-new-123"})
    assert res2.status_code == 200

    updated = mock_db_client.collection("users").document(mobile_agent.id).get().to_dict()
    assert updated["fcm_tokens"] == ["existing-token", "fcm-new-123"]

    del_res = client.delete("/api/users/fcm-token", headers=headers, json={"fcm_token": "fcm-new-123"})
    assert del_res.status_code == 200
    after_del = mock_db_client.collection("users").document(mobile_agent.id).get().to_dict()
    assert after_del["fcm_tokens"] == ["existing-token"]


def test_proxy_fix_reads_x_forwarded_for(app, client):
    @app.route("/_test_ip_probe")
    def _probe():
        return {"remote_addr": request.remote_addr}

    resp = client.get("/_test_ip_probe", headers={"X-Forwarded-For": "203.0.113.55"})
    assert resp.status_code == 200
    assert resp.json["remote_addr"] == "203.0.113.55"


def test_expired_mobile_logout_requests_refresh(client, mobile_agent):
    from datetime import timedelta

    expired = create_access_token(mobile_agent.id, mobile_agent.role, timedelta(seconds=-1))
    response = client.post("/api/auth/logout", json={"fcm_token": "existing-token"}, headers={
        "Authorization": f"Bearer {expired}",
        "X-Client-Type": "mobile",
    })
    assert response.status_code == 401
