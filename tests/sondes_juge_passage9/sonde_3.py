"""Sonde 3 : en mode `--mission`, `runner._conversation` écrit les messages `case.turns` en clair dans `evalab.db`.

Depuis la correction de la sonde 50, `PseudoProvider.generate` (`src/evalab/providers/pseudo.py:28-35`) masque
la requête sortante pour qu'un jeu non passé par `dataset import` (jeu du projet ou chemin externe) ne laisse pas
de données personnelles en clair. Toutefois, pour une conversation multi-tours, `src/evalab/runner.py:123-128`
enregistre les tours bruts `case.turns` dans `meta["conversation"]`, persisté en clair dans `results.meta` de
`<mission>/evalab.db`, en violation de GRILLE C1 (la table de correspondance doit être le seul fichier contenant
les valeurs en clair).
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing
from evalab.store.db import Store


def test_mission_conversation_hors_import_stocke_pii_en_clair_dans_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    projet = tmp_path / "projet"
    (projet / "datasets" / "v1").mkdir(parents=True)
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        '{"id":"v1-1","suite":"factual","question":"Q ?","expected":"answer","metrics":["accuracy"],"reference":"R"}\n',
        encoding="utf-8",
    )
    email = "jeanne.canari@exemple-client.fr"
    tel = "06 12 34 56 78"
    (projet / "datasets" / "conv_client").mkdir(parents=True)
    cas = {
        "id": "conv-1",
        "suite": "conversation",
        "question": "Quel est mon numéro de dossier ?",
        "expected": "answer",
        "metrics": ["relevance"],
        "turns": [
            f"Bonjour, mon e-mail est {email} et mon téléphone est le {tel}.",
            "Quel est mon numéro de dossier ?",
        ],
    }
    (projet / "datasets" / "conv_client" / "cases.jsonl").write_text(
        json.dumps(cas, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (projet / "prompts").mkdir()
    (projet / "prompts" / "assistant-v1.md").write_text("Réponds brièvement.", encoding="utf-8")
    (projet / "evalab.toml").write_text(
        'db = "data/evalab.db"\ndataset = "datasets/v1"\nprompts = "prompts"\ncassettes = "cassettes"\n',
        encoding="utf-8",
    )
    missions_dir = tmp_path / "missions"
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(missions_dir))
    monkeypatch.setitem(
        testing.COMPORTEMENTS, "juge_ok_s3", lambda r: '{"raisonnement": "ok", "relevance": 1}'
    )

    cli = CliRunner()
    try:
        assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
        mission = missions_dir / "acme"

        res = cli.invoke(
            app,
            [
                "--mission",
                "acme",
                "run",
                "mock:echo",
                "-d",
                "conv_client",
                "--judge",
                "mock:juge_ok_s3",
                "--cache",
                "record",
                "-c",
                "1",
            ],
        )
        assert res.exit_code == 0, res.output

        # Preuve que PseudoProvider a bien tourné sur les échanges : la cassette ne contient aucune PII.
        cassette = (mission / "cassettes" / "mock__echo.jsonl").read_text(encoding="utf-8")
        assert email not in cassette and tel not in cassette

        store = Store(mission / "evalab.db")
        try:
            (row,) = store.query(
                "SELECT meta FROM results"
            )  # seul cas du jeu (identifiant en jeton en mission)
            meta_texte = str(row["meta"])
        finally:
            store.close()

        octets_db = b"".join(p.read_bytes() for p in mission.glob("evalab.db*") if p.is_file())
        # FAILLE : les tours bruts de case.turns sont stockés en clair dans results.meta et evalab.db.
        assert email in meta_texte and tel in meta_texte
        assert email.encode("utf-8") in octets_db and tel.encode("utf-8") in octets_db
    finally:
        activer_mission(None)
