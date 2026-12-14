from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import EmailRecipient, Notification, Offer, Scan
from app.services import app_settings
from app.services.mailer import (
    MailError,
    render_email,
    send_email,
    send_test_email,
    smtp_configured,
)
from app.timeutils import local_now, utc_now

logger = logging.getLogger(__name__)

ELIGIBLE_STATUSES = ("new", "review", "favorite")


@dataclass
class NotificationSummary:
    sent: int = 0
    skipped: int = 0
    errors: int = 0


def _already_sent(db: Session, recipient: str, kind: str, offer_ids: list[int]) -> set[int]:
    if not offer_ids:
        return set()
    rows = db.scalars(
        select(Notification.offer_id).where(
            Notification.recipient == recipient,
            Notification.kind == kind,
            Notification.status == "sent",
            Notification.offer_id.in_(offer_ids),
        )
    ).all()
    return {int(row) for row in rows if row is not None}


def send_instant_for_scan(
    db: Session, scan: Scan, offer_ids: list[int], initial: bool = False
) -> NotificationSummary:
    summary = NotificationSummary()
    if initial:
        logger.info("Import initial : notifications instantanées désactivées")
        return summary
    if not app_settings.get_bool(db, "instant_email_enabled", True):
        return summary
    if not offer_ids:
        return summary

    recipients = db.scalars(
        select(EmailRecipient).where(
            EmailRecipient.active.is_(True), EmailRecipient.receive_instant.is_(True)
        )
    ).all()
    if not recipients:
        logger.info("Aucun destinataire d'email instantané configuré")
        return summary

    now = utc_now()
    offers = list(
        db.scalars(
            select(Offer)
            .where(
                Offer.id.in_(offer_ids),
                Offer.relevance == "alert",
                Offer.portal_status == "active",
                Offer.status.in_(ELIGIBLE_STATUSES),
                (Offer.deadline_at.is_(None)) | (Offer.deadline_at >= now),
            )
            .order_by(Offer.score.desc(), Offer.publication_at.desc())
        ).all()
    )
    if not offers:
        return summary

    all_ids = [offer.id for offer in offers]
    for recipient in recipients:
        sent_ids = _already_sent(db, recipient.email, "instant", all_ids)
        pending = [offer for offer in offers if offer.id not in sent_ids]
        if not pending:
            summary.skipped += 1
            continue

        subject = f"[{settings.app_name}] {len(pending)} nouvelle(s) offre(s) pertinente(s)"
        html, text = render_email(
            "instant",
            recipient_name=recipient.name,
            offers=pending,
            scan=scan,
        )
        try:
            send_email(recipient.email, subject, html, text)
            sent_at = utc_now()
            for offer in pending:
                db.add(
                    Notification(
                        offer_id=offer.id,
                        recipient=recipient.email,
                        kind="instant",
                        subject=subject,
                        status="sent",
                        sent_at=sent_at,
                    )
                )
            db.commit()
            summary.sent += len(pending)
        except MailError as exc:
            db.rollback()
            db.add(
                Notification(
                    recipient=recipient.email,
                    kind="instant",
                    subject=subject,
                    status="failed",
                    error=str(exc)[:2000],
                )
            )
            db.commit()
            summary.errors += 1
            logger.error("Notification instantanée impossible pour %s : %s", recipient.email, exc)

    return summary


def run_digest(
    db: Session,
    manual: bool = False,
    recipient_email: str | None = None,
) -> NotificationSummary:
    summary = NotificationSummary()
    if not manual and not app_settings.get_bool(db, "digest_enabled", True):
        return summary

    now = utc_now()
    since = now - timedelta(hours=24)
    common_filters = (
        Offer.relevance == "alert",
        Offer.portal_status == "active",
        Offer.status.in_(ELIGIBLE_STATUSES),
    )

    new_offers = list(
        db.scalars(
            select(Offer)
            .where(
                *common_filters,
                Offer.first_seen_at >= since,
                (Offer.deadline_at.is_(None)) | (Offer.deadline_at >= now),
            )
            .order_by(Offer.score.desc(), Offer.publication_at.desc())
            .limit(100)
        ).all()
    )
    closing_offers = list(
        db.scalars(
            select(Offer)
            .where(
                *common_filters,
                Offer.deadline_at.is_not(None),
                Offer.deadline_at >= now,
                Offer.deadline_at <= now + timedelta(days=7),
            )
            .order_by(Offer.deadline_at.asc(), Offer.score.desc())
            .limit(100)
        ).all()
    )
    new_ids = {offer.id for offer in new_offers}
    closing_offers = [offer for offer in closing_offers if offer.id not in new_ids]

    if recipient_email:
        recipients = [SimpleNamespace(email=recipient_email.strip(), name="")]
    else:
        recipients = list(
            db.scalars(
                select(EmailRecipient).where(
                    EmailRecipient.active.is_(True),
                    EmailRecipient.receive_digest.is_(True),
                )
            ).all()
        )

    if not recipients:
        logger.info("Aucun destinataire de digest configuré")
        return summary

    for recipient in recipients:
        if not recipient.email:
            continue
        sent_new = _already_sent(db, recipient.email, "digest", [o.id for o in new_offers])
        sent_deadline = _already_sent(
            db, recipient.email, "deadline", [o.id for o in closing_offers]
        )
        pending_new = [offer for offer in new_offers if offer.id not in sent_new]
        pending_closing = [offer for offer in closing_offers if offer.id not in sent_deadline]

        if not pending_new and not pending_closing:
            summary.skipped += 1
            continue

        subject = (
            f"[{settings.app_name}] Digest du {local_now().strftime('%d/%m/%Y')} — "
            f"{len(pending_new)} nouvelle(s), {len(pending_closing)} échéance(s)"
        )
        html, text = render_email(
            "digest",
            recipient_name=recipient.name,
            new_offers=pending_new,
            closing_offers=pending_closing,
        )
        try:
            send_email(recipient.email, subject, html, text)
            sent_at = utc_now()
            for offer in pending_new:
                db.add(
                    Notification(
                        offer_id=offer.id,
                        recipient=recipient.email,
                        kind="digest",
                        subject=subject,
                        status="sent",
                        sent_at=sent_at,
                    )
                )
            for offer in pending_closing:
                db.add(
                    Notification(
                        offer_id=offer.id,
                        recipient=recipient.email,
                        kind="deadline",
                        subject=subject,
                        status="sent",
                        sent_at=sent_at,
                    )
                )
            db.commit()
            summary.sent += len(pending_new) + len(pending_closing)
        except MailError as exc:
            db.rollback()
            db.add(
                Notification(
                    recipient=recipient.email,
                    kind="digest",
                    subject=subject,
                    status="failed",
                    error=str(exc)[:2000],
                )
            )
            db.commit()
            summary.errors += 1
            logger.error("Digest impossible pour %s : %s", recipient.email, exc)

    return summary


def send_test(db: Session, recipient_email: str) -> None:
    try:
        send_test_email(recipient_email)
        db.add(
            Notification(
                recipient=recipient_email,
                kind="test",
                subject=f"[{settings.app_name}] Email de test",
                status="sent",
                sent_at=utc_now(),
            )
        )
        db.commit()
    except MailError as exc:
        db.add(
            Notification(
                recipient=recipient_email,
                kind="test",
                subject=f"[{settings.app_name}] Email de test",
                status="failed",
                error=str(exc)[:2000],
            )
        )
        db.commit()
        raise


def maybe_send_admin_alert(db: Session, scan: Scan) -> None:
    recent = list(
        db.scalars(select(Scan).order_by(Scan.started_at.desc()).limit(3)).all()
    )
    if len(recent) < 3 or any(item.status != "failed" for item in recent):
        return
    if not smtp_configured():
        logger.error("Trois scans consécutifs en échec, mais SMTP n'est pas configuré")
        return

    cutoff = utc_now() - timedelta(hours=12)
    existing = db.scalar(
        select(Notification.id).where(
            Notification.kind == "admin_alert",
            Notification.created_at >= cutoff,
        )
    )
    if existing:
        return

    subject = f"[{settings.app_name}] Alerte : 3 scans consécutifs en échec"
    try:
        html, text = render_email(
            "admin_alert", scans=recent, last_scan=scan, smtp_hint=settings.smtp_host
        )
        send_email(settings.admin_email, subject, html, text)
        db.add(
            Notification(
                recipient=settings.admin_email,
                kind="admin_alert",
                subject=subject,
                status="sent",
                sent_at=utc_now(),
            )
        )
        db.commit()
    except MailError as exc:
        db.rollback()
        db.add(
            Notification(
                recipient=settings.admin_email,
                kind="admin_alert",
                subject=subject,
                status="failed",
                error=str(exc)[:2000],
            )
        )
        db.commit()
        logger.error("Alerte administrateur non envoyée : %s", exc)
