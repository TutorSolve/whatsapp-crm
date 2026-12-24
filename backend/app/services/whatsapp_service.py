import logging
import os
import requests
from google.cloud import firestore
from app.db.firebase import db
from app.models.customer import Customer
from app.models.conversation import Conversation
from app.models.message import Message
from app.core.config import WHATSAPP_ACCESS_TOKEN, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_BUSINESS_ACCOUNT_ID
from app.core.phone_utils import extract_country_from_phone
from app.core.security import encrypt_phone, decrypt_phone, hash_phone, generate_unique_masked_id
from app.services.search_index import search_index
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)

class ConversationNotFoundError(Exception):
    """Raised when a conversation_id doesn't correspond to an existing conversation."""

class CustomerNotFoundError(Exception):
    """Raised when a conversation's customer record is missing."""

MESSAGE_PREVIEW_LABELS = {
    "TEXT": "Message",
    "IMAGE": "\U0001F4F7 Photo",
    "VIDEO": "\U0001F3A5 Video",
    "AUDIO": "\U0001F3B5 Audio",
    "VOICE": "\U0001F3A4 Voice message",
    "DOCUMENT": "\U0001F4C4 Document",
    "STICKER": "Sticker",
}

def _build_message_preview(text: str | None, message_type: str) -> str:
    """
    The inbox chat list shows this as the one-line summary of a conversation.
    A caption/body always wins; without one, fall back to a WhatsApp-style
    friendly label instead of the raw message_type -- both because a bare
    "[DOCUMENT]" reads as a bug, not a feature, and because an empty string
    makes the chat list wrongly claim "No messages yet" for a real message.
    """
    if text:
        return text[:50]
    return MESSAGE_PREVIEW_LABELS.get(message_type, message_type.title())


def _build_reply_preview(orig_msg: dict, customer_data: dict | None = None) -> dict:
    """Build a PII-safe quoted reply preview for an inbound or outbound message."""
    sender_type = orig_msg.get("sender_type") or "CUSTOMER"
    if sender_type == "CUSTOMER":
        sender_label = (
            (customer_data or {}).get("whatsapp_name")
            or (customer_data or {}).get("masked_id")
            or "Customer"
        )
    elif sender_type == "SYSTEM":
        sender_label = "System"
    else:
        sender_id = orig_msg.get("sender_id")
        if sender_id == "system":
            sender_label = "System"
        else:
            sender_label = "Agent"
            if sender_id:
                try:
                    agent_doc = db.client.collection("users").document(sender_id).get()
                    if agent_doc.exists:
                        sender_label = (agent_doc.to_dict() or {}).get("full_name") or "Agent"
                except Exception:
                    logger.warning("Failed to resolve agent name for sender_id %s in reply preview", sender_id, exc_info=True)

    msg_type = (orig_msg.get("message_type") or "TEXT").upper()
    text_body = (orig_msg.get("text_body") or "").strip()
    if text_body:
        text_snippet = text_body[:120]
    elif orig_msg.get("media_filename"):
        text_snippet = f"{MESSAGE_PREVIEW_LABELS.get(msg_type, msg_type.title())}: {orig_msg['media_filename']}"[:120]
    else:
        text_snippet = MESSAGE_PREVIEW_LABELS.get(msg_type, msg_type.title())

    return {
        "sender_label": sender_label,
        "message_type": msg_type,
        "text_snippet": text_snippet,
    }


def _resolve_outbound_reply_target(
    conversation_id: str,
    reply_to_message_id: str | None,
    customer_data: dict | None = None,
) -> tuple[dict | None, str | None, str | None]:
    """Validate an outbound reply target and return (reply_to_preview, target_wamid, error)."""
    if not reply_to_message_id:
        return None, None, None

    target_doc = db.client.collection("messages").document(reply_to_message_id).get()
    if not target_doc.exists:
        return None, None, "Quoted message not found in this conversation"

    target_msg = target_doc.to_dict() or {}
    if target_msg.get("conversation_id") != conversation_id:
        return None, None, "Quoted message not found in this conversation"

    if target_msg.get("sender_type") == "INTERNAL_NOTE":
        return None, None, "Cannot reply to an internal note on WhatsApp"

    preview = _build_reply_preview(target_msg, customer_data)
    return preview, target_msg.get("meta_message_id"), None

SUPPORTED_MEDIA_MIME_TYPES = {
    # Documents & Office (Whitelisted by Meta WhatsApp Cloud API)
    '.pdf': 'application/pdf',
    '.doc': 'application/msword',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.xls': 'application/vnd.ms-excel',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    '.csv': 'text/plain',  # Meta rejects 'text/csv' with (#100). Plain text MIME delivers CSV cleanly with original filename
    '.ppt': 'application/vnd.ms-powerpoint',
    '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    '.txt': 'text/plain',
    '.rtf': 'text/plain',
    # Images
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.png': 'image/png',
    '.webp': 'image/webp',
    # Audio
    '.mp3': 'audio/mpeg',
    '.m4a': 'audio/mp4',
    '.aac': 'audio/aac',
    '.amr': 'audio/amr',
    '.ogg': 'audio/ogg',
    '.opus': 'audio/opus',
    # Video
    '.mp4': 'video/mp4',
    '.3gp': 'video/3gpp',
}

FORBIDDEN_FILE_EXTENSIONS = {
    '.exe', '.apk', '.bat', '.cmd', '.msi', '.dmg', '.sh', '.vbs', '.bin', '.com', '.scr', '.pif'
}

ARCHIVE_FILE_EXTENSIONS = {
    '.zip', '.rar', '.7z', '.tar', '.gz', '.bz2', '.7zip', '.tgz', '.xz', '.z'
}

MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024       # 5 MB (Meta limit)
MAX_MEDIA_SIZE_BYTES = 16 * 1024 * 1024      # 16 MB (video / audio)
MAX_DOCUMENT_SIZE_BYTES = 100 * 1024 * 1024  # 100 MB (documents)

def _normalize_media_payload(filename: str, incoming_mime: str | None, file_bytes: bytes) -> tuple[str, str, str | None]:
    """
    Normalizes filename, mime_type, and message type for Meta WhatsApp Cloud API.
    Returns: (canonical_mime_type, msg_type, error_message)
    where msg_type is 'image', 'video', 'audio', or 'document'.
    """
    import os
    ext = os.path.splitext(filename or "")[1].lower()

    if ext in FORBIDDEN_FILE_EXTENSIONS:
        return "", "", "WhatsApp does not permit sending executable files (.exe, .apk) for security. Please share a cloud link instead."

    if ext in ARCHIVE_FILE_EXTENSIONS or (incoming_mime and any(k in incoming_mime for k in ('zip', 'compressed', 'archive', 'tar', 'x-gzip', 'x-7z'))):
        return "", "", "WhatsApp Cloud API does not support sending .zip or archive files. Please share files individually (.pdf, .docx, .xlsx, .pptx) or send a Google Drive / OneDrive cloud link."

    mime = (incoming_mime or "").strip().lower()
    if mime in ("image/jpg", "image/pjpeg"):
        mime = "image/jpeg"

    if ext in SUPPORTED_MEDIA_MIME_TYPES:
        canonical_mime = SUPPORTED_MEDIA_MIME_TYPES[ext]
    elif mime and mime != "application/octet-stream":
        canonical_mime = mime
    else:
        canonical_mime = "application/octet-stream"

    if canonical_mime.startswith("image/"):
        msg_type = "image"
        if canonical_mime not in ("image/jpeg", "image/png"):
            return "", "", "WhatsApp only supports JPEG (.jpg, .jpeg) and PNG (.png) images."
        if len(file_bytes) > MAX_IMAGE_SIZE_BYTES:
            size_mb = round(len(file_bytes) / (1024 * 1024), 1)
            return "", "", f"Images on WhatsApp cannot exceed 5MB. This file is {size_mb}MB. Please compress it or send as a document."
    elif canonical_mime.startswith("video/"):
        msg_type = "video"
        if len(file_bytes) > MAX_MEDIA_SIZE_BYTES:
            return "", "", "Videos on WhatsApp cannot exceed 16MB."
    elif canonical_mime.startswith("audio/"):
        msg_type = "audio"
        if len(file_bytes) > MAX_MEDIA_SIZE_BYTES:
            return "", "", "Audio files on WhatsApp cannot exceed 16MB."
    else:
        msg_type = "document"
        if len(file_bytes) > MAX_DOCUMENT_SIZE_BYTES:
            return "", "", "Documents on WhatsApp cannot exceed 100MB."
        if canonical_mime == "application/octet-stream":
            return "", "", f"Unsupported document format '{ext or filename}'. WhatsApp Cloud API supports PDF, Word (.docx, .doc), Excel (.xlsx, .xls), PowerPoint (.pptx, .ppt), and Text (.txt, .csv)."

    return canonical_mime, msg_type, None

DEFAULT_GREETING_MESSAGE = "Hi there! Welcome. An agent will be with you shortly."
BUSINESS_SETTINGS_DOC_ID = "global_config"

def _is_within_business_hours(settings: dict, now: datetime | None = None) -> bool:
    """
    No hours configured means "always open" -- a business that hasn't set
    hours yet shouldn't suddenly go silent outside some arbitrary default window.
    """
    start = settings.get("business_hours_start")
    end = settings.get("business_hours_end")
    if not start or not end:
        return True

    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(settings.get("timezone") or "UTC")
    except Exception:
        tz = timezone.utc

    now_local = (now or datetime.now(timezone.utc)).astimezone(tz)

    try:
        start_h, start_m = (int(p) for p in start.split(":"))
        end_h, end_m = (int(p) for p in end.split(":"))
    except (ValueError, AttributeError):
        return True

    start_minutes = start_h * 60 + start_m
    end_minutes = end_h * 60 + end_m
    now_minutes = now_local.hour * 60 + now_local.minute

    if start_minutes <= end_minutes:
        return start_minutes <= now_minutes < end_minutes
    # Overnight window (e.g. 22:00 -> 06:00) wraps past midnight.
    return now_minutes >= start_minutes or now_minutes < end_minutes

def _pick_least_loaded_agent(active_agents: list[dict], all_open_convs: list[dict]) -> str | None:
    """
    Implements a Least Loaded assignment algorithm with Tie Breaking and Fallback.
    1. Filter ONLINE agents.
    2. Compute active chats for each agent based on all_open_convs.
    3. Tie-break using last_assigned_at.
    4. If no ONLINE agents, fallback to BUSY agents where agent_status_reason == 'CAPACITY'.
    """
    if not active_agents:
        return None

    # Count active chats for each agent based on open conversations in the last 24h
    active_counts = {a["id"]: 0 for a in active_agents}
    now = datetime.now(timezone.utc)
    for conv in all_open_convs:
        agent_id = conv.get("assigned_agent_id")
        if agent_id in active_counts:
            last_msg_at = conv.get("last_message_at")
            if last_msg_at:
                if last_msg_at.tzinfo is None:
                    last_msg_at = last_msg_at.replace(tzinfo=timezone.utc)
                if now - last_msg_at < timedelta(hours=24):
                    active_counts[agent_id] += 1

    # Define a sorting key: (active_chats, last_assigned_at)
    def sort_key(agent):
        last_assigned = agent.get("last_assigned_at")
        if last_assigned is None:
            # If never assigned, prioritize them by giving them an ancient timestamp
            last_assigned = datetime.min.replace(tzinfo=timezone.utc)
        elif last_assigned.tzinfo is None:
            last_assigned = last_assigned.replace(tzinfo=timezone.utc)
        return (active_counts[agent["id"]], last_assigned)

    # 1. Try ONLINE agents
    online_agents = [a for a in active_agents if a.get("agent_status") == "ONLINE"]
    if online_agents:
        best_agent = min(online_agents, key=sort_key)
        return best_agent["id"]

    # 2. Fallback to BUSY agents (only if blocked by CAPACITY)
    busy_agents = [a for a in active_agents if a.get("agent_status") == "BUSY" and a.get("agent_status_reason") == "CAPACITY"]
    if busy_agents:
        best_agent = min(busy_agents, key=sort_key)
        return best_agent["id"]

    # 3. No one available
    return None

# Meta's status webhooks don't guarantee delivery order, so a status can only
# move a message forward through this progression -- a late "delivered" must
# never overwrite an already-recorded "read". FAILED is terminal and applies
# unconditionally regardless of rank.
STATUS_RANK = {"SENT": 1, "DELIVERED": 2, "READ": 3}
META_STATUS_TO_DELIVERY_STATUS = {
    "sent": "SENT",
    "delivered": "DELIVERED",
    "read": "READ",
    "failed": "FAILED",
}

def _extract_meta_error(e: requests.exceptions.RequestException) -> str:
    status = getattr(e.response, "status_code", 500)
    if e.response is not None:
        try:
            err_json = e.response.json()
            if isinstance(err_json, dict) and "error" in err_json and "message" in err_json["error"]:
                raw_msg = err_json['error']['message']
                if "Param file must be a file with one of the following types" in raw_msg:
                    return "This file format is not supported by Meta's WhatsApp Cloud API. Please send as PDF, Office document (.docx, .xlsx, .pptx), text file, or share a cloud link."
                return f"{raw_msg} (HTTP {status})"
        except Exception:
            pass
    return f"Meta API returned HTTP {status}"

class WhatsAppService:
    @staticmethod
    def process_status_update(meta_message_id: str, status: str) -> None:
        normalized_status = (status or "").lower().strip()
        new_delivery_status = META_STATUS_TO_DELIVERY_STATUS.get(normalized_status)
        if not new_delivery_status:
            logger.info("Ignoring unknown Meta status: %s for meta_message_id %s", status, meta_message_id)
            return

        matches = list(
            db.client.collection("messages")
            .where("meta_message_id", "==", meta_message_id)
            .limit(1)
            .stream()
        )
        if not matches:
            logger.info("No message found for meta_message_id %s (status: %s)", meta_message_id, status)
            return

        msg_doc = matches[0]
        msg_data = msg_doc.to_dict()
        current_delivery_status = msg_data.get("delivery_status")

        if new_delivery_status != "FAILED":
            current_rank = STATUS_RANK.get(current_delivery_status, 0)
            new_rank = STATUS_RANK.get(new_delivery_status, 0)
            if new_rank <= current_rank:
                return

        db.client.collection("messages").document(msg_doc.id).update({"delivery_status": new_delivery_status})

        from app.core.socket_events import socketio
        conversation_id = msg_data.get("conversation_id")
        socketio.emit('message_status_updated', {
            'conversation_id': conversation_id,
            'message_id': msg_doc.id,
            'delivery_status': new_delivery_status
        })
        logger.info("Updated message %s (%s) status to %s", msg_doc.id, meta_message_id, new_delivery_status)

        # When a message is marked as READ, cascade READ status to any prior outbound messages in that conversation
        if new_delivery_status == "READ" and conversation_id:
            target_ts = msg_data.get("timestamp")
            target_str = target_ts.isoformat() if hasattr(target_ts, "isoformat") else str(target_ts or "")
            conv_messages = list(
                db.client.collection("messages")
                .where("conversation_id", "==", conversation_id)
                .stream()
            )
            for doc in conv_messages:
                if doc.id == msg_doc.id:
                    continue
                d = doc.to_dict()
                if d.get("direction") == "OUTBOUND" and d.get("delivery_status") in ["SENT", "DELIVERED"]:
                    doc_ts = d.get("timestamp")
                    doc_str = doc_ts.isoformat() if hasattr(doc_ts, "isoformat") else str(doc_ts or "")
                    if not target_str or not doc_str or doc_str <= target_str:
                        db.client.collection("messages").document(doc.id).update({"delivery_status": "READ"})
                        socketio.emit('message_status_updated', {
                            'conversation_id': conversation_id,
                            'message_id': doc.id,
                            'delivery_status': 'READ'
                        })
                        logger.info("Cascaded READ status to prior message %s in conversation %s", doc.id, conversation_id)

    @staticmethod
    def process_incoming_message(
        phone: str, name: str, text: str | None, meta_message_id: str | None = None,
        media_id: str | None = None, mime_type: str | None = None, msg_type: str = 'text',
        filename: str | None = None, reply_to_meta_message_id: str | None = None,
        order_details: dict | None = None
    ) -> None:
        if not phone or not isinstance(phone, str) or not phone.strip():
            raise ValueError("Phone number is required")

        messages_ref = db.client.collection("messages")
        if meta_message_id:
            # Atomic lock via Firestore document creation: prevents duplicate concurrent processing
            lock_ref = db.client.collection("processed_webhooks").document(meta_message_id)
            if hasattr(lock_ref, "create"):
                try:
                    lock_ref.create({"processed_at": datetime.now(timezone.utc)})
                except Exception:
                    logger.info("Ignoring duplicate webhook for meta_message_id %s", meta_message_id)
                    return
            else:
                # Fallback for mock environments (e.g. mockfirestore)
                if lock_ref.get().exists:
                    return
                lock_ref.set({"processed_at": datetime.now(timezone.utc)})

            existing = list(messages_ref.where("meta_message_id", "==", meta_message_id).limit(1).stream())
            if existing:
                return

        customers_ref = db.client.collection("customers")
        convs_ref = db.client.collection("conversations")
        routing_state_ref = db.client.collection("business_settings").document("routing_state")
        business_settings_ref = db.client.collection("business_settings").document(BUSINESS_SETTINGS_DOC_ID)

        phone_hash_val = hash_phone(phone)
        customer_ref = customers_ref.document(phone_hash_val)

        @firestore.transactional
        def get_or_create_customer_and_conversation(transaction):
            # --- Reads first: Firestore transactions require every read to
            # happen before any write, so nothing below this block may write. ---
            customer_snapshot = next(transaction.get(customer_ref))
            customer_exists = customer_snapshot.exists
            existing_cust_data = customer_snapshot.to_dict() if customer_exists else {}

            if customer_exists and existing_cust_data.get("is_blocked"):
                return None, False, None, None, None, None, None

            query = convs_ref.where("customer_id", "==", phone_hash_val).limit(1)
            results = list(query.stream(transaction=transaction))
            if results and results[0].to_dict().get("status") == "BLOCKED":
                return None, False, None, None, None, None, None

            new_masked_id = None
            if not customer_exists:
                new_masked_id = generate_unique_masked_id(customers_ref, transaction=transaction)

            active_agents = []
            all_open_convs = []
            round_robin_enabled = True
            if not results:
                # Fetch all ACTIVE agents (exclude Managers)
                active_agents = [
                    doc.to_dict() | {"id": doc.id} for doc in 
                    db.client.collection("users")
                    .where("system_status", "==", "ACTIVE")
                    .where("role", "==", "AGENT")
                    .stream(transaction=transaction)
                ]
                
                settings_snapshot = next(transaction.get(business_settings_ref))
                if settings_snapshot.exists:
                    round_robin_enabled = settings_snapshot.to_dict().get("round_robin_enabled", True)
                
                if round_robin_enabled and active_agents:
                    all_open_convs = [
                        doc.to_dict() for doc in 
                        db.client.collection("conversations")
                        .where("status", "in", ["OPEN", "PENDING"])
                        .stream(transaction=transaction)
                    ]

            # --- Pure decision-making over the data we already read. ---
            is_new_window = False
            needs_reopen = False
            conv_id = None
            if results:
                conv_doc = results[0]
                conv_id = conv_doc.id
                conv_data = conv_doc.to_dict()
                expires_at = conv_data.get("whatsapp_window_expires_at")

                if not expires_at:
                    is_new_window = True
                else:
                    if expires_at.tzinfo is None:
                        expires_at = expires_at.replace(tzinfo=timezone.utc)
                    if datetime.now(timezone.utc) > expires_at:
                        is_new_window = True

                if conv_data.get("status") == "PENDING":
                    needs_reopen = True
                resolved_assigned_agent_id = conv_data.get("assigned_agent_id")
            else:
                is_new_window = True
                resolved_assigned_agent_id = None

            # --- Writes last. ---
            if not customer_exists:
                resolved_masked_id = new_masked_id
                resolved_name = name
                resolved_country_code, resolved_country_name = extract_country_from_phone(phone)
                transaction.set(customer_ref, Customer(
                    id=phone_hash_val,
                    phone_hash=phone_hash_val,
                    real_phone_number_encrypted=encrypt_phone(phone),
                    whatsapp_name=name,
                    masked_id=resolved_masked_id,
                    country_code=resolved_country_code,
                    country_name=resolved_country_name,
                ).to_dict())
            else:
                resolved_masked_id = existing_cust_data.get("masked_id")
                resolved_name = existing_cust_data.get("whatsapp_name")
                resolved_country_code = existing_cust_data.get("country_code")
                resolved_country_name = existing_cust_data.get("country_name")
                updates = {}
                if name and name != "Customer" and name != resolved_name:
                    resolved_name = name
                    updates["whatsapp_name"] = name
                if not resolved_country_name or not resolved_country_code:
                    resolved_country_code, resolved_country_name = extract_country_from_phone(phone)
                    updates["country_code"] = resolved_country_code
                    updates["country_name"] = resolved_country_name
                if updates:
                    updates["updated_at"] = datetime.now(timezone.utc)
                    transaction.update(customer_ref, updates)

            if not results:
                assigned_agent_id = None
                if round_robin_enabled:
                    assigned_agent_id = _pick_least_loaded_agent(active_agents, all_open_convs)
                resolved_assigned_agent_id = assigned_agent_id
                conversation = Conversation(
                    customer_id=phone_hash_val,
                    status="OPEN",
                    assigned_agent_id=assigned_agent_id
                )
                conv_id = conversation.id
                transaction.set(convs_ref.document(conv_id), conversation.to_dict())
                if assigned_agent_id:
                    # Update the agent's last_assigned_at timestamp
                    agent_ref = db.client.collection("users").document(assigned_agent_id)
                    transaction.update(agent_ref, {"last_assigned_at": datetime.now(timezone.utc)})
            elif needs_reopen:
                transaction.update(convs_ref.document(conv_id), {"status": "OPEN"})

            return conv_id, is_new_window, resolved_masked_id, resolved_name, resolved_country_code, resolved_country_name, resolved_assigned_agent_id

        transaction = db.client.transaction()
        conversation_id, is_new_window, resolved_masked_id, resolved_name, resolved_country_code, resolved_country_name, resolved_assigned_agent_id = get_or_create_customer_and_conversation(transaction)
        if not conversation_id:
            logger.info("Dropping incoming message from blocked customer %s", phone_hash_val)
            return

        search_index.upsert(phone_hash_val, resolved_masked_id, resolved_name)

        reply_to_message_id = None
        reply_to_preview = None
        if reply_to_meta_message_id:
            try:
                matched = list(
                    messages_ref
                    .where("meta_message_id", "==", reply_to_meta_message_id)
                    .limit(1)
                    .stream()
                )
                if matched and (matched[0].to_dict() or {}).get("conversation_id") == conversation_id:
                    orig_doc = matched[0]
                    reply_to_message_id = orig_doc.id
                    reply_to_preview = _build_reply_preview(
                        orig_doc.to_dict() or {},
                        {"whatsapp_name": resolved_name, "masked_id": resolved_masked_id},
                    )
                else:
                    reply_to_preview = {
                        "sender_label": "Message",
                        "message_type": "TEXT",
                        "text_snippet": "Original message unavailable",
                    }
            except Exception:
                # Best-effort quote resolution: never drop an inbound customer message
                # after processed_webhooks has already locked its meta_message_id.
                logger.exception("Failed to resolve inbound reply context %s", reply_to_meta_message_id)
                reply_to_message_id = None
                reply_to_preview = {
                    "sender_label": "Message",
                    "message_type": "TEXT",
                    "text_snippet": "Original message unavailable",
                }

        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(hours=24)
        message_type = msg_type.upper()
        media_url = f"/api/media/{media_id}" if media_id else None

        message = Message(
            conversation_id=conversation_id,
            meta_message_id=meta_message_id,
            sender_type="CUSTOMER",
            message_type=message_type,
            text_body=text,
            media_url=media_url,
            media_mime_type=mime_type,
            media_filename=filename,
            reply_to_message_id=reply_to_message_id,
            reply_to_preview=reply_to_preview,
            order_details=order_details,
            direction="INBOUND",
            delivery_status="DELIVERED"
        )
        messages_ref.document(message.id).set(message.to_dict())

        preview = _build_message_preview(text, message_type)
        convs_ref.document(conversation_id).update({
            "last_message_preview": preview,
            "unread_count": firestore.Increment(1),
            "last_message_at": now,
            "last_customer_message_at": now,
            "whatsapp_window_expires_at": expires_at
        })

        from app.core.socket_events import socketio
        socketio.emit('conversation_updated', {
            'conversation_id': conversation_id,
            'whatsapp_window_expires_at': expires_at.isoformat(),
            'country_code': resolved_country_code,
            'country_name': resolved_country_name,
        })

        socketio.emit('new_message', {
            'conversation_id': conversation_id,
            'message': {
                'id': message.id,
                'text_body': message.text_body,
                'media_url': media_url,
                'media_mime_type': mime_type,
                'media_filename': filename,
                'reply_to_message_id': reply_to_message_id,
                'reply_to_preview': reply_to_preview,
                'order_details': order_details,
                'direction': 'INBOUND',
                'sender_type': 'CUSTOMER',
                'message_type': message_type,
                'timestamp': now.isoformat(),
                'preview': preview
            }
        })

        try:
            from app.services.fcm_service import FcmService
            FcmService.notify_incoming_message(
                conversation_id=conversation_id,
                assigned_agent_id=resolved_assigned_agent_id,
                masked_id=resolved_masked_id or "",
                preview=preview,
                whatsapp_name=resolved_name,
                message_type=message_type,
                media_url=media_url,
            )
        except Exception as exc:
            logger.warning("Incoming message FCM push skipped: %s", exc)

        # Auto-read heuristic: A customer reply implies they have seen/read prior outbound messages
        conv_messages = list(
            messages_ref
            .where("conversation_id", "==", conversation_id)
            .stream()
        )
        for doc in conv_messages:
            d = doc.to_dict()
            if d.get("direction") == "OUTBOUND" and d.get("delivery_status") in ["SENT", "DELIVERED"]:
                messages_ref.document(doc.id).update({"delivery_status": "READ"})
                socketio.emit('message_status_updated', {
                    'conversation_id': conversation_id,
                    'message_id': doc.id,
                    'delivery_status': 'READ'
                })
                logger.info("Auto-read outbound message %s on customer reply in conversation %s", doc.id, conversation_id)
        
        # Trigger greeting automation if this is a new window
        if is_new_window:
            settings_doc = business_settings_ref.get()
            settings = settings_doc.to_dict() if settings_doc.exists else {}

            if _is_within_business_hours(settings):
                greeting = settings.get("first_greeting_message") or DEFAULT_GREETING_MESSAGE
                WhatsAppService.send_message(conversation_id, greeting, sender_id="system")
            else:
                out_of_office = settings.get("out_of_office_message")
                if out_of_office:
                    WhatsAppService.send_message(conversation_id, out_of_office, sender_id="system")

    @staticmethod
    def send_message(conversation_id: str, text: str, sender_id: str | None = None, reply_to_message_id: str | None = None) -> tuple[bool, str | None]:
        convs_ref = db.client.collection("conversations")
        conv_doc = convs_ref.document(conversation_id).get()

        if not conv_doc.exists:
            raise ConversationNotFoundError("Conversation not found")

        conv_data = conv_doc.to_dict()
        if conv_data.get("status") == "BLOCKED" or conv_data.get("is_blocked"):
            return False, "Cannot send message: customer is blocked. Please unblock first."

        customer_id = conv_data.get("customer_id")

        cust_doc = db.client.collection("customers").document(customer_id).get()
        if not cust_doc.exists:
            raise CustomerNotFoundError("Customer not found")

        cust_data = cust_doc.to_dict()
        if cust_data.get("is_blocked"):
            return False, "Cannot send message: customer is blocked. Please unblock first."

        reply_to_preview, target_wamid, reply_err = _resolve_outbound_reply_target(
            conversation_id, reply_to_message_id, cust_data
        )
        if reply_err:
            return False, reply_err

        try:
            to_phone = decrypt_phone(cust_data.get("real_phone_number_encrypted"))
        except ValueError as e:
            return False, str(e)

        url = f"https://graph.facebook.com/v25.0/{WHATSAPP_PHONE_NUMBER_ID}/messages"
        headers = {
            "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
            "Content-Type": "application/json"
        }
        payload = {
            "messaging_product": "whatsapp",
            "to": to_phone,
            "type": "text",
            "text": {"body": text}
        }
        if target_wamid:
            payload["context"] = {"message_id": target_wamid}
        if WHATSAPP_BUSINESS_ACCOUNT_ID and WHATSAPP_BUSINESS_ACCOUNT_ID != "dummy_waba_id":
            payload["messaging_account_id"] = WHATSAPP_BUSINESS_ACCOUNT_ID

        try:
            response = requests.post(url, headers=headers, json=payload, timeout=10)
            response.raise_for_status()

            outbound_msg = Message(
                conversation_id=conversation_id,
                sender_type="AGENT",
                sender_id=sender_id,
                message_type="TEXT",
                text_body=text,
                reply_to_message_id=reply_to_message_id if reply_to_preview else None,
                reply_to_preview=reply_to_preview,
                direction="OUTBOUND",
                delivery_status="SENT"
            )
            meta_msg_id = response.json().get("messages", [{}])[0].get("id")
            if meta_msg_id:
                outbound_msg.meta_message_id = meta_msg_id

            db.client.collection("messages").document(outbound_msg.id).set(outbound_msg.to_dict())

            now = datetime.now(timezone.utc)
            preview = _build_message_preview(text, "TEXT")
            convs_ref.document(conversation_id).update({
                "last_message_preview": preview,
                "last_message_at": now
            })

            from app.core.socket_events import socketio
            socketio.emit('new_message', {
                'conversation_id': conversation_id,
                'message': {
                    'id': outbound_msg.id,
                    'text_body': text,
                    'reply_to_message_id': outbound_msg.reply_to_message_id,
                    'reply_to_preview': reply_to_preview,
                    'direction': 'OUTBOUND',
                    'sender_type': 'AGENT',
                    'delivery_status': 'SENT',
                    'timestamp': now.isoformat(),
                    'preview': preview
                }
            })

            return outbound_msg.to_dict(), None

        except requests.exceptions.RequestException as e:
            status = getattr(e.response, "status_code", 500)
            body = getattr(e.response, "text", "")
            logger.warning("Meta API request failed with HTTP %s: %s", status, body)
            err_msg = _extract_meta_error(e)
            return False, f"Failed to send message: {err_msg}"

    @staticmethod
    def send_media_message(
        conversation_id: str, file_bytes: bytes, mime_type: str, filename: str, text: str,
        sender_id: str | None = None, reply_to_message_id: str | None = None
    ) -> tuple[bool, str | None]:
        convs_ref = db.client.collection("conversations")
        conv_doc = convs_ref.document(conversation_id).get()

        if not conv_doc.exists:
            raise ConversationNotFoundError("Conversation not found")

        conv_data = conv_doc.to_dict()
        if conv_data.get("status") == "BLOCKED" or conv_data.get("is_blocked"):
            return False, "Cannot send message: customer is blocked. Please unblock first."

        customer_id = conv_data.get("customer_id")
        cust_doc = db.client.collection("customers").document(customer_id).get()
        if not cust_doc.exists:
            raise CustomerNotFoundError("Customer not found")

        cust_data = cust_doc.to_dict()
        if cust_data.get("is_blocked"):
            return False, "Cannot send message: customer is blocked. Please unblock first."

        reply_to_preview, target_wamid, reply_err = _resolve_outbound_reply_target(
            conversation_id, reply_to_message_id, cust_data
        )
        if reply_err:
            return False, reply_err

        try:
            to_phone = decrypt_phone(cust_data.get("real_phone_number_encrypted"))
        except ValueError as e:
            return False, str(e)

        # Step 0a: Cloud-host .zip / .exe files and deliver a download link via Meta text API
        from app.services.hosted_media_service import HostedMediaService, is_hosted_archive
        if is_hosted_archive(filename):
            if len(file_bytes) > MAX_DOCUMENT_SIZE_BYTES:
                return False, "Hosted files cannot exceed 100MB."
            hosted = HostedMediaService.save_hosted_file(file_bytes, filename, mime_type)
            url_path = hosted["url_path"]
            safe_name = hosted["filename"]
            resolved_mime = hosted["mime_type"]

            base_url = (os.environ.get("PUBLIC_API_BASE_URL") or "").strip().rstrip("/")
            if not base_url:
                try:
                    from flask import has_request_context, request as flask_request
                    if has_request_context():
                        base_url = flask_request.url_root.rstrip("/")
                except Exception:
                    base_url = ""
            download_url = f"{base_url}{url_path}" if base_url else url_path
            link_text = f"{text}\n\nDownload {safe_name}: {download_url}" if text else f"Download {safe_name}: {download_url}"

            send_url = f"https://graph.facebook.com/v25.0/{WHATSAPP_PHONE_NUMBER_ID}/messages"
            json_headers = {
                "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
                "Content-Type": "application/json",
            }
            payload = {
                "messaging_product": "whatsapp",
                "to": to_phone,
                "type": "text",
                "text": {"body": link_text, "preview_url": False},
            }
            if target_wamid:
                payload["context"] = {"message_id": target_wamid}
            if WHATSAPP_BUSINESS_ACCOUNT_ID and WHATSAPP_BUSINESS_ACCOUNT_ID != "dummy_waba_id":
                payload["messaging_account_id"] = WHATSAPP_BUSINESS_ACCOUNT_ID

            try:
                send_resp = requests.post(send_url, headers=json_headers, json=payload, timeout=10)
                send_resp.raise_for_status()
            except requests.exceptions.RequestException as e:
                err_msg = _extract_meta_error(e)
                return False, f"Failed to send hosted file link: {err_msg}"

            outbound_msg = Message(
                conversation_id=conversation_id,
                sender_type="AGENT",
                sender_id=sender_id,
                message_type="DOCUMENT",
                text_body=link_text,
                media_url=url_path,
                media_mime_type=resolved_mime,
                media_filename=safe_name,
                reply_to_message_id=reply_to_message_id if reply_to_preview else None,
                reply_to_preview=reply_to_preview,
                direction="OUTBOUND",
                delivery_status="SENT",
            )
            meta_msg_id = send_resp.json().get("messages", [{}])[0].get("id")
            if meta_msg_id:
                outbound_msg.meta_message_id = meta_msg_id

            db.client.collection("messages").document(outbound_msg.id).set(outbound_msg.to_dict())

            now = datetime.now(timezone.utc)
            preview = _build_message_preview(safe_name, "DOCUMENT")
            convs_ref.document(conversation_id).update({
                "last_message_preview": preview,
                "last_message_at": now,
            })

            from app.core.socket_events import socketio
            socketio.emit('new_message', {
                'conversation_id': conversation_id,
                'message': {
                    'id': outbound_msg.id,
                    'text_body': link_text,
                    'media_url': url_path,
                    'media_mime_type': resolved_mime,
                    'media_filename': safe_name,
                    'reply_to_message_id': outbound_msg.reply_to_message_id,
                    'reply_to_preview': reply_to_preview,
                    'direction': 'OUTBOUND',
                    'sender_type': 'AGENT',
                    'message_type': 'DOCUMENT',
                    'delivery_status': 'SENT',
                    'timestamp': now.isoformat(),
                    'preview': preview,
                },
            })
            return outbound_msg.to_dict(), None

        # Step 0: Validate & normalize media
        canonical_mime, msg_type, norm_err = _normalize_media_payload(filename, mime_type, file_bytes)
        if norm_err:
            return False, norm_err

        # Step 1: Upload media to Meta
        upload_url = f"https://graph.facebook.com/v25.0/{WHATSAPP_PHONE_NUMBER_ID}/media"
        headers = {"Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}"}
        
        files = {
            "file": (filename, file_bytes, canonical_mime)
        }
        data = {
            "messaging_product": "whatsapp",
            "type": canonical_mime
        }

        try:
            upload_resp = requests.post(upload_url, headers=headers, data=data, files=files, timeout=30)
            upload_resp.raise_for_status()
            media_id = upload_resp.json().get("id")
        except requests.exceptions.RequestException as e:
            status = getattr(e.response, "status_code", 500)
            body = getattr(e.response, "text", "")
            logger.warning("Meta media upload failed with HTTP %s: %s", status, body)
            err_msg = _extract_meta_error(e)
            return False, f"Failed to upload media: {err_msg}"

        # Step 2: Send message with media id
        send_url = f"https://graph.facebook.com/v25.0/{WHATSAPP_PHONE_NUMBER_ID}/messages"
        json_headers = {
            "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
            "Content-Type": "application/json"
        }
        
        media_payload = {"id": media_id}
        if text:
            if msg_type == "document":
                media_payload["filename"] = filename
                media_payload["caption"] = text
            else:
                media_payload["caption"] = text
        elif msg_type == "document":
            media_payload["filename"] = filename

        payload = {
            "messaging_product": "whatsapp",
            "to": to_phone,
            "type": msg_type,
            msg_type: media_payload
        }
        if target_wamid:
            payload["context"] = {"message_id": target_wamid}
        if WHATSAPP_BUSINESS_ACCOUNT_ID and WHATSAPP_BUSINESS_ACCOUNT_ID != "dummy_waba_id":
            payload["messaging_account_id"] = WHATSAPP_BUSINESS_ACCOUNT_ID

        try:
            send_resp = requests.post(send_url, headers=json_headers, json=payload, timeout=10)
            send_resp.raise_for_status()

            media_url = f"/api/media/{media_id}"
            outbound_msg = Message(
                conversation_id=conversation_id,
                sender_type="AGENT",
                sender_id=sender_id,
                message_type=msg_type.upper(),
                text_body=text,
                media_url=media_url,
                media_mime_type=canonical_mime,
                media_filename=filename,
                reply_to_message_id=reply_to_message_id if reply_to_preview else None,
                reply_to_preview=reply_to_preview,
                direction="OUTBOUND",
                delivery_status="SENT"
            )
            meta_msg_id = send_resp.json().get("messages", [{}])[0].get("id")
            if meta_msg_id:
                outbound_msg.meta_message_id = meta_msg_id

            db.client.collection("messages").document(outbound_msg.id).set(outbound_msg.to_dict())

            now = datetime.now(timezone.utc)
            preview = _build_message_preview(text, msg_type.upper())
            convs_ref.document(conversation_id).update({
                "last_message_preview": preview,
                "last_message_at": now
            })

            from app.core.socket_events import socketio
            socketio.emit('new_message', {
                'conversation_id': conversation_id,
                'message': {
                    'id': outbound_msg.id,
                    'text_body': text,
                    'media_url': media_url,
                    'media_mime_type': canonical_mime,
                    'media_filename': filename,
                    'reply_to_message_id': outbound_msg.reply_to_message_id,
                    'reply_to_preview': reply_to_preview,
                    'direction': 'OUTBOUND',
                    'sender_type': 'AGENT',
                    'message_type': msg_type.upper(),
                    'delivery_status': 'SENT',
                    'timestamp': now.isoformat(),
                    'preview': preview
                }
            })

            return outbound_msg.to_dict(), None

        except requests.exceptions.RequestException as e:
            status = getattr(e.response, "status_code", 500)
            body = getattr(e.response, "text", "")
            logger.warning("Meta API request failed with HTTP %s: %s", status, body)
            err_msg = _extract_meta_error(e)
            return False, f"Failed to send message: {err_msg}"

    @staticmethod
    def send_template_message(conversation_id: str, template_name: str, language_code: str = "en_US", sender_id: str | None = None, parameters: list[str] | None = None) -> tuple[bool, str | None]:
        convs_ref = db.client.collection("conversations")
        conv_doc = convs_ref.document(conversation_id).get()

        if not conv_doc.exists:
            raise ConversationNotFoundError("Conversation not found")

        conv_data = conv_doc.to_dict()
        if conv_data.get("status") == "BLOCKED" or conv_data.get("is_blocked"):
            return False, "Cannot send message: customer is blocked. Please unblock first."

        customer_id = conv_data.get("customer_id")
        cust_doc = db.client.collection("customers").document(customer_id).get()
        if not cust_doc.exists:
            raise CustomerNotFoundError("Customer not found")

        cust_data = cust_doc.to_dict()
        if cust_data.get("is_blocked"):
            return False, "Cannot send message: customer is blocked. Please unblock first."

        try:
            to_phone = decrypt_phone(cust_doc.to_dict().get("real_phone_number_encrypted"))
        except ValueError as e:
            return False, str(e)

        # If language_code is defaulted or unspecified, check meta_templates for the registered language
        if not language_code or language_code == "en_US":
            try:
                tmpl_docs = list(db.client.collection("meta_templates")
                                .where("template_name", "==", template_name)
                                .limit(1).stream())
                if tmpl_docs:
                    registered_lang = tmpl_docs[0].to_dict().get("language_code")
                    if registered_lang:
                        language_code = registered_lang
            except Exception:
                pass

        url = f"https://graph.facebook.com/v25.0/{WHATSAPP_PHONE_NUMBER_ID}/messages"
        headers = {
            "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
            "Content-Type": "application/json"
        }
        
        payload = {
            "messaging_product": "whatsapp",
            "to": to_phone,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {
                    "code": language_code
                }
            }
        }
        if WHATSAPP_BUSINESS_ACCOUNT_ID and WHATSAPP_BUSINESS_ACCOUNT_ID != "dummy_waba_id":
            payload["messaging_account_id"] = WHATSAPP_BUSINESS_ACCOUNT_ID
        
        if parameters:
            payload["template"]["components"] = [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": str(val)} for val in parameters]
                }
            ]

        try:
            response = requests.post(url, headers=headers, json=payload, timeout=10)
            # Automatic fallback retry if language translation is missing (#132001)
            if not response.ok:
                try:
                    err_json = response.json().get("error", {})
                    if err_json.get("code") == 132001:
                        fallback_lang = "en" if language_code == "en_US" else ("en_US" if language_code == "en" else None)
                        if fallback_lang:
                            logger.info("Template %s translation missing for %s. Retrying with fallback %s...", template_name, language_code, fallback_lang)
                            payload["template"]["language"]["code"] = fallback_lang
                            fallback_res = requests.post(url, headers=headers, json=payload, timeout=10)
                            if fallback_res.ok:
                                response = fallback_res
                except Exception:
                    pass
            response.raise_for_status()

            # Resolve actual human body text from Firestore meta_templates
            resolved_text = f"[Template: {template_name}]"
            try:
                tmpl_docs = list(db.client.collection("meta_templates")
                                .where("template_name", "==", template_name)
                                .limit(1).stream())
                if tmpl_docs:
                    raw_body = tmpl_docs[0].to_dict().get("body", "")
                    if raw_body:
                        resolved_text = raw_body
                        if parameters:
                            for idx, val in enumerate(parameters):
                                resolved_text = resolved_text.replace(f"{{{{{idx + 1}}}}}", str(val))
            except Exception:
                logger.warning("Could not resolve body for template %s", template_name)

            # Record the sent template with the actual message body
            outbound_msg = Message(
                conversation_id=conversation_id,
                sender_type="AGENT",
                sender_id=sender_id,
                message_type="TEMPLATE",
                text_body=resolved_text,
                direction="OUTBOUND",
                delivery_status="SENT"
            )
            meta_msg_id = response.json().get("messages", [{}])[0].get("id")
            if meta_msg_id:
                outbound_msg.meta_message_id = meta_msg_id

            db.client.collection("messages").document(outbound_msg.id).set(outbound_msg.to_dict())

            now = datetime.now(timezone.utc)
            preview = resolved_text
            convs_ref.document(conversation_id).update({
                "last_message_preview": preview,
                "last_message_at": now
            })

            from app.core.socket_events import socketio
            socketio.emit('new_message', {
                'conversation_id': conversation_id,
                'message': {
                    'id': outbound_msg.id,
                    'text_body': resolved_text,
                    'direction': 'OUTBOUND',
                    'sender_type': 'AGENT',
                    'message_type': 'TEMPLATE',
                    'delivery_status': 'SENT',
                    'timestamp': now.isoformat(),
                    'preview': preview
                }
            })

            return outbound_msg.to_dict(), None

        except requests.exceptions.RequestException as e:
            status = getattr(e.response, "status_code", 500)
            body = getattr(e.response, "text", "")
            logger.warning("Meta API request failed with HTTP %s: %s", status, body)
            err_msg = _extract_meta_error(e)
            return False, f"Failed to send message: {err_msg}"

    @staticmethod
    def block_customer(conversation_id: str, actor_user_id: str | None = None) -> tuple[bool, str | None]:
        convs_ref = db.client.collection("conversations")
        conv_doc = convs_ref.document(conversation_id).get()
        if not conv_doc.exists:
            raise ConversationNotFoundError("Conversation not found")

        conv_data = conv_doc.to_dict()
        customer_id = conv_data.get("customer_id")
        cust_ref = db.client.collection("customers").document(customer_id)
        cust_doc = cust_ref.get()
        if not cust_doc.exists:
            raise CustomerNotFoundError("Customer not found")

        cust_data = cust_doc.to_dict()

        to_phone = None
        try:
            to_phone = decrypt_phone(cust_data.get("real_phone_number_encrypted"))
        except Exception as e:
            logger.warning("Could not decrypt phone number for block: %s", e)

        # Call Meta Block Users API if configured
        if to_phone and WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID:
            meta_url = f"https://graph.facebook.com/v25.0/{WHATSAPP_PHONE_NUMBER_ID}/block_users"
            headers = {
                "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
                "Content-Type": "application/json"
            }
            payload = {
                "messaging_product": "whatsapp",
                "block_users": [{"user": to_phone}]
            }
            try:
                resp = requests.post(meta_url, headers=headers, json=payload, timeout=10)
                if not resp.ok:
                    logger.warning("Meta block_users returned %s: %s", resp.status_code, resp.text)
            except Exception as e:
                logger.warning("Failed to call Meta block_users API: %s", e)

        now = datetime.now(timezone.utc)
        cust_ref.update({
            "is_blocked": True,
            "blocked_at": now,
            "blocked_by": actor_user_id,
            "updated_at": now
        })
        convs_ref.document(conversation_id).update({
            "status": "BLOCKED",
            "is_blocked": True,
            "updated_at": now
        })

        from app.core.socket_events import socketio
        socketio.emit('conversation_updated', {
            'conversation_id': conversation_id,
            'status': 'BLOCKED',
            'is_blocked': True
        })

        logger.info("Successfully blocked customer %s in conversation %s by %s", customer_id, conversation_id, actor_user_id)
        return True, None

    @staticmethod
    def unblock_customer(conversation_id: str, actor_user_id: str | None = None) -> tuple[bool, str | None]:
        convs_ref = db.client.collection("conversations")
        conv_doc = convs_ref.document(conversation_id).get()
        if not conv_doc.exists:
            raise ConversationNotFoundError("Conversation not found")

        conv_data = conv_doc.to_dict()
        customer_id = conv_data.get("customer_id")
        cust_ref = db.client.collection("customers").document(customer_id)
        cust_doc = cust_ref.get()
        if not cust_doc.exists:
            raise CustomerNotFoundError("Customer not found")

        cust_data = cust_doc.to_dict()

        to_phone = None
        try:
            to_phone = decrypt_phone(cust_data.get("real_phone_number_encrypted"))
        except Exception as e:
            logger.warning("Could not decrypt phone number for unblock: %s", e)

        # Call Meta Unblock API if configured
        if to_phone and WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID:
            meta_url = f"https://graph.facebook.com/v25.0/{WHATSAPP_PHONE_NUMBER_ID}/block_users"
            headers = {
                "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
                "Content-Type": "application/json"
            }
            payload = {
                "messaging_product": "whatsapp",
                "block_users": [{"user": to_phone}]
            }
            try:
                resp = requests.delete(meta_url, headers=headers, json=payload, timeout=10)
                if not resp.ok:
                    logger.warning("Meta unblock returned %s: %s", resp.status_code, resp.text)
            except Exception as e:
                logger.warning("Failed to call Meta unblock API: %s", e)

        now = datetime.now(timezone.utc)
        cust_ref.update({
            "is_blocked": False,
            "blocked_at": None,
            "blocked_by": None,
            "updated_at": now
        })
        convs_ref.document(conversation_id).update({
            "status": "OPEN",
            "is_blocked": False,
            "updated_at": now
        })

        from app.core.socket_events import socketio
        socketio.emit('conversation_updated', {
            'conversation_id': conversation_id,
            'status': 'OPEN',
            'is_blocked': False
        })

        logger.info("Successfully unblocked customer %s in conversation %s by %s", customer_id, conversation_id, actor_user_id)
        return True, None

    @staticmethod
    def mark_conversation_read(conversation_id: str) -> None:
        """Reset CRM unread_count and send a best-effort Meta WhatsApp read receipt."""
        from google.cloud.firestore_v1 import Query

        db.client.collection("conversations").document(conversation_id).update({"unread_count": 0})

        if (
            not WHATSAPP_ACCESS_TOKEN
            or WHATSAPP_ACCESS_TOKEN == "dummy_access_token"
            or not WHATSAPP_PHONE_NUMBER_ID
            or WHATSAPP_PHONE_NUMBER_ID == "dummy_phone_id"
        ):
            return

        try:
            inbound_docs = list(
                db.client.collection("messages")
                .where("conversation_id", "==", conversation_id)
                .where("direction", "==", "INBOUND")
                .order_by("timestamp", direction=Query.DESCENDING)
                .limit(1)
                .stream()
            )
            if not inbound_docs:
                return

            target_wamid = (inbound_docs[0].to_dict() or {}).get("meta_message_id")
            if not target_wamid:
                return

            url = f"https://graph.facebook.com/v25.0/{WHATSAPP_PHONE_NUMBER_ID}/messages"
            headers = {
                "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
                "Content-Type": "application/json",
            }
            payload = {
                "messaging_product": "whatsapp",
                "status": "read",
                "message_id": target_wamid,
            }
            resp = requests.post(url, headers=headers, json=payload, timeout=5)
            resp.raise_for_status()
        except Exception as exc:
            logger.warning("Best-effort Meta mark-read failed for %s: %s", conversation_id, exc)

