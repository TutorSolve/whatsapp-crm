import hmac
import logging
from flask import Blueprint, current_app, request, Response, jsonify
from app.core.config import WHATSAPP_VERIFY_TOKEN, WHATSAPP_BUSINESS_ACCOUNT_ID
from app.schemas.whatsapp import WebhookPayloadSchema
from marshmallow import ValidationError

logger = logging.getLogger(__name__)

# Webhooks are an exception to the standard /api prefix (API_GUIDELINES.md #5).
bp = Blueprint('whatsapp', __name__)
webhook_schema = WebhookPayloadSchema()

@bp.route('/webhook', methods=['GET', 'POST'])
def webhook():
    if request.method == 'GET':
        """
        Meta Webhook Verification Handshake.
        """
        mode = request.args.get('hub.mode')
        token = request.args.get('hub.verify_token')
        challenge = request.args.get('hub.challenge')

        if not mode or not token:
            return Response("Missing parameters", status=400)

        if mode == 'subscribe' and token == WHATSAPP_VERIFY_TOKEN:
            return Response(challenge, status=200, mimetype='text/plain')
        
        return Response("Verification failed", status=403)

    if request.method == 'POST':
        app_secret = current_app.config["WHATSAPP_APP_SECRET"]
        if not app_secret:
            logger.error("Cannot accept Meta webhooks without WHATSAPP_APP_SECRET")
            return jsonify({"status": "error", "message": "Webhook unavailable"}), 503

        digest = hmac.digest(app_secret.encode(), request.get_data(), "sha256").hex()
        signature = request.headers.get("X-Hub-Signature-256", "").encode()
        if not hmac.compare_digest(signature, f"sha256={digest}".encode()):
            return jsonify({"status": "error", "message": "Invalid webhook signature"}), 403

        payload = request.get_json() or {}
        
        # 1. Validate strict JSON structure
        try:
            data = webhook_schema.load(payload)
        except ValidationError as err:
            return jsonify({"status": "error", "message": "Invalid payload structure", "errors": err.messages}), 400

        # 2. Extract data safely
        try:
            entry = data['entry'][0]
            waba_id = entry.get('id')
            if WHATSAPP_BUSINESS_ACCOUNT_ID and WHATSAPP_BUSINESS_ACCOUNT_ID != 'dummy_waba_id':
                if waba_id and str(waba_id) != str(WHATSAPP_BUSINESS_ACCOUNT_ID):
                    logger.info("Ignoring webhook for non-primary WABA %s", waba_id)
                    return jsonify({"status": "ignored", "reason": "unmatched_waba"}), 200

            change = entry['changes'][0]
            value = change['value']

            # Edge Case 1: Template Status Update
            if change.get('field') == 'message_template_status_update':
                event = value.get('event')
                template_id = value.get('message_template_id')
                template_name = value.get('message_template_name')
                language = value.get('message_template_language')
                
                if template_id and template_name and language and event:
                    from app.db.firebase import db
                    
                    try:
                        docs = list(db.client.collection("meta_templates")
                                    .where("template_name", "==", template_name)
                                    .where("language_code", "==", language)
                                    .limit(1)
                                    .stream())
                        
                        if docs:
                            docs[0].reference.update({
                                "status": event,
                                "meta_template_id": str(template_id)
                            })
                        else:
                            db.client.collection("meta_templates").add({
                                "template_name": template_name,
                                "meta_template_id": str(template_id),
                                "language_code": language,
                                "status": event,
                                "body": "" # Body isn't provided in the webhook
                            })
                    except Exception:
                        logger.exception("Failed to process template status update")
                
                return jsonify({"status": "success"}), 200

            # Edge Case 1: Status Updates (read receipts, delivery)
            if 'statuses' in value and value['statuses']:
                from app.services.whatsapp_service import WhatsAppService
                for status_obj in value.get('statuses', []):
                    meta_message_id = status_obj.get('id')
                    status = status_obj.get('status')
                    if meta_message_id and status:
                        if str(status).lower() == "failed":
                            logger.warning(
                                "Meta webhook delivery failed for %s: %s",
                                meta_message_id,
                                status_obj.get("errors"),
                            )
                        try:
                            WhatsAppService.process_status_update(meta_message_id, status)
                        except Exception:
                            logger.exception("Failed to process status update for %s", meta_message_id)
                return jsonify({"status": "success"}), 200

            # Happy Path: Message exists
            if 'messages' in value and value['messages']:
                message = value['messages'][0]

                msg_type = message['type']
                
                # Valid message types we support
                supported_types = ['text', 'image', 'video', 'document', 'audio', 'sticker', 'order']
                if msg_type not in supported_types:
                    return jsonify({"status": "ignored", "reason": f"unsupported_type_{msg_type}"}), 200

                contacts = value.get('contacts') or []
                contact = contacts[0] if contacts else {}
                phone = contact.get('wa_id') or message.get('from') or message.get('from_')
                if not phone:
                    return jsonify({"status": "error", "message": "Missing sender phone number"}), 400

                profile = contact.get('profile') or {}
                name = profile.get('name') or 'Customer'
                meta_message_id = message.get('id')
                context_obj = message.get('context') or {}
                reply_to_meta_message_id = context_obj.get('id') if isinstance(context_obj, dict) else None
                
                text_body = None
                media_id = None
                mime_type = None
                
                filename = None
                order_details = None
                if msg_type == 'text':
                    text_body = message.get('text', {}).get('body')
                elif msg_type == 'order':
                    order_obj = message.get('order', {}) or {}
                    items = order_obj.get('product_items') or []
                    order_details = {
                        'catalog_id': order_obj.get('catalog_id'),
                        'text': order_obj.get('text') or '',
                        'product_items': items,
                    }
                    text_body = order_obj.get('text') or f"Order received ({len(items)} item{'s' if len(items) != 1 else ''})"
                else:
                    media_obj = message.get(msg_type, {})
                    media_id = media_obj.get('id')
                    mime_type = media_obj.get('mime_type')
                    text_body = media_obj.get('caption', '')
                    filename = media_obj.get('filename')

                from app.services.whatsapp_service import WhatsAppService
                try:
                    WhatsAppService.process_incoming_message(
                        phone=phone, name=name, text=text_body, meta_message_id=meta_message_id,
                        media_id=media_id, mime_type=mime_type, msg_type=msg_type, filename=filename,
                        reply_to_meta_message_id=reply_to_meta_message_id,
                        order_details=order_details,
                    )
                except Exception:
                    # Meta retries on anything but 200, which would hammer us with the same
                    # broken payload; log it and ack anyway so the retry storm doesn't happen.
                    logger.exception("Failed to process inbound WhatsApp message %s", meta_message_id)

                return jsonify({"status": "success"}), 200

        except (KeyError, IndexError):
            return jsonify({"status": "error", "message": "Malformed payload structure"}), 400

        return jsonify({"status": "ignored", "reason": "unknown_event"}), 200
