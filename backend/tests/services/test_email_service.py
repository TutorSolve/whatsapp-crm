import logging
from types import SimpleNamespace
from unittest.mock import patch

from app.services.email_service import EmailService


def test_password_reset_email_logs_link_when_brevo_fails_in_debug_mode(app, caplog, monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "xkeysib-real-key-in-dev")
    app.debug = True
    reset_link = "http://localhost:3000/reset-password?token=tok-dev-123"

    failed_resp = SimpleNamespace(status_code=401, text="unrecognized IP address")
    with app.app_context(), caplog.at_level(logging.WARNING):
        with patch("app.services.email_service.requests.post", return_value=failed_resp):
            sent = EmailService.send_password_reset_email("agent@test.com", "Agent One", reset_link)

    assert sent is False
    assert reset_link in caplog.text


def test_password_reset_email_does_not_log_link_when_brevo_fails_in_prod(app, caplog, monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "xkeysib-real-key-in-prod")
    app.debug = False
    reset_link = "https://crm.example.com/reset-password?token=tok-secret-999"

    failed_resp = SimpleNamespace(status_code=401, text="unrecognized IP address")
    with app.app_context(), caplog.at_level(logging.WARNING):
        with patch("app.services.email_service.requests.post", return_value=failed_resp):
            sent = EmailService.send_password_reset_email("agent@test.com", "Agent One", reset_link)

    assert sent is False
    assert "tok-secret-999" not in caplog.text


def test_password_reset_email_includes_both_link_and_token_in_html_payload(app, monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "xkeysib-real-key")
    reset_link = "http://localhost:3000/reset-password?token=tok-email-456"
    ok_resp = SimpleNamespace(status_code=201, json=lambda: {"messageId": "m-1"})

    with app.app_context():
        with patch("app.services.email_service.requests.post", return_value=ok_resp) as mock_post:
            sent = EmailService.send_password_reset_email("agent@test.com", "Agent One", reset_link)

    assert sent is True
    payload = mock_post.call_args.kwargs["json"]
    html = payload["htmlContent"]
    assert reset_link in html
    assert ">tok-email-456<" in html or "tok-email-456" in html.replace(reset_link, "")


def test_password_reset_email_does_not_log_token_when_key_missing_in_prod(app, caplog, monkeypatch):
    monkeypatch.delenv("BREVO_API_KEY", raising=False)
    monkeypatch.delenv("SENDGRID_API_KEY", raising=False)
    app.debug = False
    reset_link = "https://crm.example.com/reset-password?token=tok-prod-secret-007"

    with app.app_context(), caplog.at_level(logging.WARNING):
        EmailService.send_password_reset_email("agent@test.com", "Agent One", reset_link)

    assert "tok-prod-secret-007" not in caplog.text
    assert reset_link not in caplog.text
