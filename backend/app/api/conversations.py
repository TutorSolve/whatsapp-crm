from flask import Blueprint, jsonify, g, request
from app.core.auth_middleware import require_role
from app.core.audit import get_client_ip, log_audit_event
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

    conversations = []
    for doc in docs:
        conv = doc.to_dict()
        cust_doc = db.client.collection("customers").document(conv.get("customer_id")).get()
        cust = cust_doc.to_dict() if cust_doc.exists else {}

        last_message_at = conv.get("last_message_at")
        expires_at = conv.get("whatsapp_window_expires_at")

        assigned_agent_id = conv.get("assigned_agent_id")
        assigned_agent_name = None
        if assigned_agent_id:
            if assigned_agent_id not in agent_name_cache:
                agent_doc = db.client.collection("users").document(assigned_agent_id).get()
                agent_name_cache[assigned_agent_id] = agent_doc.to_dict().get("full_name") if agent_doc.exists else None
            assigned_agent_name = agent_name_cache[assigned_agent_id]

        conversations.append({
            "id": conv.get("id"),
            "status": conv.get("status"),
            "tags": conv.get("tags", []),
            "whatsapp_window_expires_at": expires_at.isoformat() if hasattr(expires_at, "isoformat") else str(expires_at) if expires_at else None,
            "unread_count": conv.get("unread_count", 0),
            "last_message_preview": conv.get("last_message_preview"),
            "last_message_at": last_message_at.isoformat() if hasattr(last_message_at, "isoformat") else str(last_message_at) if last_message_at else None,
            "assigned_agent_id": assigned_agent_id,
            "assigned_agent_name": assigned_agent_name,
            "is_blocked": conv.get("is_blocked", False) or conv.get("status") == "BLOCKED",
            "masked_id": cust.get("masked_id"),
            "whatsapp_name": cust.get("whatsapp_name"),
            "country_code": cust.get("country_code"),
            "country_name": cust.get("country_name"),
            "profile_photo_url": cust.get("profile_photo_url")
        })

    return jsonify({
        "status": "success", 
        "data": conversations, 
        "has_more": has_more,
        "total_unread": _count_unread_conversations(convs_ref)
    }), 200

@bp.route('/<conversation_id>/messages', methods=['GET'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def get_messages(conversation_id):
    conv_doc = db.client.collection("conversations").document(conversation_id).get()
    if not conv_doc.exists:
        return jsonify({"status": "error", "message": "Conversation not found"}), 404

    conv_data = conv_doc.to_dict()
    
    msgs_ref = db.client.collection("messages").where("conversation_id", "==", conversation_id).order_by("timestamp", direction=Query.ASCENDING)
    messages = msgs_ref.stream()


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
            "delivery_status": msg.get("delivery_status"),
            "timestamp": ts.isoformat() if hasattr(ts, "isoformat") else str(ts),
            "sender_name": sender_name
        })

    return jsonify({"status": "success", "data": msg_data}), 200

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
            filename = file.filename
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
