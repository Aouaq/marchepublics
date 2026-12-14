from __future__ import annotations

import logging
import re
from datetime import date

from bs4 import BeautifulSoup

from app.config import settings
from app.matching import normalize
from app.sources.base import DocumentData, OfferData, PortalClient, PortalError, SearchHit
from app.sources.utils import (
    clean_text,
    dedupe_documents,
    find_amount_near_label,
    strip_prefix,
)
from app.timeutils import parse_portal_datetime, to_utc_naive

logger = logging.getLogger(__name__)

SEARCH_URL = (
    "https://www.marchespublics.gov.ma/index.php"
    "?page=entreprise.EntrepriseAdvancedSearch&searchAnnCons"
)
FORM_NAME = "main_form"
FIELD_PREFIX = "ctl0$CONTENU_PAGE$AdvancedSearch$"
RESULT_PREFIX = "ctl0$CONTENU_PAGE$resultSearch$"
SUMMARY_PREFIX = "ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_"


def _serialize_form(form) -> dict[str, str]:
    data: dict[str, str] = {}
    for element in form.find_all(["input", "select", "textarea"]):
        name = element.get("name")
        if not name:
            continue
        if element.name == "input":
            input_type = (element.get("type") or "text").lower()
            if input_type in {"submit", "button", "reset", "image", "file"}:
                continue
            if input_type in {"checkbox", "radio"} and not element.has_attr("checked"):
                continue
            data[name] = element.get("value", "") or ""
        elif element.name == "select":
            option = element.find("option", selected=True) or element.find("option")
            data[name] = option.get("value", "") if option else ""
        else:
            data[name] = element.get_text(" ", strip=True)
    return data


def parse_consultation_cards(html: str) -> list[SearchHit]:
    soup = BeautifulSoup(html, "lxml")
    cards = soup.select('div.contentColumn[onclick*="EntrepriseDetailsConsultation"]')
    hits: list[SearchHit] = []
    seen: set[str] = set()

    for card in cards:
        onclick = card.get("onclick", "")
        ref_match = re.search(r"refConsultation=(\d+)", onclick)
        org_match = re.search(r"orgAcronyme=([^&'\"]+)", onclick)
        if not ref_match:
            continue
        external_id = ref_match.group(1)
        if external_id in seen:
            continue
        seen.add(external_id)
        org = org_match.group(1) if org_match else ""
        url = (
            "https://www.marchespublics.gov.ma/index.php"
            f"?page=entreprise.EntrepriseDetailsConsultation&refConsultation={external_id}"
            f"&orgAcronyme={org}&echanges"
        )

        reference = strip_prefix(
            card.select_one(".status").get_text(" ", strip=True) if card.select_one(".status") else "",
            "Référence",
        )
        reference = re.sub(r"\s*\.\.\.\s*$", "", reference).strip()
        object_text = strip_prefix(
            card.select_one(".p-objet").get_text(" ", strip=True) if card.select_one(".p-objet") else "",
            "Objet",
        )
        buyer = strip_prefix(
            card.select_one(".title.p-card").get_text(" ", strip=True)
            if card.select_one(".title.p-card")
            else "",
            "Acheteur public",
        )

        deadline = None
        for block in card.select(".leftColumn .limita.p-card"):
            parsed = parse_portal_datetime(clean_text(block.get_text(" ", strip=True)))
            if parsed:
                deadline = to_utc_naive(parsed)
                break

        location = ""
        marker = card.select_one(".leftColumn i.fa-map-marker")
        if marker:
            container = marker.parent
            if container is not None:
                for hidden in container.select(".info-bulle, .bloc-info-bulle"):
                    hidden.decompose()
                location = clean_text(container.get_text(" ", strip=True))
        if not location or location == "...":
            left_text = clean_text(
                card.select_one(".leftColumn").get_text(" ", strip=True)
                if card.select_one(".leftColumn")
                else ""
            )
            match = re.search(r"Lieu d'exécution\s+(.+?)(?:\s*\.\.\.|$)", left_text)
            if match:
                location = clean_text(match.group(1))

        hits.append(
            SearchHit(
                source="consultations",
                external_id=external_id,
                reference=reference,
                object=object_text,
                buyer=buyer,
                location=location,
                deadline_at=deadline,
                url=url,
                extra={"org_acronyme": org},
            )
        )
    return hits


def _summary_value(soup: BeautifulSoup, suffix: str) -> str:
    node = soup.find(id=SUMMARY_PREFIX + suffix)
    if node is None:
        return ""
    return clean_text(node.get_text(" ", strip=True))


def _summary_scope(soup: BeautifulSoup):
    node = soup.find(id=SUMMARY_PREFIX + "reference")
    return node.find_parent("div", class_="card") if node else None


def parse_consultation_detail(
    html: str, url: str, external_id: str = ""
) -> OfferData:
    soup = BeautifulSoup(html, "lxml")

    reference = _summary_value(soup, "reference")
    object_text = _summary_value(soup, "objet")
    publication = parse_portal_datetime(_summary_value(soup, "dateMiseEnLigne"))
    deadline = parse_portal_datetime(_summary_value(soup, "dateHeureLimiteRemisePlis"))
    buyer = _summary_value(soup, "entiteAchat")
    category = _summary_value(soup, "categoriePrincipale")
    location = _summary_value(soup, "lieuxExecutions")

    type_procedure = _summary_value(soup, "typeProcedure")
    mode_passation = strip_prefix(_summary_value(soup, "modePassation"), "|")
    procedure_parts = [part for part in (type_procedure, mode_passation) if part]
    procedure = " — ".join(dict.fromkeys(procedure_parts))

    domains = _summary_value(soup, "domainesActiviteComplet") or _summary_value(
        soup, "domainesActivite"
    )
    lots = _summary_value(soup, "nbrLots")
    modalities = _summary_value(soup, "modalitesReponse")
    annonce = _summary_value(soup, "annonce")

    description_parts: list[str] = []
    if annonce:
        description_parts.append(f"Type d'annonce : {annonce}")
    if domains:
        description_parts.append(f"Domaines d'activité : {domains}")
    if lots:
        description_parts.append(f"Allotissement : {lots}")
    if modalities:
        description_parts.append(f"Modalités de réponse : {modalities}")
    description = "\n".join(description_parts)[:6000]

    estimate = find_amount_near_label(
        soup,
        [
            "Estimation TTC",
            "Montant estimé",
            "Estimation",
            "Montant de l'estimation",
        ],
    )

    portal_status = "active"
    scope = _summary_scope(soup)
    scope_text = normalize(scope.get_text(" ", strip=True) if scope else "")
    if "annul" in scope_text:
        portal_status = "cancelled"
    for badge in soup.select(".badge"):
        badge_text = normalize(badge.get_text(" ", strip=True))
        if "annul" in badge_text:
            portal_status = "cancelled"
        elif "attribu" in badge_text or "conclu" in badge_text:
            portal_status = "closed"

    contacts = []
    contact_name = _summary_value(soup, "contactAdministratif")
    contact_email = _summary_value(soup, "email")
    contact_phone = _summary_value(soup, "telephone")
    contact_fax = _summary_value(soup, "telecopieur")
    if any((contact_name, contact_email, contact_phone, contact_fax)):
        contacts.append(
            {
                "role": "Contact administratif",
                "name": contact_name,
                "email": contact_email,
                "phone": contact_phone,
                "fax": contact_fax,
            }
        )

    documents: list[DocumentData] = []
    dce_links = soup.select(
        '#ctl0_CONTENU_PAGE_linkDownloadDce, '
        'a[href*="EntrepriseDemandeTelechargementDce"]'
    )
    for link in dce_links:
        label = clean_text(link.get_text(" ", strip=True)) or "Dossier de consultation"
        href = link.get("href", "")
        if href:
            documents.append(
                DocumentData(
                    label=label,
                    url=self_absolute(href),
                    kind="dce",
                )
            )
    for link in soup.select(
        'a[href*="EntrepriseDownloadAvisJAL"], a[href*="DownloadAvis"]'
    ):
        label = clean_text(link.get_text(" ", strip=True)) or "Avis de publicité"
        href = link.get("href", "")
        if href:
            documents.append(
                DocumentData(
                    label=label,
                    url=self_absolute(href),
                    kind="notice",
                )
            )

    return OfferData(
        source="consultations",
        external_id=external_id,
        reference=reference,
        object=object_text,
        description=description,
        buyer=buyer,
        category=category,
        procedure=procedure,
        location=location,
        publication_at=to_utc_naive(publication),
        deadline_at=to_utc_naive(deadline),
        estimate=estimate,
        url=url,
        contacts=contacts,
        documents=dedupe_documents(documents),
        portal_status=portal_status,
    )


def self_absolute(href: str) -> str:
    if href.startswith("http"):
        return href
    return "https://www.marchespublics.gov.ma/" + href.lstrip("/")


class ConsultationsAdapter:
    source = "consultations"

    def __init__(self, client: PortalClient | None = None) -> None:
        self.client = client or PortalClient()
        self.last_pages = 0

    def close(self) -> None:
        self.client.close()

    def _search_form_data(self, term: str, start: date, end: date) -> dict[str, str]:
        response = self.client.get(SEARCH_URL)
        soup = BeautifulSoup(response.text, "lxml")
        form = soup.find("form", {"name": FORM_NAME})
        if form is None:
            raise PortalError("Formulaire de recherche avancée introuvable")
        data = _serialize_form(form)
        if "PRADO_PAGESTATE" not in data:
            raise PortalError("Jeton PRADO_PAGESTATE absent du formulaire de recherche")

        data[FIELD_PREFIX + "dateMiseEnLigneCalculeStart"] = start.strftime("%d/%m/%Y")
        data[FIELD_PREFIX + "dateMiseEnLigneCalculeEnd"] = end.strftime("%d/%m/%Y")
        data[FIELD_PREFIX + "keywordSearch"] = term
        data[FIELD_PREFIX + "rechercheFloue"] = FIELD_PREFIX + "floue"
        data[FIELD_PREFIX + "annonceType"] = "3"
        data[FIELD_PREFIX + "lancerRecherche"] = "Lancer la recherche"
        return data

    def _parse_results(self, html: str):
        soup = BeautifulSoup(html, "lxml")
        form = soup.find("form", {"name": FORM_NAME})
        if form is None:
            raise PortalError("Page de résultats sans formulaire principal")

        count_node = soup.find(id=RESULT_PREFIX + "nombreElement")
        total = 0
        if count_node:
            try:
                total = int(re.sub(r"[^\d]", "", count_node.get_text(" ", strip=True)) or 0)
            except ValueError:
                total = 0

        cards = parse_consultation_cards(html)
        if total == 0 and cards:
            total = len(cards)
        if (
            total == 0
            and not cards
            and "aucun resultat" not in normalize(soup.get_text(" ", strip=True))
        ):
            logger.warning("Nombre de résultats introuvable sur la page de recherche")
        return cards, total, _serialize_form(form)

    def _postback(self, form_data: dict[str, str], updates: dict[str, str], target: str):
        data = dict(form_data)
        data.update(updates)
        data["PRADO_POSTBACK_TARGET"] = target
        data["PRADO_POSTBACK_MODE"] = "Normal"
        response = self.client.post(SEARCH_URL, data=data)
        return response

    def search(
        self,
        term: str,
        start: date,
        end: date,
        max_pages: int | None = None,
    ) -> list[SearchHit]:
        max_pages = max_pages or settings.portal_max_pages
        self.last_pages = 0
        payload = self._search_form_data(term, start, end)
        response = self.client.post(SEARCH_URL, data=payload)
        cards, total, form_data = self._parse_results(response.text)
        self.last_pages = 1
        if not cards:
            return []

        # Ask for 50 results per page, which avoids most pagination round-trips.
        if total > len(cards) and len(cards) < 50:
            response = self._postback(
                form_data,
                {
                    RESULT_PREFIX + "listePageSizeTop": "50",
                    RESULT_PREFIX + "listePageSizeBottom": "50",
                },
                RESULT_PREFIX + "listePageSizeTop",
            )
            cards, total, form_data = self._parse_results(response.text)
            self.last_pages += 1

        results = list(cards)
        page = 1
        while len(results) < total and page < max_pages:
            page += 1
            response = self._postback(
                form_data,
                {RESULT_PREFIX + "numPageTop": str(page)},
                RESULT_PREFIX + "DefaultButtonTop",
            )
            page_cards, page_total, form_data = self._parse_results(response.text)
            self.last_pages += 1
            if not page_cards:
                break
            results.extend(page_cards)
            total = max(total, page_total)

        if len(results) < total:
            logger.warning(
                "Recherche « %s » tronquée à %s résultats sur %s (limite de pages)",
                term,
                len(results),
                total,
            )

        deduped: dict[str, SearchHit] = {}
        for hit in results:
            deduped.setdefault(hit.external_id, hit)
        logger.info("Consultations « %s » : %s résultats", term, len(deduped))
        return list(deduped.values())

    def fetch_detail(self, url: str, external_id: str = "") -> OfferData:
        response = self.client.get(url)
        detail = parse_consultation_detail(response.text, url, external_id)
        if not detail.reference:
            detail.reference = external_id
        return detail
