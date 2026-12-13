from app.core.phone_utils import extract_country_from_phone
from app.models.customer import Customer
from app.core.security import hash_phone, encrypt_phone, create_access_token
from app.models.user import User


def test_extract_country_from_phone_numbers():
    assert extract_country_from_phone("919876543210") == ("IN", "India")
    assert extract_country_from_phone("+14155552671") == ("US", "United States")
    assert extract_country_from_phone("+447700900077") == ("GB", "United Kingdom")
    assert extract_country_from_phone("invalid-number") == (None, "Unknown")
    assert extract_country_from_phone("") == (None, "Unknown")


def test_customer_model_and_conversations_include_country_without_phone_leak(app, client, mock_db_client):
    agent = User(full_name="Agent", email="agent@c.com", password_hash="h", role="AGENT")
    mock_db_client.collection("users").document(agent.id).set(agent.to_dict())

    cust = Customer(
        phone_hash=hash_phone("919876543210"),
        real_phone_number_encrypted=encrypt_phone("919876543210"),
        masked_id="ABC1234",
        whatsapp_name="Rahul",
        country_code="IN",
        country_name="India",
    )
    mock_db_client.collection("customers").document(cust.id).set(cust.to_dict())
    mock_db_client.collection("conversations").document("conv-c1").set({
        "id": "conv-c1",
        "customer_id": cust.id,
        "status": "OPEN",
        "unread_count": 1,
        "last_message_at": None,
        "assigned_agent_id": agent.id,
    })

    token = create_access_token(user_id=agent.id, role="AGENT")
    resp = client.get("/api/conversations", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200
    row = resp.json["data"][0]
    assert row["country_code"] == "IN"
    assert row["country_name"] == "India"
    serialized = str(resp.json)
    assert "919876543210" not in serialized
    assert "+91" not in serialized
