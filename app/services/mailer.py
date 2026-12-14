from __future__ import annotations

import logging
import smtplib
import ssl
import time
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from app.config import settings
from app.templates import templates
from app.timeutils import local_now

logger = logging.getLogger(__name__)


class MailError(RuntimeError):
    pass


def sender_address() -> str:
    return (settings.smtp_from or settings.smtp_username).strip()


def smtp_configured() -> bool:
    return bool(settings.smtp_host.strip() and sender_address())


def configuration_hint() -> str:
    if not settings.smtp_host.strip():
        return "SMTP_HOST n'est pas configuré dans le fichier .env."
    if not sender_address():
        return "SMTP_FROM (ou SMTP_USERNAME) doit contenir l'adresse d'expédition."
    return ""


def render_email(template: str, **context) -> tuple[str, str]:
    """Render the HTML and plain-text variants of an email template."""
    context.setdefault("app_name", settings.app_name)
    context.setdefault("base_url", settings.app_base_url.rstrip("/"))
    context.setdefault("generated_at", local_now())
    html = templates.env.get_template(f"email/{template}.html").render(**context)
    text = templates.env.get_template(f"email/{template}.txt").render(**context)
    return html, text


def send_email(to_address: str, subject: str, html: str, text: str) -> str:
    if not smtp_configured():
        raise MailError(configuration_hint() or "Configuration SMTP incomplète.")

    to_address = (to_address or "").strip()
    if "@" not in to_address:
        raise MailError("Adresse de destination invalide.")

    from_address = sender_address()
    try:
        domain = from_address.rsplit("@", 1)[1]
    except IndexError:
        domain = None

    message_id = make_msgid(domain=domain)
    last_error: Exception | None = None

    for attempt in range(1, 4):
        try:
            message = EmailMessage()
            message["From"] = from_address
            message["To"] = to_address
            message["Subject"] = " ".join(subject.split())
            message["Date"] = formatdate(localtime=True)
            message["Message-ID"] = message_id
            message["Auto-Submitted"] = "auto-generated"
            message["X-Mailer"] = f"{settings.app_name} 1.0"
            message.set_content(text or "")
            message.add_alternative(html, subtype="html")

            if settings.smtp_ssl:
                context = ssl.create_default_context()
                with smtplib.SMTP_SSL(
                    settings.smtp_host,
                    settings.smtp_port,
                    timeout=settings.smtp_timeout,
                    context=context,
                ) as server:
                    if settings.smtp_username:
                        server.login(settings.smtp_username, settings.smtp_password)
                    server.send_message(message, from_addr=from_address, to_addrs=[to_address])
            else:
                with smtplib.SMTP(
                    settings.smtp_host,
                    settings.smtp_port,
                    timeout=settings.smtp_timeout,
                ) as server:
                    server.ehlo()
                    if settings.smtp_start_tls:
                        context = ssl.create_default_context()
                        server.starttls(context=context)
                        server.ehlo()
                    if settings.smtp_username:
                        server.login(settings.smtp_username, settings.smtp_password)
                    server.send_message(message, from_addr=from_address, to_addrs=[to_address])

            logger.info("Email envoyé à %s : %s", to_address, subject)
            return message_id
        except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
            last_error = exc
            logger.warning(
                "Envoi de l'email à %s échoué (essai %s/3) : %s", to_address, attempt, exc
            )
            if attempt < 3:
                time.sleep(2 ** attempt)

    raise MailError(f"Échec de l'envoi à {to_address} : {last_error}")


def send_test_email(to_address: str) -> str:
    html, text = render_email(
        "test",
        recipient=to_address,
        smtp_host=settings.smtp_host,
        sender=sender_address(),
        timestamp=datetime.now(),
    )
    return send_email(to_address, f"[{settings.app_name}] Email de test", html, text)
