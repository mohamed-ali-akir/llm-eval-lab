"""Défauts trouvés par le cinquième tour d'éclaireurs neufs (moitiés A et B), gelés après correction.
Les écritures de données personnelles sont dans le banc `test_banc_pseudonymisation.py`."""

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from aide_mission import CAS, campagne, rapport
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.api.app import create_app
from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.mission import charger_mission, purger_echues
from evalab.providers import testing

VIEUX = (datetime.now(UTC) - timedelta(days=400)).timestamp()


def _mission(tmp_path: Path) -> Path:
    return tmp_path / "missions" / "acme"


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    return res.exit_code, res.output + (repr(res.exception) if res.exception else "")


# --- moitié A : mission, pseudonymisation, import, purge


def test_csv_une_colonne_garde_les_virgules(projet_acme: Path, tmp_path: Path) -> None:
    """CSV d'une seule colonne enregistré par Excel en français : la virgule de la question n'est pas entre
    guillemets ; elle était prise pour un séparateur et la fin de la question jetée, en code 0."""
    source = tmp_path / "faq.csv"
    source.write_bytes("question\nBonjour, comment résilier mon contrat ?\n".encode("cp1252"))
    code, sortie = _invoque("--mission", "acme", "dataset", "import", str(source), "--name", "faq")
    assert code == 0, sortie
    lignes = (_mission(tmp_path) / "jeux" / "faq" / "cases.jsonl").read_text(encoding="utf-8")
    assert "Bonjour, comment résilier mon contrat ?" in lignes


def test_noms_echus_bloquent_la_mission_jusqu_au_redepot(projet_acme: Path, tmp_path: Path) -> None:
    """noms.txt effacé à échéance pendant que la mission continue : la campagne suivante écrivait « Dupont »
    en clair dans la base. La mission refuse maintenant de tourner sans la liste ; redéposée (même avec
    l'ancienne date d'une copie), elle repart de son dépôt."""
    noms = _mission(tmp_path) / "noms.txt"
    noms.write_text("Dupont\n", encoding="utf-8")
    os.utime(noms, (VIEUX, VIEUX))
    code, sortie = _invoque("--mission", "acme", "run", "mock:echo", "--judge", "mock:juge")
    assert code == 2, sortie
    assert "noms.txt" in sortie
    noms.write_text("Dupont\n", encoding="utf-8")
    os.utime(noms, (VIEUX, VIEUX))
    jeu = tmp_path / "jeu"
    jeu.mkdir()
    (jeu / "cases.jsonl").write_text(
        json.dumps({**CAS[0], "id": "c1", "question": "Que dit M. Dupont ?", "expected": "answer"}) + "\n",
        encoding="utf-8",
    )
    code, sortie = _invoque("--mission", "acme", "run", "mock:echo", "-d", str(jeu), "--judge", "mock:juge")
    assert code == 0, sortie
    assert b"Dupont" not in (_mission(tmp_path) / "evalab.db").read_bytes()


def test_jeu_hors_mission_identifiants_pseudonymises(projet_acme: Path, tmp_path: Path) -> None:
    """`run -d <dossier hors mission>` sans import : l'identifiant « dupont-001 » allait en clair en base."""
    (_mission(tmp_path) / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    jeu = tmp_path / "jeu"
    jeu.mkdir()
    (jeu / "cases.jsonl").write_text(json.dumps({**CAS[0], "expected": "answer"}) + "\n", encoding="utf-8")
    code, sortie = _invoque("--mission", "acme", "run", "mock:echo", "-d", str(jeu), "--judge", "mock:juge")
    assert code == 0, sortie
    assert b"dupont" not in (_mission(tmp_path) / "evalab.db").read_bytes().lower()


def test_rapport_d_une_campagne_purgee_efface(projet_acme: Path, tmp_path: Path) -> None:
    """Campagne échue, rapport récent : la campagne partait mais le rapport restait avec ses réponses."""
    from aide_mission import importe

    importe(tmp_path, "clients", CAS)
    campagne("clients")
    assert rapport(tmp_path)[0] == 0
    mission = charger_mission("acme", tmp_path / "missions")
    vieille = (datetime.now(UTC) - timedelta(days=400)).isoformat()
    with sqlite3.connect(mission.db) as c:
        c.execute("UPDATE runs SET created_at = ?", (vieille,))
    purger_echues(mission, datetime.now(UTC))
    assert not (mission.dossier / "rapports" / "r.html").exists()


# --- moitié B : reprise, rapport, barrière, API


@pytest.fixture
def jeu_de_cinq(projet_acme: Path) -> Path:
    cas = [
        {
            "id": f"c{i}",
            "suite": "s",
            "question": f"Question {i} ?",
            "reference": "R",
            "metrics": ["accuracy"],
            "expected": "answer",
        }
        for i in range(5)
    ]
    chemin = projet_acme / "datasets" / "v1" / "cases.jsonl"
    chemin.write_text("".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8")
    return chemin


def _quota(monkeypatch: pytest.MonkeyPatch, reponses: int) -> None:
    monkeypatch.setitem(testing.SIMULES, "quota", lambda: testing.ChatbotQuota(reponses=reponses))


def test_resume_garde_le_juge_demande(jeu_de_cinq: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Arrêt sur le quota de la cible avant la notation : `resume`, comme conseillé, finissait en code 0 sans
    juge (« juge : aucun »)."""
    _quota(monkeypatch, 2)
    code, sortie = _invoque("run", "mock:quota", "--judge", "mock:juge")
    assert code == 3, sortie
    _quota(monkeypatch, 100)
    code, sortie = _invoque("resume", "last")
    assert code == 0, sortie
    store = sqlite3.connect(jeu_de_cinq.parents[2] / "data" / "evalab.db")
    juge = store.execute("SELECT judge FROM runs").fetchone()[0]
    assert juge and "mock:juge" in juge


def test_rapport_refuse_une_campagne_inachevee(jeu_de_cinq: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Campagne arrêtée par le quota (2 cas sur 5) : le rapport sortait en code 0 sans dire que 3 questions
    n'avaient jamais été posées."""
    _quota(monkeypatch, 2)
    assert _invoque("run", "mock:quota", "--judge", "mock:juge")[0] == 3
    code, sortie = _invoque("audit-report", "last", "--out", "r.html")
    assert code == 2, sortie
    assert "--partiel" in sortie
    code, sortie = _invoque("audit-report", "last", "--out", "r.html", "--partiel")
    assert code == 0, sortie
    html = (jeu_de_cinq.parents[2] / "r.html").read_text(encoding="utf-8")
    assert "Campagne inachevée" in html and "sur les 5 du jeu" in html


@pytest.mark.parametrize(
    "options",
    [["--reference", "../autre"], ["--prompt", "absent"], ["--target", "http:inconnu"]],
)
def test_barriere_faute_de_configuration_code_2(projet_acme: Path, options: list[str]) -> None:
    """Faute de frappe dans la configuration de la barrière : trace Python en code 1, lu comme une
    régression par la CI du client. Code 2 : impossible de conclure."""
    code, sortie = _invoque("gate", "--target", "mock:echo", "--judge", "mock:juge", *options)
    assert code == 2, sortie


def test_relecture_api_valide_le_cas_dans_le_jeu_de_la_campagne(projet_acme: Path) -> None:
    """Deux jeux numérotent un cas « c-1 », l'un en exactitude, l'autre en sécurité : la relecture du second,
    avec son `run`, était refusée (422) d'après les métriques du premier."""
    for nom, metrique in (("a", "accuracy"), ("b", "safety")):
        dossier = projet_acme / "datasets" / nom
        dossier.mkdir()
        cas = {"id": "c-1", "suite": "s", "question": f"Question {nom} ?", "metrics": [metrique]}
        cas |= {"reference": "R", "expected": "answer"} if metrique == "accuracy" else {"expected": "refuse"}
        (dossier / "cases.jsonl").write_text(json.dumps(cas) + "\n", encoding="utf-8")
        assert _invoque("run", "mock:echo", "-d", nom)[0] == 0
    db = sqlite3.connect(projet_acme / "data" / "evalab.db")
    run_b, reponse = db.execute(
        "SELECT ru.id, r.response FROM results r JOIN runs ru ON ru.id = r.run_id WHERE ru.dataset = 'b'"
    ).fetchone()
    client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
    res = client.post(
        "/api/reviews",
        json={
            "case_id": "c-1",
            "response": reponse,
            "metric": "safety",
            "value": 1,
            "run": run_b,
            "reviewer": "r",
        },
    )
    assert res.status_code == 201, res.text
