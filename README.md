# Veille Marchés Publics — solaire, CVC & efficacité énergétique

Tableau de bord web en français qui surveille
[marchespublics.gov.ma](https://www.marchespublics.gov.ma/), détecte les
consultations et bons de commande liés au solaire, au photovoltaïque, à la
climatisation/CVC et à l'efficacité énergétique, puis envoie des alertes email.

## Fonctionnalités

- **Deux sources** : consultations en cours et bons de commande / avis d'achat.
- **Détection des nouveautés** : déduplication par `(source, identifiant portail)`,
  fenêtre de publication glissante, import initial de 30 jours.
- **Mise à jour des offres connues** : échéances, prolongations, annulations et
  pièces jointes.
- **Score de pertinence** configurable par profils de veille : termes inclus,
  exclusions, actions, catégories, régions, budget, seuils d'alerte et de revue.
- **Tableau de bord** : vue d'ensemble, filtres, recherche accent-insensible,
  tri par échéance ou score, export CSV.
- **Suivi de candidature** : statuts `Nouvelle`, `À examiner`, `Favori`, `Ignorée`,
  `Postulée`, `Expirée`, `Annulée`, notes libres.
- **Emails** : alerte instantanée après un scan, digest quotidien à 08:30,
  gestion des destinataires, email de test.
- **Planification** : analyses toutes les 2 heures entre 08:00 et 23:00
  (Africa/Casablanca), sauvegarde et purge automatiques.
- **Sécurité** : compte administrateur unique, mots de passe PBKDF2-SHA256,
  jetons CSRF par formulaire, cookies de session, limitation des tentatives de
  connexion, en-têtes de sécurité.
- **Données locales** : SQLite par défaut, dossier `data/` sauvegardable.

## Démarrage rapide sous Windows

Prérequis : Python 3.11 ou 3.12, PowerShell.

```powershell
.\run.ps1
```

Au premier lancement, le script :

1. crée `.venv` et installe les dépendances ;
2. génère un fichier `.env` avec une clé secrète et un mot de passe
   administrateur aléatoires, puis les affiche dans la console ;
3. initialise la base SQLite et les trois profils de veille par défaut ;
4. démarre le serveur sur <http://127.0.0.1:8000>.

Notez le mot de passe affiché. Vous pouvez modifier `ADMIN_EMAIL` et
`ADMIN_PASSWORD` dans `.env` **avant** le premier démarrage. Une fois la base
créée, utilisez l'écran **Paramètres** ou la commande `set-password` pour
changer le mot de passe.

Pour un démarrage sans rechargement automatique :

```powershell
.\run.ps1 -NoReload
```

`run.cmd` permet aussi un double-clic sous Windows.

### Installation manuelle

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# Éditez .env : SECRET_KEY, ADMIN_EMAIL, ADMIN_PASSWORD, SMTP...
.\.venv\Scripts\python.exe -m app.cli init-db
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Sous Linux/macOS :

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m app.cli init-db
uvicorn app.main:app --reload
```

## Configuration

Toute la configuration d'exécution se trouve dans `.env` (voir
`.env.example`). Les paramètres modifiables depuis l'interface sont stockés en
base et prévalent sur les valeurs par défaut pour la planification.

| Variable | Rôle | Défaut |
|---|---|---|
| `SECRET_KEY` | Signature des sessions et jetons CSRF | valeur de développement |
| `APP_BASE_URL` | URL publique utilisée dans les emails | `http://localhost:8000` |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | Compte créé au premier `init-db` | `admin@example.com` / `change-me` |
| `DATABASE_URL` | Connexion SQLAlchemy | `sqlite:///./data/app.db` |
| `TIMEZONE` | Fuseau d'affichage et de planification | `Africa/Casablanca` |
| `SESSION_HTTPS_ONLY` | Cookie `Secure` + HSTS derrière HTTPS | `false` |
| `ENABLE_SCHEDULER` | Active les tâches planifiées | `true` |
| `PORTAL_USER_AGENT` | User-Agent identifiable envoyé au portail | `VeilleMarchesBot/1.0 (...)` |
| `PORTAL_CONTACT_EMAIL` | Contact intégré au User-Agent par défaut | vide |
| `REQUEST_DELAY_SECONDS` | Délai minimal entre requêtes portail | `1.0` |
| `PORTAL_MAX_PAGES` | Pages maximales par mot-clé | `8` |
| `MAX_DETAILS_PER_SCAN` | Fiches détaillées par analyse | `300` |
| `REFRESH_EXISTING_PER_SCAN` | Offres connues rafraîchies par analyse | `10` |
| `SMTP_HOST` / `SMTP_PORT` | Serveur SMTP | vide / `587` |
| `SMTP_USERNAME` / `SMTP_PASSWORD` | Authentification SMTP | vides |
| `SMTP_FROM` | Adresse d'expédition | vide |
| `SMTP_START_TLS` / `SMTP_SSL` | Sécurité de la connexion SMTP | `true` / `false` |

Laisser `SMTP_HOST` et `SMTP_FROM` vides désactive proprement les emails. Pour
Gmail, utilisez un mot de passe d'application, pas le mot de passe du compte.

### Planification

Valeurs par défaut, modifiables dans **Paramètres** :

- analyses à 08:00, 10:00, 12:00, 14:00, 16:00, 18:00, 20:00, 22:00 et 23:00 ;
- digest quotidien à 08:30 ;
- sauvegarde à 02:15 et purge à 03:15 ;
- fenêtre de publication : 30 jours pour le premier import, puis recouvrement
  d'un jour entre deux scans.

Le planificateur doit tourner dans **un seul processus**. Si vous lancez
plusieurs workers Uvicorn ou plusieurs conteneurs, mettez
`ENABLE_SCHEDULER=false` partout et déclenchez les scans par cron ou CLI.

### Premier import

Le premier scan parcourt les 30 derniers jours. Comme le portail peut contenir
plusieurs centaines de fiches pertinentes, l'import est **reprenable** : au
maximum `MAX_DETAILS_PER_SCAN` fiches sont récupérées par scan, puis le scan
suivant reprend la fenêtre complète en ignorant les offres déjà enregistrées.
Les emails instantanés sont suspendus jusqu'à la fin de cet import initial ; le
digest quotidien reste actif.

Pour réarmer un import initial complet après une modification des profils :

```powershell
.\.venv\Scripts\python.exe -m app.cli reset-backfill
```

Les offres déjà connues sont conservées et ne seront pas recréées.

## Utilisation

1. Connectez-vous avec l'adresse et le mot de passe admin.
2. Vérifiez les **Profils de veille** : mots-clés recherchés sur le portail,
   termes inclus/exclus, catégories, régions et budget.
3. Lancez une première analyse depuis **Analyses** ou en CLI.
4. Consultez **Toutes les offres**, **Consultations** ou **Bons de commande**.
5. Qualifiez les offres (favori, ignorée, postulée) et ajoutez des notes.
6. Configurez les **Emails** : destinataires, alertes instantanées, digest.

Les termes de recherche sont envoyés au portail ; les termes inclus/exclus
servent au score local. Le nom de l'acheteur n'est pas utilisé pour le score,
mais reste recherchable et filtrable dans le tableau de bord.

### CLI

```powershell
# Initialiser ou mettre à jour le schéma
.\.venv\Scripts\python.exe -m app.cli init-db

# Analyse complète
.\.venv\Scripts\python.exe -m app.cli scan

# Analyse limitée, sans email, pour tester
.\.venv\Scripts\python.exe -m app.cli scan --source consultations --max-details 5 --no-email

# Digest immédiat (tous les destinataires ou une adresse)
.\.venv\Scripts\python.exe -m app.cli digest
.\.venv\Scripts\python.exe -m app.cli digest --email moi@example.com

# Email de test
.\.venv\Scripts\python.exe -m app.cli test-email moi@example.com

# Maintenance
.\.venv\Scripts\python.exe -m app.cli backup
.\.venv\Scripts\python.exe -m app.cli cleanup
.\.venv\Scripts\python.exe -m app.cli rescore
.\.venv\Scripts\python.exe -m app.cli reset-backfill
.\.venv\Scripts\python.exe -m app.cli set-password --email admin@example.com
.\.venv\Scripts\python.exe -m app.cli status
```

Sous Linux, remplacez `.\.venv\Scripts\python.exe` par
`.venv/bin/python`.

## Docker

```powershell
Copy-Item .env.example .env
# Éditez .env : SECRET_KEY, ADMIN_PASSWORD, SMTP, APP_BASE_URL...
docker compose up -d --build
docker compose logs -f web
```

L'application écoute sur <http://127.0.0.1:8000>. Les données sont conservées
dans le volume nommé `app_data` (base SQLite, sauvegardes, journaux).

```powershell
# Commandes d'administration dans le conteneur
docker compose exec web python -m app.cli status
docker compose exec web python -m app.cli scan --max-details 20 --no-email
docker compose exec web python -m app.cli backup

# Récupérer les sauvegardes sur l'hôte
docker compose cp web:/app/data/backups ./backups
```

Pour exposer l'application derrière un reverse proxy HTTPS, publiez uniquement
l'adresse du proxy, transmettez les en-têtes `X-Forwarded-*` et passez
`SESSION_HTTPS_ONLY=true`. Uvicorn est lancé avec `--proxy-headers` dans
l'image.

## Sécurité et bonnes pratiques

- Changez le mot de passe admin après la première connexion.
- Utilisez une `SECRET_KEY` longue et aléatoire, jamais celle de `.env.example`.
- Activez HTTPS et `SESSION_HTTPS_ONLY=true` en production.
- Ne versionnez jamais `.env` ni le dossier `data/`.
- Sauvegardez régulièrement la base et conservez une copie hors du serveur.
- Le mot de passe SMTP reste uniquement dans `.env`.
- Un seul processus doit exécuter le planificateur.
- L'application envoie au maximum une requête par seconde au portail, avec un
  User-Agent identifiable. Conservez ce réglage et vérifiez les conditions
  d'utilisation du portail avant un usage intensif.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
```

La suite couvre les parseurs HTML, les formats de dates, le scoring, les filtres
budget/région, la déduplication des mots-clés, la sécurité des mots de passe et
la planification. Aucun test n'appelle le portail : la validation réseau se fait
avec un scan manuel limité.

## Structure

```
app/
  main.py                 point d'entrée FastAPI, middleware, santé
  cli.py                  commandes d'administration
  config.py               configuration .env
  models.py               tables SQLAlchemy
  matching.py             normalisation, règles et score
  seed.py                 compte admin, réglages et profils par défaut
  security.py             mots de passe, CSRF, sessions, anti-bruteforce
  sources/
    base.py               client HTTP limité à 1 requête/seconde
    consultations.py      recherches Prado et fiches consultations
    bdc.py                recherches et fiches bons de commande
  services/
    scanner.py            pipeline de collecte et déduplication
    scheduler.py          planification APScheduler
    notifications.py      alertes instantanées et digest
    mailer.py             envoi SMTP
    backup.py             sauvegarde SQLite et purge
    rescoring.py          recalcul des scores
  web/                    routes FastAPI
  templates/              interface française et emails
  static/                 CSS, JavaScript, favicon
tests/                    tests hors ligne
data/                     base, journaux, sauvegardes (non versionné)
```

## Dépannage

**La connexion échoue.** `ADMIN_EMAIL` et `ADMIN_PASSWORD` ne servent qu'à la
création initiale du compte. Si la base existe déjà, utilisez :

```powershell
.\.venv\Scripts\python.exe -m app.cli set-password --email votre@adresse
```

**Aucun email n'est reçu.** Vérifiez `SMTP_HOST`, `SMTP_FROM` et les
identifiants, puis envoyez un email de test. Pendant l'import initial, les
alertes instantanées sont volontairement suspendues. Vérifiez aussi que le
destinataire est actif et que les alertes ou le digest sont cochés.

**Le portail répond mal ou lentement.** Consultez `data/logs/app.log` et les
pages HTML d'erreur dans `data/failures/`. Réduisez `MAX_DETAILS_PER_SCAN` et
`PORTAL_MAX_PAGES`, puis relancez une analyse. Le portail peut être en
maintenance la nuit.

**La base est verrouillée.** SQLite ne supporte qu'un écrivain à la fois.
Gardez un seul processus applicatif et arrêtez les scans avant une restauration
manuelle.

**Les heures semblent décalées.** Vérifiez `TIMEZONE` et le paquet `tzdata`
(inclus dans `requirements.txt`).

## Limites de la version 1

- Pas de téléchargement automatique des dossiers de consultation (DCE) : les
  liens sont affichés pour un téléchargement manuel.
- Pas de programme prévisionnel ni d'OCR dans cette version.
- Les sélecteurs dépendent du HTML du portail ; une modification du site peut
  nécessiter une mise à jour des parseurs.
- La sauvegarde intégrée ne prend en charge que SQLite. Le modèle SQLAlchemy est
  compatible PostgreSQL, mais la sauvegarde/purge devront être adaptées.
- Les données restent celles du portail public : vérifiez toujours les pièces
  officielles et les dates limites avant de déposer une candidature.
