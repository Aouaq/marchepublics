from __future__ import annotations

import html
import re
from datetime import datetime

from bs4 import BeautifulSoup


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    value = html.unescape(str(value))
    value = value.replace("\u200b", "").replace("\ufeff", "")
    value = value.replace("\xa0", " ").replace("\u202f", " ")
    return re.sub(r"\s+", " ", value).strip()


def strip_prefix(value: str, prefix: str) -> str:
    value = clean_text(value)
    if value.lower().startswith(prefix.lower()):
        value = value[len(prefix) :]
    return value.lstrip(" :|–-").strip()


def parse_amount(value: str | None) -> float | None:
    if not value:
        return None
    match = re.search(r"\d[\d\s.,]*", str(value))
    if not match:
        return None
    raw = match.group(0).replace(" ", "").strip(" .,")
    if not raw:
        return None
    if "," in raw and "." in raw:
        if raw.rfind(",") > raw.rfind("."):
            raw = raw.replace(".", "").replace(",", ".")
        else:
            raw = raw.replace(",", "")
    elif "," in raw:
        raw = raw.replace(",", ".")
    elif raw.count(".") > 1:
        raw = raw.replace(".", "")
    elif raw.count(".") == 1:
        decimals = len(raw.rsplit(".", 1)[1])
        if decimals == 3 and len(raw.split(".")[0]) <= 3:
            raw = raw.replace(".", "")
    try:
        return float(raw)
    except ValueError:
        return None


def label_value(soup: BeautifulSoup, label: str) -> str:
    """Extract the value sibling of a label span (BDC detail pages)."""
    target = label.replace(":", "").strip().lower()

    def matches(text: str | None) -> bool:
        return bool(text) and clean_text(text).rstrip(":").strip().lower() == target

    node = soup.find("span", string=matches)
    if not node:
        # Fall back to a text search for labels split across nodes.
        node = soup.find(
            lambda tag: tag.name == "span"
            and target in clean_text(tag.get_text(" ", strip=True)).lower()
            and len(clean_text(tag.get_text(" ", strip=True))) < len(label) + 15
        )
    if not node:
        return ""
    sibling = node.find_next_sibling("span")
    if sibling:
        return clean_text(sibling.get_text(" ", strip=True))
    parent = node.parent
    if parent:
        texts = [clean_text(x.get_text(" ", strip=True)) for x in parent.find_all("span")]
        if len(texts) >= 2:
            return texts[-1]
    return ""


def find_amount_near_label(soup: BeautifulSoup, labels: list[str]) -> float | None:
    text = clean_text(soup.get_text(" ", strip=True))
    for label in labels:
        pattern = re.escape(label) + r"[^0-9]{0,120}([\d][\d\s.,]*)\s*(?:MAD|DH|DHS|dirhams?)?"
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            amount = parse_amount(match.group(1))
            if amount and amount > 0:
                return amount
    return None


def parse_datetime_or_none(value: str | None) -> datetime | None:
    from app.timeutils import parse_portal_datetime

    return parse_portal_datetime(value)


def dedupe_documents(documents: list) -> list:
    seen: set[str] = set()
    result = []
    for document in documents:
        if not document.url or document.url in seen:
            continue
        seen.add(document.url)
        result.append(document)
    return result
