import pytest
from app.core.security import encrypt_phone, decrypt_phone, hash_phone, generate_masked_id
import hashlib
from app.core.config import ENCRYPTION_KEY

def test_encrypt_decrypt_phone(app):
    """
    Test that encrypt_phone and decrypt_phone are inverses of each other
    and that the encrypted value differs from the plaintext.
    """
    with app.app_context():
        phone = "1234567890"
        encrypted = encrypt_phone(phone)
        
        assert encrypted != phone
        assert len(encrypted) > len(phone)
        
        decrypted = decrypt_phone(encrypted)
        assert decrypted == phone

def test_encrypt_is_nondeterministic(app):
    """
    Test that encrypting the same phone number twice yields different ciphertexts
    (due to random IV in Fernet).
    """
    with app.app_context():
        phone = "5551234567"
        enc1 = encrypt_phone(phone)
        enc2 = encrypt_phone(phone)
        
        assert enc1 != enc2
        assert decrypt_phone(enc1) == phone
        assert decrypt_phone(enc2) == phone

def test_hash_phone(app):
    """
    Test that hash_phone is deterministic and irreversible (one-way).
    """
    with app.app_context():
        phone = "5551234567"
        hash1 = hash_phone(phone)
        hash2 = hash_phone(phone)
        
        assert hash1 == hash2
        assert hash1 != phone
        # Should be a fixed length hex string (SHA-256)
        assert len(hash1) == 64 

def test_encrypt_non_string_input(app):
    with app.app_context():
        import pytest
        with pytest.raises(ValueError, match="Phone number must be a valid string"):
            encrypt_phone(12345)
        
        with pytest.raises(ValueError, match="Phone number must be a valid string"):
            hash_phone(12345)

def test_encrypt_empty_string_raises_error(app):
    with app.app_context():
        import pytest
        with pytest.raises(ValueError, match="Phone number cannot be empty"):
            encrypt_phone("")

        with pytest.raises(ValueError, match="Phone number cannot be empty"):
            hash_phone("")

def test_decrypt_invalid_token_raises_error(app):
    with app.app_context():
        import pytest
        with pytest.raises(ValueError, match="Invalid or corrupted encryption token"):
            decrypt_phone("not-a-valid-token")

def test_masked_id_is_not_derivable_from_the_phone_number(app):
    """
    An agent must not be able to confirm a customer's identity by guessing
    their phone number and computing a hash themselves, so masked_id must
    NOT be a deterministic function of the phone (or its hash) -- it takes
    no phone-derived input at all.
    """
    with app.app_context():
        phone = "16505559999"
        phone_hash = hash_phone(phone)

        masked_id = generate_masked_id()

        assert phone_hash[:8] not in masked_id

def test_masked_id_is_not_deterministic(app):
    """
    Calling the generator twice must not produce the same label, otherwise
    it would still be guessable/replayable like the old hash-based scheme.
    """
    with app.app_context():
        ids = {generate_masked_id() for _ in range(20)}
        assert len(ids) == 20

def test_masked_id_matches_aaa1234_format(app):
    """Customer codes must follow the 3-uppercase-letters + 4-digits format (e.g. ABF3030)."""
    import re
    with app.app_context():
        for _ in range(50):
            code = generate_masked_id()
            assert re.fullmatch(r"[A-Z]{3}[0-9]{4}", code), f"Unexpected code format: {code}"

def test_generate_unique_masked_id_skips_collisions(app, mock_db_client, mocker):
    """Uniqueness check must retry when Firestore already contains the candidate code."""
    from app.core.security import generate_unique_masked_id
    mock_db_client.collection("customers").document("cust-existing").set({"masked_id": "ABF3030"})
    mocker.patch("app.core.security.generate_masked_id", side_effect=["ABF3030", "XYZ9012"])

    code = generate_unique_masked_id(mock_db_client.collection("customers"))
    assert code == "XYZ9012"

def test_generate_unique_masked_id_raises_after_max_attempts(app, mock_db_client, mocker):
    from app.core.security import generate_unique_masked_id
    mock_db_client.collection("customers").document("cust-existing").set({"masked_id": "DUP0001"})
    mocker.patch("app.core.security.generate_masked_id", return_value="DUP0001")

    with pytest.raises(RuntimeError, match="unique masked_id"):
        generate_unique_masked_id(mock_db_client.collection("customers"), max_attempts=3)

