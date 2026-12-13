from app.models.customer import Customer
from app.core.security import encrypt_phone, hash_phone
from scripts.backfill_country_codes import backfill_customer_countries


def test_backfill_country_codes_is_idempotent_and_supports_dry_run(app, mock_db_client):
    c_missing = Customer(
        phone_hash=hash_phone("919876543210"),
        real_phone_number_encrypted=encrypt_phone("919876543210"),
        masked_id="AAA1001",
    )
    c_done = Customer(
        phone_hash=hash_phone("14155552671"),
        real_phone_number_encrypted=encrypt_phone("14155552671"),
        masked_id="AAA1002",
        country_code="US",
        country_name="United States",
    )
    mock_db_client.collection("customers").document(c_missing.id).set(c_missing.to_dict())
    mock_db_client.collection("customers").document(c_done.id).set(c_done.to_dict())

    dry_summary = backfill_customer_countries(mock_db_client, dry_run=True)
    assert dry_summary == {"total": 2, "updated": 1, "skipped": 1, "failed": 0}
    unchanged = mock_db_client.collection("customers").document(c_missing.id).get().to_dict()
    assert unchanged["country_code"] is None

    summary = backfill_customer_countries(mock_db_client, dry_run=False)
    assert summary == {"total": 2, "updated": 1, "skipped": 1, "failed": 0}

    updated = mock_db_client.collection("customers").document(c_missing.id).get().to_dict()
    assert updated["country_code"] == "IN"
    assert updated["country_name"] == "India"

    repeat = backfill_customer_countries(mock_db_client, dry_run=False)
    assert repeat == {"total": 2, "updated": 0, "skipped": 2, "failed": 0}


def test_backfill_skips_corrupted_or_mismatched_fernet_without_writing_unknown(app, mock_db_client):
    c_bad_key = Customer(
        phone_hash=hash_phone("919999888877"),
        real_phone_number_encrypted="gAAAAABrFufiFakeDifferentEncryptionKeyToken==",
        masked_id="ERR1001",
    )
    mock_db_client.collection("customers").document(c_bad_key.id).set(c_bad_key.to_dict())

    summary = backfill_customer_countries(mock_db_client, dry_run=False)
    assert summary == {"total": 1, "updated": 0, "skipped": 0, "failed": 1}

    unchanged = mock_db_client.collection("customers").document(c_bad_key.id).get().to_dict()
    assert unchanged["country_code"] is None
    assert unchanged["country_name"] is None


def test_backfill_cli_refuses_default_db_without_explicit_flag(monkeypatch):
    import pytest
    import sys
    from scripts import backfill_country_codes

    monkeypatch.delenv("FIRESTORE_DATABASE_ID", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **kw: None)
    monkeypatch.setattr(sys, "argv", ["backfill_country_codes.py", "--dry-run"])

    with pytest.raises(SystemExit) as exc_info:
        backfill_country_codes.main()
    assert exc_info.value.code != 0
