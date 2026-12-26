import logging
import re
from flask import Blueprint, jsonify, request, g
from app.db.firebase import db
from firebase_admin import firestore
from google.cloud.firestore_v1 import Query
from google.cloud.firestore_v1.base_query import FieldFilter
from app.core.security import decrypt_phone
from app.core.audit import get_client_ip, log_audit_event
from app.core.auth_middleware import require_role
from app.services.login_otp_service import LoginOtpService
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

bp = Blueprint('admin', __name__, url_prefix='/api/admin')
GENERIC_ERROR_MESSAGE = "An unexpected error occurred. Please try again."

def _as_utc(dt):
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt

def _calculate_avg_response_time_seconds() -> float | None:
    """
    Pools every (customer message -> next agent reply) gap across all
    conversations into one average, rather than averaging per-conversation
    averages -- a conversation with many quick exchanges should weigh in
    proportionally to how many replies it took, not get diluted to one point.
    """
    from datetime import timedelta, datetime
    thirty_days_ago = datetime.now(timezone.utc) - timedelta(days=30)

    response_gaps_seconds = []
    conversations = db.client.collection("conversations").where("last_message_at", ">=", thirty_days_ago).stream()
    for conv in conversations:
        msgs = (
            db.client.collection("messages")
            .where("conversation_id", "==", conv.id)
            .order_by("timestamp", direction=Query.ASCENDING)
            .stream()
        )
        pending_customer_ts = None
        for m_doc in msgs:
            m = m_doc.to_dict()
            if m.get("sender_type") == "CUSTOMER" and m.get("direction") == "INBOUND":
                if pending_customer_ts is None:
                    if _as_utc(m.get("timestamp")) >= thirty_days_ago:
                        pending_customer_ts = m.get("timestamp")
            elif m.get("sender_type") == "AGENT" and m.get("direction") == "OUTBOUND":
                if pending_customer_ts is not None:
                    delta = (_as_utc(m.get("timestamp")) - _as_utc(pending_customer_ts)).total_seconds()
                    if delta >= 0:
                        response_gaps_seconds.append(delta)
                    pending_customer_ts = None

    if not response_gaps_seconds:
        return None
    return sum(response_gaps_seconds) / len(response_gaps_seconds)

@bp.route('/analytics', methods=['GET'])
@require_role('ADMIN')
def get_analytics():
    try:
        users = list(db.client.collection("users").stream())
        total_agents = len(users)
        online_agents = len([u for u in users if u.to_dict().get("agent_status") == "ONLINE"])

        conversations = list(db.client.collection("conversations").stream())
        total_conversations = len(conversations)
        open_conversations = len([c for c in conversations if c.to_dict().get("status") == "OPEN"])
        resolved_conversations = len([c for c in conversations if c.to_dict().get("status") == "RESOLVED"])

        avg_response_time_seconds = _calculate_avg_response_time_seconds()

        return jsonify({
            "status": "success",
            "data": {
                "total_agents": total_agents,
                "online_agents": online_agents,
                "total_conversations": total_conversations,
                "open_conversations": open_conversations,
                "resolved_conversations": resolved_conversations,
                "avg_response_time_seconds": avg_response_time_seconds
            }
        }), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500

@bp.route('/reveal-number', methods=['POST'])
@require_role('ADMIN')
def reveal_number():
    data = request.get_json()
    if not data or 'conversation_id' not in data:
        return jsonify({"status": "error", "message": "Missing conversation_id"}), 400
        
    conversation_id = data['conversation_id']
    
    try:
        conv_doc = db.client.collection("conversations").document(conversation_id).get()
        if not conv_doc.exists:
            return jsonify({"status": "error", "message": "Conversation not found"}), 404
            
        customer_id = conv_doc.to_dict().get("customer_id")
        
        customer_doc = db.client.collection("customers").document(customer_id).get()
        if not customer_doc.exists:
            return jsonify({"status": "error", "message": "Customer not found"}), 404
            
        encrypted_phone = customer_doc.to_dict().get("real_phone_number_encrypted")
        if not encrypted_phone:
            return jsonify({"status": "error", "message": "No phone number available"}), 404
            
        try:
            real_phone = decrypt_phone(encrypted_phone)
        except ValueError:
            real_phone = encrypted_phone
        
        # Log to audit_logs
        log_audit_event(
            user_id=g.current_user["id"],
            action="REVEAL_NUMBER",
            entity_type="CUSTOMER",
            entity_id=customer_id,
            ip_address=get_client_ip(),
            required=True,
        )
        
        return jsonify({
            "status": "success",
            "data": {
                "real_phone_number": real_phone
            }
        }), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500

BUSINESS_SETTINGS_DOC_ID = "global_config"
BUSINESS_SETTINGS_DEFAULTS = {
    "business_hours_start": None,
    "business_hours_end": None,
    "timezone": "UTC",
    "out_of_office_message": None,
    "first_greeting_message": None,
    "round_robin_enabled": True,
}
TIME_FORMAT_PATTERN = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

@bp.route('/business-settings', methods=['GET'])
@require_role('ADMIN')
def get_business_settings():
    try:
        doc = db.client.collection("business_settings").document(BUSINESS_SETTINGS_DOC_ID).get()
        settings = {**BUSINESS_SETTINGS_DEFAULTS, **(doc.to_dict() if doc.exists else {})}
        return jsonify({"status": "success", "data": settings}), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500

@bp.route('/business-settings', methods=['PUT'])
@require_role('ADMIN')
def update_business_settings():
    data = request.get_json()
    if not data:
        return jsonify({"status": "error", "message": "Missing request body"}), 400

    updates = {}

    for field in ("business_hours_start", "business_hours_end"):
        if field in data:
            value = data[field]
            if value is not None:
                if not isinstance(value, str) or not TIME_FORMAT_PATTERN.match(value):
                    return jsonify({"status": "error", "message": f"'{field}' must be in HH:MM 24-hour format"}), 400
            updates[field] = value

    if "timezone" in data:
        tz_value = data["timezone"]
        if tz_value is not None:
            from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
            try:
                ZoneInfo(tz_value)
            except (ZoneInfoNotFoundError, ValueError):
                return jsonify({"status": "error", "message": "Unknown timezone"}), 400
        updates["timezone"] = tz_value

    for field in ("out_of_office_message", "first_greeting_message"):
        if field in data:
            value = data[field]
            if value is not None and not isinstance(value, str):
                return jsonify({"status": "error", "message": f"'{field}' must be a string"}), 400
            updates[field] = value

    if "round_robin_enabled" in data:
        value = data["round_robin_enabled"]
        if not isinstance(value, bool):
            return jsonify({"status": "error", "message": "'round_robin_enabled' must be a boolean"}), 400
        updates["round_robin_enabled"] = value

    try:
        db.client.collection("business_settings").document(BUSINESS_SETTINGS_DOC_ID).set(updates, merge=True)
        doc = db.client.collection("business_settings").document(BUSINESS_SETTINGS_DOC_ID).get()
        settings = {**BUSINESS_SETTINGS_DEFAULTS, **doc.to_dict()}
        return jsonify({"status": "success", "message": "Business settings updated", "data": settings}), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500

@bp.route('/business-settings/status', methods=['GET'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def get_business_settings_status():
    try:
        doc = db.client.collection("business_settings").document(BUSINESS_SETTINGS_DOC_ID).get()
        settings = {**BUSINESS_SETTINGS_DEFAULTS, **(doc.to_dict() if doc.exists else {})}
        
        from app.services.whatsapp_service import _is_within_business_hours
        is_open = _is_within_business_hours(settings)
        
        return jsonify({"status": "success", "data": {"is_open": is_open}}), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500


@bp.route('/quick-replies', methods=['GET'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def get_quick_replies():
    try:
        docs = db.client.collection("quick_replies").stream()
        replies = [{"id": doc.id, **doc.to_dict()} for doc in docs]
        return jsonify({"status": "success", "data": replies}), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500

@bp.route('/quick-replies', methods=['POST'])
@require_role('ADMIN', 'MANAGER')
def create_quick_reply():
    data = request.get_json()
    if not data or 'shortcut' not in data or 'message' not in data:
        return jsonify({"status": "error", "message": "Missing shortcut or message"}), 400
    
    try:
        doc_ref = db.client.collection("quick_replies").document()
        reply_data = {
            "shortcut": data["shortcut"].lower(),
            "message": data["message"],
            "created_by": g.current_user["id"],
            "created_at": datetime.now(timezone.utc)
        }
        doc_ref.set(reply_data)
        return jsonify({"status": "success", "data": {"id": doc_ref.id, **reply_data}}), 201
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500

@bp.route('/audit-logs', methods=['GET'])
@require_role('ADMIN')
def get_audit_logs():
    try:
        from app.services.audit_presenter import query_audit_logs

        limit = int(request.args.get('limit', 50))
        cursor_id = (request.args.get('cursor') or '').strip() or None
        category = request.args.get('category')
        action = request.args.get('action')
        search = request.args.get('search')

        entries, pagination = query_audit_logs(
            limit=limit,
            cursor_id=cursor_id,
            category=category,
            action=action,
            search=search,
        )
        return jsonify({
            "status": "success",
            "data": entries,
            "pagination": pagination,
        }), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500


@bp.route('/login-otps', methods=['GET'])
@require_role('ADMIN')
def get_login_otps():
    try:
        items = LoginOtpService.list_pending_otps()
        return jsonify({"status": "success", "data": items}), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500


@bp.route('/login-otps/<session_id>/approve', methods=['POST'])
@require_role('ADMIN')
def approve_login_otp(session_id):
    try:
        ok, err = LoginOtpService.approve_session(
            session_id,
            admin_user_id=g.current_user["id"],
            admin_ip=get_client_ip(),
        )
        if not ok:
            msg, code = err
            return jsonify({"status": "error", "message": msg}), code
        return jsonify({"status": "success", "message": "Login request approved"}), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500


@bp.route('/login-otps/<session_id>', methods=['DELETE'])
@require_role('ADMIN')
def deny_login_otp(session_id):
    try:
        ok, err = LoginOtpService.deny_session(
            session_id,
            admin_user_id=g.current_user["id"],
            admin_ip=get_client_ip(),
        )
        if not ok:
            msg, code = err
            return jsonify({"status": "error", "message": msg}), code
        return jsonify({"status": "success", "message": "Login request denied"}), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500

@bp.route('/meta-templates', methods=['GET'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def get_meta_templates():
    try:
        docs = db.client.collection("meta_templates").stream()
        templates = [{"id": doc.id, **doc.to_dict()} for doc in docs]
        return jsonify({"status": "success", "data": templates}), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500

@bp.route('/meta-templates/sync', methods=['POST'])
@require_role('ADMIN', 'MANAGER')
def sync_meta_templates():
    import requests
    from app.core.config import WHATSAPP_ACCESS_TOKEN, WHATSAPP_BUSINESS_ACCOUNT_ID
    
    if not WHATSAPP_BUSINESS_ACCOUNT_ID or WHATSAPP_BUSINESS_ACCOUNT_ID == 'dummy_waba_id':
        return jsonify({"status": "error", "message": "WHATSAPP_BUSINESS_ACCOUNT_ID is not configured in .env"}), 400
        
    try:
        url = f"https://graph.facebook.com/v17.0/{WHATSAPP_BUSINESS_ACCOUNT_ID}/message_templates"
        headers = {
            "Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}",
            "Content-Type": "application/json"
        }
        
        response = requests.get(url, headers=headers)
        if not response.ok:
            logger.error("Failed to fetch templates from Meta: %s", response.text)
            return jsonify({"status": "error", "message": "Failed to fetch templates from Meta API"}), 502
            
        data = response.json().get('data', [])
        
        # Batch write for efficiency
        batch = db.client.batch()
        count = 0
        
        # Pull existing to avoid duplicates if ID changes/doesn't match exactly
        existing_docs = list(db.client.collection("meta_templates").stream())
        existing_map = { f"{d.to_dict().get('template_name')}_{d.to_dict().get('language_code')}": d for d in existing_docs }
        
        for tmpl in data:
            name = tmpl.get('name')
            language = tmpl.get('language')
            status = tmpl.get('status')
            template_id = tmpl.get('id')
            
            # Extract body text from components
            body = ""
            components = tmpl.get('components', [])
            for comp in components:
                if comp.get('type') == 'BODY':
                    body = comp.get('text', '')
                    break
                    
            key = f"{name}_{language}"
            
            doc_data = {
                "template_name": name,
                "language_code": language,
                "meta_template_id": str(template_id) if template_id else "",
                "status": status,
                "body": body
            }
            
            if key in existing_map:
                batch.update(existing_map[key].reference, doc_data)
            else:
                new_ref = db.client.collection("meta_templates").document()
                batch.set(new_ref, doc_data)
            
            count += 1
            
            # Firestore batch limit is 500
            if count >= 450:
                batch.commit()
                batch = db.client.batch()
                count = 0
                
        if count > 0:
            batch.commit()
            
        return jsonify({"status": "success", "message": "Templates synced successfully"}), 200
        
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500

@bp.route('/meta-templates/<template_id>', methods=['DELETE'])
@require_role('ADMIN')
def delete_meta_template(template_id):
    try:
        db.client.collection("meta_templates").document(template_id).delete()
        return jsonify({"status": "success"}), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500

COLOR_HEX_PATTERN = re.compile(r"^#[0-9A-Fa-f]{6}$")

@bp.route('/tags', methods=['GET'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def get_tags():
    try:
        docs = db.client.collection("tags").stream()
        tags = [{"id": doc.id, **doc.to_dict()} for doc in docs]
        return jsonify({"status": "success", "data": tags}), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500

@bp.route('/tags', methods=['POST'])
@require_role('ADMIN', 'MANAGER')
def create_tag():
    data = request.get_json()
    if not data or not data.get('name') or not data.get('color_hex'):
        return jsonify({"status": "error", "message": "Missing name or color_hex"}), 400

    if not COLOR_HEX_PATTERN.match(data['color_hex']):
        return jsonify({"status": "error", "message": "'color_hex' must be a hex color like #FF0000"}), 400

    name = data['name'].strip()
    if not name:
        return jsonify({"status": "error", "message": "Missing name or color_hex"}), 400

    try:
        existing = list(db.client.collection("tags").where("name", "==", name).limit(1).stream())
        if existing:
            return jsonify({"status": "error", "message": f"A tag named '{name}' already exists"}), 400

        doc_ref = db.client.collection("tags").document()
        tag_data = {"name": name, "color_hex": data['color_hex']}
        doc_ref.set(tag_data)
        return jsonify({"status": "success", "data": {"id": doc_ref.id, **tag_data}}), 201
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500

@bp.route('/tags/<tag_id>', methods=['DELETE'])
@require_role('ADMIN', 'MANAGER')
def delete_tag(tag_id):
    try:
        db.client.collection("tags").document(tag_id).delete()
        return jsonify({"status": "success"}), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500

@bp.route('/quick-replies/<reply_id>', methods=['DELETE'])
@require_role('ADMIN', 'MANAGER')
def delete_quick_reply(reply_id):
    try:
        db.client.collection("quick_replies").document(reply_id).delete()
        return jsonify({"status": "success"}), 200
    except Exception:
        logger.exception("Unexpected error in %s", request.path)
        return jsonify({"status": "error", "message": GENERIC_ERROR_MESSAGE}), 500


@bp.route('/catalog', methods=['GET'])
@require_role('ADMIN', 'MANAGER', 'AGENT')
def get_catalog():
    """Fetch WhatsApp product catalogs & products using WHATSAPP_BUSINESS_ACCOUNT_ID."""
    import requests
    from app.core.config import WHATSAPP_ACCESS_TOKEN, WHATSAPP_BUSINESS_ACCOUNT_ID

    if not WHATSAPP_ACCESS_TOKEN or not WHATSAPP_BUSINESS_ACCOUNT_ID:
        return jsonify({
            "status": "success",
            "data": {"catalogs": [], "products": [], "configured": False},
        }), 200

    headers = {"Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}"}
    try:
        cat_resp = requests.get(
            f"https://graph.facebook.com/v25.0/{WHATSAPP_BUSINESS_ACCOUNT_ID}/product_catalogs",
            headers=headers,
            timeout=10,
        )
        cat_resp.raise_for_status()
        catalogs = cat_resp.json().get("data", []) or []

        products = []
        max_pages = 10
        for cat in catalogs:
            cat_id = cat.get("id")
            if not cat_id:
                continue
            next_url = f"https://graph.facebook.com/v25.0/{cat_id}/products"
            next_params = {
                "fields": "id,retailer_id,name,description,price,currency,image_url,availability",
            }
            for _ in range(max_pages):
                if not next_url:
                    break
                prod_resp = requests.get(
                    next_url,
                    headers=headers,
                    params=next_params,
                    timeout=10,
                )
                prod_resp.raise_for_status()
                payload = prod_resp.json() or {}
                for p in payload.get("data", []) or []:
                    products.append({
                        "id": p.get("id"),
                        "catalog_id": cat_id,
                        "retailer_id": p.get("retailer_id") or p.get("id"),
                        "name": p.get("name") or "Product",
                        "description": p.get("description") or "",
                        "price": p.get("price") or "",
                        "currency": p.get("currency") or "",
                        "image_url": p.get("image_url"),
                        "availability": p.get("availability"),
                    })
                next_url = (payload.get("paging") or {}).get("next")
                next_params = None

        return jsonify({
            "status": "success",
            "data": {"catalogs": catalogs, "products": products, "configured": True},
        }), 200
    except requests.exceptions.RequestException as exc:
        logger.warning("Failed fetching WhatsApp catalog: %s", exc)
        return jsonify({
            "status": "error",
            "message": "Failed to fetch WhatsApp catalog. Ensure WHATSAPP_ACCESS_TOKEN includes catalog_management permission.",
        }), 502


