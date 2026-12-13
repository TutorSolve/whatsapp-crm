from datetime import datetime, timedelta, timezone
from app.models.customer import Customer
from app.models.conversation import Conversation
from app.models.user import User
from app.core.security import create_access_token, encrypt_phone, hash_phone, hash_password


def _seed_admin_token(mock_db_client) -> str:
    admin = User(
        full_name="Admin User",
        email="admin@test.com",
        password_hash=hash_password("adminpass123"),
        role="ADMIN",
    )
    mock_db_client.collection("users").document(admin.id).set(admin.to_dict())
    return create_access_token(user_id=admin.id, role="ADMIN")


def test_audit_logs_returns_human_readable_summary_and_hides_raw_phones(client, mock_db_client):
    admin_token = _seed_admin_token(mock_db_client)
    agent = User(
        full_name="Agent Priya",
        email="priya@crm.com",
        password_hash=hash_password("pass1234"),
        role="AGENT",
    )
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())

    raw_phone = "919876543210"
    cust = Customer(
        phone_hash=hash_phone(raw_phone),
        real_phone_number_encrypted=encrypt_phone(raw_phone),
        masked_id="HSP3063",
        whatsapp_name="Priya Nair",
        country_code="IN",
        country_name="India",
    )
    mock_db_client.collection("customers").document(cust.id).set(cust.to_dict())

    conv = Conversation(customer_id=cust.id, status="OPEN")
    mock_db_client.collection("conversations").document(conv.id).set(conv.to_dict())

    base_ts = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    logs = [
        {
            "user_id": agent.id,
            "action": "CONVERSATION_MARKED_READ",
            "entity_type": "CONVERSATION",
            "entity_id": conv.id,
            "ip_address": "127.0.0.1",
            "timestamp": base_ts + timedelta(minutes=1),
        },
        {
            "user_id": agent.id,
            "action": "CONVERSATION_ASSIGNED",
            "entity_type": "CONVERSATION",
            "entity_id": conv.id,
            "ip_address": "127.0.0.1",
            "details": {"assigned_agent_id": agent.id},
            "timestamp": base_ts + timedelta(minutes=2),
        },
        {
            "user_id": None,
            "action": "LOGIN_FAILED",
            "entity_type": "USER",
            "entity_id": None,
            "ip_address": "203.0.113.55",
            "details": {"email": "attacker@example.com", "reason": "invalid_credentials"},
            "timestamp": base_ts + timedelta(minutes=3),
        },
        {
            "user_id": agent.id,
            "action": "REVEAL_NUMBER",
            "entity_type": "CUSTOMER",
            "entity_id": cust.id,
            "ip_address": "127.0.0.1",
            "timestamp": base_ts + timedelta(minutes=4),
        },
    ]
    for item in logs:
        mock_db_client.collection("audit_logs").add(item)

    client.set_cookie("access_token", admin_token)
    res = client.get("/api/admin/audit-logs")
    assert res.status_code == 200
    body = res.get_json()
    entries = body["data"]
    assert len(entries) == 4
    assert body["pagination"]["has_more"] is False

    # Never leak raw phone or ciphertext anywhere
    assert raw_phone not in res.get_data(as_text=True)

    reveal_entry = entries[0]
    assert reveal_entry["action_label"] == "Revealed Phone Number"
    assert reveal_entry["category"] == "SECURITY"
    assert reveal_entry["severity"] == "critical"
    assert "Priya Nair (HSP3063)" in reveal_entry["entity_label"]

    failed_entry = entries[1]
    assert failed_entry["category"] == "AUTH"
    assert "attacker@example.com" in failed_entry["summary"]
    assert failed_entry["user"]["email"] == "attacker@example.com"

    assigned_entry = entries[2]
    assert assigned_entry["category"] == "INBOX"
    assert "Agent Priya" in assigned_entry["summary"]
    assert "Priya Nair (HSP3063)" in assigned_entry["entity_label"]

    read_entry = entries[3]
    assert read_entry["action_label"] == "Marked Chat Read"
    assert "Priya Nair (HSP3063)" in read_entry["summary"]


def test_audit_logs_supports_filtering_and_cursor_pagination(client, mock_db_client):
    admin_token = _seed_admin_token(mock_db_client)
    base_ts = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
    for i in range(5):
        mock_db_client.collection("audit_logs").add({
            "user_id": None,
            "action": "LOGIN_FAILED" if i % 2 == 0 else "CONVERSATION_MARKED_READ",
            "entity_type": "USER" if i % 2 == 0 else "CONVERSATION",
            "entity_id": f"ent-{i}",
            "ip_address": f"198.51.100.{i + 1}",
            "details": {"email": f"user{i}@crm.com"} if i % 2 == 0 else None,
            "timestamp": base_ts + timedelta(minutes=i),
        })

    client.set_cookie("access_token", admin_token)

    # Filter by category=AUTH (should match i=0, 2, 4 -> 3 entries) with page size 2
    p1 = client.get("/api/admin/audit-logs?category=AUTH&limit=2")
    assert p1.status_code == 200
    b1 = p1.get_json()
    assert len(b1["data"]) == 2
    assert b1["pagination"]["has_more"] is True
    assert b1["pagination"]["next_cursor"]
    assert all(item["category"] == "AUTH" for item in b1["data"])

    p2 = client.get(f"/api/admin/audit-logs?category=AUTH&limit=2&cursor={b1['pagination']['next_cursor']}")
    assert p2.status_code == 200
    b2 = p2.get_json()
    assert len(b2["data"]) == 1
    assert b2["pagination"]["has_more"] is False

    # Search filter by IP or text
    search_res = client.get("/api/admin/audit-logs?search=198.51.100.4")
    assert search_res.status_code == 200
    assert len(search_res.get_json()["data"]) == 1


def test_filtered_audit_logs_returns_scan_continuation_cursor_when_window_has_no_matches(app, mock_db_client):
    from app.services.audit_presenter import query_audit_logs

    base_ts = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)
    # Oldest entry matches SECURITY; 3 newer entries are INBOX (outside SECURITY)
    mock_db_client.collection("audit_logs").document("oldest-sec").set({
        "user_id": None,
        "action": "REVEAL_NUMBER",
        "entity_type": "CUSTOMER",
        "entity_id": "cust-sec",
        "ip_address": "127.0.0.1",
        "timestamp": base_ts,
    })
    for i in range(1, 4):
        mock_db_client.collection("audit_logs").document(f"inbox-{i}").set({
            "user_id": None,
            "action": "CONVERSATION_MARKED_READ",
            "entity_type": "CONVERSATION",
            "entity_id": f"conv-{i}",
            "ip_address": "127.0.0.1",
            "timestamp": base_ts + timedelta(minutes=i),
        })

    with app.app_context():
        page1, meta1 = query_audit_logs(limit=1, category="SECURITY", max_scan=2)
        assert page1 == []
        assert meta1["has_more"] is True
        assert meta1["next_cursor"] is not None

        page2, meta2 = query_audit_logs(limit=1, cursor_id=meta1["next_cursor"], category="SECURITY", max_scan=2)
        assert len(page2) == 1
        assert page2[0]["id"] == "oldest-sec"
        assert meta2["has_more"] is False
