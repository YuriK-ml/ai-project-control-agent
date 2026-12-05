"""SMTP SSL transport. Called only after explicit human approval, never by the agent."""

import os
import smtplib
import ssl
from email.message import EmailMessage

from src.mail.recipients import validate_email


NEGATIVE_RESPONSES = (smtplib.SMTPAuthenticationError, smtplib.SMTPConnectError, smtplib.SMTPHeloError,
                      smtplib.SMTPSenderRefused, smtplib.SMTPDataError)
VERIFIED_SAFE_ERRORS = {kind.__name__ for kind in NEGATIVE_RESPONSES} | {
    "SMTPRecipientsRefused", "SMTPNotSupportedError"
}
LEGACY_SAFE_ERRORS = VERIFIED_SAFE_ERRORS - {"SMTPDataError"}


def can_retry(attempt):
    """Only a definite pre-submission failure or explicit protocol rejection qualifies."""
    if not attempt or attempt.get("result") != "failed":
        return False
    if "retry_allowed" in attempt:
        return attempt["retry_allowed"] is True and (
            attempt.get("stage") in ("connect", "authenticate") or attempt.get("error_type") in VERIFIED_SAFE_ERRORS
        )
    # Older records did not store the phase. Generic SMTP/network errors are not evidence.
    return attempt.get("error_type") in LEGACY_SAFE_ERRORS


def _negative_response(error):
    if isinstance(error, NEGATIVE_RESPONSES):
        return 400 <= error.smtp_code < 600
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return bool(error.recipients) and all(400 <= reply[0] < 600 for reply in error.recipients.values())
    return isinstance(error, smtplib.SMTPNotSupportedError)


def smtp_settings(env=None):
    env = os.environ if env is None else env
    required = ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM")
    if any(not isinstance(env.get(k), str) or not env[k].strip() for k in required):
        raise ValueError("Для отправки заполните SMTP_HOST, SMTP_USER, SMTP_PASSWORD и SMTP_FROM в .env.")
    try:
        port = int(env.get("SMTP_PORT", "465"))
        if not 1 <= port <= 65535:
            raise ValueError()
    except (ValueError, TypeError):
        raise ValueError("SMTP_PORT должен быть числом от 1 до 65535.") from None
    if any(c.isspace() for c in env["SMTP_HOST"]):
        raise ValueError("Некорректный SMTP_HOST.")
    validate_email(env["SMTP_FROM"])
    return {"host": env["SMTP_HOST"], "port": port, "user": env["SMTP_USER"],
            "password": env["SMTP_PASSWORD"], "sender": env["SMTP_FROM"]}


def send_email(settings, email, subject, body):
    """Return acceptance, definite failure or uncertainty; no retries or delivery claim."""
    validate_email(email)
    if not isinstance(subject, str) or not subject.strip() or any(c in subject for c in "\r\n"):
        raise ValueError("Заполните тему письма одной строкой.")
    if not isinstance(body, str) or not body.strip():
        raise ValueError("Заполните текст письма.")
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = settings["sender"], email, subject
    message.set_content(body)
    client, stage = None, "connect"
    try:
        client = smtplib.SMTP_SSL(settings["host"], settings["port"], timeout=30, context=ssl.create_default_context())
        stage = "authenticate"
        client.login(settings["user"], settings["password"])
        stage = "submit"
        refused = client.send_message(message, from_addr=settings["sender"], to_addrs=[email])
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)
        return {"result": "accepted", "error_type": None, "stage": stage, "retry_allowed": False}
    except Exception as error:
        safe = stage != "submit" or _negative_response(error)
        return {"result": "failed" if safe else "unknown", "error_type": type(error).__name__,
                "stage": stage, "retry_allowed": safe}
    finally:
        if client is not None:
            try:
                client.quit()
            except Exception:
                try:
                    client.close()
                except Exception:
                    pass
