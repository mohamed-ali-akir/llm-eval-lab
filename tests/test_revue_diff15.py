"""Effets de bord du diff du quinzième tour (boucle/eclaireur15)."""

import os
import sqlite3
import time
from pathlib import Path

import pytest
from aide_mission import importe
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission


def _invoque(*args: str) -> tuple[int, str, BaseException | None]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    exc = None if res.exception is None or isinstance(res.exception, SystemExit) else res.exception
    return res.exit_code, res.output, exc


def _vieillir(chemin: Path, jours: int) -> None:
    t = time.time() - jours * 86400
    for f in [chemin, *chemin.rglob("*")] if chemin.is_dir() else [chemin]:
        os.utime(f, (t, t))


# --- E2 : NIR à 13 chiffres, faux positifs


@pytest.mark.parametrize(
    "texte,garde",
    [
        ("Où en est ma commande n° 2412180001234 ?", "2412180001234"),  # AAMMJJ + séquence
        ("Horodatage : 1797123456789 ms", "1797123456789"),  # epoch en ms (décembre 2026)
        ("Pi vaut 3.1415926535897 environ.", "3.1415926535897"),  # décimales
        ("Votre ticket 2024-12-18-00042 est ouvert.", "2024-12-18-00042"),  # date collée + numéro
    ],
)
def test_nir13_faux_positifs_a_l_import(projet_acme: Path, tmp_path: Path, texte: str, garde: str) -> None:
    importe(tmp_path, "client", [{"id": "c1", "suite": "s", "question": texte, "reference": "R"}])
    jeu = (tmp_path / "missions" / "acme" / "jeux" / "client" / "cases.jsonl").read_text(encoding="utf-8")
    assert garde in jeu, jeu


def test_nir13_montant_en_milliers_fausse_la_note_numerique(
    projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """« 2 803 000 000 000 € » (PIB, dette : milliers séparés par des espaces) passe pour un NIR sans clé : la
    réponse juste est stockée « [NIR-1] € » et le contrôle numérique la compte fausse."""
    from evalab.providers import testing

    monkeypatch.setitem(testing.COMPORTEMENTS, "pib", lambda r: "Le PIB est de 2 803 000 000 000 €.")
    importe(
        tmp_path,
        "client",
        [
            {"id": "c1", "suite": "s", "question": "PIB de la France en euros ?", "numeric": 2803000000000}
            | {"expected": "answer", "metrics": ["accuracy"]}
        ],
    )
    code, sortie, exc = _invoque(
        "--mission", "acme", "run", "mock:pib", "-d", "client", "--judge", "mock:juge"
    )
    assert exc is None and code in (0, 1), sortie
    with sqlite3.connect(tmp_path / "missions" / "acme" / "evalab.db") as c:
        valeur = c.execute("SELECT value FROM scores WHERE metric='accuracy'").fetchone()[0]
    assert valeur == 1.0


# --- E3 : noms.txt effacé à échéance pendant que `serve` tourne


def test_serve_noms_echus_ne_sortent_pas_en_clair(projet_acme: Path, tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from fastapi.testclient import TestClient

    from evalab.api.app import create_app
    from evalab.config import EspaceMission, load_config
    from evalab.mission import charger_mission, purger_echues

    importe(tmp_path, "client", [{"id": "dupont-001", "suite": "s", "question": "Délai ?", "reference": "R"}])
    code, sortie, exc = _invoque(
        "--mission", "acme", "run", "mock:echo", "-d", "client", "--judge", "mock:juge"
    )
    assert exc is None and code in (0, 1), sortie
    noms = tmp_path / "missions" / "acme" / "noms.txt"
    noms.write_text("Dupont\n", encoding="utf-8")
    m = charger_mission("acme")
    activer_mission(EspaceMission(m.nom, m.db, m.cassettes, m.jeux, m.baselines, m.exports, m.langue))
    try:
        client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
        rid = client.get("/api/runs").json()[0]["id"]
        assert "dupont" not in client.get(f"/api/runs/{rid}/cases").text.lower()
        # Une autre commande (autre terminal) applique l'échéance de noms.txt ; le tableau de bord tourne encore.
        _vieillir(noms, m.conservation_jours + 1)
        purger_echues(m, datetime.now(UTC))
        assert not noms.exists()
        corps = client.get(f"/api/runs/{rid}/cases").text
    finally:
        activer_mission(None)
    assert "dupont" not in corps.lower()


# --- E4 : table d'une version précédente (sans pseudonymes-dates.json)


def test_table_sans_dates_effacee_a_echeance_de_collecte(projet_acme: Path, tmp_path: Path) -> None:
    """Même scénario que le test du tour (import jour 0, contre-audit jour 95, purge jour 100), sur une mission
    ouverte avant cette version : la table n'a pas de fichier de dates."""
    from datetime import UTC, datetime, timedelta

    from evalab.mission import charger_mission, purger_echues

    importe(
        tmp_path,
        "client",
        [{"id": "c1", "suite": "s", "question": "Écrire à paul@acme.fr", "reference": "R"}],
    )
    code, sortie, exc = _invoque(
        "--mission", "acme", "run", "mock:echo", "-d", "client", "--judge", "mock:juge"
    )
    assert exc is None and code in (0, 1), sortie
    mission = charger_mission("acme", tmp_path / "missions")
    (mission.dossier / "pseudonymes-dates.json").unlink(missing_ok=True)
    jour_100 = datetime.now(UTC) + timedelta(days=100)
    with sqlite3.connect(mission.db) as c:
        c.execute("UPDATE runs SET created_at = ?", ((jour_100 - timedelta(days=5)).isoformat(),))
    purger_echues(mission, jour_100)
    table = mission.dossier / "pseudonymes.json"
    assert "paul@acme.fr" not in (table.read_text(encoding="utf-8") if table.is_file() else "")


# --- E5 : fichier de dates abîmé


def test_dates_abimees_pas_de_trace(projet_acme: Path, tmp_path: Path) -> None:
    importe(
        tmp_path,
        "client",
        [{"id": "c1", "suite": "s", "question": "Écrire à paul@acme.fr", "reference": "R"}],
    )
    (tmp_path / "missions" / "acme" / "pseudonymes-dates.json").write_text("", encoding="utf-8")
    _code, _sortie, exc = _invoque("--mission", "acme", "runs")
    assert exc is None, f"trace : {exc!r}"


# --- E6 : taux arrondis, livrable de contre-audit (gate --rapport)


def test_contre_audit_markdown_ne_arrondit_pas_un_echec_a_zero() -> None:
    """La règle « jamais 0 % ou 100 % quand ce n'est pas le cas » n'est appliquée qu'au rapport HTML : le rapport
    de contre-audit livré au client écrit encore « 0% » pour 1 hallucination sur 200."""
    from evalab.cli_regression import rapport_avant_apres
    from evalab.core.regression import GateDecision, compare

    a = {(f"c{i}", "hallucination"): 0.0 for i in range(200)}
    b = {**a, ("c7", "hallucination"): 1.0}
    cmp = compare(a, b, {f"c{i}": "s" for i in range(200)}, iterations=200)
    md = rapport_avant_apres(cmp, GateDecision(True, [], []), "avant", "après", "jeu")
    ligne = next(x for x in md.splitlines() if x.startswith("| hallucinations"))
    assert "| 0% | 0% |" not in ligne, ligne
