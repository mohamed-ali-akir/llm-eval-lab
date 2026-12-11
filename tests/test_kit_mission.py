"""Kit de mission (GRILLE E2) : documents présents, marqués pour le juriste, et rapport d'exemple à jour."""

import importlib.util
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
KIT = RACINE / "docs" / "mission"
JURIDIQUES = ("contrat-sous-traitance.md", "registre.md", "fiche-information.md")


def _script():
    spec = importlib.util.spec_from_file_location(
        "exemple_rapport", RACINE / "scripts" / "exemple_rapport.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.grille("E2")
def test_exemple_de_rapport_identique() -> None:
    attendu = (KIT / "exemple-rapport.html").read_text(encoding="utf-8")
    assert _script().generer() == attendu, "python scripts/exemple_rapport.py pour régénérer l'exemple"


@pytest.mark.grille("E2")
def test_documents_juridiques_marques_pour_le_juriste() -> None:
    for nom in JURIDIQUES:
        texte = (KIT / nom).read_text(encoding="utf-8")
        assert "faire valider par un juriste" in texte, nom
    contrat = (KIT / "contrat-sous-traitance.md").read_text(encoding="utf-8")
    for sujet in ("article 28", "Sous-traitants ultérieurs", "Durée de conservation", "Pseudonymisation"):
        assert sujet.lower() in contrat.lower(), sujet


@pytest.mark.grille("E2")
def test_offre_sans_prix_et_protocole_complet() -> None:
    offre = (KIT / "offre.md").read_text(encoding="utf-8")
    for section in ("## Périmètre", "## Livrables", "## Durée", "## Exclusions"):
        assert section in offre, section
    assert "€" not in offre
    protocole = (KIT / "protocole.md").read_text(encoding="utf-8")
    for commande in ("mission init", "dataset import", "audit-report", "mission purge"):
        assert commande in protocole, commande
