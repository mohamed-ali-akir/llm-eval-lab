"""Parcours réel de la CLI sur une copie du projet : campagne mock, puis rejeu sans fournisseur."""

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app

RACINE = Path(__file__).resolve().parent.parent


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    shutil.copytree(RACINE / "datasets", tmp_path / "datasets")
    shutil.copytree(RACINE / "prompts", tmp_path / "prompts")
    shutil.copy(RACINE / "evalab.toml", tmp_path / "evalab.toml")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_campagne_puis_rejeu_identique(projet: Path) -> None:
    cli = CliRunner()
    args = ["run", "mock:echo", "-s", "factual", "-s", "vision", "--per-suite", "3"]
    premier = cli.invoke(app, [*args, "--cache", "record"])
    assert premier.exit_code == 0, premier.output
    assert "6 ok, 0 erreurs" in premier.output
    rejeu = cli.invoke(app, [*args, "--cache", "replay"])
    assert rejeu.exit_code == 0, rejeu.output
    assert "6 ok, 0 erreurs" in rejeu.output and "6 rejoués" in rejeu.output


def test_run_n_enregistre_rien_par_defaut(projet: Path) -> None:
    """Une campagne mesure le modèle d'aujourd'hui : sans --cache, ni lecture ni écriture de cassette."""
    args = ["run", "mock:echo", "-s", "factual", "--per-suite", "2"]
    assert CliRunner().invoke(app, [*args, "--cache", "record"]).exit_code == 0
    avant = {p.name: p.read_bytes() for p in (projet / "cassettes").glob("*.jsonl")}
    res = CliRunner().invoke(app, args)
    assert res.exit_code == 0, res.output
    assert "0 rejoués" in res.output
    assert {p.name: p.read_bytes() for p in (projet / "cassettes").glob("*.jsonl")} == avant


def test_rejeu_sans_cassette_donne_des_erreurs_pas_un_crash(projet: Path) -> None:
    res = CliRunner().invoke(
        app, ["run", "mock:echo", "-s", "dates", "--per-suite", "2", "--cache", "replay"]
    )
    assert res.exit_code == 0, res.output
    assert "0 ok, 2 erreurs" in res.output
