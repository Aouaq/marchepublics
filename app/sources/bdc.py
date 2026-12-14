from __future__ import annotations

import logging
import re
from datetime import date
from urllib.parse import urlencode

from bs4 import BeautifulSoup

from app.config import settings
from app.matching import normalize
from app.sources.base import (
    DocumentData,
    OfferData,
    PortalClient,
    PortalError,
    SearchHit,
)
from app.sources.utils import (
    clean_text,
    dedupe_documents,
    find_amount_near_label,
    label_value,
    strip_prefix,
)
from app.timeutils import parse_portal_datetime, to_utc_naive

logger = logging.getLogger(__name__)

LIST_URL = "https://www.marchespublics.gov.ma/bdc/entreprise/consultation/"
DETAIL_URL = "https://www.marchespublics.gov.ma/bdc/entreprise/consultation/show/{external_id}"


def parse_bdc_cards(html: str, base_url: str = LIST_URL) -> list[SearchHit]:
    soup = BeautifulSoup(html, "lxml")
    hits: list[SearchHit] = []
    seen: set[str] = set()

    for article in soup.select("article.bdc-card"):
        link = article.select_one('a.bdc-card__title[href*="/show/"]')
        if not link:
            continue
        match = re.search(r"/show/(\d+)", link.get("href", ""))
        if not match:
            continue
        external_id = match.group(1)
        if external_id in seen:
            continue
        seen.add(external_id)

        side = article.select_one(".bdc-card__side")
        deadline = None
        if side:
            deadline_text = strip_prefix(clean_text(side.get_text(" ", strip=True)), "Clôture")
            deadline = parse_portal_datetime(deadline_text)

        buyer = ""
        meta = article.select_one(".bdc-card__meta")
        if meta:
            for span in meta.find_all("span"):
                classes = span.get("class") or []
                if "bdc-card__lieu" not in classes:
                    buyer = clean_text(span.get_text(" ", strip=True))
                    break

        location_node = article.select_one(".bdc-card__lieu")
        location = ""
        if location_node:
            location = clean_text(
                location_node.get("data-bs-title") or location_node.get_text(" ", strip=True)
            )

        hits.append(
            SearchHit(
                source="bons_commande",
                external_id=external_id,
                reference=clean_text(
                    article.select_one(".bdc-card__ref").get_text(" ", strip=True)
                    if article.select_one(".bdc-card__ref")
                    else ""
                ),
                object=clean_text(link.get_text(" ", strip=True)),
                buyer=buyer,
                location=location,
                deadline_at=to_utc_naive(deadline),
                url=base_url.rstrip("/") + f"/show/{external_id}",
            )
        )
    return hits


def _reference_from_page(soup: BeautifulSoup) -> str:
    for heading in soup.find_all("h4"):
        text = clean_text(heading.get_text(" ", strip=True))
        if text.startswith("#"):
            return text.lstrip("#").strip()
    title = clean_text(soup.title.get_text(" ", strip=True)) if soup.title else ""
    match = re.search(r"#([^\s]+)", title)
    return match.group(1) if match else ""


def parse_bdc_detail(html: str, url: str, external_id: str = "") -> OfferData:
    soup = BeautifulSoup(html, "lxml")

    reference = _reference_from_page(soup) or external_id
    object_text = clean_text(
        soup.select_one(".bdc-objet").get_text(" ", strip=True)
        if soup.select_one(".bdc-objet")
        else ""
    )
    buyer = label_value(soup, "Acheteur public")
    publication = parse_portal_datetime(label_value(soup, "Date mise en ligne"))
    deadline_text = label_value(soup, "Date limite de réception des devis") or label_value(
        soup, "Date limite de réception des offres"
    )
    deadline = parse_portal_datetime(deadline_text)
    location = label_value(soup, "Lieu d'exécution")
    category = label_value(soup, "Catégorie principale")
    nature = label_value(soup, "Nature de prestation")
    estimate = find_amount_near_label(
        soup, ["Montant estimé", "Estimation", "Montant de l'estimation"]
    )

    portal_status = "active"
    for badge in soup.select(".badge"):
        text = normalize(badge.get_text(" ", strip=True))
        if "annul" in text:
            portal_status = "cancelled"
        elif "attribu" in text or "conclu" in text:
            portal_status = "closed"

    description_parts: list[str] = []
    if nature:
        description_parts.append(f"Nature de prestation : {nature}")
    article_texts = []
    for item in soup.select(".accordion-item"):
        text = clean_text(item.get_text(" ", strip=True))
        if text:
            article_texts.append(text)
    if article_texts:
        description_parts.append("Articles : " + " | ".join(article_texts))
    description = "\n".join(description_parts)[:8000]

    documents: list[DocumentData] = []
    for link in soup.select('a[href*="/bdc/entreprise/consultation/download/"]'):
        href = link.get("href", "")
        if not href:
            continue
        label = clean_text(link.get_text(" ", strip=True))
        if href.startswith("/"):
            href = "https://www.marchespublics.gov.ma" + href
        if "/download/annulation/" in href:
            documents.append(
                DocumentData(label=label or "Pièce d'annulation", url=href, kind="cancellation")
            )
        else:
            documents.append(
                DocumentData(label=label or href.rsplit("/", 1)[-1], url=href, kind="attachment")
            )

    return OfferData(
        source="bons_commande",
        external_id=external_id,
        reference=reference,
        object=object_text,
        description=description,
        buyer=buyer,
        category=category,
        procedure="Bon de commande",
        location=location,
        publication_at=to_utc_naive(publication),
        deadline_at=to_utc_naive(deadline),
        estimate=estimate,
        url=url,
        contacts=[],
        documents=dedupe_documents(documents),
        portal_status=portal_status,
    )


class BonsCommandeAdapter:
    source = "bons_commande"

    def __init__(self, client: PortalClient | None = None) -> None:
        self.client = client or PortalClient()
        self.last_pages = 0

    def close(self) -> None:
        self.client.close()

    def _params(self, term: str, start: date, end: date, page: int) -> dict[str, str]:
        return {
            "search_consultation_entreprise[keyword]": term,
            "search_consultation_entreprise[dateMiseEnLigneStart]": start.isoformat(),
            "search_consultation_entreprise[dateMiseEnLigneEnd]": end.isoformat(),
            "search_consultation_entreprise[pageSize]": "50",
            "page": str(page),
        }

    @staticmethod
    def _last_page(html: str) -> int:
        soup = BeautifulSoup(html, "lxml")
        pages = []
        for link in soup.select('a[href*="page="]'):
            match = re.search(r"[?&]page=(\d+)", link.get("href", ""))
            if match:
                pages.append(int(match.group(1)))
        return max(pages) if pages else 1

    def search(
        self,
        term: str,
        start: date,
        end: date,
        max_pages: int | None = None,
    ) -> list[SearchHit]:
        max_pages = max_pages or settings.portal_max_pages
        self.last_pages = 0
        first_url = LIST_URL + "?" + urlencode(self._params(term, start, end, 1))
        response = self.client.get(first_url)
        last_page = min(max_pages, self._last_page(response.text))

        hits: list[SearchHit] = []
        seen: set[str] = set()
        for page in range(1, last_page + 1):
            if page == 1:
                html = response.text
            else:
                url = LIST_URL + "?" + urlencode(self._params(term, start, end, page))
                html = self.client.get(url).text
            page_hits = parse_bdc_cards(html)
            if not page_hits:
                break
            self.last_pages += 1
            for hit in page_hits:
                if hit.external_id not in seen:
                    seen.add(hit.external_id)
                    hits.append(hit)

        logger.info(
            "Bons de commande « %s » : %s résultats (%s page(s))",
            term,
            len(hits),
            last_page,
        )
        return hits

    def fetch_detail(self, url: str, external_id: str = "") -> OfferData:
        response = self.client.get(url)
        detail = parse_bdc_detail(response.text, url, external_id)
        if not detail.reference:
            detail.reference = external_id
        return detail
