from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Scan, User
from app.security import csrf_guard, require_user
from app.services.scanner import is_scan_running, start_scan_background
from app.services.scheduler import next_job_time
from app.timeutils import from_utc
from app.web.common import flash, redirect, render, render_partial

router = APIRouter()


@router.get("/scans")
def scans_list(
    request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)
):
    scans = list(db.scalars(select(Scan).order_by(Scan.started_at.desc()).limit(60)).all())
    last_success = db.scalar(
        select(func.max(Scan.finished_at)).where(Scan.status.in_(("success", "partial")))
    )
    return render(
        request,
        "scans/list.html",
        current_user=user,
        active_nav="scans",
        scans=scans,
        last_success=from_utc(last_success),
        scan_running=is_scan_running(),
        next_scan=next_job_time("scan"),
        page_title="Historique des analyses",
    )


@router.post("/scans/now")
async def scan_now(
    request: Request,
    form=Depends(csrf_guard),
    user: User = Depends(require_user),
):
    if start_scan_background("manual"):
        flash(request, "Analyse lancée en arrière-plan.", "success")
    else:
        flash(request, "Une analyse est déjà en cours.", "warning")
    return redirect("/scans")


@router.get("/scans/status")
def scan_status(
    request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)
):
    scan = db.scalar(select(Scan).order_by(Scan.started_at.desc()))
    return render_partial(
        request,
        "scans/status.html",
        scan=scan,
        scan_running=is_scan_running(),
    )


@router.get("/scans/{scan_id}")
def scan_detail(
    scan_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    scan = db.get(Scan, scan_id)
    if not scan:
        raise HTTPException(status_code=404, detail="Analyse introuvable.")
    return render(
        request,
        "scans/detail.html",
        current_user=user,
        active_nav="scans",
        scan=scan,
        page_title=f"Analyse #{scan.id}",
    )
