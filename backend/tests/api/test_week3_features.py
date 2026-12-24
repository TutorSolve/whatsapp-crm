from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from app.core.security import create_access_token, encrypt_phone, hash_phone
from app.models.conversation import Conversation
from app.models.customer import Customer
from app.models.message import Message
from app.models.user import User
from app.services.hosted_media_service import HostedMediaService
from app.services.whatsapp_service import WhatsAppService


def _make_agent_headers(mock_db_client, *, user_id="agent-w3", role="AGENT"):
    user = User(
        id=user_id,
        full_name="Week 3 Agent",
        email=f"{user_id}@tutorsolve.com",
        password_hash="hashed",
        role=role,
        system_status="ACTIVE",
    )
    mock_db_client.collection("users").document(user.id).set(user.to_dict())
    token = create_access_token(user.id, role)
    return {"Authorization": f"Bearer {token}"}


def _seed_conv(mock_db_client, *, conv_id="conv-w3", cust_id="cust-w3", phone="+15551234567"):
    cust = Customer(
        id=cust_id,
        whatsapp_name="Test Student",
        masked_id="W3T1234",
        real_phone_number_encrypted=encrypt_phone(phone),
        phone_hash=hash_phone(phone),
    )
    mock_db_client.collection("customers").document(cust.id).set(cust.to_dict())

    conv = Conversation(
        id=conv_id,
        customer_id=cust.id,
        status="OPEN",
        assigned_agent_id=None,
    )
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())
    return cust, conv


def test_pin_message_lifecycle_and_auto_expiry(client, mock_db_client):
    agent_headers = _make_agent_headers(mock_db_client)
    _, conv = _seed_conv(mock_db_client)
    msg1 = Message(
        id="msg-1",
        conversation_id=conv.id,
        sender_type="CUSTOMER",
        message_type="TEXT",
        text_body="Important deadline Friday",
        direction="INBOUND",
        delivery_status="DELIVERED",
    )
    msg2 = Message(
        id="msg-2",
        conversation_id=conv.id,
        sender_type="AGENT",
        message_type="TEXT",
        text_body="Updated syllabus link",
        direction="OUTBOUND",
        delivery_status="SENT",
    )
    mock_db_client.collection("messages").document(msg1.id).set(msg1.to_dict())
    mock_db_client.collection("messages").document(msg2.id).set(msg2.to_dict())

    # Invalid duration rejected
    bad = client.patch(
        f"/api/conversations/{conv.id}/messages/{msg1.id}/pin",
        json={"duration": "10y"},
        headers=agent_headers,
    )
    assert bad.status_code == 400

    # Pin msg1 for 24h
    with patch("app.core.socket_events.socketio.emit") as mock_emit:
        res = client.patch(
            f"/api/conversations/{conv.id}/messages/{msg1.id}/pin",
            json={"duration": "24h"},
            headers=agent_headers,
        )
    assert res.status_code == 200
    assert res.json["data"]["pinned_message_id"] == msg1.id
    assert res.json["data"]["pinned_expires_at"] is not None
    assert mock_db_client.collection("messages").document(msg1.id).get().to_dict()["is_pinned"] is True
    mock_emit.assert_called_once()
    assert mock_emit.call_args[0][0] == "message_pinned"

    # Pin msg2 forever -> automatically unpins msg1
    res2 = client.patch(
        f"/api/conversations/{conv.id}/messages/{msg2.id}/pin",
        json={"duration": "forever"},
        headers=agent_headers,
    )
    assert res2.status_code == 200
    assert res2.json["data"]["pinned_expires_at"] is None
    assert mock_db_client.collection("messages").document(msg1.id).get().to_dict()["is_pinned"] is False
    assert mock_db_client.collection("messages").document(msg2.id).get().to_dict()["is_pinned"] is True

    # Unpin msg2
    res3 = client.patch(
        f"/api/conversations/{conv.id}/messages/{msg2.id}/pin",
        json={"duration": "unpin"},
        headers=agent_headers,
    )
    assert res3.status_code == 200
    assert res3.json["data"]["unpinned"] is True
    assert mock_db_client.collection("conversations").document(conv.id).get().to_dict()["pinned_message_id"] is None

    # Auto-expiry check when listing conversations
    expired_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    mock_db_client.collection("conversations").document(conv.id).update({
        "pinned_message_id": msg1.id,
        "pinned_message_preview": "Expired pin",
        "pinned_expires_at": expired_at,
    })
    list_res = client.get("/api/conversations", headers=agent_headers)
    assert list_res.status_code == 200
    item = next(c for c in list_res.json["data"] if c["id"] == conv.id)
    assert item["pinned_message_id"] is None
    assert item["pinned_message_preview"] is None


def test_hosted_zip_and_exe_upload_and_serve(client, mock_db_client, tmp_path):
    _, conv = _seed_conv(mock_db_client, conv_id="conv-hosted", cust_id="cust-hosted")

    with patch("app.services.hosted_media_service._LOCAL_HOSTED_DIR", tmp_path):
        saved = HostedMediaService.save_hosted_file(b"PK\x03\x04archive", "notes bundle.zip", "application/zip")
        assert saved["url_path"].startswith("/api/media/hosted/")

        # Serves file with safe attachment headers
        resp = client.get(saved["url_path"])
        assert resp.status_code == 200
        assert resp.data == b"PK\x03\x04archive"
        assert "attachment" in resp.headers.get("Content-Disposition", "")
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"

        # Unknown file ID -> 404
        assert client.get("/api/media/hosted/nonexistent123/file.zip").status_code == 404

        # WhatsAppService.send_media_message hosts .exe and sends a text link instead of uploading raw exe to Meta
        mock_send_resp = MagicMock()
        mock_send_resp.raise_for_status.return_value = None
        mock_send_resp.json.return_value = {"messages": [{"id": "wamid.hosted1"}]}

        with patch("app.services.whatsapp_service.requests.post", return_value=mock_send_resp) as mock_post, \
             patch("app.core.socket_events.socketio.emit"):
            ok, err = WhatsAppService.send_media_message(
                conv.id, b"MZexe", "application/x-msdownload", "setup.exe", "Installer attached"
            )

        assert isinstance(ok, dict)
        assert ok["media_url"].startswith("/api/media/hosted/")
        assert ok["media_filename"] == "setup.exe"
        assert err is None
        assert mock_post.call_count == 1
        sent_payload = mock_post.call_args.kwargs["json"]
        assert sent_payload["type"] == "text"
        assert "/api/media/hosted/" in sent_payload["text"]["body"]
        assert "setup.exe" in sent_payload["text"]["body"]


def test_catalog_endpoints_and_order_webhook(client, mock_db_client):
    agent_headers = _make_agent_headers(mock_db_client, user_id="agent-cat")
    _, conv = _seed_conv(mock_db_client, conv_id="conv-cat", cust_id="cust-cat")

    # GET /api/admin/catalog returns catalog items from Meta
    mock_catalog_resp = MagicMock()
    mock_catalog_resp.raise_for_status.return_value = None
    mock_catalog_resp.json.return_value = {"data": [{"id": "cat-1", "name": "TutorSolve Courses"}]}

    with patch("requests.get", return_value=mock_catalog_resp):
        cat_res = client.get("/api/admin/catalog", headers=agent_headers)
    assert cat_res.status_code == 200

    # POST /api/conversations/<id>/messages/catalog validation
    bad_cat = client.post(
        f"/api/conversations/{conv.id}/messages/catalog",
        json={"type": "product"},
        headers=agent_headers,
    )
    assert bad_cat.status_code == 400

    # Valid catalog_message with real Meta credentials writes MESSAGE_SENT audit entry
    mock_cat_ok = MagicMock()
    mock_cat_ok.raise_for_status.return_value = None
    mock_cat_ok.json.return_value = {"messages": [{"id": "wamid.cat_msg_1"}]}
    with patch("app.core.config.WHATSAPP_ACCESS_TOKEN", "real_token"), \
         patch("app.core.config.WHATSAPP_PHONE_NUMBER_ID", "123456"), \
         patch("requests.post", return_value=mock_cat_ok), \
         patch("app.core.socket_events.socketio.emit"):
        ok_cat = client.post(
            f"/api/conversations/{conv.id}/messages/catalog",
            json={"type": "catalog_message", "catalog_id": "cat-1", "body_text": "See courses"},
            headers=agent_headers,
        )
    assert ok_cat.status_code == 200
    assert ok_cat.json["data"]["message_type"] == "CATALOG"

    # Incoming type: "order" webhook stores order_details AND emits them on live Socket.IO event
    with patch("app.core.socket_events.socketio.emit") as mock_emit:
        WhatsAppService.process_incoming_message(
            phone="15551234567",
            name="Test Student",
            text="Order: 2 item(s)",
            meta_message_id="wamid.order1",
            msg_type="order",
            order_details={
                "catalog_id": "cat-1",
                "product_items": [{"product_retailer_id": "sku-1", "quantity": 2, "item_price": 49.0, "currency": "USD"}],
                "text": "Please confirm availability",
            },
        )
    stored_docs = [
        d.to_dict() for d in mock_db_client.collection("messages").stream()
        if (d.to_dict() or {}).get("meta_message_id") == "wamid.order1"
    ]
    assert len(stored_docs) == 1
    assert stored_docs[0]["order_details"]["catalog_id"] == "cat-1"
    assert stored_docs[0]["order_details"]["product_items"][0]["product_retailer_id"] == "sku-1"
    new_msg_emits = [c for c in mock_emit.call_args_list if c[0][0] == "new_message"]
    assert new_msg_emits
    assert new_msg_emits[-1][0][1]["message"]["order_details"]["catalog_id"] == "cat-1"


def test_webhook_accepts_order_type_end_to_end(app, client, mock_db_client):
    import hmac

    app.config["WHATSAPP_APP_SECRET"] = "test-order-secret"
    _seed_conv(mock_db_client, conv_id="conv-wh-ord", cust_id="cust-wh-ord", phone="+15559876543")
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "waba-1",
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "contacts": [{"wa_id": "15559876543", "profile": {"name": "Buyer"}}],
                    "messages": [{
                        "id": "wamid.wh_order_99",
                        "from": "15559876543",
                        "timestamp": "1700000000",
                        "type": "order",
                        "order": {
                            "catalog_id": "cat-99",
                            "text": "Ordering calculus pack",
                            "product_items": [
                                {"product_retailer_id": "CALC-1", "quantity": 1, "item_price": 25.0, "currency": "USD"}
                            ],
                        },
                    }],
                }
            }]
        }]
    }
    body = client.application.json.dumps(payload).encode()
    sig = hmac.digest(b"test-order-secret", body, "sha256").hex()
    with patch("app.core.socket_events.socketio.emit"):
        res = client.post(
            "/webhook",
            data=body,
            content_type="application/json",
            headers={"X-Hub-Signature-256": f"sha256={sig}"},
        )

    assert res.status_code == 200
    assert res.json.get("status") == "success"
    stored = [
        d.to_dict() for d in mock_db_client.collection("messages").stream()
        if (d.to_dict() or {}).get("meta_message_id") == "wamid.wh_order_99"
    ]
    assert len(stored) == 1
    assert stored[0]["order_details"]["catalog_id"] == "cat-99"
    assert stored[0]["order_details"]["product_items"][0]["product_retailer_id"] == "CALC-1"


def test_hosted_media_sanitizes_mime_and_blocks_traversal(client, mock_db_client, tmp_path):
    with patch("app.services.hosted_media_service._LOCAL_HOSTED_DIR", tmp_path):
        # Attempt to spoof HTML MIME type on .zip and .exe
        zip_meta = HostedMediaService.save_hosted_file(b"PKdata", "evil.zip", "text/html")
        assert zip_meta["mime_type"] == "application/zip"
        resp = client.get(zip_meta["url_path"])
        assert resp.status_code == 200
        assert resp.headers["Content-Type"] == "application/zip"
        assert resp.headers["X-Content-Type-Options"] == "nosniff"
        assert resp.headers["Cache-Control"] == "private, max-age=3600"

        exe_meta = HostedMediaService.save_hosted_file(b"MZdata", "tool.exe", "image/svg+xml")
        assert exe_meta["mime_type"] == "application/octet-stream"

        # Tampered storage_path pointing outside hosted_media/ is rejected
        mock_db_client.collection("hosted_files").document("badtraversal12").set({
            "id": "badtraversal12",
            "filename": "secret.zip",
            "mime_type": "application/zip",
            "backend": "firebase_storage",
            "storage_path": "../other_bucket/secret.zip",
        })
        assert HostedMediaService.get_hosted_file("badtraversal12") is None


def test_catalog_sends_to_meta_and_rejects_blocked_customer(client, mock_db_client):
    agent_headers = _make_agent_headers(mock_db_client, user_id="agent-cat-meta")
    cust, conv = _seed_conv(mock_db_client, conv_id="conv-cat-meta", cust_id="cust-cat-meta")

    # product requires catalog_id
    missing_cat = client.post(
        f"/api/conversations/{conv.id}/messages/catalog",
        json={"type": "product", "product_retailer_id": "SKU-1"},
        headers=agent_headers,
    )
    assert missing_cat.status_code == 400

    # Meta failure returns 502 and does NOT save a false SENT message
    import requests
    with patch("app.core.config.WHATSAPP_ACCESS_TOKEN", "real_token"), \
         patch("app.core.config.WHATSAPP_PHONE_NUMBER_ID", "123456"), \
         patch("requests.post", side_effect=requests.exceptions.Timeout("timeout")):
        fail_res = client.post(
            f"/api/conversations/{conv.id}/messages/catalog",
            json={"type": "product", "catalog_id": "cat-1", "product_retailer_id": "SKU-1"},
            headers=agent_headers,
        )
    assert fail_res.status_code == 502
    assert not [
        d for d in mock_db_client.collection("messages").stream()
        if (d.to_dict() or {}).get("conversation_id") == conv.id
    ]

    # Meta success posts interactive payload and saves meta_message_id
    mock_meta_ok = MagicMock()
    mock_meta_ok.raise_for_status.return_value = None
    mock_meta_ok.json.return_value = {"messages": [{"id": "wamid.cat_ok"}]}
    with patch("app.core.config.WHATSAPP_ACCESS_TOKEN", "real_token"), \
         patch("app.core.config.WHATSAPP_PHONE_NUMBER_ID", "123456"), \
         patch("requests.post", return_value=mock_meta_ok) as mock_post, \
         patch("app.core.socket_events.socketio.emit"):
        ok_res = client.post(
            f"/api/conversations/{conv.id}/messages/catalog",
            json={
                "type": "product_list",
                "catalog_id": "cat-1",
                "product_retailer_ids": ["SKU-1", "SKU-2"],
                "body_text": "Pick a pack",
            },
            headers=agent_headers,
        )
    assert ok_res.status_code == 200
    sent_json = mock_post.call_args.kwargs["json"]
    assert sent_json["type"] == "interactive"
    assert sent_json["interactive"]["type"] == "product_list"
    assert len(sent_json["interactive"]["action"]["sections"][0]["product_items"]) == 2

    # Customer-level is_blocked is also enforced
    mock_db_client.collection("customers").document(cust.id).update({"is_blocked": True})
    blocked_res = client.post(
        f"/api/conversations/{conv.id}/messages/catalog",
        json={"type": "catalog_message", "body_text": "Blocked test"},
        headers=agent_headers,
    )
    assert blocked_res.status_code == 403


def test_pin_cross_conversation_and_message_list_expiry(client, mock_db_client):
    agent_headers = _make_agent_headers(mock_db_client, user_id="agent-pin-edge")
    _, conv1 = _seed_conv(mock_db_client, conv_id="conv-pin-1", cust_id="cust-pin-1", phone="+15550000001")
    _, conv2 = _seed_conv(mock_db_client, conv_id="conv-pin-2", cust_id="cust-pin-2", phone="+15550000002")

    expired_naive = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(tzinfo=None)
    msg = Message(
        id="msg-exp",
        conversation_id=conv1.id,
        sender_type="CUSTOMER",
        message_type="TEXT",
        text_body="Old pin",
        direction="INBOUND",
        delivery_status="DELIVERED",
        is_pinned=True,
        pin_expires_at=expired_naive,
    )
    mock_db_client.collection("messages").document(msg.id).set(msg.to_dict())

    # Cannot pin msg belonging to conv1 via conv2
    cross = client.patch(
        f"/api/conversations/{conv2.id}/messages/{msg.id}/pin",
        json={"duration": "24h"},
        headers=agent_headers,
    )
    assert cross.status_code == 400

    # Expired pin is automatically cleared in get_messages response (naive datetime safe)
    list_res = client.get(f"/api/conversations/{conv1.id}/messages", headers=agent_headers)
    assert list_res.status_code == 200
    assert list_res.json["data"][0]["is_pinned"] is False
    assert list_res.json["data"][0]["pin_expires_at"] is None


def test_zip_send_through_flask_route_returns_200_and_audits(client, mock_db_client, tmp_path):
    import io

    agent_headers = _make_agent_headers(mock_db_client, user_id="agent-zip-route")
    _, conv = _seed_conv(mock_db_client, conv_id="conv-zip-route", cust_id="cust-zip-route")
    mock_send_resp = MagicMock()
    mock_send_resp.raise_for_status.return_value = None
    mock_send_resp.json.return_value = {"messages": [{"id": "wamid.zip_route_1"}]}

    with patch("app.services.hosted_media_service._LOCAL_HOSTED_DIR", tmp_path), \
         patch("app.services.whatsapp_service.requests.post", return_value=mock_send_resp), \
         patch("app.core.socket_events.socketio.emit"):
        res = client.post(
            f"/api/conversations/{conv.id}/messages",
            data={"file": (io.BytesIO(b"PK\x03\x04zipbytes"), "notes.zip"), "text": "Here is the zip"},
            content_type="multipart/form-data",
            headers=agent_headers,
        )

    assert res.status_code == 200
    assert res.json["status"] == "success"
    assert res.json["data"]["media_url"].startswith("/api/media/hosted/")
    assert res.json["data"]["media_filename"] == "notes.zip"
    audits = [d.to_dict() for d in mock_db_client.collection("audit_logs").stream()]
    assert any(a.get("action") == "MESSAGE_SENT" for a in audits)


def test_hosted_file_expires_after_45_days_and_upload_cap_allows_100mb(client, mock_db_client, tmp_path):
    from app.core.config import HOSTED_FILE_TTL_DAYS, MAX_UPLOAD_SIZE_BYTES

    assert HOSTED_FILE_TTL_DAYS == 45
    assert MAX_UPLOAD_SIZE_BYTES >= 100 * 1024 * 1024 + 1024 * 1024

    with patch("app.services.hosted_media_service._LOCAL_HOSTED_DIR", tmp_path):
        # 31-day-old hosted link MUST still be served under the 45-day contract
        saved_31 = HostedMediaService.save_hosted_file(b"PKok", "still-valid.zip", "application/zip")
        created_31 = datetime.now(timezone.utc) - timedelta(days=31)
        mock_db_client.collection("hosted_files").document(saved_31["id"]).update({
            "created_at": created_31,
            "expires_at": created_31 + timedelta(days=45),
        })
        assert client.get(saved_31["url_path"]).status_code == 200

        # 46-day-old hosted link MUST return 410 Gone
        saved_46 = HostedMediaService.save_hosted_file(b"PKold", "expired.zip", "application/zip")
        created_46 = datetime.now(timezone.utc) - timedelta(days=46)
        mock_db_client.collection("hosted_files").document(saved_46["id"]).update({
            "created_at": created_46,
            "expires_at": created_46 + timedelta(days=45),
        })
        assert client.get(saved_46["url_path"]).status_code == 410


def test_hosted_media_refuses_tmp_fallback_outside_dev():
    import pytest

    with patch("app.services.hosted_media_service.FIREBASE_STORAGE_BUCKET", None), \
         patch.dict("os.environ", {"FLASK_ENV": "production", "ALLOW_LOCAL_HOSTED_MEDIA": ""}, clear=False), \
         patch("flask.has_app_context", return_value=False):
        with pytest.raises(RuntimeError, match="FIREBASE_STORAGE_BUCKET"):
            HostedMediaService.save_hosted_file(b"PKdata", "prod.zip", "application/zip")


def test_pin_transaction_failure_does_not_fallback_to_non_atomic_writes(client, mock_db_client):
    agent_headers = _make_agent_headers(mock_db_client, user_id="agent-txn-fail")
    _, conv = _seed_conv(mock_db_client, conv_id="conv-txn-fail", cust_id="cust-txn-fail")
    msg = Message(
        id="msg-txn", conversation_id=conv.id, sender_type="CUSTOMER",
        message_type="TEXT", text_body="Pin me", direction="INBOUND", delivery_status="DELIVERED",
    )
    mock_db_client.collection("messages").document(msg.id).set(msg.to_dict())

    mock_db_client.transaction = MagicMock(return_value=MagicMock())
    try:
        with patch("google.cloud.firestore.transactional", lambda fn: lambda txn: (_ for _ in ()).throw(RuntimeError("Aborted"))):
            res = client.patch(
                f"/api/conversations/{conv.id}/messages/{msg.id}/pin",
                json={"duration": "24h"},
                headers=agent_headers,
            )
    finally:
        delattr(mock_db_client, "transaction")

    assert res.status_code == 500
    assert mock_db_client.collection("conversations").document(conv.id).get().to_dict().get("pinned_message_id") is None


def test_webhook_accepts_sticker_message_end_to_end(app, client, mock_db_client):
    import hmac

    app.config["WHATSAPP_APP_SECRET"] = "test-sticker-secret"
    _seed_conv(mock_db_client, conv_id="conv-wh-stk", cust_id="cust-wh-stk", phone="+15551112222")
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "waba-1",
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "contacts": [{"wa_id": "15551112222", "profile": {"name": "Fun Student"}}],
                    "messages": [{
                        "id": "wamid.wh_sticker_1",
                        "from": "15551112222",
                        "timestamp": "1700000100",
                        "type": "sticker",
                        "sticker": {
                            "id": "987654321",
                            "mime_type": "image/webp",
                            "sha256": "abc",
                            "animated": True,
                        },
                    }],
                }
            }]
        }]
    }
    body = client.application.json.dumps(payload).encode()
    sig = hmac.digest(b"test-sticker-secret", body, "sha256").hex()
    with patch("app.core.socket_events.socketio.emit") as mock_emit:
        res = client.post(
            "/webhook",
            data=body,
            content_type="application/json",
            headers={"X-Hub-Signature-256": f"sha256={sig}"},
        )

    assert res.status_code == 200
    assert res.json.get("status") == "success"
    stored = [
        d.to_dict() for d in mock_db_client.collection("messages").stream()
        if (d.to_dict() or {}).get("meta_message_id") == "wamid.wh_sticker_1"
    ]
    assert len(stored) == 1
    assert stored[0]["message_type"] == "STICKER"
    assert stored[0]["media_url"] == "/api/media/987654321"
    assert stored[0]["media_mime_type"] == "image/webp"
    new_msg_emits = [c for c in mock_emit.call_args_list if c[0][0] == "new_message"]
    assert new_msg_emits[-1][0][1]["message"]["message_type"] == "STICKER"
    assert new_msg_emits[-1][0][1]["message"]["preview"] == "Sticker"


def test_multipart_upload_prefers_explicit_filename_over_cache_uuid(client, mock_db_client, tmp_path):
    import io

    agent_headers = _make_agent_headers(mock_db_client, user_id="agent-fname")
    _, conv = _seed_conv(mock_db_client, conv_id="conv-fname", cust_id="cust-fname")
    mock_send_resp = MagicMock()
    mock_send_resp.raise_for_status.return_value = None
    mock_send_resp.json.return_value = {"messages": [{"id": "wamid.fname_1"}]}

    with patch("app.services.hosted_media_service._LOCAL_HOSTED_DIR", tmp_path), \
         patch("app.services.whatsapp_service.requests.post", return_value=mock_send_resp) as mock_post, \
         patch("app.core.socket_events.socketio.emit"):
        res = client.post(
            f"/api/conversations/{conv.id}/messages",
            data={
                "file": (io.BytesIO(b"PK\x03\x04zip"), "d257eab3-72a0-4317-ab16-063d33269d82.zip"),
                "filename": "test-95mb.zip",
                "text": "Uploaded",
            },
            content_type="multipart/form-data",
            headers=agent_headers,
        )

    assert res.status_code == 200
    assert res.json["data"]["media_filename"] == "test-95mb.zip"
    assert "test-95mb.zip" in res.json["data"]["media_url"]
    assert "d257eab3" not in res.json["data"]["media_url"]
    sent_body = mock_post.call_args.kwargs["json"]["text"]["body"]
    assert "test-95mb.zip" in sent_body
    assert "d257eab3" not in sent_body


def test_stale_unpin_cannot_clear_replacement_pin(client, mock_db_client):
    agent_headers = _make_agent_headers(mock_db_client, user_id="agent-stale-unpin")
    _, conv = _seed_conv(mock_db_client, conv_id="conv-stale-pin", cust_id="cust-stale-pin")
    for mid, text in [("msg-A", "First"), ("msg-B", "Second")]:
        m = Message(
            id=mid, conversation_id=conv.id, sender_type="CUSTOMER",
            message_type="TEXT", text_body=text, direction="INBOUND", delivery_status="DELIVERED",
        )
        mock_db_client.collection("messages").document(mid).set(m.to_dict())

    assert client.patch(f"/api/conversations/{conv.id}/messages/msg-A/pin", json={"duration": "24h"}, headers=agent_headers).status_code == 200
    assert client.patch(f"/api/conversations/{conv.id}/messages/msg-B/pin", json={"duration": "7d"}, headers=agent_headers).status_code == 200

    # Stale unpin of msg-A MUST NOT clear msg-B banner!
    with patch("app.core.socket_events.socketio.emit") as mock_emit:
        stale = client.patch(f"/api/conversations/{conv.id}/messages/msg-A/pin", json={"duration": "unpin"}, headers=agent_headers)
    assert stale.status_code == 409
    mock_emit.assert_not_called()

    conv_after = mock_db_client.collection("conversations").document(conv.id).get().to_dict()
    assert conv_after["pinned_message_id"] == "msg-B"
    assert mock_db_client.collection("messages").document("msg-B").get().to_dict()["is_pinned"] is True
    assert mock_db_client.collection("messages").document("msg-A").get().to_dict()["is_pinned"] is False


def test_catalog_enforces_window_credentials_30_item_cap_and_audit(client, mock_db_client):
    agent_headers = _make_agent_headers(mock_db_client, user_id="agent-cat-rules")
    _, conv = _seed_conv(mock_db_client, conv_id="conv-cat-rules", cust_id="cust-cat-rules")

    # 1. Dummy Meta credentials -> 503 and NO false SENT message
    with patch("app.core.config.WHATSAPP_ACCESS_TOKEN", "dummy_access_token"), \
         patch("app.core.config.WHATSAPP_PHONE_NUMBER_ID", "dummy_phone_id"):
        no_creds = client.post(
            f"/api/conversations/{conv.id}/messages/catalog",
            json={"type": "catalog_message", "body_text": "No creds"},
            headers=agent_headers,
        )
    assert no_creds.status_code == 503

    # 2. Expired 24h window -> 403
    mock_db_client.collection("conversations").document(conv.id).update({
        "whatsapp_window_expires_at": datetime.now(timezone.utc) - timedelta(hours=2),
    })
    with patch("app.core.config.WHATSAPP_ACCESS_TOKEN", "real_token"), \
         patch("app.core.config.WHATSAPP_PHONE_NUMBER_ID", "123456"), \
         patch("requests.post") as mock_post:
        expired = client.post(
            f"/api/conversations/{conv.id}/messages/catalog",
            json={"type": "catalog_message", "body_text": "Expired"},
            headers=agent_headers,
        )
    assert expired.status_code == 403
    mock_post.assert_not_called()

    # 3. 35 SKUs -> capped to 30 in BOTH Meta payload and persisted Firestore record + MESSAGE_SENT audit
    mock_db_client.collection("conversations").document(conv.id).update({
        "whatsapp_window_expires_at": datetime.now(timezone.utc) + timedelta(hours=12),
    })
    mock_ok = MagicMock()
    mock_ok.raise_for_status.return_value = None
    mock_ok.json.return_value = {"messages": [{"id": "wamid.cat_30"}]}
    skus = [f"SKU-{i}" for i in range(35)]
    with patch("app.core.config.WHATSAPP_ACCESS_TOKEN", "real_token"), \
         patch("app.core.config.WHATSAPP_PHONE_NUMBER_ID", "123456"), \
         patch("requests.post", return_value=mock_ok) as mock_post, \
         patch("app.core.socket_events.socketio.emit"):
        ok_res = client.post(
            f"/api/conversations/{conv.id}/messages/catalog",
            json={"type": "product_list", "catalog_id": "cat-1", "product_retailer_ids": skus},
            headers=agent_headers,
        )
    assert ok_res.status_code == 200
    assert len(mock_post.call_args.kwargs["json"]["interactive"]["action"]["sections"][0]["product_items"]) == 30
    assert len(ok_res.json["data"]["order_details"]["product_retailer_ids"]) == 30
    audits = [d.to_dict() for d in mock_db_client.collection("audit_logs").stream()]
    assert any(a.get("action") == "MESSAGE_SENT" and a.get("entity_id") == ok_res.json["data"]["id"] for a in audits)


def test_get_catalog_follows_pagination_and_propagates_product_failures(client, mock_db_client):
    agent_headers = _make_agent_headers(mock_db_client, user_id="agent-cat-page")

    cat_resp = MagicMock()
    cat_resp.raise_for_status.return_value = None
    cat_resp.json.return_value = {"data": [{"id": "cat-1", "name": "Main"}]}

    page1_resp = MagicMock()
    page1_resp.ok = True
    page1_resp.raise_for_status.return_value = None
    page1_resp.json.return_value = {
        "data": [{"id": "p1", "retailer_id": "SKU-1", "name": "Item 1"}],
        "paging": {"next": "https://graph.facebook.com/v25.0/cat-1/products?after=cursor1"},
    }

    page2_resp = MagicMock()
    page2_resp.ok = True
    page2_resp.raise_for_status.return_value = None
    page2_resp.json.return_value = {
        "data": [{"id": "p2", "retailer_id": "SKU-2", "name": "Item 2"}],
        "paging": {},
    }

    with patch("app.core.config.WHATSAPP_ACCESS_TOKEN", "real_token"), \
         patch("app.core.config.WHATSAPP_BUSINESS_ACCOUNT_ID", "waba_123"), \
         patch("requests.get", side_effect=[cat_resp, page1_resp, page2_resp]) as mock_get:
        res = client.get("/api/admin/catalog", headers=agent_headers)

    assert res.status_code == 200
    assert [p["retailer_id"] for p in res.json["data"]["products"]] == ["SKU-1", "SKU-2"]
    assert mock_get.call_count == 3

    # Upstream product failure must return 502 (not 200 with empty products)
    import requests as req_lib

    fail_resp = MagicMock()
    fail_resp.ok = False
    fail_resp.status_code = 500
    fail_resp.raise_for_status.side_effect = req_lib.exceptions.HTTPError("Meta 500")

    with patch("app.core.config.WHATSAPP_ACCESS_TOKEN", "real_token"), \
         patch("app.core.config.WHATSAPP_BUSINESS_ACCOUNT_ID", "waba_123"), \
         patch("requests.get", side_effect=[cat_resp, fail_resp]):
        err_res = client.get("/api/admin/catalog", headers=agent_headers)

    assert err_res.status_code == 502
    assert err_res.json["status"] == "error"
