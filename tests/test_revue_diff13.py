"""Effets de bord du treizième tour, trouvés par la relecture neuve du diff et gelés : la table abîmée d'une
autre mission ne plante pas les commandes ; seul un dossier de mission (marqueur) est une « autre mission » ;
restore garde le fichier du dossier courant ; une commande --mission n'écrit que dans sa mission (A5) ;
evalab.toml hors UTF-8 en code 2."""

import os
import time
from pathlib import Path

import pytest
from aide_mission import TOML
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing

VIEUX = time.time() - 400 * 86400


def _invoque(*args: str):
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    return res


def test_table_abimee_d_une_autre_mission_plante_toutes_les_commandes(
    projet_acme: Path, tmp_path: Path
) -> None:
    """Une mission « beta » abîmée (table de pseudonymisation illisible) ne doit pas faire planter, en trace
    Python, les commandes du projet ni celles de la mission acme."""
    assert _invoque("mission", "init", "beta").exit_code == 0
    table = tmp_path / "missions" / "beta" / "pseudonymes.json"
    table.write_text("{ tronqué", encoding="utf-8")
    os.utime(table, (VIEUX, VIEUX))
    res = _invoque("--mission", "acme", "mission", "list")
    assert res.exception is None or isinstance(res.exception, SystemExit), repr(res.exception)


def test_jeu_du_projet_refuse_si_le_projet_est_sous_evalab_missions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sans_mission: None
) -> None:
    """EVALAB_MISSIONS englobe le dossier du projet : le jeu du projet (datasets/v1) n'est le jeu d'aucune
    autre mission, il doit rester utilisable en mission."""
    travail = tmp_path / "travail"
    racine = travail / "projet"
    (racine / "datasets" / "v1").mkdir(parents=True)
    (racine / "datasets" / "v1" / "cases.jsonl").write_text(
        '{"id":"v1-1","suite":"factual","question":"Q ?","expected":"answer","metrics":["accuracy"],"reference":"R"}\n',
        encoding="utf-8",
    )
    (racine / "prompts").mkdir()
    (racine / "prompts" / "assistant-v1.md").write_text("Réponds brièvement.", encoding="utf-8")
    (racine / "evalab.toml").write_text(TOML, encoding="utf-8")
    monkeypatch.chdir(racine)
    monkeypatch.setenv("EVALAB_MISSIONS", str(travail))
    monkeypatch.delenv("EVALAB_API_TOKEN", raising=False)
    monkeypatch.setitem(testing.COMPORTEMENTS, "juge", lambda r: '{"raisonnement": "ok", "accuracy": 1}')
    assert _invoque("mission", "init", "acme").exit_code == 0
    res = _invoque("--mission", "acme", "run", "mock:echo", "-d", "v1", "--judge", "mock:juge")
    assert "autre mission" not in res.output, res.output


def test_dossier_partage_hors_mission_sous_evalab_missions_refuse(projet_acme: Path, tmp_path: Path) -> None:
    """Un dossier sous EVALAB_MISSIONS qui n'est pas une mission (pas de marqueur) est « hors des missions »
    selon le message lui-même : il ne doit pas être refusé comme « jeu d'une autre mission »."""
    commun = tmp_path / "missions" / "communs" / "faq"
    commun.mkdir(parents=True)
    (commun / "cases.jsonl").write_text(
        '{"id":"f-1","suite":"factual","question":"Q ?","expected":"answer","metrics":["accuracy"],"reference":"R"}\n',
        encoding="utf-8",
    )
    res = _invoque("--mission", "acme", "run", "mock:echo", "-d", str(commun), "--judge", "mock:juge")
    assert "autre mission" not in res.output, res.output


def test_restore_d_un_fichier_du_dossier_courant_en_mission(projet_acme: Path, tmp_path: Path) -> None:
    """`evalab --mission acme restore copie.db` avec copie.db dans le dossier courant marchait avant le diff ;
    il est désormais cherché dans sauvegardes/ seulement et refusé."""
    assert _invoque("--mission", "acme", "backup", "copie.db").exit_code == 0
    sauvegarde = tmp_path / "missions" / "acme" / "sauvegardes" / "copie.db"
    (projet_acme / "recue.db").write_bytes(sauvegarde.read_bytes())
    res = _invoque("--mission", "acme", "restore", "recue.db", "--force")
    assert res.exit_code == 0, res.output


def test_commande_en_mission_acme_ecrit_dans_la_mission_beta(projet_acme: Path, tmp_path: Path) -> None:
    """GRILLE A5 : « toute commande lancée avec --mission lit et écrit seulement là ». Une commande de la
    mission acme efface maintenant des fichiers de la mission beta."""
    assert _invoque("mission", "init", "beta").exit_code == 0
    rapport = tmp_path / "missions" / "beta" / "rapports" / "ancien.html"
    rapport.write_text("<p>rapport</p>", encoding="utf-8")
    os.utime(rapport, (VIEUX, VIEUX))
    res = _invoque("--mission", "acme", "mission", "list")
    assert res.exit_code == 0, res.output
    assert rapport.is_file(), "une commande --mission acme a écrit dans la mission beta"


def test_evalab_toml_non_utf8_trace_python(projet_acme: Path) -> None:
    """evalab.toml enregistré en Windows-1252 (« é ») : ConfigInvalide promise, trace UnicodeDecodeError."""
    (projet_acme / "evalab.toml").write_bytes((TOML + "# copié de la doc : entrée\n").encode("cp1252"))
    res = _invoque("dataset", "stats")
    assert res.exception is None or isinstance(res.exception, SystemExit), repr(res.exception)
