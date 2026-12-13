from app.core.socket_events import socketio
from app.models.user import User
import jwt
from app.core.config import SECRET_KEY

def hash_password(password: str) -> str:
    import bcrypt
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def test_socket_rejects_unauthenticated_connection(app):
    socket_client = socketio.test_client(app)
    # The client shouldn't be connected because we didn't have a cookie
    assert socket_client.is_connected() is False

def test_socket_accepts_authenticated_connection(client, app, mock_db_client):
    admin = User(email="admin@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())

    client.post('/api/auth/login', json={"email": "admin@example.com", "password": "password"})

    socket_client = socketio.test_client(app, flask_test_client=client)
    assert socket_client.is_connected() is True

def test_socket_rejects_expired_token(client, app, mock_db_client):
    from datetime import datetime, timezone, timedelta
    admin = User(email="admin@example.com", full_name="Admin", password_hash=hash_password("password"), role="ADMIN")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())

    expired_token = jwt.encode(
        {
            "sub": admin.id,
            "role": admin.role,
            "exp": datetime.now(timezone.utc) - timedelta(hours=1)
        },
        SECRET_KEY,
        algorithm="HS256"
    )
    client.set_cookie('access_token', expired_token)
    socket_client = socketio.test_client(app, flask_test_client=client)
    assert socket_client.is_connected() is False

def test_socket_rejects_invalid_token(client, app):
    client.set_cookie('access_token', "invalid.token.string")
    socket_client = socketio.test_client(app, flask_test_client=client)
    assert socket_client.is_connected() is False

def test_socket_rejects_inactive_user(client, app, mock_db_client):
    inactive = User(email="inactive@example.com", full_name="Inactive", password_hash=hash_password("password"), role="AGENT", system_status="INACTIVE")
    mock_db_client.collection("users").document(inactive.id).set(inactive.to_dict())

    valid_token = jwt.encode(
        {
            "sub": inactive.id,
            "role": inactive.role,
        },
        SECRET_KEY,
        algorithm="HS256"
    )
    client.set_cookie('access_token', valid_token)
    socket_client = socketio.test_client(app, flask_test_client=client)
    assert socket_client.is_connected() is False


def test_socket_accepts_auth_payload_token(app, mock_db_client):
    from app.core.security import create_access_token
    agent = User(email="mobile-sock1@example.com", full_name="Mobile1", password_hash=hash_password("pw"), role="AGENT")
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())
    token = create_access_token(user_id=agent.id, role=agent.role)

    socket_client = socketio.test_client(app, auth={"token": token})
    assert socket_client.is_connected() is True


def test_socket_accepts_bearer_header_token(app, mock_db_client):
    from app.core.security import create_access_token
    agent = User(email="mobile-sock2@example.com", full_name="Mobile2", password_hash=hash_password("pw"), role="AGENT")
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())
    token = create_access_token(user_id=agent.id, role=agent.role)

    socket_client = socketio.test_client(app, headers={"Authorization": f"Bearer {token}"})
    assert socket_client.is_connected() is True


def test_socket_accepts_query_param_token(app, mock_db_client):
    from app.core.security import create_access_token
    agent = User(email="mobile-sock3@example.com", full_name="Mobile3", password_hash=hash_password("pw"), role="AGENT")
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())
    token = create_access_token(user_id=agent.id, role=agent.role)

    socket_client = socketio.test_client(app, query_string=f"token={token}")
    assert socket_client.is_connected() is True


def test_socket_rejects_refresh_and_password_reset_tokens(app, mock_db_client):
    from app.core.security import create_password_reset_token, create_refresh_token

    agent = User(email="wrong-tok@example.com", full_name="Agent", password_hash=hash_password("pw"), role="AGENT")
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())

    refresh_tok = create_refresh_token(user_id=agent.id, token_version=0)
    reset_tok = create_password_reset_token(user_id=agent.id)

    assert socketio.test_client(app, auth={"token": refresh_tok}).is_connected() is False
    assert socketio.test_client(app, auth={"token": reset_tok}).is_connected() is False


def test_login_otp_requested_only_reaches_admin_sockets_without_plaintext_otp(app, client, mock_db_client):
    from app.core.security import create_access_token

    admin = User(email="admin-room@example.com", full_name="Admin Room", password_hash=hash_password("pw"), role="ADMIN")
    agent = User(email="agent-room@example.com", full_name="Agent Room", password_hash=hash_password("pw"), role="AGENT")
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())

    admin_sock = socketio.test_client(app, auth={"token": create_access_token(admin.id, "ADMIN")})
    agent_sock = socketio.test_client(app, auth={"token": create_access_token(agent.id, "AGENT")})
    assert admin_sock.is_connected() and agent_sock.is_connected()
    admin_sock.get_received()
    agent_sock.get_received()

    client.post(
        "/api/auth/login",
        headers={"X-Forwarded-For": "203.0.113.199"},
        json={"email": "agent-room@example.com", "password": "pw"},
    )

    admin_events = [e for e in admin_sock.get_received() if e["name"] == "login_otp_requested"]
    agent_events = [e for e in agent_sock.get_received() if e["name"] == "login_otp_requested"]
    assert len(admin_events) == 1
    assert "otp_code" not in admin_events[0]["args"][0]
    assert agent_events == []
