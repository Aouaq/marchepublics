from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"


class Settings(BaseSettings):
    """Runtime configuration, loaded from environment variables and ``.env``."""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Veille Marchés Publics"
    app_base_url: str = "http://localhost:8000"
    secret_key: str = "dev-insecure-key-change-me"
    admin_email: str = "admin@example.com"
    admin_password: str = "change-me"
    database_url: str = f"sqlite:///{(DATA_DIR / 'app.db').as_posix()}"
    timezone: str = "Africa/Casablanca"
    log_level: str = "INFO"

    session_https_only: bool = False
    enable_scheduler: bool = True
    scan_on_startup: bool = False

    portal_user_agent: str = ""
    portal_contact_email: str = ""
    request_delay_seconds: float = 1.0
    max_details_per_scan: int = 300
    refresh_existing_per_scan: int = 10
    portal_timeout_seconds: int = 60
    portal_max_pages: int = 8

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_start_tls: bool = True
    smtp_ssl: bool = False
    smtp_timeout: int = 30

    @property
    def effective_portal_user_agent(self) -> str:
        if self.portal_user_agent.strip():
            return self.portal_user_agent.strip()
        contact = self.portal_contact_email.strip() or "contact@example.com"
        return f"VeilleMarchesBot/1.0 (+{contact})"

    @property
    def data_dir(self) -> Path:
        return DATA_DIR

    def ensure_dirs(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        (DATA_DIR / "logs").mkdir(parents=True, exist_ok=True)
        (DATA_DIR / "backups").mkdir(parents=True, exist_ok=True)
        (DATA_DIR / "failures").mkdir(parents=True, exist_ok=True)


settings = Settings()
