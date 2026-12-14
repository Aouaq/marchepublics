from __future__ import annotations

import argparse
import getpass
import logging
import sys

from sqlalchemy import select

from app import __version__
from app.config import settings
from app.db import SessionLocal, init_db
from app.logging_conf import configure_logging
from app.models import Scan, User
from app.security import hash_password
from app.services import app_settings
from app.services.backup import backup_database, cleanup_old_data
from app.services.mailer import MailError
from app.services.notifications import run_digest, send_test
from app.services.rescoring import rescore_offers
from app.services.scanner import ALLOWED_SOURCES, ScanBusyError, run_scan

logger = logging.getLogger(__name__)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Outils d'administration de la veille des marchés publics.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init-db", help="Créer les tables et les données initiales.")

    scan = subparsers.add_parser("scan", help="Lancer une analyse du portail.")
    scan.add_argument(
        "--source",
        action="append",
        choices=ALLOWED_SOURCES,
        dest="sources",
        help="Source à interroger (répétable). Par défaut : toutes.",
    )
    scan.add_argument(
        "--lookback",
        type=int,
        metavar="JOURS",
        help="Fenêtre de publication en jours (par défaut : paramètre de l'application).",
    )
    scan.add_argument(
        "--max-details",
        type=int,
        metavar="N",
        help="Nombre maximal de fiches détaillées à récupérer.",
    )
    scan.add_argument(
        "--no-email",
        action="store_true",
        help="Ne pas envoyer les notifications instantanées.",
    )
    scan.add_argument(
        "--trigger",
        default="cli",
        help="Libellé du déclencheur enregistré dans l'historique (défaut : cli).",
    )

    digest = subparsers.add_parser("digest", help="Envoyer le digest quotidien.")
    digest.add_argument(
        "--email",
        help="Envoyer le digest à cette adresse uniquement, au lieu des destinataires configurés.",
    )

    test_email = subparsers.add_parser("test-email", help="Envoyer un email de test.")
    test_email.add_argument("email", help="Adresse de destination.")

    subparsers.add_parser("backup", help="Créer une sauvegarde SQLite de la base.")
    subparsers.add_parser("cleanup", help="Purger les anciennes notifications et analyses.")
    subparsers.add_parser("rescore", help="Recalculer les scores de toutes les offres.")
    subparsers.add_parser(
        "reset-backfill",
        help="Relancer un import initial complet (les offres connues sont conservées).",
    )

    password = subparsers.add_parser("set-password", help="Changer le mot de passe d'un compte.")
    password.add_argument("--email", help="Adresse du compte (défaut : ADMIN_EMAIL).")
    password.add_argument(
        "--password",
        help="Nouveau mot de passe. Omis, il est demandé de façon interactive.",
    )

    status = subparsers.add_parser("status", help="Afficher un résumé de l'application.")
    status.add_argument("--limit", type=int, default=5, help="Nombre d'analyses à afficher.")
    return parser


def _format_scan(scan: Scan) -> str:
    return (
        f"Analyse #{scan.id} [{scan.status}] "
        f"{scan.new_offers} nouvelle(s), {scan.updated_offers} mise(s) à jour, "
        f"{scan.details_fetched} fiche(s), {scan.error_count} erreur(s)"
    )


def _init_db() -> None:
    init_db()


def _command_init_db(_args: argparse.Namespace) -> int:
    _init_db()
    print(f"Base initialisée : {settings.database_url}")
    return 0


def _command_scan(args: argparse.Namespace) -> int:
    init_db()
    scan = run_scan(
        trigger=args.trigger,
        sources=args.sources,
        max_details=args.max_details,
        lookback_days=args.lookback,
        allow_email=not args.no_email,
    )
    print(_format_scan(scan))
    if scan.errors:
        print("\nErreurs :")
        print(scan.errors)
    return 0 if scan.status != "failed" else 1


def _command_digest(args: argparse.Namespace) -> int:
    init_db()
    with SessionLocal() as db:
        summary = run_digest(db, manual=True, recipient_email=args.email)
    print(
        f"Digest : {summary.sent} offre(s) envoyée(s), "
        f"{summary.skipped} destinataire(s) ignoré(s), {summary.errors} erreur(s)."
    )
    return 0 if summary.errors == 0 else 1


def _command_test_email(args: argparse.Namespace) -> int:
    init_db()
    try:
        with SessionLocal() as db:
            send_test(db, args.email)
    except MailError as exc:
        print(f"Échec de l'envoi : {exc}", file=sys.stderr)
        return 1
    print(f"Email de test envoyé à {args.email}.")
    return 0


def _command_backup(_args: argparse.Namespace) -> int:
    init_db()
    path = backup_database()
    print(f"Sauvegarde créée : {path}")
    return 0


def _command_cleanup(_args: argparse.Namespace) -> int:
    init_db()
    result = cleanup_old_data()
    print(
        f"Nettoyage : {result['notifications']} notification(s), "
        f"{result['scans']} analyse(s), {result['failure_files']} fichier(s)."
    )
    return 0


def _command_rescore(_args: argparse.Namespace) -> int:
    init_db()
    with SessionLocal() as db:
        count = rescore_offers(db)
    print(f"{count} offre(s) recalculée(s).")
    return 0


def _command_reset_backfill(_args: argparse.Namespace) -> int:
    init_db()
    with SessionLocal() as db:
        app_settings.update_values(db, {"initial_backfill_done": "false"})
        db.commit()
    print(
        "Import initial réarmé. Le prochain scan repart de la fenêtre complète "
        "et suspend les emails instantanés jusqu'à la fin de l'import."
    )
    return 0


def _command_set_password(args: argparse.Namespace) -> int:
    init_db()
    email = (args.email or settings.admin_email).strip().lower()
    password = args.password
    if not password:
        password = getpass.getpass("Nouveau mot de passe : ")
        confirmation = getpass.getpass("Confirmation : ")
        if password != confirmation:
            print("Les mots de passe ne correspondent pas.", file=sys.stderr)
            return 1
    if len(password) < 10:
        print("Le mot de passe doit contenir au moins 10 caractères.", file=sys.stderr)
        return 1

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            print(f"Aucun compte trouvé pour {email}.", file=sys.stderr)
            return 1
        user.password_hash = hash_password(password)
        db.commit()
    print(f"Mot de passe modifié pour {email}.")
    return 0


def _command_status(args: argparse.Namespace) -> int:
    init_db()
    with SessionLocal() as db:
        scans = list(
            db.scalars(select(Scan).order_by(Scan.started_at.desc()).limit(args.limit)).all()
        )
    print(f"Application : {settings.app_name} {__version__}")
    print(f"Base : {settings.database_url}")
    print(f"Fuseau : {settings.timezone}")
    print(f"Planificateur : {'activé' if settings.enable_scheduler else 'désactivé'}")
    print(f"Analyses récentes ({len(scans)}) :")
    for scan in scans:
        print(f"  {_format_scan(scan)}")
    if not scans:
        print("  Aucune analyse enregistrée.")
    return 0


_COMMANDS = {
    "init-db": _command_init_db,
    "scan": _command_scan,
    "digest": _command_digest,
    "test-email": _command_test_email,
    "backup": _command_backup,
    "cleanup": _command_cleanup,
    "rescore": _command_rescore,
    "reset-backfill": _command_reset_backfill,
    "set-password": _command_set_password,
    "status": _command_status,
}


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    configure_logging()
    try:
        return _COMMANDS[args.command](args)
    except ScanBusyError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrompu.", file=sys.stderr)
        return 130
    except Exception:  # noqa: BLE001 - CLI boundary
        logger.exception("Commande %s en échec", args.command)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
