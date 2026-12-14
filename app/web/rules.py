from __future__ import annotations

import re
from datetime import timedelta
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.matching import evaluate_rule
from app.models import Match, Offer, User, WatchRule
from app.security import csrf_guard, require_user
from app.seed import DEFAULT_ACTIONS, DEFAULT_EXCLUDES
from app.services.rescoring import rescore_offers
from app.timeutils import utc_now
from app.web.common import flash, redirect, render

router = APIRouter()

ALLOWED_SOURCES = {"consultations", "bons_commande"}


def _split_terms(value: str | None) -> list[str]:
    if not value:
        return []
    items = re.split(r"[\n,;]+", value)
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        item = item.strip()
        key = item.lower()
        if item and key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _blank_rule() -> SimpleNamespace:
    return SimpleNamespace(
        id=None,
        name="",
        description="",
        enabled=True,
        sources=["consultations", "bons_commande"],
        search_terms=[],
        includes=[],
        excludes=list(DEFAULT_EXCLUDES),
        actions=list(DEFAULT_ACTIONS),
        categories=["Travaux", "Fournitures"],
        regions=[],
        min_budget=None,
        max_budget=None,
        min_score=60,
        review_score=40,
    )


def _rule_from_form(form, base=None):
    rule = base or _blank_rule()
    errors: list[str] = []

    rule.name = str(form.get("name", "")).strip()
    rule.description = str(form.get("description", "")).strip()
    rule.enabled = form.get("enabled") is not None
    rule.sources = [source for source in form.getlist("sources") if source in ALLOWED_SOURCES]
    rule.search_terms = _split_terms(str(form.get("search_terms", "")))
    rule.includes = _split_terms(str(form.get("includes", "")))
    rule.excludes = _split_terms(str(form.get("excludes", "")))
    rule.actions = _split_terms(str(form.get("actions", "")))
    rule.categories = _split_terms(str(form.get("categories", "")))
    rule.regions = _split_terms(str(form.get("regions", "")))

    if not rule.name:
        errors.append("Le nom du profil est obligatoire.")
    if not rule.sources:
        errors.append("Sélectionnez au moins une source.")
    if not rule.includes:
        errors.append("Ajoutez au moins un terme positif.")
    if not rule.search_terms and rule.includes:
        rule.search_terms = rule.includes[:3]

    try:
        rule.min_score = int(str(form.get("min_score", "60")).strip() or "60")
    except ValueError:
        errors.append("Le seuil de notification doit être un nombre entier.")
        rule.min_score = 60
    try:
        rule.review_score = int(str(form.get("review_score", "40")).strip() or "40")
    except ValueError:
        errors.append("Le seuil de revue doit être un nombre entier.")
        rule.review_score = 40
    if not 0 <= rule.review_score <= 100 or not 0 <= rule.min_score <= 100:
        errors.append("Les seuils doivent être compris entre 0 et 100.")
    if rule.min_score < rule.review_score:
        errors.append("Le seuil de notification doit être supérieur ou égal au seuil de revue.")

    def optional_float(field: str, label: str) -> float | None:
        raw = str(form.get(field, "")).replace(",", ".").strip()
        if not raw:
            return None
        try:
            value = float(raw)
        except ValueError:
            errors.append(f"{label} doit être un nombre.")
            return None
        if value < 0:
            errors.append(f"{label} ne peut pas être négatif.")
            return None
        return value

    rule.min_budget = optional_float("min_budget", "Le budget minimum")
    rule.max_budget = optional_float("max_budget", "Le budget maximum")
    if (
        rule.min_budget is not None
        and rule.max_budget is not None
        and rule.min_budget > rule.max_budget
    ):
        errors.append("Le budget minimum dépasse le budget maximum.")

    return rule, errors


def _render_form(
    request: Request,
    user: User,
    rule,
    errors: list[str],
    *,
    form_action: str,
    title: str,
):
    return render(
        request,
        "rules/form.html",
        current_user=user,
        active_nav="rules",
        rule=rule,
        errors=errors,
        form_action=form_action,
        page_title=title,
    )


@router.get("/rules")
def rules_list(
    request: Request, db: Session = Depends(get_db), user: User = Depends(require_user)
):
    rules = list(db.scalars(select(WatchRule).order_by(WatchRule.id)).all())
    total_counts = dict(
        db.execute(select(Match.rule_id, func.count(Match.id)).group_by(Match.rule_id)).all()
    )
    alert_counts = dict(
        db.execute(
            select(Match.rule_id, func.count(Match.id))
            .where(Match.relevance == "alert")
            .group_by(Match.rule_id)
        ).all()
    )
    return render(
        request,
        "rules/list.html",
        current_user=user,
        active_nav="rules",
        rules=rules,
        total_counts=total_counts,
        alert_counts=alert_counts,
        page_title="Règles de veille",
    )


@router.get("/rules/new")
def rule_new(request: Request, user: User = Depends(require_user)):
    return _render_form(
        request,
        user,
        _blank_rule(),
        [],
        form_action="/rules/new",
        title="Nouveau profil de veille",
    )


@router.post("/rules/new")
async def rule_create(
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    data, errors = _rule_from_form(form)
    if errors:
        return _render_form(
            request,
            user,
            data,
            errors,
            form_action="/rules/new",
            title="Nouveau profil de veille",
        )
    rule = WatchRule(
        name=data.name,
        description=data.description,
        enabled=data.enabled,
        sources=data.sources,
        search_terms=data.search_terms,
        includes=data.includes,
        excludes=data.excludes,
        actions=data.actions,
        categories=data.categories,
        regions=data.regions,
        min_budget=data.min_budget,
        max_budget=data.max_budget,
        min_score=data.min_score,
        review_score=data.review_score,
    )
    db.add(rule)
    db.commit()
    rescore_offers(db)
    flash(request, "Le profil de veille a été créé.", "success")
    return redirect("/rules")


@router.get("/rules/{rule_id}/edit")
def rule_edit(
    rule_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    rule = db.get(WatchRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Profil introuvable.")
    return _render_form(
        request,
        user,
        rule,
        [],
        form_action=f"/rules/{rule.id}/edit",
        title=f"Modifier — {rule.name}",
    )


@router.post("/rules/{rule_id}/edit")
async def rule_update(
    rule_id: int,
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    rule = db.get(WatchRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Profil introuvable.")
    data, errors = _rule_from_form(form, rule)
    if errors:
        return _render_form(
            request,
            user,
            data,
            errors,
            form_action=f"/rules/{rule_id}/edit",
            title=f"Modifier — {rule.name}",
        )
    db.commit()
    rescore_offers(db)
    flash(request, "Le profil de veille a été mis à jour.", "success")
    return redirect("/rules")


@router.post("/rules/{rule_id}/toggle")
async def rule_toggle(
    rule_id: int,
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    rule = db.get(WatchRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Profil introuvable.")
    rule.enabled = not rule.enabled
    db.commit()
    rescore_offers(db)
    flash(
        request,
        f"Profil « {rule.name} » {'activé' if rule.enabled else 'désactivé'}.",
        "success",
    )
    return redirect("/rules")


@router.post("/rules/{rule_id}/delete")
async def rule_delete(
    rule_id: int,
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    rule = db.get(WatchRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Profil introuvable.")
    name = rule.name
    db.delete(rule)
    db.commit()
    rescore_offers(db)
    flash(request, f"Profil « {name} » supprimé.", "success")
    return redirect("/rules")


@router.post("/rules/{rule_id}/dry-run")
async def rule_dry_run(
    rule_id: int,
    request: Request,
    form=Depends(csrf_guard),
    db: Session = Depends(get_db),
    user: User = Depends(require_user),
):
    rule = db.get(WatchRule, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Profil introuvable.")

    cutoff = utc_now() - timedelta(days=30)
    offers = list(
        db.scalars(
            select(Offer)
            .where(or_(Offer.publication_at >= cutoff, Offer.first_seen_at >= cutoff))
            .order_by(Offer.publication_at.desc(), Offer.id.desc())
            .limit(1000)
        ).all()
    )

    counts = {"alert": 0, "review": 0, "hidden": 0, "excluded": 0, "none": 0}
    results = []
    was_enabled = rule.enabled
    rule.enabled = True
    try:
        for offer in offers:
            result = evaluate_rule(offer, rule)
            if result is None:
                counts["none"] += 1
                continue
            if result.excluded:
                counts["excluded"] += 1
            else:
                counts[result.relevance] = counts.get(result.relevance, 0) + 1
            results.append((offer, result))
    finally:
        rule.enabled = was_enabled

    results.sort(key=lambda item: (-item[1].score, -item[0].id))
    return render(
        request,
        "rules/dry_run.html",
        current_user=user,
        active_nav="rules",
        rule=rule,
        results=results[:30],
        counts=counts,
        evaluated=len(offers),
        page_title=f"Test à blanc — {rule.name}",
    )
