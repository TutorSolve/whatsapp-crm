from app.models.user import User
from app.core.security import hash_password
from scripts.set_otp_exempt import update_user_otp_exempt


def test_set_otp_exempt_toggles_flag_and_audits(app, mock_db_client):
    reviewer = User(
        full_name="Play Reviewer",
        email="reviewer@tutorsolve.com",
        password_hash=hash_password("pass123"),
        role="AGENT",
    )
    mock_db_client.collection("users").document(reviewer.id).set(reviewer.to_dict())

    assert update_user_otp_exempt(mock_db_client, "missing@tutorsolve.com", enabled=True) is False
    assert update_user_otp_exempt(mock_db_client, "reviewer@tutorsolve.com", enabled=True) is True
    assert mock_db_client.collection("users").document(reviewer.id).get().to_dict()["otp_exempt"] is True

    assert update_user_otp_exempt(mock_db_client, "reviewer@tutorsolve.com", enabled=False) is True
    assert mock_db_client.collection("users").document(reviewer.id).get().to_dict()["otp_exempt"] is False

    actions = [d.to_dict()["action"] for d in mock_db_client.collection("audit_logs").stream()]
    assert actions.count("OTP_EXEMPT_UPDATED") == 2


def test_set_otp_exempt_cli_refuses_default_db_without_explicit_flag(monkeypatch):
    import pytest
    import sys
    from scripts import set_otp_exempt

    monkeypatch.delenv("FIRESTORE_DATABASE_ID", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **kw: None)
    monkeypatch.setattr(sys, "argv", ["set_otp_exempt.py", "--email", "a@b.com", "--enable"])

    with pytest.raises(SystemExit) as exc_info:
        set_otp_exempt.main()
    assert exc_info.value.code != 0
