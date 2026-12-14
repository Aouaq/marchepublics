from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import EmailRecipient, Notification, User
from app.security import csrf_guard, require_user
from app.services import app_settings
from app.services.mailer import (
    MailError,
    configuration_hint,
    sender_address,
    smtp_configured,
)
from app.services.notifications import run_digest, send_test
from app.services.scheduler import next_job_time, reload_jobs
from app.web.common import flash, redirect, render

router = APIRouter()

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _email_page_context(db: Session, user: User) -> dict:
    recipients = list(
        db.scalars(select(EmailRecipient).order_by(EmailRecipient.email)).all()
    )
    notifications = list(
        db.scalars(select(Notification).order_by(Notification.created_at.desc()).limit(60)).all()
    )
    sent_count = db.scalar(
        select(func.count(Notification.id)).where(Notification.status == "sent")
    ) or 0
    failed_count = db.scalar(
        select(func.count(Notification.id)).where(Notification.status == "failed")
    ) or 0
    return {
        "current_user": user,
        "active_nav": "emails",
        "recipients": recipients,
        "notifications": notifications,
        "instant_enabled": app_settings.get_bool(db, "instant_email_enabled", True),
        "digest_enabled": app_settings.get_bool(db, "digest_enabled", True),
        "smtp_ready": smtp_configured(),
        "smtp_hint": configuration_hint(),
        "smtp_host": settings.smtp_host,
        "smtp_port": settings.smtp_port,
        "smtp_from": sender_address(),
        "smtp_ssl": settings.smtp_ssl,
        "smtp_starttls": settings.smtp_start_tls,
        "next_digest": next_job_time("digest"),
        "recipient_count": len(recipients),
        "sent_count": sent_count,
        "failed_count": failed_count,
    }


@router.get("/emails")
def emails_page(
    request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)
):
    return render(
        request,
        "emails/index.html",
        page_title="Emails & notifications",
        **_email_page_context(db, user),
    )


@router.post("/emails/settings")
async def update_email_settings(
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    app_settings.update_values(
        db,
        {
            "instant_email_enabled": "true" if form.get("instant_email_enabled") else "false",
            "digest_enabled": "true" if form.get("digest_enabled") else "false",
        },
    )
    db.commit()
    reload_jobs()
    flash(request, "Les préférences d'envoi ont été enregistrées.", "success")
    return redirect("/emails")


@router.post("/emails/recipients/new")
async def add_recipient(
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    email = str(form.get("email", "")).strip().lower()
    name = str(form.get("name", "")).strip()[:160]
    if not EMAIL_RE.match(email):
        flash(request, "Adresse e-mail invalide.", "danger")
        return redirect("/emails")
    existing = db.scalar(select(EmailRecipient).where(EmailRecipient.email == email))
    if existing:
        flash(request, "Ce destinataire existe déjà.", "warning")
        return redirect("/emails")
    db.add(
        EmailRecipient(
            email=email,
            name=name,
            active=form.get("active") is not None,
            receive_instant=form.get("receive_instant") is not None,
            receive_digest=form.get("receive_digest") is not None,
        )
    )
    db.commit()
    flash(request, f"Destinataire {email} ajouté.", "success")
    return redirect("/emails")


@router.post("/emails/recipients/{recipient_id}/edit")
async def edit_recipient(
    recipient_id: int,
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    recipient = db.get(EmailRecipient, recipient_id)
    if not recipient:
        raise HTTPException(status_code=404, detail="Destinataire introuvable.")
    email = str(form.get("email", "")).strip().lower()
    if not EMAIL_RE.match(email):
        flash(request, "Adresse e-mail invalide.", "danger")
        return redirect("/emails")
    duplicate = db.scalar(
        select(EmailRecipient).where(
            EmailRecipient.email == email, EmailRecipient.id != recipient.id
        )
    )
    if duplicate:
        flash(request, "Une autre fiche utilise déjà cette adresse.", "warning")
        return redirect("/emails")
    recipient.email = email
    recipient.name = str(form.get("name", "")).strip()[:160]
    recipient.active = form.get("active") is not None
    recipient.receive_instant = form.get("receive_instant") is not None
    recipient.receive_digest = form.get("receive_digest") is not None
    db.commit()
    flash(request, "Destinataire mis à jour.", "success")
    return redirect("/emails")


@router.post("/emails/recipients/{recipient_id}/delete")
async def delete_recipient(
    recipient_id: int,
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    recipient = db.get(EmailRecipient, recipient_id)
    if not recipient:
        raise HTTPException(status_code=404, detail="Destinataire introuvable.")
    email = recipient.email
    db.delete(recipient)
    db.commit()
    flash(request, f"Destinataire {email} supprimé.", "success")
    return redirect("/emails")


@router.post("/emails/test")
async def send_test_email_route(
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    recipient = str(form.get("email", "")).strip().lower()
    if not recipient:
        recipient = db.scalar(select(EmailRecipient.email).order_by(EmailRecipient.id)) or ""
    if not EMAIL_RE.match(recipient):
        flash(request, "Saisissez une adresse e-mail valide.", "danger")
        return redirect("/emails")
    try:
        send_test(db, recipient)
        flash(request, f"Email de test envoyé à {recipient}.", "success")
    except MailError as exc:
        flash(request, f"Échec de l'envoi : {exc}", "danger")
    except Exception as exc:  # noqa: BLE001
        flash(request, f"Échec inattendu : {exc}", "danger")
    return redirect("/emails")


@router.post("/emails/digest-now")
async def digest_now(
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    try:
        summary = run_digest(db, manual=True)
    except MailError as exc:
        flash(request, f"Digest impossible : {exc}", "danger")
        return redirect("/emails")
    if summary.sent == 0 and summary.errors == 0:
        flash(request, "Aucune nouvelle offre à inclure dans le digest.", "info")
    else:
        flash(
            request,
            f"Digest traité : {summary.sent} offre(s) envoyée(s), "
            f"{summary.skipped} destinataire(s) ignoré(s), {summary.errors} erreur(s).",
            "success" if summary.errors == 0 else "warning",
        )
    return redirect("/emails")
