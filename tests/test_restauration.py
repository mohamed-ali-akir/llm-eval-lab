"""Sauvegarde et restauration (GRILLE D4) : les campagnes et relectures reviennent à l'identique."""

import shutil
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.store.db import Store

RACINE = Path(__file__).resolve().parent.parent
TABLES = ("runs", "results", "scores", "spans", "reviews")


def _contenu(db: Path) -> dict[str, list[tuple[object, ...]]]:
    conn = sqlite3.connect(db)
    try:
        return {t: sorted(conn.execute(f"SELECT * FROM {t}").fetchall(), key=repr) for t in TABLES}
    finally:
        conn.close()


@pytest.mark.grille("D4")
def test_restauration_identique(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    projet = tmp_path / "projet"
    projet.mkdir()
    shutil.copytree(RACINE / "prompts", projet / "prompts")
    shutil.copytree(RACINE / "datasets", projet / "datasets")
    shutil.copy(RACINE / "evalab.toml", projet / "evalab.toml")
    monkeypatch.chdir(projet)
    cli = CliRunner()
    campagne = [
        "run",
        "mock:echo",
        "--per-suite",
        "2",
        "--judge",
        "mock:echo",
        "--cache",
        "off",
        "--max-errors",
        "1",
    ]
    assert cli.invoke(app, campagne).exit_code == 0
    db = projet / "data" / "evalab.db"
    store = Store(db)
    try:
        cas, reponse = store.query("SELECT case_id, response FROM results LIMIT 1")[0].values()
        store.save_review(cas, reponse, "accuracy", 1.0, "auditeur", "relu", "")
    finally:
        store.close()
    avant = _contenu(db)
    assert all(avant[t] for t in TABLES)
    assert cli.invoke(app, ["backup", "sauvegarde.db"]).exit_code == 0

    # Une base qui a des campagnes n'est pas écrasée sans --force.
    refus = cli.invoke(app, ["restore", "sauvegarde.db"])
    assert refus.exit_code == 1 and "Restauration refusée" in refus.output and "--force" in refus.output
    # Perte de la base, puis restauration : contenu identique, table par table.
    for suffixe in ("", "-wal", "-shm"):
        Path(f"{db}{suffixe}").unlink(missing_ok=True)
    res = cli.invoke(app, ["restore", "sauvegarde.db"])
    assert res.exit_code == 0, res.output
    assert _contenu(db) == avant
    assert cli.invoke(app, ["report", "last"]).exit_code == 0
    # Un fichier qui n'est pas une base evalab est refusé.
    (projet / "pas-une-base.db").write_bytes(b"ceci n'est pas du SQLite")
    mauvais = cli.invoke(app, ["restore", "pas-une-base.db", "--force"])
    assert mauvais.exit_code == 1 and "Restauration refusée" in mauvais.output
    assert _contenu(db) == avant  # la base en place n'a pas bougé
