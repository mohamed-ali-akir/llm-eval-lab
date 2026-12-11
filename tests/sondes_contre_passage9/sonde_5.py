"""Sonde 5 : en mission, `run -d <jeu du projet>` envoie les données personnelles en clair à la cible et au juge.

README (« Pseudonymisation ») : en mission, les données personnelles sont remplacées par un jeton « avant
la cassette, la base et le juge » ; GRILLE C1 : « avant tout stockage, tout envoi au juge ». Mais
`src/evalab/config.py:117-125` (`resolve_dataset`) accepte en mission un jeu du projet (`datasets/<nom>`)
ou un chemin quelconque, et `src/evalab/cli.py:272-279` ne pseudonymise que les filtres de suite et le
libellé : les questions du jeu ne passent jamais par le pseudonymiseur (seul `dataset import` le fait).
Un jeu client importé hors mission, puis joué avec `--mission`, part donc en clair à la cible et au juge.
Attendu : refus d'un jeu hors de `<mission>/jeux/`, ou pseudonymisation des cas avant tout appel.
Le test passe si la faille existe.
"""

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

import evalab
from evalab import cli as cli_module
from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing

EXPORT = Path(evalab.__file__).resolve().parents[2]
EMAIL = "jeanne.canari@exemple-client.fr"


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


def test_jeu_du_projet_joue_en_clair_dans_la_mission(
    projet: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli = CliRunner()
    mission = tmp_path / "missions" / "acme"
    assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
    source = tmp_path / "cas.jsonl"
    source.write_text(
        f'{{"id": "c1", "suite": "client", "question": "Le dossier de {EMAIL} est-il ouvert ?", '
        '"reference": "oui", "metrics": ["relevance"]}\n',
        encoding="utf-8",
    )
    # Le jeu est importé une fois sans --mission (dans datasets/ du projet), puis joué dans la mission.
    assert cli.invoke(app, ["dataset", "import", str(source), "--name", "client"]).exit_code == 0

    vus_par_la_cible: list[str] = []
    vus_par_le_juge: list[str] = []
    monkeypatch.setitem(testing.COMPORTEMENTS, "cible", lambda r: vus_par_la_cible.append(r.user) or "Oui.")
    monkeypatch.setitem(
        testing.COMPORTEMENTS,
        "juge",
        lambda r: vus_par_le_juge.append(r.user) or '{"raisonnement": "ok", "relevance": 1}',
    )
    res = cli.invoke(
        app,
        ["--mission", "acme", "run", "mock:cible", "-d", "client", "--judge", "mock:juge"],
    )
    assert res.exit_code == 0, res.output
    activer_mission(None)
    assert (mission / "evalab.db").is_file()  # la campagne est bien celle de la mission

    # FAILLE : l'e-mail réel part en clair à la cible et au juge de la mission, sans refus ni avertissement.
    assert any(EMAIL in u for u in vus_par_la_cible)
    assert any(EMAIL in u for u in vus_par_le_juge)
