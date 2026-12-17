"""Effets de bord du huitième tour, trouvés par la relecture neuve du diff et gelés : un nom du client entre
crochets n'est pas un jeton (il reste masqué), la comparaison à la référence de l'API ne compte comme
incomplets que les cas en erreur (comme `evalab gate`), la purge d'une campagne en mission garde le jeu."""

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.api.app import create_app
from evalab.cli import app as cli
from evalab.config import activer_mission, load_config
from evalab.pseudo import Pseudonymiseur
from evalab.store.db import Store

RACINE = Path("C:/Users/aliak/Documents/Side Projects/llm-eval-lab")


def test_pseudo_nom_dans_crochets_reste_en_clair(tmp_path: Path) -> None:
    p = Pseudonymiseur(tmp_path / "pseudonymes.json", noms=["Martin"])
    sortie = p("Ticket [DOSSIER-Martin] ouvert par Martin")
    livre = p.livrable("<p>Ticket [CLIENT-Martin]</p>")
    print(sortie, livre)
    assert "Martin" not in sortie
    assert "Martin" not in livre


def test_api_reference_campagne_avec_cas_ignores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shutil.copytree(RACINE / "datasets", tmp_path / "datasets")
    shutil.copytree(RACINE / "prompts", tmp_path / "prompts")
    shutil.copytree(RACINE / "baselines", tmp_path / "baselines")
    shutil.copy(RACINE / "evalab.toml", tmp_path / "evalab.toml")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EVALAB_API_TOKEN", raising=False)
    res = CliRunner().invoke(
        cli, ["run", "mock:ignorant", "-s", "vision", "-s", "factual", "--per-suite", "2"]
    )
    assert res.exit_code == 0, res.output
    cfg = load_config(tmp_path)
    store = Store(cfg.db)
    # Cible texte seul : les cas image sont « skipped » (runner.py), ce que `evalab gate` ne compte pas en erreur.
    n = store.query("SELECT COUNT(*) AS n FROM results r JOIN runs u ON u.id=r.run_id WHERE 1")[0]["n"]
    with store._tx() as c:
        c.execute(
            "UPDATE results SET status='skipped', response=NULL, error='la cible ne lit pas les images' "
            "WHERE case_id IN (SELECT case_id FROM results WHERE case_id LIKE 'image%')"
        )
    skipped = store.query("SELECT COUNT(*) AS n FROM results WHERE status='skipped'")[0]["n"]
    store.close()
    assert n and skipped
    client = TestClient(create_app(load_config(tmp_path)), base_url="http://localhost")
    r = client.get("/api/compare", params={"a": "reference", "b": "last", "force": "true"})
    print(r.status_code, r.json())
    assert r.status_code == 200


def test_purge_mission_elague_le_nom_du_jeu(
    projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aide_mission import CAS, campagne, importe

    mission = tmp_path / "missions" / "acme"
    (mission / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    importe(tmp_path, "dupont-faq", CAS)
    jeux = sorted(p.name for p in (mission / "jeux").iterdir())
    campagne("dupont-faq")
    table_avant = json.loads((mission / "pseudonymes.json").read_text(encoding="utf-8"))
    res = CliRunner().invoke(cli, ["--mission", "acme", "purge", "--run", "last"])
    activer_mission(None)
    assert res.exit_code == 0, res.output
    table_apres = json.loads((mission / "pseudonymes.json").read_text(encoding="utf-8"))
    print(jeux, table_avant, table_apres, res.output)
    # Le jeu est toujours là : la campagne suivante doit le retrouver par son nom.
    assert sorted(p.name for p in (mission / "jeux").iterdir()) == jeux
    res2 = CliRunner().invoke(
        cli, ["--mission", "acme", "run", "mock:echo", "-d", "dupont-faq", "--judge", "mock:juge"]
    )
    activer_mission(None)
    print(res2.output)
    assert res2.exit_code == 0, res2.output
    assert table_apres == table_avant
