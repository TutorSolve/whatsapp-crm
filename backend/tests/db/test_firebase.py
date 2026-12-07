import pytest
import firebase_admin
from flask import Flask
from app.db.firebase import FirebaseDB

def test_init_app_does_not_raise_when_unconfigured(monkeypatch):
    """
    Local dev/test with no FIREBASE_SERVICE_ACCOUNT_B64 set is expected and
    must not crash the app -- it just means Firestore isn't wired up yet.
    """
    monkeypatch.delenv("FIREBASE_SERVICE_ACCOUNT_B64", raising=False)
    monkeypatch.setattr(firebase_admin, "_apps", {})
    app = Flask(__name__)
    db = FirebaseDB()

    db.init_app(app)  # must not raise

def test_init_app_fails_fast_on_invalid_credentials(monkeypatch):
    """
    A FIREBASE_SERVICE_ACCOUNT_B64 that's set but malformed is a real
    misconfiguration, not an expected dev-mode state. It must fail loudly at
    startup (CODING_STANDARDS.md's Fail Fast rule) instead of leaving
    db.client as None, which would otherwise surface as an opaque
    'NoneType has no attribute collection' deep inside a request handler.
    """
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_B64", "not-valid-base64-or-json")
    monkeypatch.setattr(firebase_admin, "_apps", {})
    app = Flask(__name__)
    db = FirebaseDB()

    with pytest.raises(Exception):
        db.init_app(app)


def test_init_app_uses_firestore_database_id_when_configured(monkeypatch, mocker, caplog):
    import base64
    import json
    import logging

    payload = base64.b64encode(json.dumps({"project_id": "test-proj"}).encode()).decode()
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_B64", payload)
    monkeypatch.setenv("FIRESTORE_DATABASE_ID", "dev")
    monkeypatch.setattr(firebase_admin, "_apps", {})

    mocker.patch("app.db.firebase.credentials.Certificate", return_value=object())
    mocker.patch("app.db.firebase.firebase_admin.initialize_app")
    mock_client_fn = mocker.patch("app.db.firebase.firestore.client", return_value="dev-client")

    app = Flask(__name__)
    db = FirebaseDB()
    with caplog.at_level(logging.INFO):
        db.init_app(app)

    mock_client_fn.assert_called_once_with(database_id="dev")
    assert db.client == "dev-client"
    assert any("dev" in rec.message for rec in caplog.records)


def test_init_app_uses_default_database_when_firestore_database_id_blank(monkeypatch, mocker, caplog):
    import base64
    import json
    import logging

    payload = base64.b64encode(json.dumps({"project_id": "test-proj"}).encode()).decode()
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_B64", payload)
    monkeypatch.setenv("FIRESTORE_DATABASE_ID", "   ")
    monkeypatch.setattr(firebase_admin, "_apps", {})

    mocker.patch("app.db.firebase.credentials.Certificate", return_value=object())
    mocker.patch("app.db.firebase.firebase_admin.initialize_app")
    mock_client_fn = mocker.patch("app.db.firebase.firestore.client", return_value="default-client")

    app = Flask(__name__)
    db = FirebaseDB()
    with caplog.at_level(logging.INFO):
        db.init_app(app)

    mock_client_fn.assert_called_once_with(database_id=None)
    assert db.client == "default-client"
    assert any("(default)" in rec.message for rec in caplog.records)


