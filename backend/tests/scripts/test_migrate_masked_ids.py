import re
from app.core.security import encrypt_phone, hash_phone
from app.models.customer import Customer


def test_migrate_customer_masked_ids_converts_legacy_and_preserves_valid(app, mock_db_client):
    from scripts.migrate_masked_ids import migrate_customer_masked_ids

    legacy_1 = Customer(
        id="c1",
        phone_hash=hash_phone("111"),
        real_phone_number_encrypted=encrypt_phone("111"),
        masked_id="Lead-a1b2c3d4",
        whatsapp_name="Rahul",
    )
    legacy_2 = Customer(
        id="c2",
        phone_hash=hash_phone("222"),
        real_phone_number_encrypted=encrypt_phone("222"),
        masked_id="L-99",
        whatsapp_name="Priya",
    )
    already_migrated = Customer(
        id="c3",
        phone_hash=hash_phone("333"),
        real_phone_number_encrypted=encrypt_phone("333"),
        masked_id="ABF3030",
        whatsapp_name="Amit",
    )
    for cust in (legacy_1, legacy_2, already_migrated):
        mock_db_client.collection("customers").document(cust.id).set(cust.to_dict())

    summary = migrate_customer_masked_ids(mock_db_client, dry_run=False)

    assert summary["migrated"] == 2
    assert summary["skipped"] == 1

    c1_after = mock_db_client.collection("customers").document("c1").get().to_dict()["masked_id"]
    c2_after = mock_db_client.collection("customers").document("c2").get().to_dict()["masked_id"]
    c3_after = mock_db_client.collection("customers").document("c3").get().to_dict()["masked_id"]

    assert re.fullmatch(r"[A-Z]{3}[0-9]{4}", c1_after)
    assert re.fullmatch(r"[A-Z]{3}[0-9]{4}", c2_after)
    assert c3_after == "ABF3030"
    assert len({c1_after, c2_after, c3_after}) == 3


def test_migrate_customer_masked_ids_dry_run_does_not_write(app, mock_db_client):
    from scripts.migrate_masked_ids import migrate_customer_masked_ids

    legacy = Customer(
        id="c-dry",
        phone_hash=hash_phone("444"),
        real_phone_number_encrypted=encrypt_phone("444"),
        masked_id="Lead-dryrun",
    )
    mock_db_client.collection("customers").document(legacy.id).set(legacy.to_dict())

    summary = migrate_customer_masked_ids(mock_db_client, dry_run=True)

    assert summary["migrated"] == 1
    assert mock_db_client.collection("customers").document("c-dry").get().to_dict()["masked_id"] == "Lead-dryrun"
