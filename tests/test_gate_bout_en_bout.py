"""Barrière de régression sur une copie du projet, en rejeu : sans réseau, comme dans la CI."""

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.store.db import Store

RACINE = Path(__file__).resolve().parent.parent


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for dossier in ("datasets", "prompts", "cassettes", "baselines"):
        shutil.copytree(RACINE / dossier, tmp_path / dossier)
    shutil.copy(RACINE / "evalab.toml", tmp_path / "evalab.toml")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    return tmp_path


@pytest.mark.grille("A6")
def test_reference_passe(projet: Path) -> None:
    res = CliRunner().invoke(app, ["gate", "--cache", "replay"])
    assert res.exit_code == 0, res.output
    assert "BARRIÈRE : OK" in res.output


@pytest.mark.grille("A6")
def test_prompt_casse_fait_echouer(projet: Path) -> None:
    res = CliRunner().invoke(app, ["gate", "--cache", "replay", "--prompt", "assistant-casse"])
    assert res.exit_code == 1, res.output
    assert "BARRIÈRE : RÉGRESSION" in res.output
    assert "Bascules réussi -> raté" in res.output


@pytest.mark.grille("A6")
def test_cassette_absente_donne_le_code_2(projet: Path) -> None:
    (projet / "prompts" / "jamais-enregistre.md").write_text("Réponds en un mot.", encoding="utf-8")
    res = CliRunner().invoke(app, ["gate", "--cache", "replay", "--prompt", "jamais-enregistre"])
    assert res.exit_code == 2, res.output
    assert "réenregistre en local avec --cache record" in res.output.lower()
    assert "BARRIÈRE" not in res.output


def test_mise_a_jour_de_la_reference_reproductible(projet: Path) -> None:
    reference = projet / "baselines" / "gate.json"
    avant = json.loads(reference.read_text(encoding="utf-8"))
    res = CliRunner().invoke(app, ["gate", "--cache", "replay", "--update-baseline"])
    assert res.exit_code == 0, res.output
    assert json.loads(reference.read_text(encoding="utf-8")) == avant
    assert b"\r\n" not in reference.read_bytes()


def test_compare_deux_campagnes(projet: Path) -> None:
    cli = CliRunner()
    assert cli.invoke(app, ["gate", "--cache", "replay"]).exit_code == 0
    assert cli.invoke(app, ["gate", "--cache", "replay", "--prompt", "assistant-casse"]).exit_code == 1
    ids = [
        r["id"] for r in Store(projet / "data" / "evalab.db").query("SELECT id FROM runs ORDER BY created_at")
    ]
    res = cli.invoke(app, ["compare", ids[0], ids[1]])
    assert res.exit_code == 0, res.output
    assert "COMPARAISON" in res.output and "p McNemar" in res.output
    assert "BARRIÈRE" not in res.output
