"""Sonde 1 : la purge des données échues d'une mission laisse les réponses du client lisibles dans evalab.db.

README (« Mission client ») et GRILLE A5 : « les données plus anciennes que la durée de conservation sont
effacées au lancement de chaque commande ». `src/evalab/mission.py:235-241` (`purger_echues`) se contente
de `store.purge_before` / `store.purge_reviews` (`src/evalab/store/db.py:315-328`, simples `DELETE`) :
ni `PRAGMA secure_delete`, ni `VACUUM` (que `evalab purge --vacuum` sait pourtant faire). SQLite laisse
les cellules supprimées dans les pages libres : la réponse échue reste dans le fichier de la mission.
Attendu : après la purge automatique, aucun octet d'une réponse échue ne subsiste dans evalab.db(-wal).
Le test passe si la faille existe (la campagne est bien purgée de la table, mais son texte reste lisible).
"""

import shutil
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

import evalab
from evalab import cli as cli_module
from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing

EXPORT = Path(evalab.__file__).resolve().parents[2]
MARQUEUR = "REPONSE-CONFIDENTIELLE-DU-CLIENT-QX7Z-" * 4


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


def test_purge_echue_laisse_les_reponses_dans_la_base(projet: Path, tmp_path: Path, monkeypatch) -> None:
    cli = CliRunner()
    mission = tmp_path / "missions" / "acme"
    assert cli.invoke(app, ["mission", "init", "acme", "--conservation-jours", "1"]).exit_code == 0
    source = tmp_path / "cas.jsonl"
    source.write_text(
        "".join(
            f'{{"id": "c{i}", "suite": "client", "question": "Question {i} ?", "reference": "oui", '
            '"metrics": ["accuracy"]}\n'
            for i in range(5)
        ),
        encoding="utf-8",
    )
    res = cli.invoke(app, ["--mission", "acme", "dataset", "import", str(source), "--name", "client"])
    assert res.exit_code == 0, res.output
    monkeypatch.setitem(testing.COMPORTEMENTS, "client", lambda r: MARQUEUR + r.user)
    monkeypatch.setitem(testing.COMPORTEMENTS, "juge", lambda r: '{"raisonnement": "ok", "accuracy": 1}')
    res = cli.invoke(app, ["--mission", "acme", "run", "mock:client", "-d", "client", "--judge", "mock:juge"])
    assert res.exit_code == 0, res.output

    base = mission / "evalab.db"
    # La campagne a 10 jours : elle est échue (conservation 1 jour).
    c = sqlite3.connect(base)
    c.execute("UPDATE runs SET created_at = '2000-01-01T00:00:00+00:00'")
    c.commit()
    c.close()

    # N'importe quelle commande de la mission déclenche la purge des données échues.
    res = cli.invoke(app, ["--mission", "acme", "version"])
    assert res.exit_code == 0, res.output
    assert "campagne(s)" in res.output  # la purge annonce avoir effacé la campagne

    c = sqlite3.connect(base)
    assert c.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
    # Plus aucune ligne vivante, dans aucune table, ne porte la réponse : seule la purge est en cause.
    tables = [t for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    vivantes = [r for t in tables for r in c.execute(f'SELECT * FROM "{t}"') if "QX7Z" in repr(tuple(r))]
    assert vivantes == []
    c.close()
    activer_mission(None)

    octets = b"".join(p.read_bytes() for p in mission.glob("evalab.db*") if p.is_file())
    # FAILLE : la réponse « effacée » se relit en clair dans le fichier de la mission.
    assert MARQUEUR[:40].encode() in octets
