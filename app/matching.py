from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models import Match, Offer, WatchRule


def normalize(value: str | None) -> str:
    """Lowercase, remove accents and punctuation for robust French matching."""
    if not value:
        return ""
    value = value.replace("œ", "oe").replace("Œ", "OE").replace("æ", "ae").replace("Æ", "AE")
    decomposed = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    value = value.lower()
    value = re.sub(r"[’'`]", " ", value)
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def build_search_text(*parts: str | None) -> str:
    return normalize(" ".join(part for part in parts if part))


def _unique_normalized(values: list | None) -> list[tuple[str, str]]:
    seen: set[str] = set()
    result: list[tuple[str, str]] = []
    for value in values or []:
        raw = str(value).strip()
        normalized = normalize(raw)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        result.append((raw, normalized))
    return result


@dataclass
class MatchResult:
    rule_id: int
    score: int
    relevance: str
    explanation: str
    matched_terms: list[str] = field(default_factory=list)
    excluded_terms: list[str] = field(default_factory=list)
    action_terms: list[str] = field(default_factory=list)
    excluded: bool = False


def relevance_for(score: int, rule: WatchRule) -> str:
    if score >= rule.min_score and score > 0:
        return "alert"
    if score >= rule.review_score and score > 0:
        return "review"
    return "hidden"


def evaluate_rule(offer: Offer, rule: WatchRule) -> MatchResult | None:
    """Score one offer against one rule. Returns None when the rule does not apply."""
    if not rule.enabled:
        return None
    if rule.sources and offer.source not in (rule.sources or []):
        return None

    location = normalize(offer.location)
    if rule.regions:
        if not location:
            return None
        if not any(normalize(region) in location for region in rule.regions if normalize(region)):
            return None

    estimate = getattr(offer, "estimate", None)
    if estimate is not None:
        if rule.min_budget is not None and estimate < rule.min_budget:
            return None
        if rule.max_budget is not None and estimate > rule.max_budget:
            return None

    corpus = normalize(
        " ".join(
            part
            for part in (
                getattr(offer, "reference", ""),
                getattr(offer, "object", ""),
                getattr(offer, "description", ""),
                getattr(offer, "category", ""),
            )
            if part
        )
    )
    if not corpus:
        return None

    includes = _unique_normalized(rule.includes)
    if not includes:
        return None

    exclude_hits = [
        raw for raw, normalized in _unique_normalized(rule.excludes) if normalized in corpus
    ]
    include_hits = [
        raw for raw, normalized in includes if normalized in corpus
    ]

    if exclude_hits:
        labels = ", ".join(exclude_hits[:4])
        return MatchResult(
            rule_id=rule.id,
            score=0,
            relevance="hidden",
            explanation=f"Exclue par le terme « {labels} ».",
            matched_terms=include_hits,
            excluded_terms=exclude_hits,
            excluded=True,
        )

    if not include_hits:
        return None

    action_hits = [
        raw for raw, normalized in _unique_normalized(rule.actions) if normalized in corpus
    ]
    category_hit = any(
        normalized in normalize(offer.category)
        for _raw, normalized in _unique_normalized(rule.categories)
    )

    score = 60
    score += min(24, 8 * (len(include_hits) - 1))
    score += min(10, 5 * len(action_hits))
    if category_hit:
        score += 5
    score = min(100, score)

    explanation_parts = ["Correspondances : " + ", ".join(include_hits[:6])]
    if action_hits:
        explanation_parts.append("Actions : " + ", ".join(action_hits[:4]))
    if category_hit:
        explanation_parts.append("Catégorie ciblée")
    explanation = ". ".join(explanation_parts) + "."

    return MatchResult(
        rule_id=rule.id,
        score=score,
        relevance=relevance_for(score, rule),
        explanation=explanation,
        matched_terms=include_hits,
        excluded_terms=[],
        action_terms=action_hits,
    )


def evaluate_offer(db: Session, offer: Offer, rules: list[WatchRule]) -> MatchResult | None:
    """Recompute all rule matches for an offer and update its scoring fields."""
    db.execute(delete(Match).where(Match.offer_id == offer.id))
    db.flush()

    best: MatchResult | None = None
    for rule in rules:
        result = evaluate_rule(offer, rule)
        if result is None:
            continue
        db.add(
            Match(
                offer_id=offer.id,
                rule_id=rule.id,
                score=result.score,
                relevance=result.relevance,
                explanation=result.explanation,
                matched_terms=result.matched_terms,
                excluded_terms=result.excluded_terms,
            )
        )
        if best is None or result.score > best.score:
            best = result

    offer.search_text = build_search_text(
        offer.reference,
        offer.object,
        offer.description,
        offer.buyer,
        offer.category,
        offer.procedure,
        offer.location,
    )

    if best is None:
        offer.score = 0
        offer.relevance = "hidden"
        offer.match_summary = "Aucune correspondance avec les profils de veille."
        return None

    offer.score = best.score
    offer.relevance = best.relevance
    offer.match_summary = best.explanation
    return best


def seeds_for_source(rules: list[WatchRule], source: str) -> list[str]:
    """Build the list of portal search keywords for a given source."""
    terms: list[str] = []
    seen: set[str] = set()
    for rule in rules:
        if not rule.enabled:
            continue
        if rule.sources and source not in rule.sources:
            continue
        candidates = list(rule.search_terms or [])
        if not candidates:
            candidates = list(rule.includes or [])[:3]
        for term in candidates:
            normalized = normalize(str(term))
            if normalized and normalized not in seen:
                seen.add(normalized)
                terms.append(str(term).strip())
    return terms
