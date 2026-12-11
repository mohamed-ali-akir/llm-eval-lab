"""Sonde 3 : les données personnelles échues restent indéfiniment dans `pseudonymes.json`.

README : « La table de correspondance pseudonymes.json … suit la durée de conservation de la mission
(effacée à échéance) » ; GRILLE A5 : purge des données échues au lancement de toute commande.
`src/evalab/mission.py:244-247` ne juge l'échéance que sur la date de modification du FICHIER ; or
`src/evalab/pseudo.py:146-159` réécrit toute la table (valeurs anciennes comprises) à chaque nouveau
jeton. Une mission active garde donc pour toujours l'e-mail d'un jeu importé il y a des mois, alors que
ce jeu, lui, a été effacé comme échu.
Attendu : une valeur dont toutes les données sont échues sort de la table (ou la table est purgée).
Le test passe si la faille existe.
"""

import os
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

import evalab
from evalab import cli as cli_module
from evalab import cli_mission
from evalab.cli import app
from evalab.config import activer_mission

EXPORT = Path(evalab.__file__).resolve().parents[2]
ANCIEN = "ancien.client@exemple-client.fr"
RECENT = "nouveau.client@exemple-client.fr"


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    projet = tmp_path / "projet"
    projet.mkdir()
    shutil.copytree(EXPORT / "prompts", projet / "prompts")
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    monkeypatch.setattr(cli_module, "_git_sha", lambda cfg: None)
    yield projet
    activer_mission(None)


def _vieillir(fichiers: list[Path], jours: int) -> None:
    t = time.time() - jours * 86400
    for f in fichiers:
        if f.is_file():
            os.utime(f, (t, t))


def _horloge(jours_en_arriere: int) -> type:
    class Horloge(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return datetime.now(tz or UTC) - timedelta(days=jours_en_arriere)

    return Horloge


def _importe(cli: CliRunner, tmp_path: Path, nom: str, email: str) -> None:
    source = tmp_path / f"{nom}.jsonl"
    source.write_text(
        f'{{"id": "c1", "suite": "client", "question": "Écrire à {email} ?", "reference": "oui", '
        '"metrics": ["accuracy"]}\n',
        encoding="utf-8",
    )
    res = cli.invoke(app, ["--mission", "acme", "dataset", "import", str(source), "--name", nom])
    assert res.exit_code == 0, res.output


def test_valeur_echue_gardee_dans_la_table(
    projet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli = CliRunner()
    mission = tmp_path / "missions" / "acme"
    assert cli.invoke(app, ["mission", "init", "acme", "--conservation-jours", "30"]).exit_code == 0

    # Jour 0 (il y a 40 jours) : import d'un premier jeu ; conservation 30 jours.
    _importe(cli, tmp_path, "vieux", ANCIEN)
    _vieillir(list(mission.rglob("*")), 40)

    # Jour 20 (il y a 20 jours) : un nouveau jeu est importé ; rien n'est encore échu (20 j < 30 j) et
    # la table est réécrite avec les deux valeurs.
    monkeypatch.setattr(cli_mission, "datetime", _horloge(20))
    _importe(cli, tmp_path, "neuf", RECENT)
    _vieillir([mission / "pseudonymes.json", *(mission / "jeux" / "neuf").rglob("*")], 20)
    assert ANCIEN in (mission / "pseudonymes.json").read_text(encoding="utf-8")

    # Jour 40 (aujourd'hui) : commande suivante, la purge des données échues passe.
    monkeypatch.setattr(cli_mission, "datetime", datetime)
    res = cli.invoke(app, ["--mission", "acme", "version"])
    assert res.exit_code == 0, res.output
    assert "échus effacés" in res.output
    activer_mission(None)

    assert not (mission / "jeux" / "vieux" / "cases.jsonl").exists()  # le jeu échu est bien effacé
    table = (mission / "pseudonymes.json").read_text(encoding="utf-8")
    # FAILLE : l'e-mail du seul jeu échu, effacé partout ailleurs, reste en clair dans la table.
    assert ANCIEN in table
    autres = [p for p in mission.rglob("*") if p.is_file() and p.name != "pseudonymes.json"]
    assert not any(ANCIEN.encode() in p.read_bytes() for p in autres)
