import logging
import os
from datetime import datetime, timezone
from flask import Blueprint, request, jsonify, make_response, g
from marshmallow import ValidationError
from app.schemas.auth import (
    LoginSchema,
    ForgotPasswordSchema,
    ResetPasswordSchema,
    RefreshTokenSchema,
    VerifyLoginOtpSchema,
    CompleteApprovedOtpSchema,
    CancelLoginOtpSchema,
)
from app.services.auth_service import AuthService
from app.services.login_otp_service import LoginOtpService
from app.services.user_service import UserService
from app.core.audit import get_client_ip, log_audit_event
from app.core.auth_middleware import authenticate_access_token, require_role, extract_bearer_token

logger = logging.getLogger(__name__)

bp = Blueprint('auth', __name__, url_prefix='/api/auth')
login_schema = LoginSchema()
forgot_password_schema = ForgotPasswordSchema()
reset_password_schema = ResetPasswordSchema()
refresh_token_schema = RefreshTokenSchema()
verify_login_otp_schema = VerifyLoginOtpSchema()
complete_approved_otp_schema = CompleteApprovedOtpSchema()
cancel_login_otp_schema = CancelLoginOtpSchema()


def _is_mobile_client() -> bool:
    return (request.headers.get("X-Client-Type") or "").strip().lower() == "mobile"


def _cookie_security_flags() -> tuple[bool, str]:
    is_secure = os.environ.get("SESSION_COOKIE_SECURE", "False").lower() == "true"
    # SameSite=None is required for cross-origin cookie sending (frontend and backend
    # on different Railway domains). SameSite=None mandates Secure=True, which is
    # satisfied on Railway (HTTPS). Localhost stays on SameSite=Lax because HTTP
    # browsers refuse SameSite=None without Secure.
    samesite = "None" if is_secure else "Lax"
    return is_secure, samesite


def _issue_session_response(result: dict, remember_me: bool = False):
    token = result.pop("token")
    refresh_token = result.pop("refresh_token")

    is_mobile = _is_mobile_client()
    if is_mobile:
        result["access_token"] = token
        result["refresh_token"] = refresh_token

    response = make_response(jsonify({
        "status": "success",
        "data": result
    }))
    if not is_mobile:
        is_secure, samesite = _cookie_security_flags()
        response.set_cookie(
            "access_token",
            token,
            httponly=True,
            secure=is_secure,
            samesite=samesite,
            max_age=900  # 15 minutes
        )
        response.set_cookie(
            "refresh_token",
            refresh_token,
            httponly=True,
            secure=is_secure,
            samesite=samesite,
            max_age=604800 if remember_me else 86400  # 7 days or 1 day
        )
    return response, 200

@bp.route('/login', methods=['POST'])
def login():
    try:
        credentials = login_schema.load(request.get_json() or {})
    except ValidationError as err:
        return jsonify({"status": "error", "message": "Invalid input", "errors": err.messages}), 400

    client_ip = get_client_ip()
    user_data, error = AuthService.verify_credentials(credentials["email"], credentials["password"])

    if error == "account_deactivated":
        log_audit_event(
            user_id=None,
            action="LOGIN_FAILED",
            entity_type="USER",
            entity_id=None,
            ip_address=client_ip,
            details={"email": credentials["email"], "reason": "account_deactivated"},
        )
        return jsonify({
            "status": "error",
            "message": "This account has been deactivated. Contact an administrator.",
            "code": "ACCOUNT_DEACTIVATED"
        }), 403

    if not user_data:
        log_audit_event(
            user_id=None,
            action="LOGIN_FAILED",
            entity_type="USER",
            entity_id=None,
            ip_address=client_ip,
            details={"email": credentials["email"], "reason": "invalid_credentials"},
        )
        return jsonify({"status": "error", "message": "Invalid email or password"}), 401

    remember_me = credentials.get("remember_me", False)
    if LoginOtpService.should_require_otp(user_data, client_ip):
        challenge = LoginOtpService.create_otp_challenge(
            user_data,
            client_ip=client_ip,
            user_agent=request.headers.get("User-Agent", ""),
            remember_me=remember_me,
        )
        return jsonify({"status": "otp_required", "data": challenge}), 200

    result = AuthService.build_login_result(user_data, remember_me=remember_me)
    log_audit_event(
        user_id=user_data["id"],
        action="LOGIN_SUCCESS",
        entity_type="USER",
        entity_id=user_data["id"],
        ip_address=client_ip,
    )
    return _issue_session_response(result, remember_me=remember_me)


@bp.route('/verify-login-otp', methods=['POST'])
def verify_login_otp():
    try:
        payload = verify_login_otp_schema.load(request.get_json(silent=True) or {})
    except ValidationError as err:
        return jsonify({"status": "error", "message": "Invalid input", "errors": err.messages}), 400

    client_ip = get_client_ip()
    result, remember_me, err = LoginOtpService.verify_otp(
        payload["otp_session_id"],
        payload["otp"],
        client_ip,
    )
    if err:
        msg, code = err
        return jsonify({"status": "error", "message": msg}), code

    return _issue_session_response(result, remember_me=remember_me)


@bp.route('/complete-approved-otp', methods=['POST'])
def complete_approved_otp():
    try:
        payload = complete_approved_otp_schema.load(request.get_json(silent=True) or {})
    except ValidationError as err:
        return jsonify({"status": "error", "message": "Invalid input", "errors": err.messages}), 400

    client_ip = get_client_ip()
    state, result, remember_me, err = LoginOtpService.complete_approved_session(
        payload["otp_session_id"],
        payload["approval_secret"],
        client_ip,
    )
    if err:
        msg, code = err
        return jsonify({"status": "error", "message": msg}), code
    if state == "pending":
        return jsonify({"status": "pending"}), 200

    return _issue_session_response(result, remember_me=remember_me)


@bp.route('/cancel-login-otp', methods=['POST'])
def cancel_login_otp():
    try:
        payload = cancel_login_otp_schema.load(request.get_json(silent=True) or {})
    except ValidationError as err:
        return jsonify({"status": "error", "message": "Invalid input", "errors": err.messages}), 400

    ok, err = LoginOtpService.cancel_session(
        payload["otp_session_id"],
        payload["approval_secret"],
        get_client_ip(),
    )
    if not ok:
        msg, code = err
        return jsonify({"status": "error", "message": msg}), code
    return jsonify({"status": "success", "message": "Login request cancelled"}), 200

import jwt
from app.core.config import SECRET_KEY
from app.db.firebase import db
from app.core.security import create_access_token

@bp.route('/refresh', methods=['POST'])
def refresh():
    refresh_token = request.cookies.get("refresh_token")
    if not refresh_token:
        body = request.get_json(silent=True) or {}
        try:
            parsed = refresh_token_schema.load(body)
            refresh_token = parsed.get("refresh_token")
        except ValidationError:
            refresh_token = None
    if not refresh_token:
        return jsonify({"status": "error", "message": "Missing refresh token"}), 401
        
    try:
        payload = jwt.decode(refresh_token, SECRET_KEY, algorithms=["HS256"])
        if payload.get("type") != "refresh":
            raise jwt.InvalidTokenError()
            
        user_id = payload.get("sub")
        user_doc = db.client.collection("users").document(user_id).get()

        if not user_doc.exists or user_doc.to_dict().get("system_status") != "ACTIVE":
            raise ValueError("Invalid user")

        user_data = user_doc.to_dict()
        if payload.get("tv", 0) != user_data.get("token_version", 0):
            raise ValueError("Refresh token was revoked by a password reset")

        role = user_data.get("role")
        new_access_token = create_access_token(
            user_id=user_id,
            role=role,
            token_version=user_data.get("token_version", 0),
        )
        
        is_mobile = _is_mobile_client()
        body_payload = {"status": "success"}
        if is_mobile:
            body_payload["data"] = {"access_token": new_access_token}

        response = make_response(jsonify(body_payload))
        if not is_mobile:
            is_secure, samesite = _cookie_security_flags()
            response.set_cookie(
                "access_token",
                new_access_token,
                httponly=True,
                secure=is_secure,
                samesite=samesite,
                max_age=900
            )
        
        return response, 200
    except Exception as e:
        # The client-facing message is intentionally generic (don't reveal
        # whether the token was expired, revoked, or the user deactivated),
        # but the real cause must still be visible to us -- otherwise a
        # genuine bug (e.g. a Firestore outage) looks identical in the logs
        # to a routine expired-token request.
        logger.warning("Refresh token rejected: %s", e, exc_info=True)
        return jsonify({"status": "error", "message": "Invalid or expired refresh token"}), 401

@bp.route('/me', methods=['GET'])
@require_role("ADMIN", "MANAGER", "AGENT")
def get_current_user():
    user = g.current_user
    return jsonify({
        "status": "success",
        "data": {
            "id": user.get("id"),
            "email": user.get("email"),
            "full_name": user.get("full_name"),
            "role": user.get("role"),
            "agent_status": user.get("agent_status")
        }
    }), 200

@bp.route('/forgot-password', methods=['POST'])
def forgot_password():
    try:
        payload = forgot_password_schema.load(request.get_json() or {})
    except ValidationError as err:
        return jsonify({"status": "error", "message": "Invalid input", "errors": err.messages}), 400

    AuthService.request_password_reset(payload["email"])
    log_audit_event(
        user_id=None,
        action="PASSWORD_RESET_REQUESTED",
        entity_type="USER",
        entity_id=None,
        ip_address=get_client_ip(),
        details={"email": payload["email"]},
    )

    # Same response whether or not the email is registered, so this endpoint
    # can't be used to enumerate accounts.
    return jsonify({
        "status": "success",
        "message": "If an account with that email exists, a reset link has been sent."
    }), 200

@bp.route('/reset-password', methods=['POST'])
def reset_password():
    try:
        payload = reset_password_schema.load(request.get_json() or {})
    except ValidationError as err:
        return jsonify({"status": "error", "message": "Invalid input", "errors": err.messages}), 400

    success, error = AuthService.reset_password(
        payload["token"],
        payload["new_password"],
        ip_address=get_client_ip(),
    )
    if not success:
        return jsonify({"status": "error", "message": error}), 400

    return jsonify({"status": "success", "message": "Password reset successfully"}), 200

@bp.route('/logout', methods=['POST'])
def logout():
    token = request.cookies.get("access_token") or extract_bearer_token(
        request.headers.get("Authorization")
    )
    body = request.get_json(silent=True) or {}
    fcm_token = body.get("fcm_token") if isinstance(body, dict) else None
    if token:
        try:
            user, err_msg = authenticate_access_token(token)
            if user:
                user_id = user["id"]
                db.client.collection("users").document(user_id).update({"agent_status": "OFFLINE"})
                if isinstance(fcm_token, str) and fcm_token.strip():
                    UserService.remove_fcm_token(user_id, fcm_token.strip())
            elif err_msg:
                if _is_mobile_client():
                    return jsonify({"status": "error", "message": err_msg}), 401
                logger.warning("Logout token cleanup skipped: %s", err_msg)
        except Exception as exc:
            logger.warning("Logout server-side cleanup failed: %s", exc)
    elif _is_mobile_client():
        return jsonify({"status": "error", "message": "Missing access token"}), 401

    response = make_response(jsonify({
        "status": "success",
        "message": "Logged out successfully"
    }))
    
    # Destroy the cookie by setting max_age=0
    is_secure, samesite = _cookie_security_flags()
    response.set_cookie(
        "access_token",
        "",
        httponly=True,
        secure=is_secure,
        samesite=samesite,
        max_age=0
    )
    response.set_cookie(
        "refresh_token",
        "",
        httponly=True,
        secure=is_secure,
        samesite=samesite,
        max_age=0
    )
    
    return response, 200

@bp.route('/heartbeat', methods=['PUT'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def heartbeat():
    from app.db.firebase import db
    try:
        user_id = g.current_user["id"]
        db.client.collection("users").document(user_id).update({
            "last_seen_at": datetime.now(timezone.utc)
        })
        return jsonify({"status": "success", "message": "Heartbeat updated"}), 200
    except Exception:
        logger.exception("Unexpected error in heartbeat")
        return jsonify({"status": "error", "message": "Failed to update heartbeat"}), 500
