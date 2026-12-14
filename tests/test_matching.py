from __future__ import annotations

from app.matching import (
    build_search_text,
    evaluate_rule,
    normalize,
    relevance_for,
    seeds_for_source,
)
from app.models import Offer, WatchRule


def make_rule(**overrides) -> WatchRule:
    values = {
        "name": "Solaire",
        "sources": ["consultations", "bons_commande"],
        "search_terms": ["solaire", "photovoltaique"],
        "includes": ["photovoltaique", "panneaux solaires", "solaire"],
        "excludes": ["informatique", "gardiennage"],
        "actions": ["installation", "fourniture"],
        "categories": ["Travaux"],
        "regions": [],
        "min_budget": None,
        "max_budget": None,
        "min_score": 60,
        "review_score": 40,
        "enabled": True,
    }
    values.update(overrides)
    rule = WatchRule(**values)
    rule.id = 1
    return rule


def make_offer(**overrides) -> Offer:
    values = {
        "source": "consultations",
        "external_id": "1",
        "reference": "12/2026",
        "object": "Installation de panneaux solaires photovoltaïques",
        "description": "Travaux d'électrification rurale",
        "buyer": "Commune de Test",
        "category": "Travaux",
        "location": "Rabat",
        "estimate": 500_000,
    }
    values.update(overrides)
    return Offer(**values)


def test_normalize_accents_case_and_punctuation() -> None:
    assert normalize("Énergies  Renouvelables, l’efficacité !") == "energies renouvelables l efficacite"
    assert normalize("Chauffe-eau solaire") == "chauffe eau solaire"
    assert normalize("") == ""
    assert normalize(None) == ""


def test_build_search_text_skips_empty_parts() -> None:
    assert build_search_text("Panneaux", None, "SOLAIRES", "") == "panneaux solaires"


def test_scoring_combines_includes_actions_and_category() -> None:
    rule = make_rule()
    offer = make_offer()

    result = evaluate_rule(offer, rule)

    assert result is not None
    assert result.excluded is False
    assert result.matched_terms == ["photovoltaique", "panneaux solaires", "solaire"]
    assert result.action_terms == ["installation"]
    # 60 + 8 * 2 additional includes + 5 action + 5 category = 86
    assert result.score == 86
    assert result.relevance == "alert"
    assert "Catégorie ciblée" in result.explanation


def test_excluded_term_wins_over_includes() -> None:
    rule = make_rule()
    offer = make_offer(description="Installation solaire et informatique")

    result = evaluate_rule(offer, rule)

    assert result is not None
    assert result.excluded is True
    assert result.score == 0
    assert result.relevance == "hidden"
    assert "informatique" in result.excluded_terms


def test_rule_ignores_other_source_and_unmatched_text() -> None:
    rule = make_rule(sources=["bons_commande"])
    assert evaluate_rule(make_offer(), rule) is None

    rule = make_rule()
    offer = make_offer(object="Fourniture de mobilier de bureau", description="")
    assert evaluate_rule(offer, rule) is None


def test_region_and_budget_are_hard_filters() -> None:
    rule = make_rule(regions=["Casablanca"])
    assert evaluate_rule(make_offer(location="Rabat"), rule) is None
    assert evaluate_rule(make_offer(location="Casablanca-Settat"), rule) is not None

    rule = make_rule(min_budget=600_000)
    assert evaluate_rule(make_offer(estimate=500_000), rule) is None
    assert evaluate_rule(make_offer(estimate=700_000), rule) is not None

    rule = make_rule(max_budget=400_000)
    assert evaluate_rule(make_offer(estimate=500_000), rule) is None


def test_budget_filter_does_not_apply_without_estimate() -> None:
    rule = make_rule(min_budget=1_000_000)
    result = evaluate_rule(make_offer(estimate=None), rule)
    assert result is not None
    assert result.score == 86


def test_relevance_thresholds() -> None:
    rule = make_rule(min_score=60, review_score=40)
    assert relevance_for(60, rule) == "alert"
    assert relevance_for(59, rule) == "review"
    assert relevance_for(40, rule) == "review"
    assert relevance_for(39, rule) == "hidden"
    assert relevance_for(0, rule) == "hidden"


def test_seeds_for_source_deduplicates_and_respects_sources() -> None:
    solar = make_rule(search_terms=["solaire", "Solaire", "photovoltaïque"])
    hvac = make_rule(
        name="CVC",
        search_terms=["climatisation"],
        sources=["bons_commande"],
    )
    disabled = make_rule(name="Off", search_terms=["éolien"], enabled=False)

    assert seeds_for_source([solar, hvac, disabled], "consultations") == [
        "solaire",
        "photovoltaïque",
    ]
    assert seeds_for_source([solar, hvac], "bons_commande") == [
        "solaire",
        "photovoltaïque",
        "climatisation",
    ]


def test_seeds_fall_back_to_includes() -> None:
    rule = make_rule(search_terms=[], includes=["pompe solaire", "centrale solaire", "kit solaire"])
    assert seeds_for_source([rule], "consultations") == [
        "pompe solaire",
        "centrale solaire",
        "kit solaire",
    ]
