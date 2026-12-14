from __future__ import annotations

import hashlib
import json
import logging
import threading
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.matching import evaluate_offer, evaluate_rule, seeds_for_source
from app.models import Offer, OfferDocument, Scan, WatchRule
from app.services import app_settings
from app.services.notifications import (
    maybe_send_admin_alert,
    send_instant_for_scan,
)
from app.sources.base import OfferData, SearchHit
from app.sources.bdc import BonsCommandeAdapter
from app.sources.consultations import ConsultationsAdapter
from app.timeutils import (
    from_utc,
    local_day_bounds,
    local_today,
    utc_now,
)

logger = logging.getLogger(__name__)

ALLOWED_SOURCES = ("consultations", "bons_commande")
_scan_lock = threading.Lock()


class ScanBusyError(RuntimeError):
    pass


def is_scan_running() -> bool:
    return _scan_lock.locked()


def _adapter_for(source: str):
    if source == "consultations":
        return ConsultationsAdapter()
    if source == "bons_commande":
        return BonsCommandeAdapter()
    raise ValueError(f"Source inconnue : {source}")


def _content_hash(detail: OfferData) -> str:
    payload = {
        "reference": detail.reference,
        "object": detail.object,
        "description": detail.description,
        "buyer": detail.buyer,
        "category": detail.category,
        "procedure": detail.procedure,
        "location": detail.location,
        "publication_at": detail.publication_at.isoformat() if detail.publication_at else None,
        "deadline_at": detail.deadline_at.isoformat() if detail.deadline_at else None,
        "estimate": detail.estimate,
        "currency": detail.currency,
        "portal_status": detail.portal_status,
        "contacts": detail.contacts,
        "documents": [
            {"label": doc.label, "url": doc.url, "kind": doc.kind}
            for doc in detail.documents
        ],
    }
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _apply_detail(offer: Offer, detail: OfferData) -> bool:
    new_hash = _content_hash(detail)
    changed = offer.content_hash != new_hash
    now = utc_now()

    if changed:
        offer.reference = detail.reference or offer.reference
        offer.object = detail.object or offer.object
        offer.description = detail.description
        offer.buyer = detail.buyer or offer.buyer
        offer.category = detail.category or offer.category
        offer.procedure = detail.procedure or offer.procedure
        offer.location = detail.location or offer.location
        if detail.publication_at is not None:
            offer.publication_at = detail.publication_at
        offer.deadline_at = detail.deadline_at
        offer.estimate = detail.estimate
        offer.currency = detail.currency or "MAD"
        offer.url = detail.url or offer.url
        offer.contacts = detail.contacts or []
        offer.portal_status = detail.portal_status or offer.portal_status
        if offer.portal_status == "cancelled" and offer.status in (
            "new",
            "review",
            "favorite",
        ):
            offer.status = "cancelled"
        offer.documents.clear()
        for document in detail.documents:
            offer.documents.append(
                OfferDocument(
                    label=document.label[:512],
                    url=document.url,
                    kind=document.kind,
                )
            )
        offer.content_hash = new_hash

    offer.last_checked_at = now
    offer.last_seen_at = now
    return changed


def _preliminary_match(hit: SearchHit, rules: list[WatchRule]) -> bool:
    provisional = Offer(
        source=hit.source,
        external_id=hit.external_id,
        reference=hit.reference,
        object=hit.object,
        buyer=hit.buyer,
        category=hit.category,
        location=hit.location,
        deadline_at=hit.deadline_at,
    )
    for rule in rules:
        result = evaluate_rule(provisional, rule)
        if result is not None and not result.excluded and result.score > 0:
            return True
    return False


def _initial_backfill_complete(
    initial: bool,
    lookback: int,
    configured_lookback: int,
    limit_reached: bool,
    errors: list[str],
) -> bool:
    return (
        initial
        and lookback >= configured_lookback
        and not limit_reached
        and not errors
    )


def _publication_allowed(publication_at: datetime | None, min_date, max_date) -> bool:
    if publication_at is None:
        return False
    local_publication = from_utc(publication_at)
    if local_publication is None:
        return False
    return min_date <= local_publication.date() <= max_date


def _update_existing_from_hit(existing: Offer, hit: SearchHit, now: datetime) -> None:
    existing.last_seen_at = now
    if hit.deadline_at is not None and existing.deadline_at != hit.deadline_at:
        existing.deadline_at = hit.deadline_at
    if not existing.object and hit.object:
        existing.object = hit.object
    if not existing.buyer and hit.buyer:
        existing.buyer = hit.buyer
    if not existing.location and hit.location:
        existing.location = hit.location


def run_scan(
    trigger: str = "manual",
    sources: list[str] | None = None,
    max_details: int | None = None,
    lookback_days: int | None = None,
    allow_email: bool = True,
) -> Scan:
    if not _scan_lock.acquire(blocking=False):
        raise ScanBusyError("Une analyse est déjà en cours.")

    db: Session = SessionLocal()
    scan: Scan | None = None
    try:
        selected_sources = [source for source in (sources or list(ALLOWED_SOURCES)) if source in ALLOWED_SOURCES]
        if not selected_sources:
            raise ValueError("Aucune source valide sélectionnée.")

        rules = list(
            db.scalars(select(WatchRule).where(WatchRule.enabled.is_(True))).all()
        )
        now = utc_now()
        scan = Scan(
            started_at=now,
            status="running",
            trigger=trigger,
            sources=selected_sources,
        )
        db.add(scan)
        db.commit()
        db.refresh(scan)

        if not rules:
            scan.status = "failed"
            scan.finished_at = utc_now()
            scan.message = "Aucun profil de veille actif."
            db.commit()
            return scan

        configured_lookback = max(1, app_settings.get_int(db, "lookback_days", 30))
        lookback = max(1, lookback_days or configured_lookback)
        detail_limit = max(1, max_details or settings.max_details_per_scan)
        refresh_limit = max(0, settings.refresh_existing_per_scan)

        today = local_today()
        last_finished = db.scalar(
            select(func.max(Scan.finished_at)).where(
                Scan.status.in_(("success", "partial")),
                Scan.id != scan.id,
            )
        )
        backfill_done = app_settings.get_bool(db, "initial_backfill_done", False)
        initial = not backfill_done
        if initial:
            # A first import is resumable: every scan re-covers the full lookback
            # window until all candidates have been detailed.
            window_start_date = today - timedelta(days=lookback)
        elif last_finished:
            window_start_date = from_utc(last_finished).date() - timedelta(days=1)
        else:
            window_start_date = today - timedelta(days=lookback)
        earliest_date = today - timedelta(days=lookback)
        if window_start_date < earliest_date:
            window_start_date = earliest_date
        window_end_date = today

        scan.window_start = local_day_bounds(window_start_date)[0]
        scan.window_end = local_day_bounds(window_end_date)[1]
        scan.message = (
            "Import initial (reprise possible)"
            if initial
            else f"Recherche depuis le {window_start_date.strftime('%d/%m/%Y')}"
        )
        scan.terms = sorted(
            {
                term
                for source in selected_sources
                for term in seeds_for_source(rules, source)
            }
        )
        db.commit()

        errors: list[str] = []
        completed_sources: set[str] = set()
        new_ids: list[int] = []
        candidates = 0
        pages = 0
        details_fetched = 0
        updated_offers = 0
        limit_reached = False
        min_publication_date = max(window_start_date - timedelta(days=1), earliest_date)
        max_publication_date = today + timedelta(days=1)

        for source in selected_sources:
            terms = seeds_for_source(rules, source)
            if not terms:
                errors.append(f"{source} : aucun mot-clé de recherche configuré")
                continue
            adapter = _adapter_for(source)
            source_search_ok = False
            try:
                for term in terms:
                    if limit_reached:
                        break
                    try:
                        hits = adapter.search(term, window_start_date, window_end_date)
                        pages += int(getattr(adapter, "last_pages", 0) or 0)
                        candidates += len(hits)
                        source_search_ok = True
                    except Exception as exc:  # noqa: BLE001 - keep scanning other terms
                        logger.exception("Recherche %s « %s » en échec", source, term)
                        errors.append(f"{source} / « {term} » : {exc}")
                        continue

                    consecutive_errors = 0
                    for hit in hits:
                        if details_fetched >= detail_limit:
                            limit_reached = True
                            errors.append(
                                f"Limite de {detail_limit} fiches détaillées atteinte ; "
                                "le reste sera traité au prochain scan."
                            )
                            break

                        existing = db.scalar(
                            select(Offer).where(
                                Offer.source == source,
                                Offer.external_id == hit.external_id,
                            )
                        )
                        if existing:
                            _update_existing_from_hit(existing, hit, now)
                            continue

                        if not _preliminary_match(hit, rules):
                            continue

                        try:
                            detail = adapter.fetch_detail(hit.url, hit.external_id)
                        except Exception as exc:  # noqa: BLE001
                            consecutive_errors += 1
                            logger.warning(
                                "Fiche %s %s inaccessible : %s", source, hit.external_id, exc
                            )
                            errors.append(f"{source} {hit.external_id} : {exc}")
                            if consecutive_errors >= 5:
                                errors.append(
                                    f"{source} : arrêt des fiches après 5 erreurs consécutives"
                                )
                                break
                            continue

                        consecutive_errors = 0
                        details_fetched += 1
                        if not detail.publication_at:
                            errors.append(
                                f"{source} {hit.external_id} : date de mise en ligne illisible"
                            )
                            continue
                        if not _publication_allowed(
                            detail.publication_at,
                            min_publication_date,
                            max_publication_date,
                        ):
                            logger.info(
                                "Fiche %s %s hors fenêtre de publication, ignorée",
                                source,
                                hit.external_id,
                            )
                            continue

                        if not detail.reference:
                            detail.reference = hit.reference
                        if not detail.url:
                            detail.url = hit.url

                        offer = Offer(
                            source=source,
                            external_id=hit.external_id,
                            reference=detail.reference,
                            object=detail.object,
                            description=detail.description,
                            buyer=detail.buyer,
                            category=detail.category,
                            procedure=detail.procedure,
                            location=detail.location,
                            publication_at=detail.publication_at,
                            deadline_at=detail.deadline_at,
                            estimate=detail.estimate,
                            currency=detail.currency or "MAD",
                            url=detail.url,
                            contacts=detail.contacts or [],
                            portal_status=detail.portal_status,
                            status=(
                                "cancelled" if detail.portal_status == "cancelled" else "new"
                            ),
                            content_hash=_content_hash(detail),
                            last_checked_at=now,
                            last_seen_at=now,
                        )
                        db.add(offer)
                        db.flush()
                        for document in detail.documents:
                            offer.documents.append(
                                OfferDocument(
                                    label=document.label[:512],
                                    url=document.url,
                                    kind=document.kind,
                                )
                            )
                        evaluate_offer(db, offer, rules)
                        new_ids.append(offer.id)

                        if details_fetched % 10 == 0:
                            scan.pages = pages
                            scan.candidates = candidates
                            scan.new_offers = len(new_ids)
                            scan.details_fetched = details_fetched
                            db.commit()

                    db.commit()
                if source_search_ok:
                    completed_sources.add(source)
            finally:
                adapter.close()

        # Refresh a few known active offers to detect deadline extensions or cancellations.
        if not initial and refresh_limit and details_fetched < detail_limit:
            refresh_count = min(refresh_limit, detail_limit - details_fetched)
            stale_before = utc_now() - timedelta(hours=24)
            refresh_candidates = list(
                db.scalars(
                    select(Offer)
                    .where(
                        Offer.source.in_(selected_sources),
                        Offer.portal_status == "active",
                        (Offer.deadline_at.is_(None)) | (Offer.deadline_at >= utc_now()),
                        (Offer.last_checked_at.is_(None))
                        | (Offer.last_checked_at < stale_before),
                    )
                    .order_by(Offer.last_checked_at.asc().nullsfirst())
                    .limit(refresh_count)
                ).all()
            )
            adapters: dict[str, object] = {}
            try:
                for offer in refresh_candidates:
                    adapter = adapters.get(offer.source)
                    if adapter is None:
                        adapter = _adapter_for(offer.source)
                        adapters[offer.source] = adapter
                    try:
                        detail = adapter.fetch_detail(offer.url, offer.external_id)
                        details_fetched += 1
                        if detail.publication_at is None:
                            continue
                        if _apply_detail(offer, detail):
                            evaluate_offer(db, offer, rules)
                            updated_offers += 1
                        db.commit()
                    except Exception as exc:  # noqa: BLE001
                        db.rollback()
                        logger.warning(
                            "Rafraîchissement de l'offre %s impossible : %s", offer.id, exc
                        )
                        errors.append(f"Rafraîchissement offre {offer.id} : {exc}")
            finally:
                for adapter in adapters.values():
                    adapter.close()

        # Automatically mark pending offers whose deadline has passed.
        expired = db.execute(
            update(Offer)
            .where(
                Offer.deadline_at.is_not(None),
                Offer.deadline_at < utc_now(),
                Offer.status.in_(("new", "review")),
            )
            .values(status="expired")
        ).rowcount or 0

        scan.finished_at = utc_now()
        scan.pages = pages
        scan.candidates = candidates
        scan.new_offers = len(new_ids)
        scan.updated_offers = updated_offers
        scan.details_fetched = details_fetched
        scan.error_count = len(errors)
        scan.errors = "\n".join(errors)[:50_000]

        if errors and not completed_sources:
            scan.status = "failed"
        elif errors:
            scan.status = "partial"
        else:
            scan.status = "success"

        prefix = "Import initial" if initial else "Analyse"
        scan.message = (
            f"{prefix} : {len(new_ids)} nouvelle(s) offre(s), "
            f"{updated_offers} mise(s) à jour, {expired} offre(s) expirée(s)."
        )
        if _initial_backfill_complete(
            initial, lookback, configured_lookback, limit_reached, errors
        ):
            app_settings.update_values(db, {"initial_backfill_done": "true"})
            scan.message += " Import initial terminé."
            logger.info("Import initial terminé : les prochains scans utilisent la fenêtre glissante")
        db.commit()

        if allow_email and scan.status != "failed":
            try:
                send_instant_for_scan(db, scan, new_ids, initial=initial)
            except Exception:  # noqa: BLE001 - email must not break a scan
                logger.exception("Envoi des notifications instantanées impossible")

        if scan.status == "failed":
            try:
                maybe_send_admin_alert(db, scan)
            except Exception:  # noqa: BLE001
                logger.exception("Alerte administrateur impossible")

        logger.info(
            "Scan #%s terminé (%s) : %s candidates, %s nouvelles, %s mises à jour, %s erreurs",
            scan.id,
            scan.status,
            candidates,
            len(new_ids),
            updated_offers,
            len(errors),
        )
        return scan

    except Exception as exc:  # noqa: BLE001 - persist failure and re-raise
        logger.exception("Analyse en échec")
        try:
            db.rollback()
            if scan is not None:
                scan.status = "failed"
                scan.finished_at = utc_now()
                scan.error_count = (scan.error_count or 0) + 1
                scan.errors = ((scan.errors or "") + f"\nErreur fatale : {exc}")[:50_000]
                scan.message = f"Échec : {exc}"
                db.commit()
        except Exception:  # noqa: BLE001
            logger.exception("Impossible d'enregistrer l'échec du scan")
        raise
    finally:
        db.close()
        _scan_lock.release()


def start_scan_background(trigger: str = "manual") -> bool:
    if _scan_lock.locked():
        return False

    def _run() -> None:
        try:
            run_scan(trigger=trigger)
        except ScanBusyError:
            logger.info("Analyse déjà en cours, lancement ignoré")
        except Exception:  # noqa: BLE001
            logger.exception("Analyse en arrière-plan en échec")

    threading.Thread(target=_run, name="scan-background", daemon=True).start()
    return True


def recover_stale_scans() -> int:
    with SessionLocal() as db:
        result = db.execute(
            update(Scan)
            .where(Scan.status == "running")
            .values(
                status="failed",
                finished_at=utc_now(),
                message="Analyse interrompue par un redémarrage de l'application.",
                error_count=1,
                errors="Analyse interrompue par un redémarrage de l'application.",
            )
        )
        db.commit()
        return int(result.rowcount or 0)


def next_scan_hint(db: Session | None = None) -> str:
    from app.services.scheduler import next_job_time

    return next_job_time("scan")
