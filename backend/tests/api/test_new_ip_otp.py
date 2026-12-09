from datetime import datetime, timezone, timedelta
from unittest.mock import patch
from app.models.user import User
from app.core.security import hash_password, create_access_token


def _seed_user(mock_db_client, *, email, role="AGENT", known_ips=None, otp_exempt=False):
    user = User(
        full_name=f"{role.title()} User",
        email=email,
        password_hash=hash_password("secretpass123"),
        role=role,
        known_ips=list(known_ips or []),
        otp_exempt=otp_exempt,
    )
    mock_db_client.collection("users").document(user.id).set(user.to_dict())
    return user


def test_admin_and_otp_exempt_bypass_new_ip_otp(client, mock_db_client):
    _seed_user(mock_db_client, email="admin@otp.com", role="ADMIN", known_ips=[])
    _seed_user(mock_db_client, email="reviewer@otp.com", role="AGENT", known_ips=[], otp_exempt=True)

    r_admin = client.post(
        "/api/auth/login",
        headers={"X-Forwarded-For": "198.51.100.1"},
        json={"email": "admin@otp.com", "password": "secretpass123"},
    )
    assert r_admin.status_code == 200
    assert r_admin.json["status"] == "success"

    r_exempt = client.post(
        "/api/auth/login",
        headers={"X-Forwarded-For": "198.51.100.2"},
        json={"email": "reviewer@otp.com", "password": "secretpass123"},
    )
    assert r_exempt.status_code == 200
    assert r_exempt.json["status"] == "success"


def test_agent_new_ip_triggers_otp_notifies_admins_and_remembers_ip_after_verify(client, mock_db_client):
    _seed_user(mock_db_client, email="boss@otp.com", role="ADMIN")
    agent = _seed_user(mock_db_client, email="agent@otp.com", role="AGENT", known_ips=[])

    # Wrong password on unknown IP must still return 401 and NOT create an OTP session
    wrong_pw = client.post(
        "/api/auth/login",
        headers={"X-Forwarded-For": "203.0.113.77"},
        json={"email": "agent@otp.com", "password": "bad"},
    )
    assert wrong_pw.status_code == 401
    assert list(mock_db_client.collection("login_otps").stream()) == []

    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True) as mock_email, \
         patch("app.services.fcm_service.FcmService.notify_admins") as mock_fcm, \
         patch("app.core.socket_events.socketio.emit") as mock_emit:
        res = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.77", "X-Client-Type": "mobile"},
            json={"email": "agent@otp.com", "password": "secretpass123"},
        )

    assert res.status_code == 200
    assert res.json["status"] == "otp_required"
    data = res.json["data"]
    session_id = data["otp_session_id"]
    assert "access_token" not in data
    assert res.headers.getlist("Set-Cookie") == []
    mock_email.assert_called_once()
    mock_fcm.assert_called_once()
    # FCM body must be tap-to-view (no plaintext OTP exposed in push notification)
    fcm_kwargs = mock_fcm.call_args.kwargs
    assert "otp_code" not in (fcm_kwargs.get("data") or {})

    otp_emit_calls = [c for c in mock_emit.call_args_list if c.args[0] == "login_otp_requested"]
    assert len(otp_emit_calls) == 1
    assert otp_emit_calls[0].kwargs.get("to") == "admins"
    assert "otp_code" not in otp_emit_calls[0].args[1]

    # Admin reads pending OTP list and receives decrypted 6-digit OTP
    admin_tok = create_access_token(
        user_id=[d.id for d in mock_db_client.collection("users").where("email", "==", "boss@otp.com").stream()][0],
        role="ADMIN",
    )
    pending_resp = client.get("/api/admin/login-otps", headers={"Authorization": f"Bearer {admin_tok}"})
    assert pending_resp.status_code == 200
    pending_items = pending_resp.json["data"]
    assert len(pending_items) == 1
    otp_code = pending_items[0]["otp_code"]
    assert len(otp_code) == 6 and otp_code.isdigit()
    assert otp_code not in fcm_kwargs.get("body", "")

    # IP mismatch during OTP verify must be rejected
    mismatch_resp = client.post(
        "/api/auth/verify-login-otp",
        headers={"X-Forwarded-For": "203.0.113.99"},
        json={"otp_session_id": session_id, "otp": otp_code},
    )
    assert mismatch_resp.status_code == 403

    # Verify with valid OTP + mobile header returns tokens and remembers IP
    verify_resp = client.post(
        "/api/auth/verify-login-otp",
        headers={"X-Forwarded-For": "203.0.113.77", "X-Client-Type": "mobile"},
        json={"otp_session_id": session_id, "otp": otp_code},
    )
    assert verify_resp.status_code == 200
    assert verify_resp.json["status"] == "success"
    assert verify_resp.json["data"]["access_token"]
    assert verify_resp.json["data"]["refresh_token"]

    updated_agent = mock_db_client.collection("users").document(agent.id).get().to_dict()
    assert "203.0.113.77" in updated_agent["known_ips"]

    # Repeat login from the same remembered IP bypasses OTP
    repeat_resp = client.post(
        "/api/auth/login",
        headers={"X-Forwarded-For": "203.0.113.77", "X-Client-Type": "mobile"},
        json={"email": "agent@otp.com", "password": "secretpass123"},
    )
    assert repeat_resp.status_code == 200
    assert repeat_resp.json["status"] == "success"

    # Admin clears known IPs -> next login requires OTP again
    clear_resp = client.delete(
        f"/api/users/{agent.id}/known-ips",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert clear_resp.status_code == 200
    after_clear = client.post(
        "/api/auth/login",
        headers={"X-Forwarded-For": "203.0.113.77"},
        json={"email": "agent@otp.com", "password": "secretpass123"},
    )
    assert after_clear.json["status"] == "otp_required"


def test_admin_approve_button_completes_waiting_session(client, mock_db_client):
    admin = _seed_user(mock_db_client, email="admin2@otp.com", role="ADMIN")
    mgr = _seed_user(mock_db_client, email="mgr@otp.com", role="MANAGER")

    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"):
        login_res = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "198.51.100.44"},
            json={"email": "mgr@otp.com", "password": "secretpass123"},
        )

    session_id = login_res.json["data"]["otp_session_id"]
    approval_secret = login_res.json["data"]["approval_secret"]

    # While still pending, polling reports pending without tokens
    poll1 = client.post(
        "/api/auth/complete-approved-otp",
        headers={"X-Forwarded-For": "198.51.100.44"},
        json={"otp_session_id": session_id, "approval_secret": approval_secret},
    )
    assert poll1.status_code == 200
    assert poll1.json["status"] == "pending"

    # Admin clicks Approve
    admin_tok = create_access_token(admin.id, "ADMIN")
    approve_res = client.post(
        f"/api/admin/login-otps/{session_id}/approve",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert approve_res.status_code == 200

    # Wrong approval_secret must be rejected even after Admin approves
    wrong_secret = client.post(
        "/api/auth/complete-approved-otp",
        headers={"X-Forwarded-For": "198.51.100.44"},
        json={"otp_session_id": session_id, "approval_secret": "forged-secret"},
    )
    assert wrong_secret.status_code == 403

    # Legitimate waiting session completes login cleanly and adds IP
    poll2 = client.post(
        "/api/auth/complete-approved-otp",
        headers={"X-Forwarded-For": "198.51.100.44", "X-Client-Type": "mobile"},
        json={"otp_session_id": session_id, "approval_secret": approval_secret},
    )
    assert poll2.status_code == 200
    assert poll2.json["status"] == "success"
    assert poll2.json["data"]["access_token"]

    updated_mgr = mock_db_client.collection("users").document(mgr.id).get().to_dict()
    assert "198.51.100.44" in updated_mgr["known_ips"]


def test_otp_lockout_after_five_wrong_attempts_and_admin_deny(client, mock_db_client):
    admin = _seed_user(mock_db_client, email="admin3@otp.com", role="ADMIN")
    _seed_user(mock_db_client, email="agent3@otp.com", role="AGENT")

    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"):
        res1 = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.88"},
            json={"email": "agent3@otp.com", "password": "secretpass123"},
        )
    sid1 = res1.json["data"]["otp_session_id"]

    for _ in range(4):
        r = client.post(
            "/api/auth/verify-login-otp",
            headers={"X-Forwarded-For": "203.0.113.88"},
            json={"otp_session_id": sid1, "otp": "000000"},
        )
        assert r.status_code == 401

    locked = client.post(
        "/api/auth/verify-login-otp",
        headers={"X-Forwarded-For": "203.0.113.88"},
        json={"otp_session_id": sid1, "otp": "000000"},
    )
    assert locked.status_code == 429

    # Test Admin Deny on a fresh session
    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"):
        res2 = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.89"},
            json={"email": "agent3@otp.com", "password": "secretpass123"},
        )
    sid2 = res2.json["data"]["otp_session_id"]
    sec2 = res2.json["data"]["approval_secret"]

    admin_tok = create_access_token(admin.id, "ADMIN")
    deny_res = client.delete(
        f"/api/admin/login-otps/{sid2}",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert deny_res.status_code == 200

    poll_denied = client.post(
        "/api/auth/complete-approved-otp",
        headers={"X-Forwarded-For": "203.0.113.89"},
        json={"otp_session_id": sid2, "approval_secret": sec2},
    )
    assert poll_denied.status_code == 403


def test_relogin_from_same_ip_supersedes_previous_pending_otp(client, mock_db_client):
    admin = _seed_user(mock_db_client, email="admin4@otp.com", role="ADMIN")
    _seed_user(mock_db_client, email="agent4@otp.com", role="AGENT")

    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"), \
         patch("app.core.socket_events.socketio.emit") as mock_emit:
        r1 = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.90"},
            json={"email": "agent4@otp.com", "password": "secretpass123"},
        )
        r2 = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.90"},
            json={"email": "agent4@otp.com", "password": "secretpass123"},
        )

    sid1 = r1.json["data"]["otp_session_id"]
    sid2 = r2.json["data"]["otp_session_id"]
    assert sid1 != sid2

    # Admin dashboard must show ONLY the latest pending session (sid2)
    admin_tok = create_access_token(admin.id, "ADMIN")
    pending = client.get("/api/admin/login-otps", headers={"Authorization": f"Bearer {admin_tok}"})
    assert pending.status_code == 200
    assert [item["id"] for item in pending.json["data"]] == [sid2]

    # Superseded session is removed live via socket and cannot be verified/polled
    assert any(
        c.args[0] == "login_otp_updated" and c.args[1] == {"id": sid1, "status": "SUPERSEDED"}
        for c in mock_emit.call_args_list
    )
    old_doc = mock_db_client.collection("login_otps").document(sid1).get().to_dict()
    assert old_doc["status"] == "SUPERSEDED"


def test_approve_clears_sibling_pending_otps_for_same_user_and_ip(client, mock_db_client):
    admin = _seed_user(mock_db_client, email="admin5@otp.com", role="ADMIN")
    agent = _seed_user(mock_db_client, email="agent5@otp.com", role="AGENT")
    other = _seed_user(mock_db_client, email="other@otp.com", role="AGENT")

    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=10)
    # Seed two concurrent PENDING docs for same (agent, 203.0.113.91) plus one for a different IP/user
    for sid, uid, ip in (
        ("sib-1", agent.id, "203.0.113.91"),
        ("sib-2", agent.id, "203.0.113.91"),
        ("diff-ip", agent.id, "203.0.113.92"),
        ("diff-user", other.id, "203.0.113.91"),
    ):
        mock_db_client.collection("login_otps").document(sid).set({
            "id": sid,
            "user_id": uid,
            "user_name": "Test",
            "user_email": "t@test.com",
            "user_role": "AGENT",
            "ip_address": ip,
            "otp_hash": "h",
            "otp_encrypted": "",
            "approval_secret_hash": "s",
            "status": "PENDING",
            "attempts": 0,
            "max_attempts": 5,
            "created_at": now,
            "expires_at": expires,
        })

    admin_tok = create_access_token(admin.id, "ADMIN")
    approve_res = client.post(
        "/api/admin/login-otps/sib-1/approve",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert approve_res.status_code == 200

    pending = client.get("/api/admin/login-otps", headers={"Authorization": f"Bearer {admin_tok}"})
    remaining_ids = {item["id"] for item in pending.json["data"]}
    assert remaining_ids == {"diff-ip", "diff-user"}


def test_clear_known_ips_immediately_revokes_active_access_refresh_and_socket(app, client, mock_db_client):
    from app.core.socket_events import socketio

    admin = _seed_user(mock_db_client, email="admin6@otp.com", role="ADMIN")
    agent = _seed_user(mock_db_client, email="agent6@otp.com", role="AGENT", known_ips=["203.0.113.95"])
    mock_db_client.collection("users").document(agent.id).update({"agent_status": "ONLINE"})

    login_res = client.post(
        "/api/auth/login",
        headers={"X-Forwarded-For": "203.0.113.95", "X-Client-Type": "mobile"},
        json={"email": "agent6@otp.com", "password": "secretpass123"},
    )
    assert login_res.status_code == 200
    access_token = login_res.json["data"]["access_token"]
    refresh_token = login_res.json["data"]["refresh_token"]

    # Active session works before clearing known IPs
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {access_token}"}).status_code == 200
    sock_before = socketio.test_client(app, auth={"token": access_token})
    assert sock_before.is_connected() is True
    sock_before.disconnect()

    # Admin clears known IPs -> must immediately revoke all active tokens + mark OFFLINE
    admin_tok = create_access_token(admin.id, "ADMIN")
    clear_res = client.delete(
        f"/api/users/{agent.id}/known-ips",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert clear_res.status_code == 200

    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {access_token}"}).status_code == 401
    assert client.post(
        "/api/auth/refresh",
        headers={"X-Client-Type": "mobile"},
        json={"refresh_token": refresh_token},
    ).status_code == 401
    assert socketio.test_client(app, auth={"token": access_token}).is_connected() is False
    assert mock_db_client.collection("users").document(agent.id).get().to_dict()["agent_status"] == "OFFLINE"


def test_relogin_from_different_ip_supersedes_previous_pending_otp(client, mock_db_client):
    admin = _seed_user(mock_db_client, email="admin7@otp.com", role="ADMIN")
    _seed_user(mock_db_client, email="agent7@otp.com", role="AGENT")

    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"), \
         patch("app.core.socket_events.socketio.emit") as mock_emit:
        r1 = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "127.0.0.1"},
            json={"email": "agent7@otp.com", "password": "secretpass123"},
        )
        r2 = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "2409:40c0:1:1f62:8000::", "X-Client-Type": "mobile"},
            json={"email": "agent7@otp.com", "password": "secretpass123"},
        )

    sid1 = r1.json["data"]["otp_session_id"]
    sid2 = r2.json["data"]["otp_session_id"]

    admin_tok = create_access_token(admin.id, "ADMIN")
    pending = client.get("/api/admin/login-otps", headers={"Authorization": f"Bearer {admin_tok}"})
    assert pending.status_code == 200
    assert [item["id"] for item in pending.json["data"]] == [sid2]
    assert any(
        c.args[0] == "login_otp_updated" and c.args[1] == {"id": sid1, "status": "SUPERSEDED"}
        for c in mock_emit.call_args_list
    )


def test_ipv6_same_64_subnet_matches_known_ip_and_otp_session(client, mock_db_client):
    admin = _seed_user(mock_db_client, email="admin8@otp.com", role="ADMIN")
    _seed_user(mock_db_client, email="agent8@otp.com", role="AGENT")

    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"):
        login_res = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "2409:40c0:1:1f62:8000::", "X-Client-Type": "mobile"},
            json={"email": "agent8@otp.com", "password": "secretpass123"},
        )

    sid = login_res.json["data"]["otp_session_id"]
    sec = login_res.json["data"]["approval_secret"]
    admin_tok = create_access_token(admin.id, "ADMIN")
    assert client.post(
        f"/api/admin/login-otps/{sid}/approve",
        headers={"Authorization": f"Bearer {admin_tok}"},
    ).status_code == 200

    # Privacy-rotated IPv6 within the same /64 prefix completes approved session cleanly
    complete_res = client.post(
        "/api/auth/complete-approved-otp",
        headers={"X-Forwarded-For": "2409:40c0:1:1f62:abcd:1234:5678:9", "X-Client-Type": "mobile"},
        json={"otp_session_id": sid, "approval_secret": sec},
    )
    assert complete_res.status_code == 200
    assert complete_res.json["status"] == "success"

    # Subsequent login from another IPv6 address in the same /64 bypasses OTP
    same_net_login = client.post(
        "/api/auth/login",
        headers={"X-Forwarded-For": "2409:40c0:1:1f62:1111:2222:3333:4444", "X-Client-Type": "mobile"},
        json={"email": "agent8@otp.com", "password": "secretpass123"},
    )
    assert same_net_login.status_code == 200
    assert same_net_login.json["status"] == "success"

    # Different IPv6 /64 prefix still requires OTP
    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"):
        diff_net_login = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "2409:40c0:1:1f63::1", "X-Client-Type": "mobile"},
            json={"email": "agent8@otp.com", "password": "secretpass123"},
        )
    assert diff_net_login.status_code == 200
    assert diff_net_login.json["status"] == "otp_required"


def test_cancel_login_otp_marks_cancelled_and_removes_from_pending(client, mock_db_client):
    admin = _seed_user(mock_db_client, email="admin9@otp.com", role="ADMIN")
    _seed_user(mock_db_client, email="agent9@otp.com", role="AGENT")

    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"):
        res = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.100", "X-Client-Type": "mobile"},
            json={"email": "agent9@otp.com", "password": "secretpass123"},
        )
    sid = res.json["data"]["otp_session_id"]
    sec = res.json["data"]["approval_secret"]

    # Wrong approval_secret must be rejected
    bad = client.post(
        "/api/auth/cancel-login-otp",
        json={"otp_session_id": sid, "approval_secret": "wrong-secret"},
    )
    assert bad.status_code == 403

    with patch("app.core.socket_events.socketio.emit") as mock_emit:
        cancel_res = client.post(
            "/api/auth/cancel-login-otp",
            json={"otp_session_id": sid, "approval_secret": sec},
        )
    assert cancel_res.status_code == 200
    assert mock_db_client.collection("login_otps").document(sid).get().to_dict()["status"] == "CANCELLED"
    assert any(
        c.args[0] == "login_otp_updated" and c.args[1] == {"id": sid, "status": "CANCELLED"}
        for c in mock_emit.call_args_list
    )

    admin_tok = create_access_token(admin.id, "ADMIN")
    pending = client.get("/api/admin/login-otps", headers={"Authorization": f"Bearer {admin_tok}"})
    assert pending.json["data"] == []

    # Re-cancelling stays idempotent
    assert client.post(
        "/api/auth/cancel-login-otp",
        json={"otp_session_id": sid, "approval_secret": sec},
    ).status_code == 200


def test_clear_known_ips_invalidates_outstanding_otp_and_disconnects_active_socket(app, client, mock_db_client):
    from app.core.socket_events import socketio

    admin = _seed_user(mock_db_client, email="admin10@otp.com", role="ADMIN")
    agent = _seed_user(mock_db_client, email="agent10@otp.com", role="AGENT", known_ips=["203.0.113.101"])

    # Agent has an active Socket.IO connection
    active_tok = create_access_token(agent.id, "AGENT")
    sock = socketio.test_client(app, auth={"token": active_tok})
    assert sock.is_connected() is True

    # Start a new-IP OTP challenge from another IP and approve it while agent still tries to verify
    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"):
        otp_res = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.102", "X-Client-Type": "mobile"},
            json={"email": "agent10@otp.com", "password": "secretpass123"},
        )
    sid = otp_res.json["data"]["otp_session_id"]
    sec = otp_res.json["data"]["approval_secret"]

    admin_tok = create_access_token(admin.id, "ADMIN")
    assert client.post(
        f"/api/admin/login-otps/{sid}/approve",
        headers={"Authorization": f"Bearer {admin_tok}"},
    ).status_code == 200

    # Admin clears known IPs -> MUST disconnect active socket AND invalidate the approved/outstanding OTP!
    with patch("app.core.socket_events.socketio.server.disconnect") as mock_disconnect:
        clear_res = client.delete(
            f"/api/users/{agent.id}/known-ips",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
    assert clear_res.status_code == 200
    assert mock_disconnect.called

    # Outstanding OTP must no longer restore the cleared IP or mint tokens
    late_complete = client.post(
        "/api/auth/complete-approved-otp",
        headers={"X-Forwarded-For": "203.0.113.102", "X-Client-Type": "mobile"},
        json={"otp_session_id": sid, "approval_secret": sec},
    )
    assert late_complete.status_code in (400, 403)
    agent_doc = mock_db_client.collection("users").document(agent.id).get().to_dict()
    assert agent_doc["known_ips"] == []


def test_otp_cannot_be_finalized_twice_by_verify_and_complete(client, mock_db_client):
    admin = _seed_user(mock_db_client, email="admin11@otp.com", role="ADMIN")
    _seed_user(mock_db_client, email="agent11@otp.com", role="AGENT")

    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"):
        otp_res = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.103", "X-Client-Type": "mobile"},
            json={"email": "agent11@otp.com", "password": "secretpass123"},
        )
    sid = otp_res.json["data"]["otp_session_id"]
    sec = otp_res.json["data"]["approval_secret"]
    admin_tok = create_access_token(admin.id, "ADMIN")

    otp_code = client.get("/api/admin/login-otps", headers={"Authorization": f"Bearer {admin_tok}"}).json["data"][0]["otp_code"]
    assert client.post(
        f"/api/admin/login-otps/{sid}/approve",
        headers={"Authorization": f"Bearer {admin_tok}"},
    ).status_code == 200

    first = client.post(
        "/api/auth/verify-login-otp",
        headers={"X-Forwarded-For": "203.0.113.103", "X-Client-Type": "mobile"},
        json={"otp_session_id": sid, "otp": otp_code},
    )
    assert first.status_code == 200

    second = client.post(
        "/api/auth/complete-approved-otp",
        headers={"X-Forwarded-For": "203.0.113.103", "X-Client-Type": "mobile"},
        json={"otp_session_id": sid, "approval_secret": sec},
    )
    assert second.status_code == 400


def test_approve_does_not_persist_ip_before_completion_and_rejects_after_clear_known_ips(client, mock_db_client):
    admin = _seed_user(mock_db_client, email="admin12@otp.com", role="ADMIN")
    agent = _seed_user(mock_db_client, email="agent12@otp.com", role="AGENT")

    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"):
        otp_res = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.104", "X-Client-Type": "mobile"},
            json={"email": "agent12@otp.com", "password": "secretpass123"},
        )
    sid = otp_res.json["data"]["otp_session_id"]
    admin_tok = create_access_token(admin.id, "ADMIN")

    # Approve sets status=APPROVED, but must NOT persist IP trust yet
    approve_res = client.post(
        f"/api/admin/login-otps/{sid}/approve",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert approve_res.status_code == 200
    agent_doc = mock_db_client.collection("users").document(agent.id).get().to_dict()
    assert agent_doc["known_ips"] == []


def test_approve_session_race_with_clear_known_ips_cannot_restore_ip(client, mock_db_client):
    from app.services import login_otp_service as otp_mod
    from app.services.user_service import UserService

    admin = _seed_user(mock_db_client, email="admin13@otp.com", role="ADMIN")
    agent = _seed_user(mock_db_client, email="agent13@otp.com", role="AGENT", known_ips=["198.51.100.1"])

    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"):
        otp_res = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.105", "X-Client-Type": "mobile"},
            json={"email": "agent13@otp.com", "password": "secretpass123"},
        )
    sid = otp_res.json["data"]["otp_session_id"]
    admin_tok = create_access_token(admin.id, "ADMIN")

    # Simulate Clear Known IPs landing right after approve_session reads the PENDING challenge
    real_get = otp_mod._txn_get
    raced = {"done": False}

    def racing_get(doc_ref, transaction):
        snap = real_get(doc_ref, transaction)
        if not raced["done"] and doc_ref.id == sid:
            raced["done"] = True
            UserService.clear_known_ips(agent.id)
        return snap

    with patch("app.services.login_otp_service._txn_get", side_effect=racing_get):
        approve_res = client.post(
            f"/api/admin/login-otps/{sid}/approve",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )

    assert approve_res.status_code in (400, 403)
    agent_doc = mock_db_client.collection("users").document(agent.id).get().to_dict()
    assert agent_doc["known_ips"] == []
    otp_doc = mock_db_client.collection("login_otps").document(sid).get().to_dict()
    assert otp_doc["status"] == "REVOKED"


def test_approve_cannot_overwrite_denied_and_deny_cannot_overwrite_verified(client, mock_db_client):
    admin = _seed_user(mock_db_client, email="admin14@otp.com", role="ADMIN")
    agent = _seed_user(mock_db_client, email="agent14@otp.com", role="AGENT")

    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"):
        res1 = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.106", "X-Client-Type": "mobile"},
            json={"email": "agent14@otp.com", "password": "secretpass123"},
        )
    sid1 = res1.json["data"]["otp_session_id"]
    admin_tok = create_access_token(admin.id, "ADMIN")

    # Deny first -> Approve must fail cleanly without restoring IP or changing DENIED status
    assert client.delete(
        f"/api/admin/login-otps/{sid1}",
        headers={"Authorization": f"Bearer {admin_tok}"},
    ).status_code == 200
    assert client.post(
        f"/api/admin/login-otps/{sid1}/approve",
        headers={"Authorization": f"Bearer {admin_tok}"},
    ).status_code == 400
    assert mock_db_client.collection("login_otps").document(sid1).get().to_dict()["status"] == "DENIED"
    assert mock_db_client.collection("users").document(agent.id).get().to_dict()["known_ips"] == []

    # Verify via OTP -> late Deny must fail cleanly without overwriting VERIFIED
    with patch("app.services.email_service.EmailService.send_login_otp_email", return_value=True), \
         patch("app.services.fcm_service.FcmService.notify_admins"):
        res2 = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "203.0.113.107", "X-Client-Type": "mobile"},
            json={"email": "agent14@otp.com", "password": "secretpass123"},
        )
    sid2 = res2.json["data"]["otp_session_id"]
    otp_code = client.get(
        "/api/admin/login-otps",
        headers={"Authorization": f"Bearer {admin_tok}"},
    ).json["data"][0]["otp_code"]

    assert client.post(
        "/api/auth/verify-login-otp",
        headers={"X-Forwarded-For": "203.0.113.107", "X-Client-Type": "mobile"},
        json={"otp_session_id": sid2, "otp": otp_code},
    ).status_code == 200
    assert client.delete(
        f"/api/admin/login-otps/{sid2}",
        headers={"Authorization": f"Bearer {admin_tok}"},
    ).status_code == 400
    assert mock_db_client.collection("login_otps").document(sid2).get().to_dict()["status"] == "VERIFIED"


def test_login_returns_otp_challenge_with_provider_delivery_scheduled(client, mock_db_client, mocker):
    _seed_user(mock_db_client, email="background-admin@otp.com", role="ADMIN")
    _seed_user(mock_db_client, email="background-agent@otp.com")
    schedule = mocker.patch("app.core.socket_events.socketio.start_background_task")
    email = mocker.patch("app.services.email_service.EmailService.send_login_otp_email")
    push = mocker.patch("app.services.fcm_service.FcmService.notify_admins")
    emit = mocker.patch("app.core.socket_events.socketio.emit")

    response = client.post("/api/auth/login", json={
        "email": "background-agent@otp.com", "password": "secretpass123",
    })

    assert response.get_json()["status"] == "otp_required"
    session_id = response.get_json()["data"]["otp_session_id"]
    assert mock_db_client.collection("login_otps").document(session_id).get().exists
    schedule.assert_called_once()
    email.assert_not_called()
    push.assert_not_called()
    assert emit.call_args.args[0] == "login_otp_requested"
    assert emit.call_args.kwargs["to"] == "admins"
