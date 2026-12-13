from functools import wraps
from flask import request, jsonify, g
import jwt
from app.core.security import decode_access_token
from app.db.firebase import db


def authenticate_access_token(token: str) -> tuple[dict | None, str | None]:
    """Validate an access JWT across HTTP and Socket.IO, returning (user, err_reason)."""
    try:
        payload = decode_access_token(token)
    except jwt.ExpiredSignatureError:
        return None, "Token has expired"
    except jwt.InvalidTokenError:
        return None, "Invalid token"

    user_doc = db.client.collection("users").document(payload["sub"]).get()
    if not user_doc.exists:
        return None, "Invalid token"

    user = user_doc.to_dict() or {}
    if user.get("system_status") != "ACTIVE":
        return None, "Invalid token"

    if int(payload.get("tv", 0)) != int(user.get("token_version", 0)):
        return None, "Session revoked"

    return user, None


def extract_bearer_token(auth_header: str | None) -> str | None:
    """Extract JWT from an HTTP Authorization Bearer header if well-formed."""
    if not auth_header:
        return None
    parts = auth_header.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


def extract_access_token(req=None, auth_payload: dict | None = None) -> str | None:
    """Resolve access token checking Web cookies first, then mobile Bearer/socket fallbacks."""
    req_obj = req or request
    cookie_token = req_obj.cookies.get("access_token")
    if cookie_token:
        return cookie_token
    if isinstance(auth_payload, dict) and auth_payload.get("token"):
        return str(auth_payload["token"]).strip()
    bearer_token = extract_bearer_token(req_obj.headers.get("Authorization"))
    if bearer_token:
        return bearer_token
    query_token = req_obj.args.get("token")
    if query_token:
        return query_token.strip()
    return None


def require_role(*allowed_roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            token = request.cookies.get("access_token") or extract_bearer_token(
                request.headers.get("Authorization")
            )
            if not token:
                return jsonify({"status": "error", "message": "Missing authentication cookie"}), 401

            user, err_msg = authenticate_access_token(token)
            if not user:
                return jsonify({"status": "error", "message": err_msg or "Invalid token"}), 401

            if user.get("role") not in allowed_roles:
                return jsonify({"status": "error", "message": "Unauthorized"}), 403

            g.current_user = user
            return f(*args, **kwargs)
        return decorated_function
    return decorator
