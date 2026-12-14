from __future__ import annotations

SOURCE_LABELS = {
    "consultations": "Consultations",
    "bons_commande": "Bons de commande",
}

SOURCE_SHORT = {
    "consultations": "Consultation",
    "bons_commande": "Bon de commande",
}

STATUS_LABELS = {
    "new": "Nouvelle",
    "review": "À vérifier",
    "favorite": "Favori",
    "ignored": "Ignorée",
    "applied": "Postulée",
    "expired": "Expirée",
    "cancelled": "Annulée",
}

STATUS_BADGES = {
    "new": "primary",
    "review": "warning",
    "favorite": "success",
    "ignored": "secondary",
    "applied": "info",
    "expired": "dark",
    "cancelled": "danger",
}

RELEVANCE_LABELS = {
    "alert": "Pertinente",
    "review": "À examiner",
    "hidden": "Faible",
}

RELEVANCE_BADGES = {
    "alert": "success",
    "review": "warning",
    "hidden": "secondary",
}

PORTAL_STATUS_LABELS = {
    "active": "En cours",
    "cancelled": "Annulée",
    "closed": "Clôturée",
    "unavailable": "Indisponible",
}

TRIGGER_LABELS = {
    "scheduled": "Planifié",
    "manual": "Manuel",
    "startup": "Démarrage",
    "cli": "Ligne de commande",
}

SCAN_STATUS_LABELS = {
    "running": "En cours",
    "success": "Réussi",
    "partial": "Partiel",
    "failed": "Échec",
}

SCAN_STATUS_BADGES = {
    "running": "info",
    "success": "success",
    "partial": "warning",
    "failed": "danger",
}

NOTIFICATION_KIND_LABELS = {
    "instant": "Instantané",
    "digest": "Digest",
    "deadline": "Échéance",
    "test": "Test",
    "admin_alert": "Alerte admin",
}

NOTIFICATION_STATUS_LABELS = {
    "sent": "Envoyé",
    "failed": "Échec",
}


def source_label(value: str | None) -> str:
    return SOURCE_LABELS.get(value or "", value or "—")


def status_label(value: str | None) -> str:
    return STATUS_LABELS.get(value or "", value or "—")


def relevance_label(value: str | None) -> str:
    return RELEVANCE_LABELS.get(value or "", value or "—")


def portal_status_label(value: str | None) -> str:
    return PORTAL_STATUS_LABELS.get(value or "", value or "—")


def notification_kind_label(value: str | None) -> str:
    return NOTIFICATION_KIND_LABELS.get(value or "", value or "—")
