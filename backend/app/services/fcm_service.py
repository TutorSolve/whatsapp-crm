import logging
from firebase_admin import messaging
from app.db.firebase import db
from app.services.user_service import UserService

logger = logging.getLogger(__name__)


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
            return {"sent": 0, "failed": 0, "pruned": 0, "skipped": True}

        string_data = {str(k): str(v) for k, v in (data or {}).items()}
        notification = messaging.Notification(title=title, body=body)
        messages = [
            messaging.Message(
                token=tok,
                notification=notification,
                data=string_data,
            )
            for tok in unique_tokens
        ]

        try:
            batch_response = messaging.send_each(messages)
        except Exception as exc:
            logger.warning("FCM dispatch skipped/failed: %s", exc)
            return {"sent": 0, "failed": len(unique_tokens), "pruned": 0, "skipped": True}

        pruned = 0
        if token_owner_map:
            for idx, send_resp in enumerate(batch_response.responses):
                if not send_resp.success and isinstance(send_resp.exception, messaging.UnregisteredError):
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
    def notify_admins(title: str, body: str, data: dict | None = None) -> dict:
        admin_docs = db.client.collection("users").where("role", "==", "ADMIN").stream()
        tokens: list[str] = []
        owner_map: dict[str, set[str]] = {}
        for doc in admin_docs:
            u = doc.to_dict() or {}
            if u.get("system_status") != "ACTIVE":
                continue
            for tok in u.get("fcm_tokens") or []:
                if isinstance(tok, str) and tok.strip():
                    clean_tok = tok.strip()
                    tokens.append(clean_tok)
                    owner_map.setdefault(clean_tok, set()).add(doc.id)
        return FcmService.send_to_tokens(tokens, title, body, data=data, token_owner_map=owner_map)
