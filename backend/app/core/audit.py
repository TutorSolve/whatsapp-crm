import logging
from datetime import datetime, timezone
from flask import has_request_context, request
from app.core.ip_utils import normalize_ip
from app.db.firebase import db

logger = logging.getLogger(__name__)


def get_client_ip() -> str:
    """Resolve best-effort client IP using ProxyFix-normalized remote_addr."""
    if not has_request_context():
        return "unknown"
    return normalize_ip(request.remote_addr)


def log_audit_event(
    user_id: str | None,
    action: str,
    entity_type: str,
    entity_id: str | None = None,
    ip_address: str | None = None,
    details: dict | None = None,
    *,
    required: bool = False,
) -> None:
    """Write an audit event and propagate write failures when persistence is required."""
    payload = {
        "user_id": user_id,
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "ip_address": ip_address or get_client_ip(),
        "timestamp": datetime.now(timezone.utc),
    }
    if details:
        payload["details"] = details

    try:
        db.client.collection("audit_logs").document().set(payload)
    except Exception:
        if required:
            raise
        logger.exception("Failed to write audit log event %s", action)
