import hmac
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from flask import current_app
from google.cloud.firestore_v1 import transactional

from app.core.audit import log_audit_event
from app.core.ip_utils import is_same_ip_identity, normalize_ip
from app.core.security import (
    decrypt_secret,
    encrypt_secret,
    hash_approval_secret,
    hash_otp,
    verify_otp_hash,
)
from app.db.firebase import db
from app.services.auth_service import AuthService
from app.services.email_service import EmailService
from app.services.fcm_service import FcmService

logger = logging.getLogger(__name__)

OTP_EXPIRY_MINUTES = 10
MAX_OTP_ATTEMPTS = 5


def _txn_get(doc_ref, transaction):
    try:
        return doc_ref.get(transaction=transaction)
    except TypeError:
        return doc_ref.get()


def _as_utc(dt) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _isoformat_or_none(dt) -> str | None:
    if not dt:
        return None
    if hasattr(dt, "isoformat"):
        return _as_utc(dt).isoformat()
    return str(dt)


class LoginOtpService:
    """Handles New-IP Admin OTP verification plus one-click Admin Approval sessions."""

    @staticmethod
    def _emit_otp_status_update(session_id: str, status: str) -> None:
        try:
            from app.core.socket_events import socketio
            socketio.emit("login_otp_updated", {"id": session_id, "status": status}, to="admins")
        except Exception:
            pass

    @staticmethod
    def revoke_user_otps(user_id: str) -> None:
        """Invalidate any PENDING or APPROVED OTP sessions for a user whose trust/session was revoked."""
        try:
            now = datetime.now(timezone.utc)
            docs = list(db.client.collection("login_otps").where("user_id", "==", user_id).stream())
            for doc in docs:
                d = doc.to_dict() or {}
                if d.get("status") in ("PENDING", "APPROVED"):
                    db.client.collection("login_otps").document(doc.id).update({
                        "status": "REVOKED",
                        "revoked_at": now,
                    })
                    LoginOtpService._emit_otp_status_update(doc.id, "REVOKED")
        except Exception:
            logger.exception("Failed revoking outstanding OTP sessions for user %s", user_id)

    @staticmethod
    def _supersede_pending_otps(
        user_id: str,
        client_ip: str | None = None,
        *,
        exclude_session_id: str | None = None,
    ) -> None:
        """Mark prior PENDING sessions for user_id (optionally scoped by IP identity) as SUPERSEDED."""
        try:
            pending_docs = list(
                db.client.collection("login_otps").where("status", "==", "PENDING").stream()
            )
            now = datetime.now(timezone.utc)
            for doc in pending_docs:
                if exclude_session_id and doc.id == exclude_session_id:
                    continue
                d = doc.to_dict() or {}
                if d.get("user_id") != user_id:
                    continue
                if client_ip is not None and not is_same_ip_identity(d.get("ip_address"), client_ip):
                    continue
                db.client.collection("login_otps").document(doc.id).update({
                    "status": "SUPERSEDED",
                    "superseded_at": now,
                })
                LoginOtpService._emit_otp_status_update(doc.id, "SUPERSEDED")
        except Exception:
            logger.exception("Failed superseding prior OTP sessions for user %s", user_id)

    @staticmethod
    def should_require_otp(user_data: dict, client_ip: str) -> bool:
        if user_data.get("role") not in ("AGENT", "MANAGER"):
            return False
        if user_data.get("otp_exempt"):
            return False
        known_ips = user_data.get("known_ips") or []
        return not any(is_same_ip_identity(known_ip, client_ip) for known_ip in known_ips)

    @staticmethod
    def _deliver_otp_notifications(session_doc: dict, otp_code: str) -> None:
        employee_name = session_doc.get("user_name") or session_doc.get("user_email")
        employee_email = session_doc.get("user_email") or ""
        employee_role = session_doc.get("user_role") or "AGENT"
        ip_address = session_doc.get("ip_address") or "unknown"

        try:
            active_admins = [
                d.to_dict()
                for d in db.client.collection("users").where("role", "==", "ADMIN").stream()
                if (d.to_dict() or {}).get("system_status") == "ACTIVE"
            ]
            for admin in active_admins:
                if admin.get("email"):
                    EmailService.send_login_otp_email(
                        to_email=admin["email"],
                        admin_name=admin.get("full_name") or "Admin",
                        employee_name=employee_name,
                        employee_email=employee_email,
                        employee_role=employee_role,
                        ip_address=ip_address,
                        otp_code=otp_code,
                    )
        except Exception:
            logger.exception("Failed sending login OTP emails to admins")

        try:
            FcmService.notify_admins(
                title="Login Approval Required",
                body=f"{employee_name} ({employee_role}) signed in from IP {ip_address}. Tap to review or approve.",
                data={
                    "type": "login_otp",
                    "otp_session_id": session_doc["id"],
                    "ip_address": ip_address,
                },
            )
        except Exception:
            logger.exception("Failed sending login OTP push to admins")

    @staticmethod
    def _alert_admins_of_otp(session_doc: dict, otp_code: str) -> None:
        from app.core.socket_events import socketio

        app = current_app._get_current_object()

        def deliver_notifications():
            with app.app_context():
                LoginOtpService._deliver_otp_notifications(session_doc, otp_code)

        try:
            socketio.emit(
                "login_otp_requested",
                {
                    "id": session_doc["id"],
                    "user_id": session_doc.get("user_id"),
                    "user_name": session_doc.get("user_name") or session_doc.get("user_email"),
                    "user_email": session_doc.get("user_email"),
                    "user_role": session_doc.get("user_role"),
                    "ip_address": session_doc.get("ip_address"),
                    "status": "PENDING",
                    "created_at": _isoformat_or_none(session_doc.get("created_at")),
                    "expires_at": _isoformat_or_none(session_doc.get("expires_at")),
                },
                to="admins",
            )
        except Exception:
            logger.exception("Failed emitting login_otp_requested socket event")

        try:
            socketio.start_background_task(deliver_notifications)
        except Exception:
            logger.exception("Failed scheduling external OTP notifications")

    @staticmethod
    def create_otp_challenge(
        user_data: dict,
        client_ip: str,
        user_agent: str = "",
        remember_me: bool = False,
    ) -> dict:
        session_id = str(uuid.uuid4())
        otp_code = f"{secrets.randbelow(1_000_000):06d}"
        approval_secret = secrets.token_urlsafe(24)
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(minutes=OTP_EXPIRY_MINUTES)

        canonical_ip = normalize_ip(client_ip)
        session_doc = {
            "id": session_id,
            "user_id": user_data["id"],
            "user_name": user_data.get("full_name"),
            "user_email": user_data.get("email"),
            "user_role": user_data.get("role"),
            "ip_address": canonical_ip,
            "user_agent": (user_agent or "")[:200],
            "otp_hash": hash_otp(session_id, otp_code),
            "otp_encrypted": encrypt_secret(otp_code),
            "approval_secret_hash": hash_approval_secret(approval_secret),
            "remember_me": bool(remember_me),
            "issued_token_version": int(user_data.get("token_version", 0)),
            "status": "PENDING",
            "attempts": 0,
            "max_attempts": MAX_OTP_ATTEMPTS,
            "created_at": now,
            "expires_at": expires_at,
            "approved_by": None,
            "approved_at": None,
        }
        # Any fresh login challenge for this user supersedes prior pending challenges
        # (even if their IP shifted across IPv4/IPv6, proxy reload, or network switch).
        LoginOtpService._supersede_pending_otps(
            user_data["id"],
            None,
            exclude_session_id=session_id,
        )
        db.client.collection("login_otps").document(session_id).set(session_doc)

        log_audit_event(
            user_id=user_data["id"],
            action="LOGIN_OTP_REQUESTED",
            entity_type="LOGIN_OTP",
            entity_id=session_id,
            ip_address=client_ip,
            details={"email": user_data.get("email"), "role": user_data.get("role")},
        )
        LoginOtpService._alert_admins_of_otp(session_doc, otp_code)

        return {
            "otp_session_id": session_id,
            "approval_secret": approval_secret,
            "ip_address": client_ip,
            "expires_in_seconds": OTP_EXPIRY_MINUTES * 60,
        }

    @staticmethod
    def _validate_session_preconditions(
        session_data: dict | None,
        client_ip: str,
        *,
        allowed_statuses: tuple[str, ...],
        user_data: dict | None = None,
    ) -> tuple[bool, str, tuple[str, int] | None]:
        """Return (ok, new_terminal_status_if_expired_else_empty, err_tuple)."""
        if not session_data:
            return False, "", ("Invalid or expired OTP session", 400)

        status = session_data.get("status")
        if status == "DENIED":
            return False, "", ("Login request was denied by an administrator.", 403)
        if status == "REVOKED":
            return False, "", ("Login session was invalidated by an administrator.", 403)
        if status == "LOCKED" or int(session_data.get("attempts") or 0) >= int(session_data.get("max_attempts") or MAX_OTP_ATTEMPTS):
            return False, "", ("Too many failed OTP attempts. Please log in again.", 429)
        if status == "VERIFIED":
            return False, "", ("OTP session has already been used.", 400)
        if status not in allowed_statuses:
            return False, "", ("Invalid or expired OTP session", 400)

        expires_at = session_data.get("expires_at")
        if not expires_at or datetime.now(timezone.utc) > _as_utc(expires_at):
            return False, "EXPIRED", ("OTP has expired. Please log in again.", 400)

        if not is_same_ip_identity(session_data.get("ip_address"), client_ip):
            return False, "", ("IP address mismatch. Please start login again.", 403)

        if user_data is not None:
            if user_data.get("system_status") != "ACTIVE":
                return False, "", ("This account has been deactivated. Contact an administrator.", 403)
            issued_tv = session_data.get("issued_token_version")
            if issued_tv is not None and int(user_data.get("token_version", 0)) != int(issued_tv):
                return False, "REVOKED", ("Login session was invalidated by an administrator.", 403)

        return True, "", None

    @staticmethod
    def _add_known_ip_in_txn(transaction, user_ref, user_data: dict, client_ip: str) -> None:
        clean_ip = normalize_ip(client_ip)
        if not clean_ip or clean_ip == "unknown":
            return
        existing = list(user_data.get("known_ips") or [])
        if any(is_same_ip_identity(item, clean_ip) for item in existing):
            return
        transaction.update(user_ref, {"known_ips": existing + [clean_ip]})

    @staticmethod
    def verify_otp(session_id: str, otp_code: str, client_ip: str) -> tuple[dict | None, bool, tuple[str, int] | None]:
        """Atomically verify OTP, count failed attempts, remember IP, and mark session VERIFIED."""
        session_ref = db.client.collection("login_otps").document(session_id)

        @transactional
        def _verify_txn(transaction):
            snap = _txn_get(session_ref, transaction)
            session_data = snap.to_dict() if snap.exists else None
            if not session_data:
                return "error", None, False, ("Invalid or expired OTP session", 400), False

            user_id = session_data.get("user_id")
            user_ref = db.client.collection("users").document(user_id) if user_id else None
            user_snap = _txn_get(user_ref, transaction) if user_ref else None
            if user_snap is None or not user_snap.exists:
                return "error", None, False, ("User account not found", 404), False
            user_data = user_snap.to_dict() or {}

            ok, mark_status, err = LoginOtpService._validate_session_preconditions(
                session_data,
                client_ip,
                allowed_statuses=("PENDING", "APPROVED"),
                user_data=user_data,
            )
            if not ok:
                if mark_status:
                    transaction.update(session_ref, {"status": mark_status})
                return "error", user_id, False, err, False

            if not verify_otp_hash(session_id, otp_code, session_data.get("otp_hash", "")):
                new_attempts = int(session_data.get("attempts") or 0) + 1
                max_attempts = int(session_data.get("max_attempts") or MAX_OTP_ATTEMPTS)
                updates: dict = {"attempts": new_attempts}
                locked = new_attempts >= max_attempts
                if locked:
                    updates["status"] = "LOCKED"
                transaction.update(session_ref, updates)
                if locked:
                    return "locked", user_id, False, ("Too many failed OTP attempts. Please log in again.", 429), True
                return "error", user_id, False, ("Invalid OTP code", 401), False

            remember_me = bool(session_data.get("remember_me", False))
            now = datetime.now(timezone.utc)
            LoginOtpService._add_known_ip_in_txn(transaction, user_ref, user_data, client_ip)
            transaction.update(session_ref, {"status": "VERIFIED", "verified_at": now})
            return "verified", user_data, remember_me, None, False

        outcome, data_or_uid, remember_me, err, was_locked = _verify_txn(db.client.transaction())
        if outcome == "locked":
            log_audit_event(
                user_id=data_or_uid,
                action="LOGIN_OTP_LOCKED",
                entity_type="LOGIN_OTP",
                entity_id=session_id,
                ip_address=client_ip,
            )
            if was_locked:
                LoginOtpService._emit_otp_status_update(session_id, "LOCKED")
            return None, False, err
        if outcome != "verified":
            return None, False, err

        user_data = data_or_uid
        result = AuthService.build_login_result(user_data, remember_me=remember_me)
        LoginOtpService._emit_otp_status_update(session_id, "VERIFIED")
        LoginOtpService._supersede_pending_otps(
            user_data["id"],
            client_ip,
            exclude_session_id=session_id,
        )
        log_audit_event(
            user_id=user_data["id"],
            action="LOGIN_OTP_VERIFIED",
            entity_type="LOGIN_OTP",
            entity_id=session_id,
            ip_address=client_ip,
        )
        return result, remember_me, None

    @staticmethod
    def complete_approved_session(
        session_id: str,
        approval_secret: str,
        client_ip: str,
    ) -> tuple[str, dict | None, bool, tuple[str, int] | None]:
        """Atomically complete an Admin-approved OTP session, preventing double-use."""
        session_ref = db.client.collection("login_otps").document(session_id)

        @transactional
        def _complete_txn(transaction):
            snap = _txn_get(session_ref, transaction)
            if not snap.exists:
                return "error", None, False, ("Invalid or expired OTP session", 400)

            session_data = snap.to_dict() or {}
            expected_secret_hash = session_data.get("approval_secret_hash") or ""
            provided_secret_hash = hash_approval_secret(approval_secret or "")
            if not expected_secret_hash or not hmac.compare_digest(expected_secret_hash, provided_secret_hash):
                return "error", None, False, ("Invalid approval session credentials", 403)

            user_id = session_data.get("user_id")
            user_ref = db.client.collection("users").document(user_id) if user_id else None
            user_snap = _txn_get(user_ref, transaction) if user_ref else None
            if user_snap is None or not user_snap.exists:
                return "error", None, False, ("User account not found", 404)
            user_data = user_snap.to_dict() or {}

            ok, mark_status, err = LoginOtpService._validate_session_preconditions(
                session_data,
                client_ip,
                allowed_statuses=("PENDING", "APPROVED"),
                user_data=user_data,
            )
            if not ok:
                if mark_status:
                    transaction.update(session_ref, {"status": mark_status})
                return "error", None, False, err

            if session_data.get("status") == "PENDING":
                return "pending", None, False, None

            remember_me = bool(session_data.get("remember_me", False))
            now = datetime.now(timezone.utc)
            LoginOtpService._add_known_ip_in_txn(transaction, user_ref, user_data, client_ip)
            transaction.update(session_ref, {"status": "VERIFIED", "verified_at": now})
            return "success", user_data, remember_me, None

        state, user_data, remember_me, err = _complete_txn(db.client.transaction())
        if state != "success":
            return state, None, False, err

        result = AuthService.build_login_result(user_data, remember_me=remember_me)
        LoginOtpService._emit_otp_status_update(session_id, "VERIFIED")
        log_audit_event(
            user_id=user_data["id"],
            action="LOGIN_SUCCESS",
            entity_type="USER",
            entity_id=user_data["id"],
            ip_address=client_ip,
            details={"method": "admin_approve"},
        )
        return "success", result, remember_me, None

    @staticmethod
    def list_pending_otps() -> list[dict]:
        now = datetime.now(timezone.utc)
        docs = db.client.collection("login_otps").where("status", "==", "PENDING").stream()
        items = []
        for doc in docs:
            d = doc.to_dict() or {}
            expires_at = d.get("expires_at")
            if not expires_at or now > _as_utc(expires_at):
                continue
            try:
                otp_code = decrypt_secret(d.get("otp_encrypted", ""))
            except ValueError:
                otp_code = None
            items.append({
                "id": d.get("id") or doc.id,
                "user_id": d.get("user_id"),
                "user_name": d.get("user_name"),
                "user_email": d.get("user_email"),
                "user_role": d.get("user_role"),
                "ip_address": d.get("ip_address"),
                "otp_code": otp_code,
                "status": d.get("status"),
                "created_at": _isoformat_or_none(d.get("created_at")),
                "expires_at": _isoformat_or_none(expires_at),
            })
        items.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        return items

    @staticmethod
    def approve_session(session_id: str, admin_user_id: str, admin_ip: str) -> tuple[bool, tuple[str, int] | None]:
        """Atomically transition a valid PENDING OTP session to APPROVED without persisting IP trust yet."""
        session_ref = db.client.collection("login_otps").document(session_id)

        @transactional
        def _approve_txn(transaction):
            snap = _txn_get(session_ref, transaction)
            if not snap.exists:
                return False, None, ("OTP session not found", 404), None

            session_data = snap.to_dict() or {}
            status = session_data.get("status")
            if status != "PENDING":
                if status == "REVOKED":
                    return False, None, ("Login session was invalidated by an administrator.", 403), None
                return False, None, ("OTP session is no longer pending", 400), None

            now = datetime.now(timezone.utc)
            expires_at = session_data.get("expires_at")
            if not expires_at or now > _as_utc(expires_at):
                transaction.update(session_ref, {"status": "EXPIRED"})
                return False, None, ("OTP session has expired", 400), "EXPIRED"

            user_id = session_data.get("user_id")
            user_ref = db.client.collection("users").document(user_id) if user_id else None
            user_snap = _txn_get(user_ref, transaction) if user_ref else None
            if user_snap is None or not user_snap.exists:
                return False, None, ("User account not found", 404), None

            user_data = user_snap.to_dict() or {}
            if user_data.get("system_status") != "ACTIVE":
                return False, None, ("This account has been deactivated. Contact an administrator.", 403), None

            issued_tv = session_data.get("issued_token_version")
            if issued_tv is not None and int(user_data.get("token_version", 0)) != int(issued_tv):
                transaction.update(session_ref, {"status": "REVOKED", "revoked_at": now})
                return False, None, ("Login session was invalidated by an administrator.", 403), "REVOKED"

            transaction.update(session_ref, {
                "status": "APPROVED",
                "approved_by": admin_user_id,
                "approved_at": now,
            })
            return True, session_data, None, "APPROVED"

        ok, session_data, err, emitted_status = _approve_txn(db.client.transaction())
        if emitted_status:
            LoginOtpService._emit_otp_status_update(session_id, emitted_status)
        if not ok:
            return False, err

        LoginOtpService._supersede_pending_otps(
            session_data["user_id"],
            session_data["ip_address"],
            exclude_session_id=session_id,
        )
        log_audit_event(
            user_id=admin_user_id,
            action="LOGIN_OTP_APPROVED",
            entity_type="LOGIN_OTP",
            entity_id=session_id,
            ip_address=admin_ip,
            details={"target_user_id": session_data.get("user_id"), "target_ip": session_data.get("ip_address")},
        )
        return True, None

    @staticmethod
    def deny_session(session_id: str, admin_user_id: str, admin_ip: str) -> tuple[bool, tuple[str, int] | None]:
        """Atomically deny an active PENDING or APPROVED OTP session."""
        session_ref = db.client.collection("login_otps").document(session_id)

        @transactional
        def _deny_txn(transaction):
            snap = _txn_get(session_ref, transaction)
            if not snap.exists:
                return False, None, ("OTP session not found", 404)

            session_data = snap.to_dict() or {}
            if session_data.get("status") not in ("PENDING", "APPROVED"):
                return False, None, ("OTP session is no longer active", 400)

            transaction.update(session_ref, {
                "status": "DENIED",
                "denied_by": admin_user_id,
                "denied_at": datetime.now(timezone.utc),
            })
            return True, session_data, None

        ok, session_data, err = _deny_txn(db.client.transaction())
        if not ok:
            return False, err

        log_audit_event(
            user_id=admin_user_id,
            action="LOGIN_OTP_DENIED",
            entity_type="LOGIN_OTP",
            entity_id=session_id,
            ip_address=admin_ip,
            details={"target_user_id": session_data.get("user_id"), "target_ip": session_data.get("ip_address")},
        )
        LoginOtpService._emit_otp_status_update(session_id, "DENIED")
        return True, None

    @staticmethod
    def cancel_session(session_id: str, approval_secret: str, client_ip: str) -> tuple[bool, tuple[str, int] | None]:
        """Cancel an abandoned PENDING OTP session when the initiator leaves the OTP prompt."""
        session_ref = db.client.collection("login_otps").document(session_id)
        snap = session_ref.get()
        if not snap.exists:
            return False, ("Invalid or expired OTP session", 400)

        session_data = snap.to_dict() or {}
        expected_secret_hash = session_data.get("approval_secret_hash") or ""
        provided_secret_hash = hash_approval_secret(approval_secret or "")
        if not expected_secret_hash or not hmac.compare_digest(expected_secret_hash, provided_secret_hash):
            return False, ("Invalid approval session credentials", 403)

        if session_data.get("status") != "PENDING":
            return True, None

        session_ref.update({"status": "CANCELLED", "cancelled_at": datetime.now(timezone.utc)})
        LoginOtpService._emit_otp_status_update(session_id, "CANCELLED")
        log_audit_event(
            user_id=session_data.get("user_id"),
            action="LOGIN_OTP_CANCELLED",
            entity_type="LOGIN_OTP",
            entity_id=session_id,
            ip_address=client_ip,
        )
        return True, None
