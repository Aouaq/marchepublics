from __future__ import annotations

import logging

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Setting, User, WatchRule

logger = logging.getLogger(__name__)

DEFAULT_EXCLUDES = [
    "informatique",
    "bureautique",
    "carburant",
    "gasoil",
    "essence",
    "assurance",
    "nettoyage",
    "gardiennage",
    "restauration",
    "fourniture de bureau",
    "fournitures de bureau",
    "vehicule",
    "vehicules",
    "location de vehicule",
    "medicament",
    "medicaments",
    "produit alimentaire",
    "produits alimentaires",
]

DEFAULT_ACTIONS = [
    "installation",
    "fourniture",
    "travaux",
    "maintenance",
    "mise en service",
    "realisation",
    "remplacement",
    "equipement",
    "acquisition",
]

DEFAULT_SETTINGS = {
    "lookback_days": "30",
    "initial_backfill_done": "false",
    "scan_enabled": "true",
    "scan_interval_hours": "2",
    "scan_start_hour": "8",
    "scan_end_hour": "23",
    "digest_hour": "8",
    "digest_minute": "30",
    "instant_email_enabled": "true",
    "digest_enabled": "true",
    "retention_days": "90",
    "backup_keep": "14",
}


def default_rules() -> list[WatchRule]:
    common = {
        "sources": ["consultations", "bons_commande"],
        "excludes": list(DEFAULT_EXCLUDES),
        "actions": list(DEFAULT_ACTIONS),
        "categories": ["Travaux", "Fournitures"],
        "min_score": 60,
        "review_score": 40,
        "enabled": True,
    }
    return [
        WatchRule(
            name="Solaire & photovoltaïque",
            description=(
                "Centrales, panneaux, pompes, chauffe-eau et équipements solaires "
                "ou photovoltaïques."
            ),
            search_terms=["solaire", "photovoltaique", "panneau solaire", "pompe solaire"],
            includes=[
                "photovoltaique",
                "panneau solaire",
                "panneaux solaires",
                "chauffe-eau solaire",
                "chauffe eau solaire",
                "pompe solaire",
                "centrale solaire",
                "kit solaire",
                "lampadaire solaire",
                "solaire",
                "onduleur",
                "stockage d'energie",
            ],
            **common,
        ),
        WatchRule(
            name="Climatisation & CVC",
            description=(
                "Climatisation, chauffage, ventilation, pompes à chaleur et froid "
                "industriel."
            ),
            search_terms=[
                "climatisation",
                "climatiseur",
                "chauffage",
                "ventilation",
                "pompe a chaleur",
                "chambre froide",
                "froid industriel",
            ],
            includes=[
                "climatisation",
                "climatiseur",
                "pompe a chaleur",
                "chauffage",
                "ventilation",
                "conditionnement d'air",
                "froid industriel",
                "chambre froide",
                "refrigeration",
                "refrigerateur",
                "chambre climatique",
            ],
            **common,
        ),
        WatchRule(
            name="Énergie & efficacité énergétique",
            description=(
                "Énergies renouvelables, efficacité énergétique, éclairage public, "
                "électrification et production d'énergie."
            ),
            search_terms=[
                "energies renouvelables",
                "efficacite energetique",
                "eclairage public",
                "electrification",
                "eolien",
                "biomasse",
                "poste de transformation",
            ],
            includes=[
                "energies renouvelables",
                "efficacite energetique",
                "economie d'energie",
                "economies d'energie",
                "eclairage public",
                "electrification",
                "eolien",
                "biomasse",
                "poste de transformation",
                "groupe electrogene",
                "centrale electrique",
            ],
            **common,
        ),
    ]


def seed_defaults(db: Session) -> None:
    """Create the admin account, default watch rules and application settings."""
    from app.security import hash_password

    user_count = db.scalar(select(func.count(User.id))) or 0
    if user_count == 0:
        db.add(
            User(
                email=settings.admin_email.strip().lower(),
                password_hash=hash_password(settings.admin_password),
                is_active=True,
            )
        )
        logger.info("Compte administrateur créé pour %s", settings.admin_email)

    rule_count = db.scalar(select(func.count(WatchRule.id))) or 0
    if rule_count == 0:
        for rule in default_rules():
            db.add(rule)
        logger.info("Trois profils de veille par défaut créés")

    existing_keys = set(db.scalars(select(Setting.key)).all())
    for key, value in DEFAULT_SETTINGS.items():
        if key not in existing_keys:
            db.add(Setting(key=key, value=value))
