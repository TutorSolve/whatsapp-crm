import logging
import re
from firebase_admin import messaging
from app.db.firebase import db
from app.services.user_service import UserService

logger = logging.getLogger(__name__)

_PHONE_REDACTION_RE = re.compile(
    r"(?<!\w)\+?\d[\d\s.\-()/\u2010-\u2015\u2212\u00a0\u202f]{6,}\d(?!\w)"
)


def _redact_phone_numbers(text: str) -> str:
    """Replace phone-number-like digit sequences so raw numbers never leak into push previews."""
    if not text:
        return ""
    return _PHONE_REDACTION_RE.sub("[number hidden]", text)


class FcmService:
    """Best-effort Firebase Cloud Messaging dispatcher with automatic stale-token pruning."""

    @staticmethod
    def send_to_tokens(
        tokens: list[str],
        title: str,
        body: str,
        data: dict | None = None,
        token_owner_map: dict[str, set[str]] | None = None,
    ) -> dict:
        unique_tokens = list(dict.fromkeys(t.strip() for t in tokens if isinstance(t, str) and t.strip()))
        if not unique_tokens:
            logger.info("FCM dispatch skipped: no registered device tokens for notification '%s'", title)
            return {"sent": 0, "failed": 0, "pruned": 0, "skipped": True}

        string_data = {str(k): str(v) for k, v in (data or {}).items()}
        safe_title = _redact_phone_numbers(str(title))
        safe_body = _redact_phone_numbers(str(body))
        string_data.setdefault("title", safe_title)
        string_data.setdefault("body", safe_body)

        # Use high-priority data-only FCM payloads across all alert types so the
        # Android Notifee handler consistently enforces Push Off, Mute Sound,
        # monochrome icon, logo, and inline Reply before anything is displayed.
        android_config = messaging.AndroidConfig(priority="high")
        messages = [
            messaging.Message(
                token=tok,
                data=string_data,
                android=android_config,
            )
            for tok in unique_tokens
        ]

        try:
            batch_response = messaging.send_each(messages)
        except Exception as exc:
            logger.warning("FCM dispatch skipped/failed: %s", exc)
            return {"sent": 0, "failed": len(unique_tokens), "pruned": 0, "skipped": True}

        pruned = 0
        for idx, send_resp in enumerate(batch_response.responses):
            if not send_resp.success:
                logger.warning(
                    "FCM send failed for token #%d: %s",
                    idx,
                    send_resp.exception,
                )
                if token_owner_map and isinstance(send_resp.exception, messaging.UnregisteredError):
                    stale_token = unique_tokens[idx]
                    for owner_id in token_owner_map.get(stale_token, ()):
                        if UserService.remove_fcm_token(owner_id, stale_token):
                            pruned += 1

        return {
            "sent": batch_response.success_count,
            "failed": batch_response.failure_count,
            "pruned": pruned,
            "skipped": False,
        }

    @staticmethod
    def send_to_user(user_id: str, title: str, body: str, data: dict | None = None) -> dict:
        if not user_id:
            return {"sent": 0, "failed": 0, "pruned": 0, "skipped": True}
        user_doc = db.client.collection("users").document(user_id).get()
        if not user_doc.exists:
            return {"sent": 0, "failed": 0, "pruned": 0, "skipped": True}
        user_data = user_doc.to_dict() or {}
        if user_data.get("system_status", "ACTIVE") != "ACTIVE":
            return {"sent": 0, "failed": 0, "pruned": 0, "skipped": True}
        tokens = list(user_data.get("fcm_tokens") or [])
        owner_map = {tok: {user_id} for tok in tokens if isinstance(tok, str)}
        return FcmService.send_to_tokens(tokens, title, body, data=data, token_owner_map=owner_map)

    @staticmethod
    def _collect_user_tokens(user_docs) -> tuple[list[str], dict[str, set[str]]]:
        tokens: list[str] = []
        owner_map: dict[str, set[str]] = {}
        for doc in user_docs:
            if not getattr(doc, "exists", True):
                continue
            u = doc.to_dict() or {}
            if u.get("system_status", "ACTIVE") != "ACTIVE":
                continue
            for tok in u.get("fcm_tokens") or []:
                if isinstance(tok, str) and tok.strip():
                    clean_tok = tok.strip()
                    tokens.append(clean_tok)
                    owner_map.setdefault(clean_tok, set()).add(doc.id)
        return tokens, owner_map

    @staticmethod
    def notify_admins(title: str, body: str, data: dict | None = None) -> dict:
        admin_docs = db.client.collection("users").where("role", "==", "ADMIN").stream()
        tokens, owner_map = FcmService._collect_user_tokens(admin_docs)
        return FcmService.send_to_tokens(tokens, title, body, data=data, token_owner_map=owner_map)

    @staticmethod
    def notify_incoming_message(
        conversation_id: str,
        assigned_agent_id: str | None,
        masked_id: str,
        preview: str,
        whatsapp_name: str | None = None,
        message_type: str | None = None,
        media_url: str | None = None,
    ) -> dict:
        """Notify all active Admins and the assigned Agent/Manager without exposing phone numbers."""
        target_docs = list(db.client.collection("users").where("role", "==", "ADMIN").stream())
        if assigned_agent_id:
            assigned_doc = db.client.collection("users").document(assigned_agent_id).get()
            if assigned_doc.exists:
                target_docs.append(assigned_doc)

        tokens, owner_map = FcmService._collect_user_tokens(target_docs)
        safe_masked = (masked_id or "").strip()
        title = f"Lead {safe_masked}" if safe_masked else "New Message"
        # Redact BEFORE truncating so a number straddling char 140 cannot leak a suffix.
        body = _redact_phone_numbers(preview or "New WhatsApp message")[:140]
        data_payload = {
            "type": "new_message",
            "conversation_id": conversation_id,
            "masked_id": safe_masked,
        }
        if message_type:
            # FCM reserves the key name "message_type", so use "msg_kind".
            data_payload["msg_kind"] = str(message_type).upper()
        if media_url and str(media_url).startswith("/api/media/"):
            data_payload["media_url"] = str(media_url)
        return FcmService.send_to_tokens(
            tokens,
            title=title,
            body=body,
            data=data_payload,
            token_owner_map=owner_map,
        )

    @staticmethod
    def notify_chat_assigned(
        conversation_id: str,
        assigned_agent_id: str,
        masked_id: str,
        whatsapp_name: str | None = None,
    ) -> dict:
        """Notify the assigned employee with a masked chat reference."""
        safe_masked = (masked_id or "").strip()
        label = f"Lead {safe_masked}" if safe_masked else "a chat"
        return FcmService.send_to_user(
            assigned_agent_id,
            title="Chat Assigned",
            body=f"You were assigned {label}.",
            data={
                "type": "conversation_assigned",
                "conversation_id": conversation_id,
                "masked_id": safe_masked,
            },
        )
