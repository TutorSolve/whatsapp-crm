from datetime import datetime, timedelta, timezone
from flask import Blueprint, jsonify, g, request
from app.core.auth_middleware import require_role
from app.core.audit import get_client_ip, log_audit_event
from app.core.message_search import (
    build_message_snippet,
    extract_anchor_token,
    matches_message_query,
)
from app.db.firebase import db
from google.cloud.firestore_v1 import Query
from app.services.search_index import search_index
from app.services.whatsapp_service import WhatsAppService, ConversationNotFoundError, CustomerNotFoundError

bp = Blueprint('conversations', __name__, url_prefix='/api/conversations')

VALID_CONVERSATION_STATUSES = {"OPEN", "PENDING", "RESOLVED", "BLOCKED"}


def _sort_ts_value(dt) -> float:
    if dt is None:
        return 0.0
    if hasattr(dt, "timestamp"):
        return dt.timestamp()
    return 0.0


def _serialize_conversation(conv_doc, agent_name_cache: dict[str, str | None]) -> dict:
    conv = conv_doc.to_dict() or {}
    cust_id = conv.get("customer_id")
    cust_doc = db.client.collection("customers").document(cust_id).get() if cust_id else None
    cust = (cust_doc.to_dict() or {}) if cust_doc and cust_doc.exists else {}

    last_message_at = conv.get("last_message_at")
    expires_at = conv.get("whatsapp_window_expires_at")

    assigned_agent_id = conv.get("assigned_agent_id")
    assigned_agent_name = None
    if assigned_agent_id:
        if assigned_agent_id not in agent_name_cache:
            agent_doc = db.client.collection("users").document(assigned_agent_id).get()
            agent_name_cache[assigned_agent_id] = (agent_doc.to_dict() or {}).get("full_name") if agent_doc.exists else None
        assigned_agent_name = agent_name_cache[assigned_agent_id]

    pinned_message_id = conv.get("pinned_message_id")
    pinned_message_preview = conv.get("pinned_message_preview")
    pinned_expires_at = conv.get("pinned_expires_at")
    if pinned_message_id and pinned_expires_at:
        try:
            exp_dt = pinned_expires_at if hasattr(pinned_expires_at, "tzinfo") else datetime.fromisoformat(str(pinned_expires_at).replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) > exp_dt:
                pinned_message_id = None
                pinned_message_preview = None
                pinned_expires_at = None
        except Exception:
            pass

    return {
        "id": conv.get("id") or conv_doc.id,
        "status": conv.get("status"),
        "tags": conv.get("tags", []),
        "whatsapp_window_expires_at": expires_at.isoformat() if hasattr(expires_at, "isoformat") else str(expires_at) if expires_at else None,
        "unread_count": conv.get("unread_count", 0),
        "last_message_preview": conv.get("last_message_preview"),
        "last_message_at": last_message_at.isoformat() if hasattr(last_message_at, "isoformat") else str(last_message_at) if last_message_at else None,
        "assigned_agent_id": assigned_agent_id,
        "assigned_agent_name": assigned_agent_name,
        "is_blocked": conv.get("is_blocked", False) or conv.get("status") == "BLOCKED",
        "pinned_message_id": pinned_message_id,
        "pinned_message_preview": pinned_message_preview,
        "pinned_expires_at": pinned_expires_at.isoformat() if hasattr(pinned_expires_at, "isoformat") else str(pinned_expires_at) if pinned_expires_at else None,
        "masked_id": cust.get("masked_id"),
        "whatsapp_name": cust.get("whatsapp_name"),
        "country_code": cust.get("country_code"),
        "country_name": cust.get("country_name"),
        "profile_photo_url": cust.get("profile_photo_url"),
    }


def _count_unread_conversations(convs_ref) -> int:
    try:
        return convs_ref.where("unread_count", ">", 0).count().get()[0][0].value
    except Exception:
        return 0


@bp.route('', methods=['GET'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def get_conversations():
    limit = int(request.args.get('limit', 20))
    cursor_id = request.args.get('cursor', None)
    search_query = (request.args.get('search') or '').strip()

    convs_ref = db.client.collection("conversations")

    if search_query:
        search_index.ensure_loaded(db.client)
        ranked_customer_ids = search_index.search(search_query)
        if not ranked_customer_ids:
            return jsonify({
                "status": "success",
                "data": [],
                "has_more": False,
                "total_unread": _count_unread_conversations(convs_ref)
            }), 200

        rank_pos = {cid: idx for idx, cid in enumerate(ranked_customer_ids)}
        matched_docs = []
        # Firestore 'in' filter supports at most 30 values per query
        for i in range(0, len(ranked_customer_ids), 30):
            batch_ids = ranked_customer_ids[i:i + 30]
            matched_docs.extend(convs_ref.where("customer_id", "in", batch_ids).stream())

        matched_docs.sort(
            key=lambda d: (
                rank_pos.get((d.to_dict() or {}).get("customer_id"), 999999),
                -_sort_ts_value((d.to_dict() or {}).get("last_message_at")),
                d.id,
            )
        )
        if cursor_id:
            cursor_idx = next((idx for idx, d in enumerate(matched_docs) if d.id == cursor_id), None)
            if cursor_idx is None:
                docs = []
                has_more = False
            else:
                start_idx = cursor_idx + 1
                docs = matched_docs[start_idx : start_idx + limit]
                has_more = (start_idx + limit) < len(matched_docs)
        else:
            has_more = len(matched_docs) > limit
            docs = matched_docs[:limit]
    else:
        query = convs_ref.order_by("last_message_at", direction=Query.DESCENDING).limit(limit)

        if cursor_id:
            cursor_doc = convs_ref.document(cursor_id).get()
            if cursor_doc.exists:
                query = query.start_after(cursor_doc)

        docs = list(query.stream())
        has_more = len(docs) == limit

    # Round robin means the same few agents repeat across many conversations
    # -- resolve each agent id's name at most once per request rather than on
    # every conversation.
    agent_name_cache: dict[str, str | None] = {}
    conversations = [_serialize_conversation(doc, agent_name_cache) for doc in docs]

    return jsonify({
        "status": "success", 
        "data": conversations, 
        "has_more": has_more,
        "total_unread": _count_unread_conversations(convs_ref)
    }), 200


@bp.route('/<conversation_id>', methods=['GET'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def get_conversation(conversation_id):
    """Fetch a single masked conversation record (used when jumping to older search hits)."""
    conv_doc = db.client.collection("conversations").document(conversation_id).get()
    if not conv_doc.exists:
        return jsonify({"status": "error", "message": "Conversation not found"}), 404

    return jsonify({
        "status": "success",
        "data": _serialize_conversation(conv_doc, {}),
    }), 200

@bp.route('/<conversation_id>/messages', methods=['GET'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def get_messages(conversation_id):
    conv_doc = db.client.collection("conversations").document(conversation_id).get()
    if not conv_doc.exists:
        return jsonify({"status": "error", "message": "Conversation not found"}), 404

    conv_data = conv_doc.to_dict()
    
    msgs_col = db.client.collection("messages")
    around_id = (request.args.get("around") or "").strip()
    meta: dict | None = None
    if around_id:
        try:
            window_limit = min(max(int(request.args.get("limit", 50)), 1), 200)
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "Invalid limit parameter"}), 400

        target_snap = msgs_col.document(around_id).get()
        if not target_snap.exists:
            found = list(msgs_col.where("id", "==", around_id).limit(1).stream())
            target_snap = found[0] if found else None

        target_data = target_snap.to_dict() if target_snap and target_snap.exists else None
        target_ts = target_data.get("timestamp") if target_data and target_data.get("conversation_id") == conversation_id else None

        if target_ts is not None:
            half = window_limit // 2
            after_limit = max(0, window_limit - 1 - half)

            before_raw = list(
                msgs_col.where("conversation_id", "==", conversation_id)
                .where("timestamp", "<=", target_ts)
                .order_by("timestamp", direction=Query.DESCENDING)
                .limit(half + 2)
                .stream()
            )
            after_raw = list(
                msgs_col.where("conversation_id", "==", conversation_id)
                .where("timestamp", ">=", target_ts)
                .order_by("timestamp", direction=Query.ASCENDING)
                .limit(after_limit + 2)
                .stream()
            )
            before_candidates = [d for d in before_raw if d.id != target_snap.id]
            has_more_before = len(before_candidates) > half
            before_docs = list(reversed(before_candidates[:half]))
            before_ids = {d.id for d in before_docs}

            after_candidates = [
                d for d in after_raw if d.id != target_snap.id and d.id not in before_ids
            ]
            has_more_after = len(after_candidates) > after_limit
            after_docs = after_candidates[:after_limit]

            # Always anchor the requested target message in the returned window
            # so timestamp ties cannot displace it.
            messages = before_docs + [target_snap] + after_docs
        else:
            latest_raw = list(
                msgs_col.where("conversation_id", "==", conversation_id)
                .order_by("timestamp", direction=Query.DESCENDING)
                .limit(window_limit + 1)
                .stream()
            )
            has_more_before = len(latest_raw) > window_limit
            has_more_after = False
            messages = list(reversed(latest_raw[:window_limit]))

        meta = {
            "windowed": True,
            "has_more_before": has_more_before,
            "has_more_after": has_more_after,
        }
    else:
        messages = list(
            msgs_col.where("conversation_id", "==", conversation_id)
            .order_by("timestamp", direction=Query.ASCENDING)
            .stream()
        )


    agent_name_cache: dict[str, str | None] = {}

    msg_data = []
    for m_doc in messages:
        msg = m_doc.to_dict()
        ts = msg.get("timestamp")
        
        sender_id = msg.get("sender_id")
        sender_name = None
        if sender_id and msg.get("sender_type") in ("AGENT", "INTERNAL_NOTE"):
            if sender_id not in agent_name_cache:
                agent_doc = db.client.collection("users").document(sender_id).get()
                agent_name_cache[sender_id] = agent_doc.to_dict().get("full_name") if agent_doc.exists else None
            sender_name = agent_name_cache[sender_id]
            
        pin_exp = msg.get("pin_expires_at")
        is_pinned = bool(msg.get("is_pinned", False))
        if is_pinned and pin_exp:
            try:
                exp_dt = pin_exp if hasattr(pin_exp, "tzinfo") else datetime.fromisoformat(str(pin_exp).replace("Z", "+00:00"))
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) > exp_dt:
                    is_pinned = False
                    pin_exp = None
            except Exception:
                pass

        msg_data.append({
            "id": msg.get("id"),
            "direction": msg.get("direction"),
            "sender_type": msg.get("sender_type"),
            "message_type": msg.get("message_type"),
            "text_body": msg.get("text_body"),
            "media_url": msg.get("media_url"),
            "media_mime_type": msg.get("media_mime_type"),
            "media_filename": msg.get("media_filename"),
            "reply_to_message_id": msg.get("reply_to_message_id"),
            "reply_to_preview": msg.get("reply_to_preview"),
            "is_pinned": is_pinned,
            "pin_expires_at": pin_exp.isoformat() if hasattr(pin_exp, "isoformat") else str(pin_exp) if pin_exp else None,
            "order_details": msg.get("order_details"),
            "delivery_status": msg.get("delivery_status"),
            "timestamp": ts.isoformat() if hasattr(ts, "isoformat") else str(ts),
            "sender_name": sender_name
        })

    response_body: dict = {"status": "success", "data": msg_data}
    if meta is not None:
        response_body["meta"] = meta
    return jsonify(response_body), 200


@bp.route('/search-messages', methods=['GET'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def search_messages():
    """Search across all conversations' message text and filenames via indexed search_tokens."""
    query_text = (request.args.get('q') or '').strip()
    try:
        limit = min(max(int(request.args.get('limit', 20)), 1), 50)
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Invalid limit parameter"}), 400

    anchor_token = extract_anchor_token(query_text)
    if len(query_text) < 2 or not anchor_token:
        return jsonify({"status": "success", "data": []}), 200

    try:
        candidates = list(
            db.client.collection("messages")
            .where("search_tokens", "array_contains", anchor_token)
            .order_by("timestamp", direction=Query.DESCENDING)
            .limit(200)
            .stream()
        )
    except Exception:
        candidates = list(
            db.client.collection("messages")
            .where("search_tokens", "array_contains", anchor_token)
            .limit(200)
            .stream()
        )

    ranked_hits: list[tuple[int, float, str, dict]] = []
    for doc in candidates:
        msg = doc.to_dict() or {}
        msg_id = msg.get("id") or doc.id
        matched, rank_tier = matches_message_query(
            query_text,
            msg.get("text_body"),
            msg.get("media_filename"),
        )
        if not matched:
            continue
        ranked_hits.append((rank_tier, -_sort_ts_value(msg.get("timestamp")), msg_id, msg))

    ranked_hits.sort(key=lambda item: (item[0], item[1], item[2]))
    ranked_hits = ranked_hits[:limit]

    conv_cache: dict[str, dict] = {}
    cust_cache: dict[str, dict] = {}
    results: list[dict] = []

    for _, _, msg_id, msg in ranked_hits:
        conv_id = msg.get("conversation_id")
        if not conv_id:
            continue
        if conv_id not in conv_cache:
            conv_doc = db.client.collection("conversations").document(conv_id).get()
            conv_cache[conv_id] = (conv_doc.to_dict() or {}) if conv_doc.exists else {}
        conv = conv_cache[conv_id]
        customer_id = conv.get("customer_id")
        if not customer_id:
            continue

        if customer_id not in cust_cache:
            cust_doc = db.client.collection("customers").document(customer_id).get()
            cust_cache[customer_id] = (cust_doc.to_dict() or {}) if cust_doc.exists else {}
        cust = cust_cache[customer_id]

        ts = msg.get("timestamp")
        results.append({
            "message_id": msg_id,
            "conversation_id": conv_id,
            "customer_id": customer_id,
            "whatsapp_name": cust.get("whatsapp_name"),
            "masked_id": cust.get("masked_id"),
            "country_code": cust.get("country_code"),
            "country_name": cust.get("country_name"),
            "message_type": msg.get("message_type"),
            "sender_type": msg.get("sender_type"),
            "direction": msg.get("direction"),
            "text_body": msg.get("text_body"),
            "media_filename": msg.get("media_filename"),
            "snippet": build_message_snippet(
                query_text,
                msg.get("text_body"),
                msg.get("media_filename"),
            ),
            "timestamp": ts.isoformat() if hasattr(ts, "isoformat") else (str(ts) if ts else None),
        })

    return jsonify({"status": "success", "data": results}), 200

@bp.route('/<conversation_id>/mark-read', methods=['PATCH'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def mark_read(conversation_id):
    conv_doc = db.client.collection("conversations").document(conversation_id).get()
    if not conv_doc.exists:
        return jsonify({"status": "error", "message": "Conversation not found"}), 404

    WhatsAppService.mark_conversation_read(conversation_id)
    log_audit_event(
        user_id=g.current_user.get("id"),
        action="CONVERSATION_MARKED_READ",
        entity_type="CONVERSATION",
        entity_id=conversation_id,
        ip_address=get_client_ip(),
    )
    return jsonify({"status": "success"}), 200

@bp.route('/<conversation_id>/messages', methods=['POST'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def send_message(conversation_id):
    from app.db.firebase import db
    from datetime import datetime, timezone
    
    # 24-Hour Rule Check
    conv_doc = db.client.collection("conversations").document(conversation_id).get()
    if not conv_doc.exists:
        return jsonify({"status": "error", "message": "Conversation not found"}), 404

    conv_data = conv_doc.to_dict()
    if conv_data.get("status") == "BLOCKED" or conv_data.get("is_blocked"):
        return jsonify({"status": "error", "message": "This customer is blocked. Unblock them before sending messages."}), 403
        
    expires_at = conv_data.get("whatsapp_window_expires_at")
    if expires_at:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) > expires_at:
            return jsonify({"status": "error", "message": "The 24-hour WhatsApp window has closed. You cannot send standard messages until the customer replies."}), 403

    try:
        if request.content_type and request.content_type.startswith('multipart/form-data'):
            file = request.files.get('file')
            text = request.form.get('text', '')
            reply_to_message_id = (request.form.get('reply_to_message_id') or '').strip() or None
            if not file:
                return jsonify({"status": "error", "message": "Missing 'file'"}), 400

            file_bytes = file.read()
            mime_type = file.mimetype
            filename = (request.form.get('filename') or '').strip() or file.filename
            success, error = WhatsAppService.send_media_message(
                conversation_id, file_bytes, mime_type, filename, text,
                sender_id=g.current_user.get("id"),
                reply_to_message_id=reply_to_message_id,
            )
        else:
            data = request.get_json()
            if not data or 'text' not in data:
                return jsonify({"status": "error", "message": "Missing 'text' in request body"}), 400

            text = data['text']
            raw_reply_id = data.get('reply_to_message_id')
            if raw_reply_id is not None and not isinstance(raw_reply_id, str):
                return jsonify({"status": "error", "message": "'reply_to_message_id' must be a string"}), 400
            reply_to_message_id = raw_reply_id.strip() or None if raw_reply_id is not None else None
            success, error = WhatsAppService.send_message(
                conversation_id, text,
                sender_id=g.current_user.get("id"),
                reply_to_message_id=reply_to_message_id,
            )
    except (ConversationNotFoundError, CustomerNotFoundError) as e:
        return jsonify({"status": "error", "message": str(e)}), 404

    if not success:
        return jsonify({"status": "error", "message": error}), 400

    msg = success
    ts = msg.get("timestamp")
    log_audit_event(
        user_id=g.current_user.get("id"),
        action="MESSAGE_SENT",
        entity_type="MESSAGE",
        entity_id=msg.get("id"),
        ip_address=get_client_ip(),
        details={"conversation_id": conversation_id, "message_type": msg.get("message_type")},
    )
    
    return jsonify({
        "status": "success",
        "data": {
            "id": msg.get("id"),
            "direction": msg.get("direction"),
            "sender_type": msg.get("sender_type"),
            "message_type": msg.get("message_type"),
            "text_body": msg.get("text_body"),
            "media_url": msg.get("media_url"),
            "media_mime_type": msg.get("media_mime_type"),
            "media_filename": msg.get("media_filename"),
            "reply_to_message_id": msg.get("reply_to_message_id"),
            "reply_to_preview": msg.get("reply_to_preview"),
            "delivery_status": msg.get("delivery_status"),
            "timestamp": ts.isoformat() if hasattr(ts, "isoformat") else str(ts)
        }
    }), 200

@bp.route('/<conversation_id>/notes', methods=['POST'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def add_note(conversation_id):
    data = request.get_json()
    if not data or 'text' not in data:
        return jsonify({"status": "error", "message": "Missing 'text' in request body"}), 400

    from app.models.message import Message
    from datetime import datetime, timezone
    
    note_msg = Message(
        conversation_id=conversation_id,
        sender_type="INTERNAL_NOTE",
        sender_id=g.current_user.get("id"),
        message_type="TEXT",
        text_body=data['text'],
        direction=None,
        delivery_status="DELIVERED"
    )
    db.client.collection("messages").document(note_msg.id).set(note_msg.to_dict())

    now = datetime.now(timezone.utc)
    from app.core.socket_events import socketio
    socketio.emit('new_message', {
        'conversation_id': conversation_id,
        'message': {
            'id': note_msg.id,
            'text_body': data['text'],
            'direction': None,
            'sender_type': 'INTERNAL_NOTE',
            'timestamp': now.isoformat(),
            'sender_name': g.current_user.get("full_name")
        }
    })

    return jsonify({
        "status": "success",
        "data": {
            "id": note_msg.id,
            "direction": None,
            "sender_type": "INTERNAL_NOTE",
            "message_type": "TEXT",
            "text_body": data['text'],
            "delivery_status": "DELIVERED",
            "timestamp": now.isoformat(),
            "sender_name": g.current_user.get("full_name")
        }
    }), 200

@bp.route('/<conversation_id>/tags', methods=['PUT'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def update_tags(conversation_id):
    data = request.get_json()
    if not data or 'tags' not in data:
        return jsonify({"status": "error", "message": "Missing 'tags' in request body"}), 400

    tags = data['tags']
    if not isinstance(tags, list):
        return jsonify({"status": "error", "message": "'tags' must be a list"}), 400

    conv_ref = db.client.collection("conversations").document(conversation_id)
    if not conv_ref.get().exists:
        return jsonify({"status": "error", "message": "Conversation not found"}), 404

    conv_ref.update({"tags": tags})
    log_audit_event(
        user_id=g.current_user.get("id"),
        action="CONVERSATION_TAGS_UPDATED",
        entity_type="CONVERSATION",
        entity_id=conversation_id,
        ip_address=get_client_ip(),
        details={"tags": tags},
    )

    return jsonify({
        "status": "success",
        "message": "Tags updated successfully",
        "data": {"tags": tags}
    }), 200

@bp.route('/<conversation_id>/assign', methods=['PATCH'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def assign_conversation(conversation_id):
    data = request.get_json()
    if not data or 'assigned_agent_id' not in data:
        return jsonify({"status": "error", "message": "Missing 'assigned_agent_id' in request body"}), 400

    assigned_agent_id = data['assigned_agent_id']

    conv_ref = db.client.collection("conversations").document(conversation_id)
    conv_doc = conv_ref.get()
    if not conv_doc.exists:
        return jsonify({"status": "error", "message": "Conversation not found"}), 404

    current_user_role = g.current_user.get("role")
    current_user_id = g.current_user.get("id")


    if assigned_agent_id is not None:
        agent_doc = db.client.collection("users").document(assigned_agent_id).get()
        if not agent_doc.exists:
            return jsonify({"status": "error", "message": "Invalid agent ID"}), 400

        target_role = agent_doc.to_dict().get("role")
        is_self_claim = assigned_agent_id == current_user_id

        # Self-claim: any role can assign a chat to themselves.
        # Cross-assignment: enforce the role hierarchy.
        if not is_self_claim:
            if current_user_role == "AGENT":
                # Agents may only self-claim; cross-assignment is not allowed.
                return jsonify({"status": "error", "message": "Agents can only assign chats to themselves"}), 403
            if current_user_role == "MANAGER" and target_role != "AGENT":
                # Managers can only assign downward to Agents.
                return jsonify({"status": "error", "message": "Managers can only assign chats to agents"}), 403
            # Admins can assign to anyone — no additional restriction.
            
        agent_name = agent_doc.to_dict().get("full_name")
    else:
        agent_name = None

    conv_ref.update({"assigned_agent_id": assigned_agent_id})
    log_audit_event(
        user_id=current_user_id,
        action="CONVERSATION_ASSIGNED",
        entity_type="CONVERSATION",
        entity_id=conversation_id,
        ip_address=get_client_ip(),
        details={"assigned_agent_id": assigned_agent_id},
    )

    from app.core.socket_events import socketio
    socketio.emit('conversation_assigned', {
        'conversation_id': conversation_id,
        'assigned_agent_id': assigned_agent_id,
        'assigned_agent_name': agent_name
    })

    if assigned_agent_id and assigned_agent_id != current_user_id:
        cust_id = (conv_doc.to_dict() or {}).get("customer_id")
        cust_doc = db.client.collection("customers").document(cust_id).get() if cust_id else None
        cust_data = (cust_doc.to_dict() or {}) if cust_doc and cust_doc.exists else {}
        from app.services.fcm_service import FcmService
        FcmService.notify_chat_assigned(
            conversation_id=conversation_id,
            assigned_agent_id=assigned_agent_id,
            masked_id=cust_data.get("masked_id") or "",
            whatsapp_name=cust_data.get("whatsapp_name"),
        )

    return jsonify({
        "status": "success",
        "message": "Conversation assigned successfully",
        "data": {"assigned_agent_id": assigned_agent_id}
    }), 200

@bp.route('/<conversation_id>/status', methods=['PATCH'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def update_status(conversation_id):
    data = request.get_json()
    if not data or 'status' not in data:
        return jsonify({"status": "error", "message": "Missing 'status' in request body"}), 400

    new_status = data['status']
    if new_status not in VALID_CONVERSATION_STATUSES:
        return jsonify({
            "status": "error",
            "message": f"'status' must be one of {sorted(VALID_CONVERSATION_STATUSES)}"
        }), 400

    conv_ref = db.client.collection("conversations").document(conversation_id)
    conv_doc = conv_ref.get()
    if not conv_doc.exists:
        return jsonify({"status": "error", "message": "Conversation not found"}), 404

    old_status = conv_doc.to_dict().get("status")
    conv_ref.update({"status": new_status})
    log_audit_event(
        user_id=g.current_user.get("id"),
        action="CONVERSATION_STATUS_CHANGED",
        entity_type="CONVERSATION",
        entity_id=conversation_id,
        ip_address=get_client_ip(),
        details={"old_status": old_status, "new_status": new_status},
    )

    if old_status == "RESOLVED" and new_status == "OPEN":
        # Check round robin
        from app.services.whatsapp_service import _pick_least_loaded_agent, BUSINESS_SETTINGS_DOC_ID
        business_settings_ref = db.client.collection("business_settings").document(BUSINESS_SETTINGS_DOC_ID)
        settings_snapshot = business_settings_ref.get()
        if settings_snapshot.exists and settings_snapshot.to_dict().get("round_robin_enabled", True):
            active_agents = [
                doc.to_dict() | {"id": doc.id} for doc in 
                db.client.collection("users")
                .where("system_status", "==", "ACTIVE")
                .where("role", "==", "AGENT")
                .stream()
            ]
            all_open_convs = [
                doc.to_dict() for doc in 
                db.client.collection("conversations")
                .where("status", "in", ["OPEN", "PENDING"])
                .stream()
            ]
            
            new_agent_id = _pick_least_loaded_agent(active_agents, all_open_convs)
            if new_agent_id:
                agent_doc = db.client.collection("users").document(new_agent_id).get()
                agent_name = agent_doc.to_dict().get("full_name") if agent_doc.exists else None
                conv_ref.update({"assigned_agent_id": new_agent_id})
                
                from app.core.socket_events import socketio
                socketio.emit('conversation_assigned', {
                    'conversation_id': conversation_id,
                    'assigned_agent_id': new_agent_id,
                    'assigned_agent_name': agent_name
                })

    return jsonify({
        "status": "success",
        "message": "Conversation status updated successfully",
        "data": {"status": new_status}
    }), 200

@bp.route('/<conversation_id>/messages/template', methods=['POST'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def send_template_message_endpoint(conversation_id):
    conv_doc = db.client.collection("conversations").document(conversation_id).get()
    if not conv_doc.exists:
        return jsonify({"status": "error", "message": "Conversation not found"}), 404

    conv_data = conv_doc.to_dict()
    if conv_data.get("status") == "BLOCKED" or conv_data.get("is_blocked"):
        return jsonify({"status": "error", "message": "This customer is blocked. Unblock them before sending messages."}), 403

    data = request.json
    if not data or not data.get('template_name'):
        return jsonify({"status": "error", "message": "template_name is required"}), 400

    template_name = data.get('template_name')
    language_code = data.get('language_code')
    if not language_code:
        try:
            tmpl_docs = list(db.client.collection("meta_templates")
                            .where("template_name", "==", template_name)
                            .limit(1).stream())
            if tmpl_docs:
                language_code = tmpl_docs[0].to_dict().get("language_code")
        except Exception:
            pass
    if not language_code:
        language_code = 'en_US'

    template_parameters = data.get('template_parameters', [])

    sender_id = g.current_user.get("id")

    try:
        success, err = WhatsAppService.send_template_message(
            conversation_id=conversation_id,
            template_name=template_name,
            language_code=language_code,
            sender_id=sender_id,
            parameters=template_parameters
        )
    except (ConversationNotFoundError, CustomerNotFoundError) as e:
        return jsonify({"status": "error", "message": str(e)}), 404

    if not success:
        return jsonify({"status": "error", "message": f"Failed to send template: {err}"}), 400

    msg = success
    ts = msg.get("timestamp")
    log_audit_event(
        user_id=g.current_user.get("id"),
        action="MESSAGE_SENT",
        entity_type="MESSAGE",
        entity_id=msg.get("id"),
        ip_address=get_client_ip(),
        details={"conversation_id": conversation_id, "message_type": msg.get("message_type")},
    )

    return jsonify({
        "status": "success",
        "data": {
            "id": msg.get("id"),
            "direction": msg.get("direction"),
            "sender_type": msg.get("sender_type"),
            "message_type": msg.get("message_type"),
            "text_body": msg.get("text_body"),
            "delivery_status": msg.get("delivery_status"),
            "timestamp": ts.isoformat() if hasattr(ts, "isoformat") else str(ts)
        }
    }), 200

@bp.route('/<conversation_id>/block', methods=['POST'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def block_conversation(conversation_id):
    current_user_id = g.current_user.get("id")
    try:
        success, err = WhatsAppService.block_customer(conversation_id, current_user_id)
        if not success:
            return jsonify({"status": "error", "message": err or "Failed to block customer"}), 400
        log_audit_event(
            user_id=current_user_id,
            action="CUSTOMER_BLOCKED",
            entity_type="CONVERSATION",
            entity_id=conversation_id,
            ip_address=get_client_ip(),
        )
        return jsonify({"status": "success", "message": "Customer blocked successfully"}), 200
    except ConversationNotFoundError:
        return jsonify({"status": "error", "message": "Conversation not found"}), 404
    except CustomerNotFoundError:
        return jsonify({"status": "error", "message": "Customer not found"}), 404
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@bp.route('/<conversation_id>/unblock', methods=['POST'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def unblock_conversation(conversation_id):
    current_user_id = g.current_user.get("id")
    try:
        success, err = WhatsAppService.unblock_customer(conversation_id, current_user_id)
        if not success:
            return jsonify({"status": "error", "message": err or "Failed to unblock customer"}), 400
        log_audit_event(
            user_id=current_user_id,
            action="CUSTOMER_UNBLOCKED",
            entity_type="CONVERSATION",
            entity_id=conversation_id,
            ip_address=get_client_ip(),
        )
        return jsonify({"status": "success", "message": "Customer unblocked successfully"}), 200
    except ConversationNotFoundError:
        return jsonify({"status": "error", "message": "Conversation not found"}), 404
    except CustomerNotFoundError:
        return jsonify({"status": "error", "message": "Customer not found"}), 404
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@bp.route('/<conversation_id>/messages/<message_id>/pin', methods=['PATCH'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def pin_message(conversation_id, message_id):
    """Pin or unpin a message within a conversation (24h, 7d, forever, unpin)."""
    from datetime import timedelta

    data = request.get_json(silent=True) or {}
    duration = str(data.get("duration") or ("unpin" if data.get("pinned") is False else "24h")).strip().lower()
    if duration not in ("24h", "7d", "forever", "unpin"):
        return jsonify({"status": "error", "message": "Invalid pin duration. Use 24h, 7d, forever, or unpin."}), 400

    conv_ref = db.client.collection("conversations").document(conversation_id)
    msg_ref = db.client.collection("messages").document(message_id)
    now = datetime.now(timezone.utc)

    def _txn_get(ref, transaction):
        res = transaction.get(ref)
        return next(iter(res)) if hasattr(res, "__iter__") else res

    def _apply_pin(transaction):
        conv_snap = _txn_get(conv_ref, transaction)
        if not conv_snap.exists:
            return None, ("Conversation not found", 404)
        conv_data = conv_snap.to_dict() or {}

        msg_snap = _txn_get(msg_ref, transaction)
        if not msg_snap.exists:
            return None, ("Message not found", 404)
        msg_data = msg_snap.to_dict() or {}
        if msg_data.get("conversation_id") != conversation_id:
            return None, ("Message does not belong to this conversation", 400)

        def _update(ref, updates):
            transaction.update(ref, updates)

        if duration == "unpin":
            current_pinned_id = conv_data.get("pinned_message_id")
            if current_pinned_id and current_pinned_id != message_id:
                # Stale unpin: another message replaced this pin — clear only this message's flag
                _update(msg_ref, {"is_pinned": False, "pin_expires_at": None})
                return None, ("This message is no longer the pinned message", 409)

            _update(msg_ref, {"is_pinned": False, "pin_expires_at": None})
            _update(conv_ref, {
                "pinned_message_id": None,
                "pinned_message_preview": None,
                "pinned_message_at": None,
                "pinned_expires_at": None,
                "updated_at": now,
            })
            return {
                "conversation_id": conversation_id,
                "message_id": message_id,
                "pinned_message_id": None,
                "pinned_message_preview": None,
                "pinned_expires_at": None,
                "unpinned": True,
            }, None

        prev_pinned_id = conv_data.get("pinned_message_id")
        if prev_pinned_id and prev_pinned_id != message_id:
            prev_ref = db.client.collection("messages").document(prev_pinned_id)
            prev_snap = _txn_get(prev_ref, transaction)
            if prev_snap.exists:
                _update(prev_ref, {"is_pinned": False, "pin_expires_at": None})

        expires_at = None
        if duration == "24h":
            expires_at = now + timedelta(hours=24)
        elif duration == "7d":
            expires_at = now + timedelta(days=7)

        preview = (msg_data.get("text_body") or msg_data.get("media_filename") or msg_data.get("message_type") or "Message")[:120]
        _update(msg_ref, {"is_pinned": True, "pin_expires_at": expires_at})
        _update(conv_ref, {
            "pinned_message_id": message_id,
            "pinned_message_preview": preview,
            "pinned_message_at": now,
            "pinned_expires_at": expires_at,
            "updated_at": now,
        })
        return {
            "conversation_id": conversation_id,
            "message_id": message_id,
            "pinned_message_id": message_id,
            "pinned_message_preview": preview,
            "pinned_expires_at": expires_at.isoformat() if expires_at else None,
            "unpinned": False,
        }, None

    # Always execute inside a Firestore transaction; never fall back to separate non-atomic writes.
    from google.cloud import firestore as gc_firestore

    txn = db.client.transaction()

    @gc_firestore.transactional
    def _txn_runner(transaction):
        return _apply_pin(transaction)

    try:
        payload, error_result = _txn_runner(txn)
    except Exception:
        return jsonify({"status": "error", "message": "Failed to update pin state atomically"}), 500

    if error_result:
        err_msg, status_code = error_result
        return jsonify({"status": "error", "message": err_msg}), status_code

    from app.core.socket_events import socketio
    socketio.emit("message_pinned", payload)
    log_audit_event(
        user_id=g.current_user.get("id"),
        action="MESSAGE_UNPINNED" if duration == "unpin" else "MESSAGE_PINNED",
        entity_type="MESSAGE",
        entity_id=message_id,
        ip_address=get_client_ip(),
        details={"conversation_id": conversation_id, "duration": duration},
    )
    return jsonify({"status": "success", "data": payload}), 200


@bp.route('/<conversation_id>/messages/catalog', methods=['POST'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def send_catalog_message(conversation_id):
    """Send a WhatsApp interactive catalog_message, single product, or product_list."""
    import requests
    from app.core.config import WHATSAPP_ACCESS_TOKEN, WHATSAPP_PHONE_NUMBER_ID
    from app.core.security import decrypt_phone
    from app.models.message import Message
    from app.core.socket_events import socketio

    data = request.get_json(silent=True) or {}
    cat_type = str(data.get("type") or "catalog_message").strip().lower()
    if cat_type not in ("catalog_message", "product", "product_list"):
        return jsonify({"status": "error", "message": "Invalid catalog message type"}), 400

    conv_ref = db.client.collection("conversations").document(conversation_id)
    conv_snap = conv_ref.get()
    if not conv_snap.exists:
        return jsonify({"status": "error", "message": "Conversation not found"}), 404

    conv_data = conv_snap.to_dict() or {}
    if conv_data.get("is_blocked") or conv_data.get("status") == "BLOCKED":
        return jsonify({"status": "error", "message": "Cannot send messages to a blocked customer"}), 403

    expires_at = conv_data.get("whatsapp_window_expires_at")
    if expires_at:
        exp_dt = expires_at if hasattr(expires_at, "tzinfo") else datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) > exp_dt:
            return jsonify({
                "status": "error",
                "message": "The 24-hour WhatsApp window has closed. You cannot send standard messages until the customer replies.",
            }), 403

    customer_id = conv_data.get("customer_id")
    cust_snap = db.client.collection("customers").document(customer_id).get() if customer_id else None
    cust_data = (cust_snap.to_dict() or {}) if (cust_snap and cust_snap.exists) else {}
    if cust_data.get("is_blocked"):
        return jsonify({"status": "error", "message": "Cannot send messages to a blocked customer"}), 403

    body_text = (data.get("body_text") or "Browse our catalog below").strip()
    header_text = (data.get("header_text") or "TutorSolve Catalog").strip()
    catalog_id = (data.get("catalog_id") or "").strip()
    product_id = (data.get("product_retailer_id") or "").strip()
    product_ids = [str(p).strip() for p in (data.get("product_retailer_ids") or []) if str(p).strip()][:30]

    if cat_type == "product" and not product_id:
        return jsonify({"status": "error", "message": "product_retailer_id is required for single product"}), 400
    if cat_type == "product_list" and not product_ids:
        return jsonify({"status": "error", "message": "product_retailer_ids is required for product_list"}), 400
    if cat_type in ("product", "product_list") and not catalog_id:
        return jsonify({"status": "error", "message": "catalog_id is required for product messages"}), 400

    # Require real Meta credentials — never record a false SENT message
    if (
        not WHATSAPP_ACCESS_TOKEN
        or WHATSAPP_ACCESS_TOKEN == "dummy_access_token"
        or not WHATSAPP_PHONE_NUMBER_ID
        or WHATSAPP_PHONE_NUMBER_ID == "dummy_phone_id"
    ):
        return jsonify({
            "status": "error",
            "message": "WhatsApp Cloud API credentials are not configured.",
        }), 503

    try:
        to_phone = decrypt_phone(cust_data.get("real_phone_number_encrypted"))
    except Exception as exc:
        return jsonify({"status": "error", "message": f"Unable to resolve recipient: {exc}"}), 400

    if cat_type == "catalog_message":
        interactive = {
            "type": "catalog_message",
            "body": {"text": body_text},
            "action": {"name": "catalog_message"},
        }
    elif cat_type == "product":
        interactive = {
            "type": "product",
            "body": {"text": body_text},
            "action": {"catalog_id": catalog_id, "product_retailer_id": product_id},
        }
    else:
        interactive = {
            "type": "product_list",
            "header": {"type": "text", "text": header_text},
            "body": {"text": body_text},
            "action": {
                "catalog_id": catalog_id,
                "sections": [
                    {
                        "title": "Products",
                        "product_items": [{"product_retailer_id": pid} for pid in product_ids],
                    }
                ],
            },
        }

    try:
        resp = requests.post(
            f"https://graph.facebook.com/v25.0/{WHATSAPP_PHONE_NUMBER_ID}/messages",
            headers={
                "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
                "Content-Type": "application/json",
            },
            json={
                "messaging_product": "whatsapp",
                "to": to_phone,
                "type": "interactive",
                "interactive": interactive,
            },
            timeout=10,
        )
        resp.raise_for_status()
        meta_msg_id = (resp.json().get("messages") or [{}])[0].get("id")
    except requests.exceptions.RequestException as exc:
        return jsonify({"status": "error", "message": f"Failed to send catalog via Meta: {exc}"}), 502

    summary = (
        f"Shared catalog: {body_text}"
        if cat_type == "catalog_message"
        else f"Shared product: {product_id}"
        if cat_type == "product"
        else f"Shared {len(product_ids)} products"
    )
    now = datetime.now(timezone.utc)
    msg = Message(
        conversation_id=conversation_id,
        sender_type="AGENT",
        sender_id=g.current_user.get("id"),
        message_type="CATALOG",
        direction="OUTBOUND",
        delivery_status="SENT",
        text_body=summary,
        meta_message_id=meta_msg_id,
        order_details={
            "catalog_type": cat_type,
            "catalog_id": catalog_id,
            "header_text": header_text,
            "body_text": body_text,
            "product_retailer_id": product_id or None,
            "product_retailer_ids": product_ids or None,
        },
        timestamp=now,
    )
    db.client.collection("messages").document(msg.id).set(msg.to_dict())
    conv_ref.update({
        "last_message_preview": summary[:120],
        "last_message_at": now,
        "updated_at": now,
    })

    msg_out = {
        "id": msg.id,
        "conversation_id": conversation_id,
        "direction": "OUTBOUND",
        "sender_type": "AGENT",
        "sender_id": msg.sender_id,
        "message_type": "CATALOG",
        "text_body": msg.text_body,
        "order_details": msg.order_details,
        "delivery_status": "SENT",
        "timestamp": now.isoformat(),
    }
    socketio.emit("new_message", {"conversation_id": conversation_id, "message": msg_out})
    log_audit_event(
        user_id=g.current_user.get("id"),
        action="MESSAGE_SENT",
        entity_type="MESSAGE",
        entity_id=msg.id,
        ip_address=get_client_ip(),
        details={"conversation_id": conversation_id, "message_type": "CATALOG", "catalog_type": cat_type},
    )
    return jsonify({"status": "success", "data": msg_out}), 200
