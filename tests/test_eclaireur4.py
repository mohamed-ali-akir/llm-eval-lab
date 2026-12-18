"""Défauts trouvés par le quatrième éclaireur neuf (méthode des portes), gelés après correction."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from aide_mission import CAS
from aide_mission import campagne as _campagne
from aide_mission import importe as _importe
from aide_mission import rapport as _rapport
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.api.app import create_app
from evalab.cli import app
from evalab.cli_regression import rapport_avant_apres
from evalab.config import load_config
from evalab.core.regression import Comparison, GateDecision
from evalab.mission import charger_mission, purger_echues
from evalab.pseudo import FICHIER_TABLE, Pseudonymiseur


def test_nom_ajoute_apres_la_campagne_ne_vide_pas_le_rapport(projet_acme: Path, tmp_path: Path) -> None:
    """« Dupont » ajouté à noms.txt après la campagne : le jeu relu changeait ses identifiants
    (« [NOM-1]-001 »), plus aucun cas ne correspondait aux réponses et le rapport annonçait 0 cas."""
    _importe(tmp_path, "clients", CAS)
    _campagne("clients")
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    code, html = _rapport(tmp_path)
    assert code == 0, html
    assert "1 cas évalués" in html


def test_rapport_refuse_un_jeu_reimporte_depuis_la_campagne(projet_acme: Path, tmp_path: Path) -> None:
    """Jeu réimporté avec --force (mêmes identifiants, autres questions) : le livrable citait des questions
    jamais posées à la campagne, sans avertissement."""
    _importe(tmp_path, "clients", CAS)
    _campagne("clients")
    _importe(tmp_path, "clients", [{**CAS[0], "question": "Horaires du support ?"}], force=True)
    code, sortie = _rapport(tmp_path)
    assert code == 2, sortie
    assert "--force" in sortie
    assert _rapport(tmp_path, "--force")[0] == 0


def test_purge_efface_le_jeu_echu_meme_utilise(projet_acme: Path, tmp_path: Path) -> None:
    """Jeu importé il y a 400 jours, campagne d'aujourd'hui : le contrat (art. 7) efface les données à l'échéance
    de leur collecte ; le jeu part, la campagne récente reste (décision du 18/12/2026, qui remplace l'exception
    « le jeu part avec la campagne » du tour 4)."""
    _importe(tmp_path, "clients", CAS)
    _campagne("clients")
    mission = charger_mission("acme", tmp_path / "missions")
    vieux = (datetime.now(UTC) - timedelta(days=400)).timestamp()
    for f in mission.jeux.rglob("*"):
        os.utime(f, (vieux, vieux))
    purger_echues(mission, datetime.now(UTC))
    assert not (mission.jeux / "clients" / "cases.jsonl").exists()


def test_api_liste_les_campagnes_malgre_un_jeu_disparu(projet_acme: Path, tmp_path: Path) -> None:
    """Une seule campagne au jeu disparu faisait répondre 404 à toute la liste `GET /api/runs`."""
    jeu = tmp_path / "jeu-temporaire"
    jeu.mkdir()
    (jeu / "cases.jsonl").write_text(json.dumps({**CAS[0], "expected": "answer"}) + "\n", encoding="utf-8")
    assert CliRunner().invoke(app, ["run", "mock:echo", "-d", str(jeu)]).exit_code == 0
    (jeu / "cases.jsonl").unlink()
    client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
    res = client.get("/api/runs")
    assert res.status_code == 200, res.text
    assert len(res.json()) == 1


@pytest.mark.parametrize(
    ("texte", "attendu"),
    [
        ("Appeler le (+33) 6 12 34 56 78 demain", "Appeler le [TEL-1] demain"),
        ("Écrire à hélène@exemple.fr", "Écrire à [EMAIL-1]"),
        ("Australie : +61 2 3456 7890", "Australie : [TEL-1]"),
    ],
)
def test_telephone_entre_parentheses_et_adresse_accentuee_masques(
    tmp_path: Path, texte: str, attendu: str
) -> None:
    """« (+33) 6 … » (signature d'e-mail) passait en clair ; « hélène@… » gardait son début en clair."""
    assert Pseudonymiseur(tmp_path / FICHIER_TABLE).texte(texte) == attendu


def test_import_csv_excel_francais(projet_acme: Path, tmp_path: Path) -> None:
    """CSV d'Excel en français (Windows-1252, points-virgules) : trace Python UnicodeDecodeError recopiant les
    octets du fichier, puis « en-tête sans colonne question »."""
    source = tmp_path / "faq.csv"
    source.write_bytes(
        "question;reference\nDélai de livraison à Besançon ?;Trois jours ouvrés\n".encode("cp1252")
    )
    res = CliRunner().invoke(app, ["--mission", "acme", "dataset", "import", str(source), "--name", "faq"])
    assert res.exit_code == 0, res.output
    lignes = (tmp_path / "missions" / "acme" / "jeux" / "faq" / "cases.jsonl").read_text(encoding="utf-8")
    assert "Besançon" in lignes and "Trois jours ouvrés" in lignes


def test_nom_du_jeu_pseudonymise_dans_le_rapport(projet_acme: Path, tmp_path: Path) -> None:
    """`--name dupont-faq` avec « Dupont » dans noms.txt : le nom du jeu apparaissait en clair dans le
    périmètre et l'annexe du livrable. Depuis l'éclaireur 6, le jeu est aussi rangé sous son nom
    pseudonymisé (dossier, base) et reste appelé par le client sous son nom."""
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    _importe(tmp_path, "dupont-faq", [{**CAS[0], "id": "c1"}])
    _campagne("dupont-faq")
    code, html = _rapport(tmp_path)
    assert code == 0, html
    assert "dupont" not in html.lower()
    mission = tmp_path / "missions" / "acme"
    assert not any("dupont" in p.name.lower() for p in (mission / "jeux").iterdir())
    assert b"dupont" not in (mission / "evalab.db").read_bytes().lower()


def test_rapport_de_contre_audit_reprend_l_alerte_de_puissance() -> None:
    """La console avertissait (puissance < 0,8) mais le fichier --rapport livré concluait sans réserve."""
    cmp = Comparison(metrics={}, flips=[], missing=[], added=[], cases=10)
    texte = rapport_avant_apres(
        cmp,
        GateDecision(passed=True, reasons=[], regressed=[]),
        "avant",
        "après",
        "jeu",
        "ATTENTION : puissance 0.41 < 0.8",
    )
    assert "puissance 0.41 < 0.8" in texte
