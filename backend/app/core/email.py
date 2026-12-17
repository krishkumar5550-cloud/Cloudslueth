from __future__ import annotations

import logging
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage

from app.core.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EmailDeliveryResult:
    sent: bool
    provider: str
    detail: str


def render_auth_email_html(
    heading: str,
    intro: str,
    action_text: str,
    action_url: str,
    expiry_text: str,
) -> str:
    """Render a branded authentication email with a plain-text fallback URL."""
    return f"""<!doctype html>
<html><body style="margin:0;background:#f4f6f8;font-family:Arial,sans-serif;color:#1f2933">
  <div style="max-width:560px;margin:32px auto;background:#ffffff;border:1px solid #dfe5ea;border-radius:8px;padding:32px">
    <div style="font-size:18px;font-weight:700;color:#17212b">CloudSleuth</div>
    <h1 style="font-size:22px;margin-top:24px">{heading}</h1>
    <p style="line-height:1.6">{intro}</p>
    <p style="margin:24px 0"><a href="{action_url}" style="display:inline-block;background:#16866b;color:#ffffff;text-decoration:none;padding:12px 18px;border-radius:6px;font-weight:700">{action_text}</a></p>
    <p style="font-size:13px;color:#596773">{expiry_text}</p>
    <p style="font-size:13px;color:#596773">If the button does not work, copy and paste this link:</p>
    <p style="font-size:12px;word-break:break-all"><a href="{action_url}" style="color:#16866b">{action_url}</a></p>
  </div>
</body></html>"""


def send_auth_email(
    to_email: str,
    subject: str,
    body_text: str,
    settings: Settings,
    body_html: str | None = None,
) -> EmailDeliveryResult:
    """Send an authentication email via SMTP when configured; never fake delivery."""
    if not settings.smtp_host:
        logger.warning(
            "Email delivery skipped for %s: SMTP_HOST is not configured.",
            to_email,
        )
        return EmailDeliveryResult(
            sent=False,
            provider="smtp_not_configured",
            detail="SMTP_HOST is not configured; email could not be delivered externally.",
        )

    smtp_password = (
        settings.smtp_password.get_secret_value()
        if settings.smtp_password is not None
        else ""
    )
    if not settings.smtp_username or not smtp_password:
        logger.warning("Email delivery skipped for %s: SMTP credentials are not configured.", to_email)
        return EmailDeliveryResult(
            sent=False,
            provider="smtp_not_configured",
            detail="SMTP credentials are not configured; email could not be delivered externally.",
        )

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_from_email
    msg["To"] = to_email
    msg.set_content(body_text)
    if body_html:
        msg.add_alternative(body_html, subtype="html")

    try:
        use_ssl = settings.smtp_use_ssl or settings.smtp_port == 465
        if use_ssl:
            server_cm: smtplib.SMTP = smtplib.SMTP_SSL(
                settings.smtp_host, settings.smtp_port, timeout=15
            )
        else:
            server_cm = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15)

        with server_cm as server:
            if not use_ssl and settings.smtp_use_tls:
                server.starttls()
            server.login(settings.smtp_username, smtp_password)
            server.send_message(msg)
        return EmailDeliveryResult(
            sent=True,
            provider="smtp",
            detail="Email delivered via SMTP.",
        )
    except smtplib.SMTPResponseException as exc:
        logger.error(
            "SMTP delivery failed for %s: %s (code=%s)",
            to_email,
            type(exc).__name__,
            exc.smtp_code,
        )
        return EmailDeliveryResult(
            sent=False,
            provider="smtp_error",
            detail=f"SMTP delivery failed ({type(exc).__name__} {exc.smtp_code}).",
        )
    except Exception as exc:
        logger.error("SMTP delivery failed for %s: %s", to_email, type(exc).__name__)
        return EmailDeliveryResult(
            sent=False,
            provider="smtp_error",
            detail=f"SMTP delivery failed ({type(exc).__name__}).",
        )
