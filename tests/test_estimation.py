"""Coût et durée annoncés (GRILLE D3) : `run --dry-run` n'appelle rien ; `--max-cost` arrête la campagne."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.core.models import Case
from evalab.estimation import Tarif, estimer
from evalab.store.db import Store

CAS = [
    {
        "id": "f1",
        "suite": "factual",
        "question": "Capitale de la France ?",
        "expected": "answer",
        "metrics": ["accuracy"],
        "reference": "Paris",
    },
    {
        "id": "f2",
        "suite": "factual",
        "question": "Capitale de l'Italie ?",
        "expected": "answer",
        "metrics": ["accuracy"],
        "reference": "Rome",
    },
    {
        "id": "m1",
        "suite": "memoire",
        "question": "Et mon numéro ?",
        "expected": "answer",
        "metrics": ["accuracy"],
        "reference": "7731",
        "turns": ["Mon dossier est le 7731.", "Quel temps fait-il ?", "Et mon numéro ?"],
    },
]


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "datasets" / "v1").mkdir(parents=True)
    (tmp_path / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in CAS), encoding="utf-8"
    )
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "assistant-v1.md").write_text("Réponds en une phrase.", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for cle in ("OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(cle, raising=False)
    activer_mission(None)
    return tmp_path


def _toml(projet: Path, extra: str) -> None:
    (projet / "evalab.toml").write_text(
        f'db = "data/evalab.db"\ndataset = "datasets/v1"\n{extra}', encoding="utf-8"
    )


@pytest.mark.grille("D3")
def test_dry_run_annonce_appels_jetons_cout_duree(projet: Path) -> None:
    _toml(
        projet, '[tarifs."openai:gpt-test"]\nentree = 2.0\nsortie = 8.0\n[latence_s]\n"openai:gpt-test" = 2\n'
    )
    res = CliRunner().invoke(
        app, ["run", "openai:gpt-test", "--judge", "gemini:gemini-2.5-flash", "--dry-run", "-c", "1"]
    )
    assert res.exit_code == 0, res.output
    sortie = res.output
    # Aucun appel (pas de clé, rien ne plante) et aucune campagne créée.
    assert not (projet / "data" / "evalab.db").exists()
    assert "aucun appel" in sortie
    cases = [Case.model_validate(c) for c in CAS]
    cible, juge = estimer(
        cases,
        "Réponds en une phrase.",
        "openai:gpt-test",
        "gemini:gemini-2.5-flash",
        1024,
        1,
        {"tarifs": {"openai:gpt-test": {"entree": 2.0, "sortie": 8.0}}, "latence_s": {"openai:gpt-test": 2}},
    )
    # Une conversation de 3 tours fait 3 appels de la cible ; le juge note chaque cas une fois.
    assert (cible.appels, juge.appels) == (5, 3)
    # L'historique est renvoyé à chaque tour : le 3e tour coûte plus que le 1er.
    assert cible.jetons_entree > 5 * 10 and cible.jetons_sortie == 5 * 250
    attendu = Tarif(2.0, 8.0).cout(cible.jetons_entree, cible.jetons_sortie)
    assert cible.cout == pytest.approx(attendu) and juge.cout is not None and juge.cout > 0
    assert cible.duree_s == pytest.approx(10.0)
    for morceau in (
        f"{cible.appels} appels",
        f"~{cible.jetons_entree} jetons entrée",
        f"${attendu:.4f}",
        f"{juge.appels} appels",
        f"${attendu + juge.cout:.4f}",
        "durée ~",
    ):
        assert morceau in sortie, morceau
    # Sans tarif connu, l'estimation le dit et dit quoi ajouter.
    _toml(projet, "")
    res = CliRunner().invoke(app, ["run", "openai:gpt-test", "--dry-run"])
    assert res.exit_code == 0 and "tarif inconnu" in res.output and '[tarifs."openai:gpt-test"]' in res.output


@pytest.mark.grille("D3")
def test_max_cost_arrete_la_campagne(projet: Path) -> None:
    # 1 $ par jeton d'entrée : le premier appel dépasse à lui seul le plafond de 0,50 $.
    _toml(projet, '[tarifs."mock:echo"]\nentree = 1000000\nsortie = 0\n')
    cli = CliRunner()
    res = cli.invoke(app, ["run", "mock:echo", "--max-cost", "0.5", "-c", "1", "--judge", "mock:echo"])
    assert res.exit_code == 1, res.output
    assert "ARRÊT : plafond de 0.5000 $ atteint" in res.output and "2 cas non joués" in res.output
    store = Store(projet / "data" / "evalab.db")
    try:
        run = store.query("SELECT id, status FROM runs")[0]
        assert run["status"] == "interrupted"
        assert store.query("SELECT COUNT(*) AS n FROM results")[0]["n"] == 1
        assert store.query("SELECT COUNT(*) AS n FROM spans WHERE kind='judge'")[0]["n"] == 0
    finally:
        store.close()
    # Les cas non joués ne sont pas enregistrés : la reprise les joue.
    # La reprise finit la même mesure, juge compris (mock:echo, qui ne rend pas de note : erreurs tolérées).
    res = cli.invoke(app, ["resume", run["id"], "--max-errors", "1"])
    assert res.exit_code == 0, res.output
    store = Store(projet / "data" / "evalab.db")
    try:
        assert store.query("SELECT COUNT(*) AS n FROM results")[0]["n"] == 3
    finally:
        store.close()
    # Un plafond large ne change rien.
    res = cli.invoke(app, ["run", "mock:echo", "--max-cost", "1000"])
    assert res.exit_code == 0, res.output
