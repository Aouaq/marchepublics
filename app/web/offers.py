from __future__ import annotations

import csv
import io
import logging
from datetime import date, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.db import get_db
from app.labels import relevance_label, source_label, status_label
from app.matching import normalize
from app.models import EmailRecipient, Match, Notification, Offer, Scan, User
from app.security import csrf_guard, require_user
from app.services import app_settings
from app.services.mailer import smtp_configured
from app.services.scanner import is_scan_running
from app.services.scheduler import next_job_time
from app.timeutils import (
    format_local,
    from_utc,
    local_day_bounds,
    local_today,
    utc_now,
)
from app.web.common import flash, is_htmx, redirect, render

logger = logging.getLogger(__name__)
router = APIRouter()

ALLOWED_STATUSES = {"new", "review", "favorite", "ignored", "applied", "expired", "cancelled"}
ALLOWED_RELEVANCE = {"alert", "review", "hidden"}
PER_PAGE = 25


def _date_param(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _build_query(request: Request, forced_source: str | None = None):
    params = request.query_params
    stmt = select(Offer)
    conditions = []

    source = forced_source or params.get("source", "").strip()
    if source and source in {"consultations", "bons_commande"}:
        conditions.append(Offer.source == source)

    relevance = params.get("relevance", "").strip()
    if relevance in ALLOWED_RELEVANCE:
        conditions.append(Offer.relevance == relevance)
    elif params.get("hidden") != "1":
        conditions.append(Offer.relevance != "hidden")

    status = params.get("status", "").strip()
    if status in ALLOWED_STATUSES:
        conditions.append(Offer.status == status)

    q = params.get("q", "").strip()
    if q:
        normalized = normalize(q)
        if normalized:
            conditions.append(Offer.search_text.contains(normalized))

    category = params.get("category", "").strip()
    if category:
        conditions.append(Offer.category.ilike(f"%{category}%"))

    location = params.get("location", "").strip()
    if location:
        conditions.append(Offer.location.ilike(f"%{location}%"))

    buyer = params.get("buyer", "").strip()
    if buyer:
        conditions.append(Offer.buyer.ilike(f"%{buyer}%"))

    publication_from = _date_param(params.get("pub_from"))
    if publication_from:
        conditions.append(Offer.publication_at >= local_day_bounds(publication_from)[0])
    publication_to = _date_param(params.get("pub_to"))
    if publication_to:
        conditions.append(Offer.publication_at < local_day_bounds(publication_to)[1])

    deadline_before = _date_param(params.get("deadline_before"))
    if deadline_before:
        conditions.append(Offer.deadline_at < local_day_bounds(deadline_before)[1])

    min_score = params.get("min_score", "").strip()
    if min_score.isdigit():
        conditions.append(Offer.score >= int(min_score))

    if conditions:
        stmt = stmt.where(*conditions)

    sort = params.get("sort", "recent")
    if sort == "deadline":
        stmt = stmt.order_by(Offer.deadline_at.is_(None), Offer.deadline_at.asc(), Offer.id.desc())
    elif sort == "score":
        stmt = stmt.order_by(Offer.score.desc(), Offer.publication_at.desc(), Offer.id.desc())
    else:
        stmt = stmt.order_by(Offer.publication_at.desc(), Offer.first_seen_at.desc(), Offer.id.desc())

    filters = {
        "source": source,
        "relevance": relevance,
        "status": status,
        "q": q,
        "category": category,
        "location": location,
        "buyer": buyer,
        "pub_from": params.get("pub_from", ""),
        "pub_to": params.get("pub_to", ""),
        "deadline_before": params.get("deadline_before", ""),
        "min_score": min_score,
        "sort": sort,
        "hidden": params.get("hidden", ""),
    }
    return stmt, filters


def _pagination(request: Request, total: int, page: int, per_page: int = PER_PAGE) -> dict:
    pages = max(1, (total + per_page - 1) // per_page)
    page = min(max(1, page), pages)
    query = dict(request.query_params)
    query.pop("page", None)

    def page_url(target: int) -> str:
        params = dict(query)
        params["page"] = str(target)
        return f"{request.url.path}?{urlencode(params)}"

    return {
        "total": total,
        "page": page,
        "per_page": per_page,
        "pages": pages,
        "has_prev": page > 1,
        "has_next": page < pages,
        "prev_url": page_url(page - 1) if page > 1 else "",
        "next_url": page_url(page + 1) if page < pages else "",
        "page_urls": [(n, page_url(n)) for n in range(max(1, page - 2), min(pages, page + 2) + 1)],
    }


def _offers_page(
    request: Request,
    db: Session,
    user: User,
    *,
    forced_source: str | None = None,
    active_nav: str = "offers",
    title: str = "Toutes les offres",
    subtitle: str = "",
):
    stmt, filters = _build_query(request, forced_source)
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    try:
        page = int(request.query_params.get("page", "1"))
    except ValueError:
        page = 1
    pagination = _pagination(request, int(total), page)
    offers = list(
        db.scalars(
            stmt.offset((pagination["page"] - 1) * pagination["per_page"]).limit(
                pagination["per_page"]
            )
        ).all()
    )
    return render(
        request,
        "offers/list.html",
        current_user=user,
        active_nav=active_nav,
        offers=offers,
        filters=filters,
        pagination=pagination,
        forced_source=forced_source,
        page_title=title,
        page_subtitle=subtitle,
        now_utc=utc_now(),
    )


@router.get("/offers")
def offers_list(request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)):
    return _offers_page(request, db, user, title="Toutes les offres")


@router.get("/consultations")
def consultations_list(
    request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)
):
    return _offers_page(
        request,
        db,
        user,
        forced_source="consultations",
        active_nav="consultations",
        title="Consultations en cours",
        subtitle="Appels d'offres et consultations publiés sur le portail.",
    )


@router.get("/bons-commande")
def bons_commande_list(
    request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)
):
    return _offers_page(
        request,
        db,
        user,
        forced_source="bons_commande",
        active_nav="bons_commande",
        title="Bons de commande",
        subtitle="Avis d'achat et bons de commande publiés sur le portail.",
    )


@router.get("/offers/{offer_id}")
def offer_detail(
    offer_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    offer = db.scalar(
        select(Offer)
        .options(
            selectinload(Offer.documents),
            selectinload(Offer.matches).joinedload(Match.rule),
        )
        .where(Offer.id == offer_id)
    )
    if not offer:
        raise HTTPException(status_code=404, detail="Offre introuvable.")
    matches = sorted(offer.matches, key=lambda item: (-item.score, item.rule.name if item.rule else ""))
    return render(
        request,
        "offers/detail.html",
        current_user=user,
        active_nav="offers",
        offer=offer,
        matches=matches,
        statuses=ALLOWED_STATUSES,
        page_title=offer.object[:90],
    )


@router.post("/offers/{offer_id}/status")
async def update_offer_status(
    offer_id: int,
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    offer = db.get(Offer, offer_id)
    if not offer:
        raise HTTPException(status_code=404, detail="Offre introuvable.")
    status = str(form.get("status", "")).strip()
    if status not in ALLOWED_STATUSES:
        raise HTTPException(status_code=400, detail="Statut invalide.")
    offer.status = status
    offer.notes = str(form.get("notes", ""))[:5000]
    db.commit()

    if is_htmx(request):
        return render(
            request,
            "partials/offer_status.html",
            offer=offer,
            statuses=ALLOWED_STATUSES,
        )
    flash(request, "Le statut de l'offre a été mis à jour.", "success")
    return redirect(f"/offers/{offer.id}")


@router.get("/export/offers.csv")
def export_offers(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    stmt, _filters = _build_query(request)
    offers = list(db.scalars(stmt.limit(10_000)).all())

    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, delimiter=";", lineterminator="\n")
    writer.writerow(
        [
            "Source",
            "Référence",
            "Objet",
            "Acheteur",
            "Catégorie",
            "Lieu",
            "Publication",
            "Échéance",
            "Estimation (MAD)",
            "Score",
            "Pertinence",
            "Statut",
            "Correspondance",
            "Lien",
        ]
    )
    for offer in offers:
        writer.writerow(
            [
                source_label(offer.source),
                offer.reference,
                offer.object,
                offer.buyer,
                offer.category,
                offer.location,
                format_local(offer.publication_at),
                format_local(offer.deadline_at),
                f"{offer.estimate:.2f}".replace(".", ",") if offer.estimate is not None else "",
                offer.score,
                relevance_label(offer.relevance),
                status_label(offer.status),
                offer.match_summary,
                offer.url,
            ]
        )

    filename = f"offres-{local_today().strftime('%Y%m%d')}.csv"
    return Response(
        content=output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/")
def overview(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    now = utc_now()
    today_start, today_end = local_day_bounds(local_today())
    active_conditions = (
        Offer.portal_status == "active",
        Offer.status.in_(("new", "review", "favorite")),
        or_(Offer.deadline_at.is_(None), Offer.deadline_at >= now),
    )

    new_today = db.scalar(
        select(func.count(Offer.id)).where(
            Offer.first_seen_at >= today_start,
            Offer.first_seen_at < today_end,
            Offer.relevance.in_(("alert", "review")),
        )
    ) or 0
    active_relevant = db.scalar(
        select(func.count(Offer.id)).where(
            *active_conditions, Offer.relevance == "alert"
        )
    ) or 0
    deadlines_7d = db.scalar(
        select(func.count(Offer.id)).where(
            *active_conditions,
            Offer.relevance == "alert",
            Offer.deadline_at.is_not(None),
            Offer.deadline_at >= now,
            Offer.deadline_at <= now + timedelta(days=7),
        )
    ) or 0
    total_offers = db.scalar(select(func.count(Offer.id))) or 0

    source_rows = db.execute(
        select(Offer.source, func.count(Offer.id)).group_by(Offer.source)
    ).all()
    source_counts = {row[0]: row[1] for row in source_rows}

    latest_offers = list(
        db.scalars(
            select(Offer)
            .where(Offer.relevance.in_(("alert", "review")))
            .order_by(Offer.first_seen_at.desc(), Offer.id.desc())
            .limit(8)
        ).all()
    )
    upcoming = list(
        db.scalars(
            select(Offer)
            .where(*active_conditions, Offer.relevance == "alert", Offer.deadline_at.is_not(None))
            .order_by(Offer.deadline_at.asc())
            .limit(6)
        ).all()
    )
    last_scans = list(db.scalars(select(Scan).order_by(Scan.started_at.desc()).limit(5)).all())
    last_scan = last_scans[0] if last_scans else None
    last_success = db.scalar(
        select(func.max(Scan.finished_at)).where(Scan.status.in_(("success", "partial")))
    )
    recent_notifications = list(
        db.scalars(select(Notification).order_by(Notification.created_at.desc()).limit(5)).all()
    )
    recipient_count = db.scalar(
        select(func.count(EmailRecipient.id)).where(EmailRecipient.active.is_(True))
    ) or 0
    last_notification = db.scalar(
        select(Notification).where(Notification.status == "sent").order_by(Notification.sent_at.desc())
    )
    unread = db.scalar(
        select(func.count(Offer.id)).where(
            Offer.status == "new",
            Offer.relevance.in_(("alert", "review")),
            Offer.first_seen_at >= now - timedelta(days=7),
        )
    ) or 0

    return render(
        request,
        "overview.html",
        current_user=user,
        active_nav="overview",
        page_title="Vue d'ensemble",
        new_today=new_today,
        active_relevant=active_relevant,
        deadlines_7d=deadlines_7d,
        total_offers=total_offers,
        source_counts=source_counts,
        latest_offers=latest_offers,
        upcoming=upcoming,
        last_scans=last_scans,
        last_scan=last_scan,
        last_success=from_utc(last_success),
        recent_notifications=recent_notifications,
        recipient_count=recipient_count,
        last_notification=last_notification,
        unread=unread,
        scan_running=is_scan_running(),
        next_scan=next_job_time("scan"),
        next_digest=next_job_time("digest"),
        smtp_ready=smtp_configured(),
        initial_import=last_success is None,
        backfill_done=app_settings.get_bool(db, "initial_backfill_done", False),
    )
