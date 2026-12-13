import pytest
from app import create_app
from mockfirestore import MockFirestore

@pytest.fixture(autouse=True)
def mock_db_client(mocker):
    from app.services.search_index import search_index
    search_index.clear()
    mock_db = MockFirestore()
    mocker.patch('app.db.firebase.db.client', mock_db)
    return mock_db

@pytest.fixture
def app(mock_db_client, monkeypatch, mocker):
    monkeypatch.setenv("TRUSTED_PROXY_NETWORKS", "127.0.0.1/32")
    monkeypatch.setenv("TRUSTED_PROXY_COUNT", "1")
    mocker.patch("app.core.socket_events.socketio.start_background_task",
                 side_effect=lambda target, *args: target(*args))
    app = create_app({
        "TESTING": True,
        "WHATSAPP_APP_SECRET": "test-app-secret",
    })
    with app.app_context():
        yield app

@pytest.fixture
def client(app):
    return app.test_client()
