import threading
from flask import request
from flask_socketio import ConnectionRefusedError, SocketIO, join_room
from app.core.auth_middleware import authenticate_access_token, extract_access_token

# Explicit "threading" async_mode (backed by the simple-websocket package for
# real WebSocket support) rather than letting Flask-SocketIO auto-detect
# eventlet/gevent. google-cloud-firestore's gRPC client bypasses greenlet
# monkey-patching (gRPC's transport is a C-extension, not pure-Python
# sockets), so any Firestore call under an eventlet/gevent worker hangs until
# it times out. Plain OS threads don't have this problem.
socketio = SocketIO(cors_allowed_origins="*", async_mode="threading")

_sids_lock = threading.Lock()
_user_sids: dict[str, set[str]] = {}
_sid_to_user: dict[str, str] = {}


def disconnect_user_sessions(user_id: str) -> None:
    """Notify and disconnect all live Socket.IO connections owned by a revoked user."""
    if not user_id:
        return
    try:
        socketio.emit("session_revoked", {"reason": "Session revoked"}, to=f"user:{user_id}")
    except Exception:
        pass

    with _sids_lock:
        sids = list(_user_sids.pop(user_id, set()))
        for sid in sids:
            _sid_to_user.pop(sid, None)

    for sid in sids:
        try:
            socketio.server.disconnect(sid, namespace="/")
        except Exception:
            pass


@socketio.on('connect')
def handle_connect(auth=None):
    token = extract_access_token(request, auth_payload=auth)
    if not token:
        raise ConnectionRefusedError('unauthorized')

    user_data, err_msg = authenticate_access_token(token)
    if not user_data:
        if err_msg == "Token has expired":
            raise ConnectionRefusedError('token expired')
        raise ConnectionRefusedError('invalid token')

    user_id = user_data.get("id")
    sid = getattr(request, "sid", None)
    if user_id:
        join_room(f"user:{user_id}")
        if sid:
            with _sids_lock:
                _user_sids.setdefault(user_id, set()).add(sid)
                _sid_to_user[sid] = user_id

    if user_data.get("role") == "ADMIN":
        join_room("admins")


@socketio.on('disconnect')
def handle_disconnect():
    sid = getattr(request, "sid", None)
    if not sid:
        return
    with _sids_lock:
        user_id = _sid_to_user.pop(sid, None)
        if user_id and user_id in _user_sids:
            _user_sids[user_id].discard(sid)
            if not _user_sids[user_id]:
                _user_sids.pop(user_id, None)
