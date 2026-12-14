from __future__ import annotations

from app.sources.bdc import parse_bdc_cards, parse_bdc_detail
from app.sources.consultations import parse_consultation_cards, parse_consultation_detail


CONSULTATION_LIST = """
<div class="contentColumn"
     onclick='location.href="https://www.marchespublics.gov.ma/index.php?page=entreprise.EntrepriseDetailsConsultation&amp;refConsultation=1065897&amp;orgAcronyme=g3h&amp;echanges";'>
  <span class="status">Référence : 103/2026/INDH ...</span>
  <div class="p-objet">Objet : Travaux d'alimentation par système photovoltaïque</div>
  <div class="title p-card">Acheteur public : WALI DE LA REGION MARRAKECH</div>
  <div class="leftColumn">
    <div class="limita p-card">Date limite : 05/01/2027 10:00</div>
    <span class="lieu">
      <i class="fa-map-marker"></i> MARRAKECH
      <span class="info-bulle">...</span>
    </span>
  </div>
</div>
"""


def test_parse_consultation_cards() -> None:
    hits = parse_consultation_cards(CONSULTATION_LIST)

    assert len(hits) == 1
    hit = hits[0]
    assert hit.external_id == "1065897"
    assert hit.reference == "103/2026/INDH"
    assert hit.object.startswith("Travaux d'alimentation")
    assert hit.buyer == "WALI DE LA REGION MARRAKECH"
    assert hit.location == "MARRAKECH"
    assert hit.deadline_at is not None
    assert hit.deadline_at.tzinfo is None
    assert "refConsultation=1065897" in hit.url
    assert hit.extra == {"org_acronyme": "g3h"}


CONSULTATION_DETAIL = """
<html><body>
<div class="card card-details-consultation">
  <div class="card-body">
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_reference">103/2026/INDH</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_objet">Travaux photovoltaïques</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_dateMiseEnLigne">Jeu 10 Dec 2026 14:17</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_dateHeureLimiteRemisePlis">05/01/2027 10:00</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_entiteAchat">WALI DE LA REGION MARRAKECH</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_categoriePrincipale">Travaux</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_lieuxExecutions">MARRAKECH</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_typeProcedure">Appel d'offres ouvert</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_modePassation">| Sur offre de prix</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_domainesActiviteComplet">Travaux / Électricité</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_nbrLots">2</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_modalitesReponse">Réponse électronique obligatoire</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_annonce">Annonce de consultation</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_contactAdministratif">ZINEB LESNASSI</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_email">contact@example.ma</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_telephone">0524307613</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_telecopieur">0524307613</span>
    <span id="ctl0_CONTENU_PAGE_idEntrepriseConsultationSummary_estimation">Estimation TTC : 890 628,00 MAD</span>
  </div>
</div>
<a id="ctl0_CONTENU_PAGE_linkDownloadDce" href="/index.php?page=entreprise.EntrepriseDemandeTelechargementDce&amp;ref=1">
  Dossier de consultation
</a>
<a href="/index.php?page=entreprise.EntrepriseDownloadAvisJAL&amp;ref=1">Avis de publicité</a>
</body></html>
"""


def test_parse_consultation_detail() -> None:
    detail = parse_consultation_detail(
        CONSULTATION_DETAIL,
        "https://www.marchespublics.gov.ma/detail",
        "1065897",
    )

    assert detail.reference == "103/2026/INDH"
    assert detail.object == "Travaux photovoltaïques"
    assert detail.buyer.startswith("WALI")
    assert detail.category == "Travaux"
    assert detail.location == "MARRAKECH"
    assert detail.procedure == "Appel d'offres ouvert — Sur offre de prix"
    assert detail.publication_at is not None
    assert detail.deadline_at is not None
    assert detail.estimate == 890_628.0
    assert detail.portal_status == "active"
    assert "Annonce de consultation" in detail.description
    assert detail.contacts[0]["email"] == "contact@example.ma"
    assert [doc.kind for doc in detail.documents] == ["dce", "notice"]


def test_parse_consultation_detail_cancelled() -> None:
    html = CONSULTATION_DETAIL.replace("<body>", '<body><span class="badge">Annulé</span>')
    detail = parse_consultation_detail(html, "https://example.test", "1")
    assert detail.portal_status == "cancelled"


BDC_LIST = """
<article class="bdc-card">
  <span class="bdc-card__ref">#11/2026</span>
  <a class="bdc-card__title" href="/bdc/entreprise/consultation/show/430121">
    Achat des panneaux solaires
  </a>
  <div class="bdc-card__meta">
    <span>INSPECTION GENERALE DES FORCES AUXILIAIRES</span>
    <span class="bdc-card__lieu" data-bs-title="AGADIR IDA OU TANANE">Agadir</span>
  </div>
  <div class="bdc-card__side">Clôture 16 déc. 2026 à 12:30</div>
</article>
"""


def test_parse_bdc_cards() -> None:
    hits = parse_bdc_cards(BDC_LIST)

    assert len(hits) == 1
    hit = hits[0]
    assert hit.external_id == "430121"
    assert hit.reference == "#11/2026"
    assert hit.object == "Achat des panneaux solaires"
    assert hit.buyer == "INSPECTION GENERALE DES FORCES AUXILIAIRES"
    assert hit.location == "AGADIR IDA OU TANANE"
    assert hit.deadline_at is not None
    assert hit.url.endswith("/show/430121")


BDC_DETAIL = """
<html><body>
<h4>#104/2026</h4>
<div class="bdc-objet">Fourniture de panneaux solaires</div>
<span class="badge">Annulé</span>
<div><span>Date mise en ligne</span><span>08/12/2026 17:04</span></div>
<div><span>Date limite de réception des devis</span><span>10/12/2027 15:00</span></div>
<div><span>Acheteur public</span><span>Commune de Test</span></div>
<div><span>Lieu d'exécution</span><span>Rabat</span></div>
<div><span>Catégorie principale</span><span>Fournitures</span></div>
<div><span>Nature de prestation</span><span>Achat de matériel</span></div>
<div><span>Montant estimé</span><span>125 000,00 MAD</span></div>
<div class="accordion-item"><span>Panneau photovoltaïque 500 W</span><span>20</span></div>
<a href="/bdc/entreprise/consultation/download/430121/pieces.pdf">Pièces</a>
<a href="/bdc/entreprise/consultation/download/annulation/430121/annulation.pdf">Annulation</a>
</body></html>
"""


def test_parse_bdc_detail() -> None:
    detail = parse_bdc_detail(
        BDC_DETAIL,
        "https://www.marchespublics.gov.ma/bdc/entreprise/consultation/show/430121",
        "430121",
    )

    assert detail.reference == "104/2026"
    assert detail.object == "Fourniture de panneaux solaires"
    assert detail.buyer == "Commune de Test"
    assert detail.category == "Fournitures"
    assert detail.location == "Rabat"
    assert detail.publication_at is not None
    assert detail.deadline_at is not None
    assert detail.estimate == 125_000.0
    assert detail.portal_status == "cancelled"
    assert "Panneau photovoltaïque 500 W" in detail.description
    assert [doc.kind for doc in detail.documents] == ["attachment", "cancellation"]
