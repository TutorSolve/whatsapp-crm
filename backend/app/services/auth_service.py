import os
from datetime import datetime, timedelta, timezone
from app.core.security import (
    verify_password,
    create_access_token,
    create_refresh_token,
    generate_short_reset_code,
    hash_password,
    hash_reset_code,
    normalize_short_reset_code,
)
from app.db.firebase import db
from app.services.email_service import EmailService

class AuthService:
    @staticmethod
    def build_login_result(user_data: dict, remember_me: bool = False) -> dict:
        token = create_access_token(
            user_id=user_data.get("id"),
            role=user_data.get("role"),
            token_version=user_data.get("token_version", 0),
        )
        refresh_token = create_refresh_token(
            user_id=user_data.get("id"),
            remember_me=remember_me,
            token_version=user_data.get("token_version", 0)
        )
        return {
            "token": token,
            "refresh_token": refresh_token,
            "user": {
                "id": user_data.get("id"),
                "email": user_data.get("email"),
                "full_name": user_data.get("full_name"),
                "role": user_data.get("role")
            }
        }

    @staticmethod
    def verify_credentials(email: str, password: str) -> tuple[dict | None, str | None]:
        """
        Verify email + password and account system_status without issuing tokens yet.
        Returns (user_data, error_code).

        Password is checked BEFORE system_status so a wrong password always
        looks identical regardless of deactivation state -- otherwise a wrong
        guess against a deactivated account's email would confirm the account
        exists and is deactivated.
        """
        docs = db.client.collection("users").where("email", "==", email).limit(1).stream()
        user_doc = None
        for d in docs:
            user_doc = d

        if not user_doc:
            return None, "invalid_credentials"

        user_data = user_doc.to_dict()

        if not verify_password(password, user_data.get("password_hash")):
            return None, "invalid_credentials"

        if user_data.get("system_status") != "ACTIVE":
            return None, "account_deactivated"

        return user_data, None

    @staticmethod
    def authenticate_user(email: str, password: str, remember_me: bool = False) -> tuple[dict | None, str | None]:
        """Verify credentials and immediately issue login tokens + user summary."""
        user_data, error = AuthService.verify_credentials(email, password)
        if error:
            return None, error
        return AuthService.build_login_result(user_data, remember_me=remember_me), None

    @staticmethod
    def issue_password_reset_code(user_id: str) -> str:
        """Issue a single-use 8-character reset code (stored hashed) and supersede prior unused codes."""
        now = datetime.now(timezone.utc)
        resets_ref = db.client.collection("password_resets")
        for doc in resets_ref.where("user_id", "==", user_id).stream():
            d = doc.to_dict() or {}
            if not d.get("used"):
                resets_ref.document(doc.id).update({"used": True, "superseded_at": now})

        code = generate_short_reset_code()
        resets_ref.document(hash_reset_code(code)).set({
            "user_id": user_id,
            "created_at": now,
            "expires_at": now + timedelta(minutes=30),
            "used": False,
        })
        return code

    @staticmethod
    def request_password_reset(email: str) -> None:
        """
        Emails a password reset link and compact reset code if the address belongs
        to an active user. Always returns silently for unknown/inactive emails.
        """
        docs = list(db.client.collection("users").where("email", "==", email).limit(1).stream())
        if not docs:
            return

        user_data = docs[0].to_dict()
        if user_data.get("system_status") != "ACTIVE":
            return

        code = AuthService.issue_password_reset_code(user_data["id"])
        frontend_url = os.environ.get("FRONTEND_URL", "http://localhost:3000")
        reset_link = f"{frontend_url}/reset-password?token={code}"
        EmailService.send_password_reset_email(user_data["email"], user_data["full_name"], reset_link)

    @staticmethod
    def reset_password(token: str, new_password: str, ip_address: str | None = None) -> tuple[bool, str | None]:
        raw = (token or "").strip()
        if "." in raw:
            return False, "Invalid or expired reset link"

        normalized_code = normalize_short_reset_code(raw)
        if len(normalized_code) != 8:
            return False, "Invalid or expired reset link"

        from google.cloud import firestore
        from google.cloud.firestore_v1 import transactional
        from app.core.audit import log_audit_event

        def _txn_get(doc_ref, transaction):
            try:
                return doc_ref.get(transaction=transaction)
            except TypeError:
                return doc_ref.get()

        @transactional
        def _reset_txn(transaction):
            now = datetime.now(timezone.utc)
            code_ref = db.client.collection("password_resets").document(hash_reset_code(normalized_code))
            code_snap = _txn_get(code_ref, transaction)
            if not code_snap.exists:
                return False, None, "Invalid or expired reset link"
            code_data = code_snap.to_dict() or {}
            if code_data.get("used"):
                return False, None, "Invalid or expired reset link"
            expires_at = code_data.get("expires_at")
            if not expires_at:
                return False, None, "Invalid or expired reset link"
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if now > expires_at:
                transaction.update(code_ref, {"used": True, "expired_at": now})
                return False, None, "Invalid or expired reset link"

            target_user_id = code_data.get("user_id")
            if not target_user_id:
                return False, None, "Invalid or expired reset link"

            user_ref = db.client.collection("users").document(target_user_id)
            user_snap = _txn_get(user_ref, transaction)
            if not user_snap.exists or (user_snap.to_dict() or {}).get("system_status") != "ACTIVE":
                return False, None, "Invalid or expired reset link"

            transaction.update(code_ref, {"used": True, "used_at": now})
            transaction.update(user_ref, {
                "password_hash": hash_password(new_password),
                "token_version": firestore.Increment(1),
            })
            return True, target_user_id, None

        ok, user_id, err = _reset_txn(db.client.transaction())
        if not ok:
            return False, err

        from app.core.socket_events import disconnect_user_sessions
        disconnect_user_sessions(user_id)
        log_audit_event(
            user_id=user_id,
            action="PASSWORD_RESET_COMPLETED",
            entity_type="USER",
            entity_id=user_id,
            ip_address=ip_address,
        )
        return True, None
