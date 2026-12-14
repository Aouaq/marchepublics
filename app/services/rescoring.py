from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.matching import evaluate_offer
from app.models import Offer, WatchRule

logger = logging.getLogger(__name__)


def rescore_offers(db: Session, limit: int = 5000) -> int:
    """Recompute matches after a watch-rule change."""
    rules = list(db.scalars(select(WatchRule).where(WatchRule.enabled.is_(True))).all())
    offers = list(
        db.scalars(
            select(Offer)
            .order_by(Offer.publication_at.desc(), Offer.id.desc())
            .limit(limit)
        ).all()
    )
    for offer in offers:
        evaluate_offer(db, offer, rules)
    db.commit()
    logger.info("Scores recalculés pour %s offres", len(offers))
    return len(offers)
