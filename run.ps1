<#
.SYNOPSIS
    Démarre la veille des marchés publics en local sous Windows.

.DESCRIPTION
    Crée l'environnement virtuel si nécessaire, installe les dépendances,
    génère un fichier .env au premier lancement, initialise la base SQLite
    puis démarre le serveur web sur http://127.0.0.1:8000.

.PARAMETER Port
    Port HTTP local (8000 par défaut).

.PARAMETER NoReload
    Désactive le rechargement automatique d'Uvicorn (mode production locale).
#>
param(
    [int]$Port = 8000,
    [switch]$NoReload
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

try {
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
    $env:PYTHONIOENCODING = "utf-8"
    $env:PYTHONUTF8 = "1"
} catch {
    # Console plus ancienne : les accents peuvent rester mal affichés.
}

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$venvCreated = $false

if (-not (Test-Path $venvPython)) {
    Write-Host "Création de l'environnement virtuel Python..." -ForegroundColor Cyan
    $created = $false
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        foreach ($version in @("-3.11", "-3.12", "-3")) {
            & py $version -m venv .venv
            if ($LASTEXITCODE -eq 0 -and (Test-Path $venvPython)) {
                $created = $true
                break
            }
            Remove-Item -Recurse -Force ".venv" -ErrorAction SilentlyContinue
        }
    }
    if (-not $created -and (Get-Command python -ErrorAction SilentlyContinue)) {
        & python -m venv .venv
        if ($LASTEXITCODE -eq 0 -and (Test-Path $venvPython)) {
            $created = $true
        }
    }
    if (-not $created) {
        throw "Impossible de créer l'environnement virtuel. Installez Python 3.11+."
    }
    $venvCreated = $true
}

$requirementsHash = (Get-FileHash -Algorithm SHA256 "requirements.txt").Hash
$markerPath = Join-Path $PSScriptRoot ".venv\.requirements.sha256"
$installedHash = if (Test-Path $markerPath) { (Get-Content $markerPath -Raw).Trim() } else { "" }

if ($venvCreated -or $installedHash -ne $requirementsHash) {
    Write-Host "Installation des dépendances..." -ForegroundColor Cyan
    & $venvPython -m pip install --upgrade pip --quiet
    if ($LASTEXITCODE -ne 0) {
        throw "La mise à jour de pip a échoué."
    }
    & $venvPython -m pip install -r requirements.txt --quiet
    if ($LASTEXITCODE -ne 0) {
        throw "L'installation des dépendances a échoué."
    }
    [System.IO.File]::WriteAllText($markerPath, $requirementsHash)
} else {
    Write-Host "Dépendances Python déjà à jour." -ForegroundColor DarkGray
}

if (-not (Test-Path ".env")) {
    Write-Host "Génération du fichier .env..." -ForegroundColor Cyan
    $secret = (& $venvPython -c "import secrets; print(secrets.token_urlsafe(48))").Trim()
    $adminPassword = (& $venvPython -c "import secrets; print(secrets.token_urlsafe(12))").Trim()
    $content = [System.IO.File]::ReadAllText(
        (Join-Path $PSScriptRoot ".env.example"),
        [System.Text.Encoding]::UTF8
    )
    $content = $content -replace "(?m)^SECRET_KEY=.*$", "SECRET_KEY=$secret"
    $content = $content -replace "(?m)^ADMIN_PASSWORD=.*$", "ADMIN_PASSWORD=$adminPassword"
    $adminMatch = [regex]::Match($content, "(?m)^ADMIN_EMAIL=(.*)$")
    $adminEmail = if ($adminMatch.Success) { $adminMatch.Groups[1].Value.Trim() } else { "admin@example.com" }
    $utf8NoBom = [System.Text.UTF8Encoding]::new($false)
    [System.IO.File]::WriteAllText((Join-Path $PSScriptRoot ".env"), $content, $utf8NoBom)

    Write-Host ""
    Write-Host "Fichier .env créé. Notez ces identifiants :" -ForegroundColor Yellow
    Write-Host "  Adresse  : $adminEmail"
    Write-Host "  Mot de passe : $adminPassword"
    Write-Host "Modifiez ADMIN_EMAIL / ADMIN_PASSWORD dans .env avant le premier démarrage si besoin."
    Write-Host ""
}

Write-Host "Initialisation de la base de données..." -ForegroundColor Cyan
& $venvPython -m app.cli init-db
if ($LASTEXITCODE -ne 0) {
    throw "L'initialisation de la base a échoué. Consultez le message ci-dessus."
}

$uvicornArgs = @(
    "-m", "uvicorn", "app.main:app",
    "--host", "127.0.0.1",
    "--port", "$Port"
)
if (-not $NoReload) {
    $uvicornArgs += @("--reload", "--reload-dir", "app")
}

Write-Host ""
Write-Host "Serveur démarré : http://127.0.0.1:$Port" -ForegroundColor Green
Write-Host "Arrêt : Ctrl+C" -ForegroundColor DarkGray
Write-Host ""

& $venvPython @uvicornArgs
