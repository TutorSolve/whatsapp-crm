from __future__ import annotations

from google.cloud.firestore_v1 import Query
from app.db.firebase import db

# (human_label, category, severity)
ACTION_META: dict[str, tuple[str, str, str]] = {
    "REVEAL_NUMBER": ("Revealed Phone Number", "SECURITY", "critical"),
    "KNOWN_IPS_CLEARED": ("Cleared Known IPs", "SECURITY", "warning"),
    "OTP_EXEMPT_UPDATED": ("Updated OTP Exemption", "SECURITY", "warning"),
    "LOGIN_OTP_LOCKED": ("Login OTP Locked Out", "SECURITY", "critical"),
    "LOGIN_OTP_DENIED": ("Denied Login OTP", "SECURITY", "critical"),
    "LOGIN_OTP_APPROVED": ("Approved Login OTP", "SECURITY", "info"),
    "LOGIN_OTP_REQUESTED": ("Requested Login OTP", "SECURITY", "warning"),
    "LOGIN_OTP_VERIFIED": ("Verified Login OTP", "SECURITY", "info"),
    "LOGIN_OTP_CANCELLED": ("Cancelled Login OTP", "SECURITY", "info"),
    "LOGIN_SUCCESS": ("Signed In", "AUTH", "info"),
    "LOGIN_FAILED": ("Failed Sign-In", "AUTH", "warning"),
    "PASSWORD_RESET_REQUESTED": ("Requested Password Reset", "AUTH", "warning"),
    "PASSWORD_RESET_COMPLETED": ("Reset Password", "AUTH", "warning"),
    "USER_CREATED": ("Created Team Member", "TEAM", "info"),
    "USER_DELETED": ("Deleted Team Member", "TEAM", "critical"),
    "USER_SYSTEM_STATUS_CHANGED": ("Changed Account Status", "TEAM", "warning"),
    "CONVERSATION_MARKED_READ": ("Marked Chat Read", "INBOX", "info"),
    "CONVERSATION_ASSIGNED": ("Assigned Conversation", "INBOX", "info"),
    "CONVERSATION_STATUS_CHANGED": ("Changed Chat Status", "INBOX", "info"),
    "CONVERSATION_TAGS_UPDATED": ("Updated Chat Tags", "INBOX", "info"),
    "MESSAGE_SENT": ("Sent Message", "INBOX", "info"),
    "INTERNAL_NOTE_ADDED": ("Added Internal Note", "INBOX", "info"),
    "CUSTOMER_BLOCKED": ("Blocked Customer", "INBOX", "critical"),
    "CUSTOMER_UNBLOCKED": ("Unblocked Customer", "INBOX", "info"),
}


def _humanize_action(action: str | None) -> tuple[str, str, str]:
    raw = (action or "").strip()
    if raw in ACTION_META:
        return ACTION_META[raw]
    fallback = raw.replace("_", " ").title() if raw else "Unknown Action"
    return (fallback, "SYSTEM", "info")


def _format_user_label(user: dict | None, fallback_email: str | None = None) -> str | None:
    if user:
        name = user.get("full_name")
        email = user.get("email")
        if name and email:
            return f"{name} ({email})"
        return name or email
    return fallback_email


def _format_customer_label(customer: dict | None) -> str | None:
    if not customer:
        return None
    name = customer.get("whatsapp_name") or "Customer"
    masked_id = customer.get("masked_id")
    return f"{name} ({masked_id})" if masked_id else name


class AuditLogPresenter:
    """Enriches raw audit_logs records into admin-readable entries without exposing PII."""

    def __init__(self, client=None):
        self._client = client or db.client
        self._users: dict[str, dict | None] = {}
        self._customers: dict[str, dict | None] = {}
        self._conversations: dict[str, dict | None] = {}
        self._login_otps: dict[str, dict | None] = {}

    def _get_doc(self, collection_name: str, doc_id: str | None, cache: dict[str, dict | None]) -> dict | None:
        if not doc_id:
            return None
        if doc_id not in cache:
            try:
                snap = self._client.collection(collection_name).document(doc_id).get()
                cache[doc_id] = snap.to_dict() if snap is not None and snap.exists else None
            except Exception:
                cache[doc_id] = None
        return cache[doc_id]

    def _resolve_actor(self, user_id: str | None, details: dict) -> dict:
        if not user_id:
            attempted_email = details.get("email")
            if attempted_email:
                return {"full_name": "Attempted Sign-In", "email": attempted_email}
            return {"full_name": "System / Guest", "email": None}

        u = self._get_doc("users", user_id, self._users)
        if not u:
            return {"full_name": "Unknown User", "email": None}
        return {"full_name": u.get("full_name"), "email": u.get("email")}

    def _resolve_customer_for_conversation(self, conversation_id: str | None) -> dict | None:
        conv = self._get_doc("conversations", conversation_id, self._conversations)
        if not conv:
            return None
        return self._get_doc("customers", conv.get("customer_id"), self._customers)

    def _resolve_entity(self, entry: dict) -> tuple[str | None, str | None]:
        entity_type = entry.get("entity_type")
        entity_id = entry.get("entity_id")
        details = entry.get("details") or {}

        if entity_type == "CUSTOMER":
            label = _format_customer_label(self._get_doc("customers", entity_id, self._customers))
            return label or entity_id, None

        if entity_type == "CONVERSATION":
            label = _format_customer_label(self._resolve_customer_for_conversation(entity_id))
            sublabel = None
            if details.get("old_status") and details.get("new_status"):
                sublabel = f"{details['old_status']} -> {details['new_status']}"
            elif isinstance(details.get("tags"), list):
                sublabel = "Tags: " + (", ".join(details["tags"]) or "None")
            elif "assigned_agent_id" in details:
                assignee = self._get_doc("users", details.get("assigned_agent_id"), self._users)
                sublabel = f"Assigned to {assignee.get('full_name')}" if assignee else "Unassigned"
            return label or entity_id, sublabel

        if entity_type == "MESSAGE":
            conv_id = details.get("conversation_id")
            label = _format_customer_label(self._resolve_customer_for_conversation(conv_id))
            msg_type = details.get("message_type")
            sublabel = f"Type: {msg_type}" if msg_type else None
            return label or conv_id or entity_id, sublabel

        if entity_type == "USER":
            target_user = self._get_doc("users", entity_id, self._users)
            label = _format_user_label(target_user, details.get("email"))
            sublabel = None
            if details.get("role"):
                sublabel = f"Role: {details['role']}"
            elif details.get("system_status"):
                sublabel = f"Status: {details['system_status']}"
            elif "otp_exempt" in details:
                sublabel = "OTP Exempt: Enabled" if details.get("otp_exempt") else "OTP Exempt: Disabled"
            return label or entity_id, sublabel

        if entity_type == "LOGIN_OTP":
            otp_doc = self._get_doc("login_otps", entity_id, self._login_otps) or {}
            target_uid = details.get("target_user_id") or otp_doc.get("user_id")
            target_user = self._get_doc("users", target_uid, self._users)
            label = (
                _format_user_label(target_user, details.get("email") or otp_doc.get("user_email"))
                or otp_doc.get("user_name")
            )
            target_ip = details.get("target_ip") or otp_doc.get("ip_address")
            sublabel = f"Target IP: {target_ip}" if target_ip else None
            return label or entity_id, sublabel

        return entity_id, None

    def _build_summary(
        self,
        action: str | None,
        action_label: str,
        entity_label: str | None,
        entity_sublabel: str | None,
        details: dict,
    ) -> str:
        target = entity_label or "record"
        if action == "CONVERSATION_MARKED_READ":
            return f"Marked {target} chat as read"
        if action == "CONVERSATION_ASSIGNED":
            return f"Conversation with {target}: {entity_sublabel or 'Assignment updated'}"
        if action == "CONVERSATION_STATUS_CHANGED" and entity_sublabel:
            return f"Changed {target} status ({entity_sublabel})"
        if action == "CONVERSATION_TAGS_UPDATED":
            return f"Updated tags on {target}" + (f" ({entity_sublabel})" if entity_sublabel else "")
        if action == "MESSAGE_SENT":
            msg_type = details.get("message_type") or "message"
            return f"Sent {msg_type} to {target}"
        if action == "INTERNAL_NOTE_ADDED":
            return f"Added internal note on {target}"
        if action == "REVEAL_NUMBER":
            return f"Revealed phone number for {target}"
        if action in ("CUSTOMER_BLOCKED", "CUSTOMER_UNBLOCKED"):
            verb = "Blocked" if action == "CUSTOMER_BLOCKED" else "Unblocked"
            return f"{verb} {target}"
        if action == "LOGIN_FAILED":
            reason = details.get("reason", "").replace("_", " ")
            email = details.get("email") or target
            return f"Failed login for {email}" + (f" ({reason})" if reason else "")
        if action == "LOGIN_SUCCESS":
            method = " via Admin Approval" if details.get("method") == "admin_approve" else ""
            return f"Signed in ({target}){method}"
        if action in ("LOGIN_OTP_REQUESTED", "LOGIN_OTP_APPROVED", "LOGIN_OTP_DENIED", "LOGIN_OTP_VERIFIED", "LOGIN_OTP_LOCKED", "LOGIN_OTP_CANCELLED"):
            suffix = f" ({entity_sublabel})" if entity_sublabel else ""
            return f"{action_label} for {target}{suffix}"
        if action == "KNOWN_IPS_CLEARED":
            return f"Cleared known IPs & revoked sessions for {target}"
        if action == "PASSWORD_RESET_REQUESTED":
            return f"Password reset requested for {details.get('email') or target}"
        if action == "PASSWORD_RESET_COMPLETED":
            return f"Completed password reset for {target}"
        if entity_sublabel:
            return f"{action_label}: {target} ({entity_sublabel})"
        if entity_label:
            return f"{action_label}: {target}"
        return action_label

    def present(self, doc_id: str, entry: dict) -> dict:
        details = entry.get("details") or {}
        action = entry.get("action")
        action_label, category, severity = _humanize_action(action)
        entity_label, entity_sublabel = self._resolve_entity(entry)
        actor = self._resolve_actor(entry.get("user_id"), details)
        summary = self._build_summary(action, action_label, entity_label, entity_sublabel, details)
        timestamp = entry.get("timestamp")

        return {
            "id": doc_id,
            "action": action,
            "action_label": action_label,
            "category": category,
            "severity": severity,
            "summary": summary,
            "entity_type": entry.get("entity_type"),
            "entity_id": entry.get("entity_id"),
            "entity_label": entity_label,
            "entity_sublabel": entity_sublabel,
            "ip_address": entry.get("ip_address"),
            "details": entry.get("details"),
            "timestamp": timestamp.isoformat() if hasattr(timestamp, "isoformat") else str(timestamp),
            "user": actor,
        }


def _matches_filters(
    presented: dict,
    *,
    category: str | None,
    action: str | None,
    search: str | None,
) -> bool:
    if category and presented.get("category") != category:
        return False
    if action and presented.get("action") != action:
        return False
    if search:
        needle = search.lower()
        haystacks = [
            presented.get("action") or "",
            presented.get("action_label") or "",
            presented.get("summary") or "",
            presented.get("entity_label") or "",
            presented.get("entity_sublabel") or "",
            presented.get("entity_id") or "",
            presented.get("ip_address") or "",
            (presented.get("user") or {}).get("full_name") or "",
            (presented.get("user") or {}).get("email") or "",
        ]
        if not any(needle in str(field).lower() for field in haystacks):
            return False
    return True


def query_audit_logs(
    *,
    limit: int = 50,
    cursor_id: str | None = None,
    category: str | None = None,
    action: str | None = None,
    search: str | None = None,
    max_scan: int = 1500,
) -> tuple[list[dict], dict]:
    """Fetch paginated, filterable, enriched audit logs ordered newest-first."""
    logs_ref = db.client.collection("audit_logs")
    presenter = AuditLogPresenter(db.client)

    clean_limit = max(1, min(int(limit), 100))
    clean_category = (category or "").strip().upper() or None
    clean_action = (action or "").strip().upper() or None
    clean_search = (search or "").strip() or None
    has_filters = bool(clean_category or clean_action or clean_search)

    cursor_doc = None
    if cursor_id:
        snap = logs_ref.document(cursor_id).get()
        if snap is not None and snap.exists:
            cursor_doc = snap

    if not has_filters:
        query = logs_ref.order_by("timestamp", direction=Query.DESCENDING).limit(clean_limit + 1)
        if cursor_doc is not None:
            query = query.start_after(cursor_doc)
        docs = list(query.stream())
        has_more = len(docs) > clean_limit
        page_docs = docs[:clean_limit]
        entries = [presenter.present(doc.id, doc.to_dict() or {}) for doc in page_docs]
        next_cursor = page_docs[-1].id if has_more and page_docs else None
        return entries, {"limit": clean_limit, "has_more": has_more, "next_cursor": next_cursor}

    # Scan descending timestamp batches in memory when filters are active so
    # Firestore never fails waiting on unprovisioned composite indexes.
    matched: list[dict] = []
    batch_cursor = cursor_doc
    batch_size = min(max_scan, max(clean_limit * 3, 100))
    scanned = 0
    exhausted = False
    last_scanned_doc = None

    while len(matched) <= clean_limit and scanned < max_scan:
        remaining_budget = max_scan - scanned
        query_limit = min(batch_size, remaining_budget)
        fetch_limit = query_limit + 1
        query = logs_ref.order_by("timestamp", direction=Query.DESCENDING).limit(fetch_limit)
        if batch_cursor is not None:
            query = query.start_after(batch_cursor)
        batch = list(query.stream())
        if not batch:
            exhausted = True
            break
        docs_to_process = batch[:query_limit]
        scanned += len(docs_to_process)
        batch_cursor = docs_to_process[-1]

        for doc in docs_to_process:
            last_scanned_doc = doc
            presented = presenter.present(doc.id, doc.to_dict() or {})
            if _matches_filters(
                presented,
                category=clean_category,
                action=clean_action,
                search=clean_search,
            ):
                matched.append(presented)
                if len(matched) > clean_limit:
                    break

        if len(batch) <= query_limit:
            exhausted = True
            break

    has_more = len(matched) > clean_limit or (not exhausted and scanned >= max_scan)
    page_entries = matched[:clean_limit]
    if len(matched) > clean_limit and page_entries:
        next_cursor = page_entries[-1]["id"]
    elif has_more and last_scanned_doc is not None:
        next_cursor = last_scanned_doc.id
    else:
        next_cursor = None
    return page_entries, {"limit": clean_limit, "has_more": has_more, "next_cursor": next_cursor}
