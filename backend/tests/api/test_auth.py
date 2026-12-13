import logging
import pytest
from unittest.mock import patch
from app.models.user import User
from app.core.security import hash_password, create_access_token, create_password_reset_token

@pytest.fixture
def test_user(app, mock_db_client):
    user = User(
        full_name="Test Agent",
        email="agent@test.com",
        password_hash=hash_password("securepassword123"),
        role="AGENT",
        known_ips=["127.0.0.1"],
    )
    mock_db_client.collection("users").document(user.id).set(user.to_dict())
    return user

def test_login_success(client, test_user):
    response = client.post('/api/auth/login', json={
        "email": "agent@test.com",
        "password": "securepassword123"
    })
    
    assert response.status_code == 200
    data = response.json
    assert data["status"] == "success"
    
    cookies = response.headers.getlist('Set-Cookie')
    assert any('access_token=' in cookie for cookie in cookies)
    
    assert data["data"]["user"]["email"] == "agent@test.com"

def test_login_nonexistent_user(client):
    response = client.post('/api/auth/login', json={
        "email": "nobody@test.com",
        "password": "password123"
    })
    
    assert response.status_code == 401
    assert response.json["status"] == "error"

def test_login_missing_fields(client):
    response = client.post('/api/auth/login', json={
        "email": "agent@test.com"
    })
    
    assert response.status_code == 400
    assert response.json["status"] == "error"
    assert "password" in response.json["errors"]

def test_login_inactive_user_with_correct_password_gets_a_distinct_message(client, mock_db_client, test_user):
    """
    A deactivated account with the RIGHT password must not see the generic
    "Invalid email or password" -- that's actively misleading (the agent
    knows their password is correct) and won't tell them to contact an admin.
    """
    mock_db_client.collection("users").document(test_user.id).update({"system_status": "INACTIVE"})

    response = client.post('/api/auth/login', json={
        "email": "agent@test.com",
        "password": "securepassword123"
    })

    assert response.status_code == 403
    assert response.json["status"] == "error"
    assert "deactivated" in response.json["message"].lower()
    assert response.json["code"] == "ACCOUNT_DEACTIVATED"

def test_login_inactive_user_with_wrong_password_still_gets_generic_message(client, mock_db_client, test_user):
    """
    A wrong password must always look identical whether or not the account
    is deactivated -- otherwise a wrong-password guess against a deactivated
    account's email would confirm the account exists and is deactivated.
    """
    mock_db_client.collection("users").document(test_user.id).update({"system_status": "INACTIVE"})

    response = client.post('/api/auth/login', json={
        "email": "agent@test.com",
        "password": "wrongpassword"
    })

    assert response.status_code == 401
    assert response.json["message"] == "Invalid email or password"

def test_login_invalid_password(client, test_user):
    response = client.post('/api/auth/login', json={
        "email": "agent@test.com",
        "password": "wrongpassword"
    })
    
    assert response.status_code == 401
    assert response.json["status"] == "error"

def test_login_user_not_found(client):
    response = client.post('/api/auth/login', json={
        "email": "nobody@test.com",
        "password": "password"
    })

    assert response.status_code == 401

def test_get_current_user_success(client, test_user):
    token = create_access_token(user_id=test_user.id, role=test_user.role)
    client.set_cookie("access_token", token)
    response = client.get('/api/auth/me')

    assert response.status_code == 200
    assert response.json["status"] == "success"
    assert response.json["data"]["email"] == "agent@test.com"

def test_get_current_user_includes_agent_status(client, mock_db_client, test_user):
    """
    The frontend (AppShell) only updates its online/busy/offline indicator
    when agent_status is present in this response; otherwise it silently
    keeps its default (OFFLINE) after every page reload, even though the
    user's real status in the database is unchanged.
    """
    mock_db_client.collection("users").document(test_user.id).update({"agent_status": "ONLINE"})
    token = create_access_token(user_id=test_user.id, role=test_user.role)
    client.set_cookie("access_token", token)

    response = client.get('/api/auth/me')

    assert response.status_code == 200
    assert response.json["data"]["agent_status"] == "ONLINE"

def test_get_current_user_no_cookie(client):
    response = client.get('/api/auth/me')
    assert response.status_code == 401

def test_get_current_user_deactivated(client, mock_db_client, test_user):
    mock_db_client.collection("users").document(test_user.id).update({"system_status": "INACTIVE"})
    token = create_access_token(user_id=test_user.id, role=test_user.role)

    client.set_cookie("access_token", token)
    response = client.get('/api/auth/me')

    assert response.status_code == 401

def test_forgot_password_known_email_sends_email(client, test_user):
    with patch("app.services.auth_service.EmailService.send_password_reset_email") as mock_send:
        response = client.post('/api/auth/forgot-password', json={"email": "agent@test.com"})

        assert response.status_code == 200
        assert response.json["status"] == "success"
        mock_send.assert_called_once()
        args, _ = mock_send.call_args
        assert args[0] == "agent@test.com"

def test_forgot_password_unknown_email_gives_same_response(client):
    with patch("app.services.auth_service.EmailService.send_password_reset_email") as mock_send:
        response = client.post('/api/auth/forgot-password', json={"email": "nobody@test.com"})

        assert response.status_code == 200
        assert response.json["status"] == "success"
        mock_send.assert_not_called()

def test_forgot_password_invalid_email_format(client):
    response = client.post('/api/auth/forgot-password', json={"email": "not-an-email"})
    assert response.status_code == 400
    assert response.json["status"] == "error"

def test_reset_password_success(client, mock_db_client, test_user):
    from app.services.auth_service import AuthService

    token = AuthService.issue_password_reset_code(test_user.id)
    response = client.post('/api/auth/reset-password', json={
        "token": token,
        "new_password": "brandnewpassword"
    })

    assert response.status_code == 200
    assert response.json["status"] == "success"

    login_response = client.post('/api/auth/login', json={
        "email": "agent@test.com",
        "password": "brandnewpassword"
    })
    assert login_response.status_code == 200

def test_reset_password_rejects_access_token(client, test_user):
    # An ordinary login token must not double as a password-reset token.
    login_token = create_access_token(user_id=test_user.id, role=test_user.role)
    response = client.post('/api/auth/reset-password', json={
        "token": login_token,
        "new_password": "brandnewpassword"
    })

    assert response.status_code == 400
    assert response.json["status"] == "error"

def test_reset_password_rejects_invalid_token(client):
    response = client.post('/api/auth/reset-password', json={
        "token": "not-a-real-token",
        "new_password": "brandnewpassword"
    })

    assert response.status_code == 400
    assert response.json["status"] == "error"

def test_reset_password_rejects_short_password(client, test_user):
    from app.services.auth_service import AuthService

    token = AuthService.issue_password_reset_code(test_user.id)
    response = client.post('/api/auth/reset-password', json={
        "token": token,
        "new_password": "short"
    })

    assert response.status_code == 400
    assert "new_password" in response.json["errors"]

def test_reset_password_revokes_existing_refresh_tokens(client, mock_db_client, test_user):
    """
    A refresh token issued before a password reset must stop working after
    the reset -- otherwise an attacker holding a stolen refresh token keeps
    a working session straight through the user's own reset.
    """
    login_response = client.post('/api/auth/login', json={
        "email": "agent@test.com",
        "password": "securepassword123"
    })
    old_refresh_cookie = next(
        c for c in login_response.headers.getlist('Set-Cookie') if c.startswith('refresh_token=')
    )
    old_refresh_token = old_refresh_cookie.split('refresh_token=')[1].split(';')[0]

    from app.services.auth_service import AuthService

    reset_token = AuthService.issue_password_reset_code(test_user.id)
    reset_response = client.post('/api/auth/reset-password', json={
        "token": reset_token,
        "new_password": "brandnewpassword"
    })
    assert reset_response.status_code == 200

    client.set_cookie("refresh_token", old_refresh_token)
    refresh_response = client.post('/api/auth/refresh')

    assert refresh_response.status_code == 401
    assert refresh_response.json["status"] == "error"

def test_refresh_logs_unexpected_errors_with_detail(client, test_user, caplog):
    """
    /refresh's generic client-facing message is intentional (don't leak
    whether a token is expired vs. revoked vs. the user is inactive), but an
    unexpected failure (e.g. a Firestore outage) must still be logged with
    real detail server-side -- otherwise it's indistinguishable from a
    routine expired-token request in the logs.
    """
    login_response = client.post('/api/auth/login', json={
        "email": "agent@test.com",
        "password": "securepassword123"
    })
    refresh_cookie = next(
        c for c in login_response.headers.getlist('Set-Cookie') if c.startswith('refresh_token=')
    )
    refresh_token = refresh_cookie.split('refresh_token=')[1].split(';')[0]
    client.set_cookie("refresh_token", refresh_token)

    with patch("app.api.auth.db.client.collection", side_effect=RuntimeError("firestore is down")):
        with caplog.at_level(logging.WARNING):
            response = client.post('/api/auth/refresh')

    assert response.status_code == 401
    assert response.get_json()["message"] == "Invalid or expired refresh token"
    assert any("firestore is down" in record.message for record in caplog.records)

def test_reset_password_rejects_deactivated_user(client, mock_db_client, test_user):
    from app.services.auth_service import AuthService

    token = AuthService.issue_password_reset_code(test_user.id)
    mock_db_client.collection("users").document(test_user.id).update({"system_status": "INACTIVE"})

    response = client.post('/api/auth/reset-password', json={
        "token": token,
        "new_password": "brandnewpassword"
    })

    assert response.status_code == 400
    assert response.json["status"] == "error"

def test_logout_sets_offline(client, mock_db_client, test_user):
    mock_db_client.collection("users").document(test_user.id).update({"agent_status": "ONLINE"})
    token = create_access_token(user_id=test_user.id, role=test_user.role)
    client.set_cookie("access_token", token)

    response = client.post('/api/auth/logout')

    assert response.status_code == 200
    assert response.json["status"] == "success"

    updated_user = mock_db_client.collection("users").document(test_user.id).get().to_dict()
    assert updated_user["agent_status"] == "OFFLINE"
    
    cookies = response.headers.getlist('Set-Cookie')
    assert any('access_token=;' in cookie or 'Max-Age=0' in cookie for cookie in cookies)


def test_forgot_password_issues_short_single_use_reset_code(client, mock_db_client, test_user):
    import re
    from urllib.parse import parse_qs, urlparse

    with patch("app.services.auth_service.EmailService.send_password_reset_email", return_value=True) as mock_send:
        forgot_resp = client.post('/api/auth/forgot-password', json={"email": "agent@test.com"})

    assert forgot_resp.status_code == 200
    reset_link = mock_send.call_args.args[2]
    code = parse_qs(urlparse(reset_link).query)["token"][0]
    assert re.fullmatch(r"[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}", code)

    # User can type code lowercase and without the hyphen
    compact_lower = code.replace("-", "").lower()
    reset_resp = client.post('/api/auth/reset-password', json={
        "token": compact_lower,
        "new_password": "shortCodePass123",
    })
    assert reset_resp.status_code == 200

    # Code is single-use: replaying it must fail
    replay_resp = client.post('/api/auth/reset-password', json={
        "token": code,
        "new_password": "anotherPass123",
    })
    assert replay_resp.status_code == 400

    # New password works
    login_resp = client.post('/api/auth/login', json={
        "email": "agent@test.com",
        "password": "shortCodePass123",
    })
    assert login_resp.status_code == 200


def test_requesting_second_reset_code_supersedes_first_code(client, test_user):
    from urllib.parse import parse_qs, urlparse

    with patch("app.services.auth_service.EmailService.send_password_reset_email", return_value=True) as mock_send:
        client.post('/api/auth/forgot-password', json={"email": "agent@test.com"})
        code1 = parse_qs(urlparse(mock_send.call_args.args[2]).query)["token"][0]

        client.post('/api/auth/forgot-password', json={"email": "agent@test.com"})
        code2 = parse_qs(urlparse(mock_send.call_args.args[2]).query)["token"][0]

    assert code1 != code2
    assert client.post('/api/auth/reset-password', json={"token": code1, "new_password": "pass123456"}).status_code == 400
    assert client.post('/api/auth/reset-password', json={"token": code2, "new_password": "pass123456"}).status_code == 200


def test_protected_http_routes_reject_refresh_and_reset_tokens(client, test_user):
    from app.core.security import create_password_reset_token, create_refresh_token

    refresh_tok = create_refresh_token(user_id=test_user.id, token_version=0)
    reset_tok = create_password_reset_token(user_id=test_user.id)

    assert client.get('/api/auth/me', headers={"Authorization": f"Bearer {refresh_tok}"}).status_code == 401
    assert client.get('/api/auth/me', headers={"Authorization": f"Bearer {reset_tok}"}).status_code == 401


def test_reset_password_does_not_burn_short_code_if_user_is_deactivated(client, mock_db_client, test_user):
    from urllib.parse import parse_qs, urlparse

    with patch("app.services.auth_service.EmailService.send_password_reset_email", return_value=True) as mock_send:
        client.post('/api/auth/forgot-password', json={"email": "agent@test.com"})
        code = parse_qs(urlparse(mock_send.call_args.args[2]).query)["token"][0]

    # Deactivate user -> transaction aborts before burning code
    mock_db_client.collection("users").document(test_user.id).update({"system_status": "INACTIVE"})
    fail_resp = client.post('/api/auth/reset-password', json={"token": code, "new_password": "newpass123"})
    assert fail_resp.status_code == 400

    # Reactivate user -> code is still unconsumed and works
    mock_db_client.collection("users").document(test_user.id).update({"system_status": "ACTIVE"})
    ok_resp = client.post('/api/auth/reset-password', json={"token": code, "new_password": "newpass123"})
    assert ok_resp.status_code == 200


def test_legacy_password_reset_jwt_is_rejected(client, mock_db_client, test_user):
    token = create_password_reset_token(test_user.id)
    res = client.post('/api/auth/reset-password', json={
        "token": token,
        "new_password": "firstResetPass1",
    })
    assert res.status_code == 400
    assert res.json["status"] == "error"

    # Original password remains active; legacy JWT did not reset it
    assert client.post('/api/auth/login', json={
        "email": "agent@test.com",
        "password": "securepassword123",
    }).status_code == 200
    assert client.post('/api/auth/login', json={
        "email": "agent@test.com",
        "password": "firstResetPass1",
    }).status_code == 401


def test_logout_clears_cookies_even_when_firestore_fails(client, test_user):
    token = create_access_token(user_id=test_user.id, role=test_user.role)
    client.set_cookie("access_token", token)
    client.set_cookie("refresh_token", "dummy-refresh")

    with patch("app.api.auth.db.client.collection", side_effect=RuntimeError("firestore outage")):
        res = client.post('/api/auth/logout', json={"fcm_token": "dev-1"})

    assert res.status_code == 200
    assert res.json["status"] == "success"
    cookies = res.headers.getlist("Set-Cookie")
    assert any(c.startswith("access_token=;") and "Max-Age=0" in c for c in cookies)
    assert any(c.startswith("refresh_token=;") and "Max-Age=0" in c for c in cookies)


def test_logout_clears_cookies_without_mutating_user_for_stale_or_non_access_tokens(client, mock_db_client, test_user):
    from datetime import timedelta
    from app.core.security import create_refresh_token

    mock_db_client.collection("users").document(test_user.id).update({
        "agent_status": "ONLINE",
        "fcm_tokens": ["dev-1"],
        "token_version": 2,
    })

    # 1. Expired access token must still clear cookies, without modifying Firestore
    expired_tok = create_access_token(
        user_id=test_user.id,
        role=test_user.role,
        expires_delta=timedelta(seconds=-10),
        token_version=2,
    )
    client.set_cookie("access_token", expired_tok)
    res_exp = client.post('/api/auth/logout', json={"fcm_token": "dev-1"})
    assert res_exp.status_code == 200
    assert any("Max-Age=0" in c for c in res_exp.headers.getlist("Set-Cookie"))
    user_doc = mock_db_client.collection("users").document(test_user.id).get().to_dict()
    assert user_doc["agent_status"] == "ONLINE"
    assert user_doc["fcm_tokens"] == ["dev-1"]

    # 2. Revoked (old token_version) token must not mutate Firestore
    revoked_tok = create_access_token(user_id=test_user.id, role=test_user.role, token_version=1)
    client.delete_cookie("access_token")
    res_rev = client.post(
        '/api/auth/logout',
        headers={"Authorization": f"Bearer {revoked_tok}"},
        json={"fcm_token": "dev-1"},
    )
    assert res_rev.status_code == 200
    user_doc = mock_db_client.collection("users").document(test_user.id).get().to_dict()
    assert user_doc["agent_status"] == "ONLINE"
    assert user_doc["fcm_tokens"] == ["dev-1"]

    # 3. Refresh token must not mutate Firestore via /logout
    refresh_tok = create_refresh_token(user_id=test_user.id, token_version=2)
    res_ref = client.post(
        '/api/auth/logout',
        headers={"Authorization": f"Bearer {refresh_tok}"},
        json={"fcm_token": "dev-1"},
    )
    assert res_ref.status_code == 200
    user_doc = mock_db_client.collection("users").document(test_user.id).get().to_dict()
    assert user_doc["agent_status"] == "ONLINE"
    assert user_doc["fcm_tokens"] == ["dev-1"]

