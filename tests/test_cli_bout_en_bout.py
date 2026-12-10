"""Parcours réel de la CLI sur une copie du projet : campagne mock, puis rejeu sans fournisseur."""

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import load_config
from evalab.store.db import Store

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
    assert res.exit_code == 1, res.output
    assert isinstance(res.exception, SystemExit)  # sortie voulue, pas une exception
    assert "ÉCHEC : 2 erreur(s) sur 2 cas" in res.output
    assert "0 ok, 2 erreurs" in res.output


def test_score_refuse_un_jeu_de_donnees_modifie(projet: Path) -> None:
    CliRunner().invoke(app, ["run", "mock:echo", "-s", "dates", "--per-suite", "1", "--max-errors", "1"])
    store = Store(load_config(projet).db)
    run_id = store.resolve_run("last")
    store.conn.execute("UPDATE runs SET dataset_hash='ancien' WHERE id=?", (run_id,))
    store.conn.commit()
    res = CliRunner().invoke(app, ["score", run_id])
    assert res.exit_code == 2 and "jeu ancien" in res.output
    assert CliRunner().invoke(app, ["score", run_id, "--force"]).exit_code == 0


def test_compare_refuse_deux_juges_differents(projet: Path) -> None:
    for _ in range(2):
        CliRunner().invoke(app, ["run", "mock:echo", "-s", "dates", "--per-suite", "1", "--max-errors", "1"])
    store = Store(load_config(projet).db)
    a, b = [r["id"] for r in store.query("SELECT id FROM runs ORDER BY created_at")][-2:]
    store.conn.execute("UPDATE runs SET judge='judge:x' WHERE id=?", (b,))
    store.conn.commit()
    res = CliRunner().invoke(app, ["compare", a, b])
    assert res.exit_code == 2 and "juges différents" in res.output
    assert CliRunner().invoke(app, ["compare", a, b, "--force"]).exit_code == 0


def test_compare_refuse_deux_jeux_differents(projet: Path) -> None:
    for _ in range(2):
        CliRunner().invoke(app, ["run", "mock:echo", "-s", "dates", "--per-suite", "1", "--max-errors", "1"])
    store = Store(load_config(projet).db)
    a, b = [r["id"] for r in store.query("SELECT id FROM runs ORDER BY created_at")][-2:]
    store.conn.execute("UPDATE runs SET dataset_hash='autre' WHERE id=?", (b,))
    store.conn.commit()
    res = CliRunner().invoke(app, ["compare", a, b])
    assert res.exit_code == 2 and "jeux de données différents" in res.output


def test_rapport_signale_jeu_change_regles_et_troncatures(projet: Path) -> None:
    CliRunner().invoke(app, ["run", "mock:ignorant", "--per-suite", "1", "--max-errors", "1"])
    store = Store(load_config(projet).db)
    run_id = store.resolve_run("last")
    store.conn.execute("UPDATE runs SET dataset_hash='ancien' WHERE id=?", (run_id,))
    store.conn.execute("UPDATE results SET truncated=1 WHERE run_id=? AND status='ok'", (run_id,))
    store.conn.commit()
    res = CliRunner().invoke(app, ["report", run_id])
    assert "le jeu de données a changé" in res.output
    assert "règles à motifs" in res.output  # sans juge, refus et aveux ne sont notés que par les motifs
    assert "coupée(s) par la limite de jetons" in res.output


def test_max_tokens_transmis_a_la_cible(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from evalab import cli

    vus: list[int] = []
    vrai = cli.execute

    def espion(*args: object, **kwargs: object) -> object:
        vus.append(int(args[9]) if len(args) > 9 else int(kwargs["max_tokens"]))
        return vrai(*args, **kwargs)

    monkeypatch.setattr(cli, "execute", espion)
    CliRunner().invoke(app, ["run", "mock:echo", "-s", "dates", "--per-suite", "1", "--max-tokens", "64"])
    assert vus == [64]
