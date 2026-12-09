import html
import logging
import os
from urllib.parse import parse_qs, urlparse
import requests
from flask import current_app, has_app_context

# ============================================================================
# SENDGRID IMPLEMENTATION (COMMENTED OUT AS PER BREVO MIGRATION)
# ============================================================================
# from sendgrid import SendGridAPIClient
# from sendgrid.helpers.mail import Mail
#
# def _sendgrid_send(to_email: str, subject: str, html_content: str) -> bool:
#     api_key = os.environ.get("SENDGRID_API_KEY", "dummy_dev_key")
#     from_email = os.environ.get("SENDGRID_FROM_EMAIL", "noreply@whatsappcrm.com")
#     if api_key == "dummy_dev_key":
#         return True
#     message = Mail(
#         from_email=from_email,
#         to_emails=to_email,
#         subject=subject,
#         html_content=html_content,
#     )
#     try:
#         sg = SendGridAPIClient(api_key)
#         sg.send(message)
#         return True
#     except Exception as e:
#         logger.error("SendGrid send failed: %s", e)
#         return False
# ============================================================================

logger = logging.getLogger(__name__)

class EmailService:
    BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"

    @classmethod
    def _send_email(cls, to_email: str, full_name: str, subject: str, html_content: str) -> bool:
        """
        Sends an email using Brevo (formerly Sendinblue) Transactional API.
        Falls back to logging link in dev mode when API key is unconfigured.
        """
        api_key = os.environ.get("BREVO_API_KEY") or os.environ.get("SENDGRID_API_KEY", "dummy_dev_key")
        from_email = os.environ.get("BREVO_FROM_EMAIL") or os.environ.get("SENDGRID_FROM_EMAIL", "tutorsolve0@gmail.com")
        from_name = os.environ.get("BREVO_FROM_NAME") or os.environ.get("SENDGRID_FROM_NAME", "TutorSolve CRM")

        if not api_key or api_key == "dummy_dev_key":
            logger.info("[DEV MODE] Skipping real email to %s (API key not configured).", to_email)
            return True

        headers = {
            "api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload = {
            "sender": {
                "name": from_name,
                "email": from_email,
            },
            "to": [
                {
                    "email": to_email,
                    "name": full_name or to_email,
                }
            ],
            "subject": subject,
            "htmlContent": html_content,
        }

        try:
            response = requests.post(cls.BREVO_API_URL, headers=headers, json=payload, timeout=10)
            if response.status_code in (200, 201, 202):
                logger.info("Successfully sent email to %s via Brevo. Message ID: %s", to_email, response.json().get("messageId"))
                return True
            else:
                logger.error("Failed to send email to %s via Brevo. Status: %s, Response: %s", to_email, response.status_code, response.text)
                return False
        except Exception as e:
            logger.error("Failed to send email to %s via Brevo: %s", to_email, str(e))
            logger.exception(e)
            return False

    @classmethod
    def _send_with_dev_fallback(
        cls,
        *,
        label: str,
        target: str,
        dev_detail: str,
        to_email: str,
        full_name: str,
        subject: str,
        html_content: str,
    ) -> bool:
        """Send via Brevo, printing the secret/link to console in local debug mode when unconfigured or rejected."""
        api_key = os.environ.get("BREVO_API_KEY") or os.environ.get("SENDGRID_API_KEY", "dummy_dev_key")
        if not api_key or api_key == "dummy_dev_key":
            if has_app_context() and current_app.debug:
                logger.warning("[DEV MODE] %s for %s: %s", label, target, dev_detail)
            else:
                logger.warning("Email provider key not configured; %s email not sent to %s", label, target)
            return cls._send_email(to_email=to_email, full_name=full_name, subject=subject, html_content=html_content)

        sent = cls._send_email(to_email=to_email, full_name=full_name, subject=subject, html_content=html_content)
        if not sent and has_app_context() and current_app.debug:
            logger.warning("[DEV FALLBACK] %s for %s: %s", label, target, dev_detail)
        return sent

    @staticmethod
    def _extract_token_from_link(link: str) -> str:
        parsed = urlparse(link or "")
        tokens = parse_qs(parsed.query).get("token")
        return tokens[0].strip() if tokens and tokens[0].strip() else ""

    @staticmethod
    def _token_callout_html(token: str, label: str) -> str:
        if not token:
            return ""
        safe_token = html.escape(token)
        return (
            f"<strong>{label} (for mobile app or manual entry):</strong><br>"
            f"<code style=\"display:inline-block;padding:6px 10px;background:#f1f5f9;"
            f"border-radius:6px;word-break:break-all;\">{safe_token}</code><br><br>"
        )

    @classmethod
    def send_welcome_email(cls, to_email: str, full_name: str, setup_link: str) -> bool:
        """
        Sends an automated welcome email with a link to set the account's own
        password (same token-based flow as password reset).
        """
        token = cls._extract_token_from_link(setup_link)
        subject = "Welcome to WhatsApp CRM"
        html_content = f"""
            <strong>Hello {full_name},</strong><br><br>
            Your account for the WhatsApp CRM has been created by your Admin.<br>
            Click the link below to set your password and log in (or copy the setup token below into the mobile app). This expires in 30 minutes:<br><br>
            <a href="{setup_link}">{setup_link}</a><br><br>
            {cls._token_callout_html(token, "Setup Token")}
            <em>Note: Please check your spam or junk folder if you don't see this in your inbox.</em><br><br>
            <em>If you weren't expecting this, contact your Admin.</em>
        """

        dev_detail = f"{setup_link} (token: {token})" if token else setup_link
        return cls._send_with_dev_fallback(
            label="Welcome Setup Link",
            target=to_email,
            dev_detail=dev_detail,
            to_email=to_email,
            full_name=full_name,
            subject=subject,
            html_content=html_content,
        )

    @classmethod
    def send_password_reset_email(cls, to_email: str, full_name: str, reset_link: str) -> bool:
        """
        Sends both a clickable password reset link and the raw reset token.
        Returns True if sent (or intentionally skipped in local dev), False if a
        real send attempt failed.
        """
        token = cls._extract_token_from_link(reset_link)
        subject = "Reset your WhatsApp CRM password"
        html_content = f"""
            <strong>Hello {full_name},</strong><br><br>
            We received a request to reset your WhatsApp CRM password.<br>
            Click the link below to choose a new password, or copy the Reset Token below to enter it manually in the web or mobile app. Expires in 30 minutes:<br><br>
            <a href="{reset_link}">{reset_link}</a><br><br>
            {cls._token_callout_html(token, "Reset Token")}
            <em>Note: Please check your spam or junk folder if you don't see this in your inbox.</em><br><br>
            <em>If you didn't request this, you can safely ignore this email.</em>
        """

        dev_detail = f"{reset_link} (token: {token})" if token else reset_link
        return cls._send_with_dev_fallback(
            label="Password Reset Link",
            target=to_email,
            dev_detail=dev_detail,
            to_email=to_email,
            full_name=full_name,
            subject=subject,
            html_content=html_content,
        )

    @classmethod
    def send_login_otp_email(
        cls,
        to_email: str,
        admin_name: str,
        employee_name: str,
        employee_email: str,
        employee_role: str,
        ip_address: str,
        otp_code: str,
    ) -> bool:
        """Notify an Admin that an employee attempted login from an unrecognized IP."""
        subject = f"TutorSolve CRM Login OTP: {employee_name} ({employee_role})"
        html_content = f"""
            <strong>Hello {admin_name},</strong><br><br>
            <strong>{employee_name}</strong> ({employee_email}, Role: {employee_role}) signed in with their password from a new IP address:<br>
            <code>{ip_address}</code><br><br>
            One-Time Verification Code (valid for 10 minutes):<br>
            <h2 style="letter-spacing: 4px;">{otp_code}</h2>
            You can share this code with them, click <strong>Approve</strong>, or click <strong>Deny</strong> inside Admin &rarr; Team Management.
        """
        return cls._send_with_dev_fallback(
            label=f"Login OTP (IP {ip_address})",
            target=f"{employee_name} ({employee_email})",
            dev_detail=otp_code,
            to_email=to_email,
            full_name=admin_name,
            subject=subject,
            html_content=html_content,
        )

