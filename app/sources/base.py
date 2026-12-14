from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

import requests

from app.config import settings

logger = logging.getLogger(__name__)

PORTAL_BASE = "https://www.marchespublics.gov.ma/"


@dataclass
class SearchHit:
    source: str
    external_id: str
    reference: str
    object: str
    buyer: str = ""
    category: str = ""
    location: str = ""
    deadline_at: datetime | None = None
    url: str = ""
    extra: dict = field(default_factory=dict)


@dataclass
class DocumentData:
    label: str
    url: str
    kind: str = "document"


@dataclass
class OfferData:
    source: str
    external_id: str
    reference: str
    object: str
    description: str = ""
    buyer: str = ""
    category: str = ""
    procedure: str = ""
    location: str = ""
    publication_at: datetime | None = None
    deadline_at: datetime | None = None
    estimate: float | None = None
    currency: str = "MAD"
    url: str = ""
    contacts: list[dict] = field(default_factory=list)
    documents: list[DocumentData] = field(default_factory=list)
    portal_status: str = "active"


class PortalError(RuntimeError):
    pass


class PortalClient:
    """Small throttled HTTP client shared by the source adapters."""

    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": settings.effective_portal_user_agent,
                "Accept-Language": "fr-FR,fr;q=0.9",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            }
        )
        self._delay = max(0.0, settings.request_delay_seconds)
        self._last_request = 0.0
        self._throttle_lock = threading.Lock()

    def close(self) -> None:
        self.session.close()

    def absolute(self, href: str | None) -> str:
        if not href:
            return ""
        return urljoin(PORTAL_BASE, href)

    def get(self, url: str, **kwargs) -> requests.Response:
        return self._request("GET", url, **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response:
        return self._request("POST", url, **kwargs)

    def _throttle(self) -> None:
        if self._delay <= 0:
            return
        with self._throttle_lock:
            elapsed = time.monotonic() - self._last_request
            if elapsed < self._delay:
                time.sleep(self._delay - elapsed)
            self._last_request = time.monotonic()

    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        timeout = kwargs.pop("timeout", settings.portal_timeout_seconds)
        last_error: Exception | None = None
        for attempt in range(1, 4):
            self._throttle()
            try:
                response = self.session.request(method, url, timeout=timeout, **kwargs)
            except requests.RequestException as exc:
                last_error = exc
                logger.warning("Requête %s %s échouée (essai %s/3) : %s", method, url, attempt, exc)
                if attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                raise PortalError(f"Impossible de joindre le portail : {exc}") from exc

            if response.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                retry_after = response.headers.get("Retry-After")
                wait = min(30, int(retry_after)) if retry_after and retry_after.isdigit() else 2 ** attempt
                logger.warning(
                    "Portail HTTP %s sur %s (essai %s/3), nouvel essai dans %ss",
                    response.status_code,
                    url,
                    attempt,
                    wait,
                )
                time.sleep(wait)
                continue

            if response.status_code >= 400:
                self._save_failure(url, response.text, response.status_code)
                raise PortalError(f"Le portail a répondu HTTP {response.status_code} pour {url}")

            content_type = response.headers.get("Content-Type", "")
            if "charset=" not in content_type.lower():
                response.encoding = response.apparent_encoding or "utf-8"
            return response

        raise PortalError(f"Échec de la requête vers {url} : {last_error}")

    @staticmethod
    def _save_failure(url: str, content: str, status: int) -> None:
        try:
            directory = Path(settings.data_dir) / "failures"
            directory.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            path = directory / f"{stamp}-http{status}.html"
            path.write_text(f"<!-- {url} -->\n{content[:500_000]}", encoding="utf-8")
            logger.info("Réponse d'erreur sauvegardée dans %s", path)
        except OSError:
            logger.exception("Impossible de sauvegarder la réponse d'erreur")
