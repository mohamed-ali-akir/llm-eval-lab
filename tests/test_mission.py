"""Espace de mission (GRILLE A5) : les données d'un client vivent hors du dépôt, et seulement là."""

import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.mission import MissionError, charger_mission, init_mission, purger_echues
from evalab.store.db import Store

RACINE = Path(__file__).resolve().parent.parent


def _instantane(dossier: Path) -> dict[str, float]:
    return {str(p.relative_to(dossier)): p.stat().st_mtime for p in dossier.rglob("*") if p.is_file()}


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    projet = tmp_path / "projet"
    projet.mkdir()
    shutil.copytree(RACINE / "datasets", projet / "datasets")
    shutil.copytree(RACINE / "prompts", projet / "prompts")
    shutil.copy(RACINE / "evalab.toml", projet / "evalab.toml")
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(tmp_path / "missions"))
    return projet


@pytest.mark.grille("A5")
def test_mission_dans_le_depot_refusee(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    depot = tmp_path / "depot"
    depot.mkdir()
    subprocess.run(["git", "init", "-q", str(depot)], check=True)
    with pytest.raises(MissionError, match="git"):
        init_mission("acme", depot / "missions")
    assert not (depot / "missions" / "acme").exists()
    # Même refus par la CLI, avec un code d'erreur.
    monkeypatch.setenv("EVALAB_MISSIONS", str(depot / "sous" / "dossier"))
    res = CliRunner().invoke(app, ["mission", "init", "acme"])
    assert res.exit_code != 0
    assert "git" in res.output
    assert not (depot / "sous" / "dossier" / "acme").exists()


@pytest.mark.grille("A5")
def test_aucune_ecriture_hors_mission(projet: Path, tmp_path: Path) -> None:
    cli = CliRunner()
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    avant = _instantane(projet)
    res = cli.invoke(
        app,
        [
            "--mission",
            "acme",
            "run",
            "mock:echo",
            "-s",
            "factual",
            "--per-suite",
            "3",
            "--judge",
            "mock:echo",
            "--cache",
            "record",
            "--max-errors",
            "1",
        ],
    )
    assert res.exit_code == 0, res.output
    # Le projet n'a pas bougé : ni base, ni cassette, ni rapport écrits hors de la mission.
    assert _instantane(projet) == avant
    assert not (projet / "data").exists() and not (projet / "cassettes").exists()
    mission = tmp_path / "missions" / "acme"
    assert len(Store(mission / "evalab.db").query("SELECT id FROM runs")) == 1
    assert list((mission / "cassettes").glob("mock__echo.jsonl"))


@pytest.mark.grille("A5")
def test_campagne_sans_juge_refusee_en_mission(projet: Path, tmp_path: Path) -> None:
    cli = CliRunner()
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    res = cli.invoke(app, ["--mission", "acme", "run", "mock:echo", "-s", "factual", "--per-suite", "2"])
    assert res.exit_code == 2
    assert "juge" in res.output
    base = tmp_path / "missions" / "acme" / "evalab.db"
    assert not base.exists() or Store(base).query("SELECT id FROM runs") == []
    # Hors mission, le comportement historique reste : notation par contrôles exacts seulement.
    hors = cli.invoke(app, ["run", "mock:echo", "-s", "factual", "--per-suite", "2"])
    assert hors.exit_code == 0, hors.output


@pytest.mark.grille("A5")
def test_purge_complete(projet: Path, tmp_path: Path) -> None:
    cli = CliRunner()
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    assert cli.invoke(app, ["mission", "init", "autre"]).exit_code == 0
    run = cli.invoke(
        app,
        [
            "--mission",
            "acme",
            "run",
            "mock:echo",
            "-s",
            "factual",
            "--per-suite",
            "2",
            "--judge",
            "mock:echo",
            "--cache",
            "record",
            "--max-errors",
            "1",
        ],
    )
    assert run.exit_code == 0, run.output
    mission = tmp_path / "missions" / "acme"
    assert (mission / "evalab.db").exists()
    # Sans confirmation, rien n'est effacé.
    assert cli.invoke(app, ["mission", "purge", "acme"]).exit_code != 0
    assert mission.exists()
    res = cli.invoke(app, ["mission", "purge", "acme", "--yes"])
    assert res.exit_code == 0, res.output
    assert not mission.exists()
    assert (tmp_path / "missions" / "autre").exists()  # les autres clients ne sont pas touchés
    # Un dossier sans marqueur de mission n'est jamais effacé.
    etranger = tmp_path / "missions" / "pas-une-mission"
    etranger.mkdir()
    (etranger / "precieux.txt").write_text("x", encoding="utf-8")
    assert cli.invoke(app, ["mission", "purge", "pas-une-mission", "--yes"]).exit_code != 0
    assert (etranger / "precieux.txt").exists()


@pytest.mark.grille("A5")
def test_purge_des_donnees_echues(tmp_path: Path) -> None:
    mission = init_mission("acme", tmp_path / "missions", conservation_jours=30)
    store = Store(mission.db)
    maintenant = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    ancien = store.create_run(
        label="vieux",
        provider="mock",
        model="echo",
        prompt_id="p",
        prompt_version="v",
        dataset="d",
        dataset_hash="h",
        judge=None,
        git_sha=None,
        config={},
    )
    recent = store.create_run(
        label="récent",
        provider="mock",
        model="echo",
        prompt_id="p",
        prompt_version="v",
        dataset="d",
        dataset_hash="h",
        judge=None,
        git_sha=None,
        config={},
    )
    with store.conn as c:
        c.execute(
            "UPDATE runs SET created_at=? WHERE id=?", ((maintenant - timedelta(days=31)).isoformat(), ancien)
        )
        c.execute(
            "UPDATE runs SET created_at=? WHERE id=?", ((maintenant - timedelta(days=29)).isoformat(), recent)
        )
    store.close()
    vieux_fichier = mission.cassettes / "vieux.jsonl"
    vieux_fichier.write_text("{}", encoding="utf-8")
    neuf_fichier = mission.cassettes / "neuf.jsonl"
    neuf_fichier.write_text("{}", encoding="utf-8")
    t_vieux = (maintenant - timedelta(days=40)).timestamp()
    os.utime(vieux_fichier, (t_vieux, t_vieux))
    t_neuf = (maintenant - timedelta(days=1)).timestamp()
    os.utime(neuf_fichier, (t_neuf, t_neuf))

    bilan = purger_echues(charger_mission("acme", tmp_path / "missions"), maintenant)

    restants = [r["id"] for r in Store(mission.db).query("SELECT id FROM runs")]
    assert restants == [recent]
    assert not vieux_fichier.exists() and neuf_fichier.exists()
    assert bilan.campagnes == 1 and bilan.fichiers == 1
