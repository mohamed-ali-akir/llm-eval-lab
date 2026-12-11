"""Sonde 4 : `/api/compare?a=reference&b=<run>` est cassé (HTTP 409) en mode `--mission` sur tout jeu client.

Dans `src/evalab/api/app.py:434-440`, lorsque `a=reference`, l'API compare l'empreinte du jeu de la
référence (`doc["dataset"]["hash"]`, celui du jeu client importé dans `<mission>/jeux/<jeu>`) à
`dataset_store.dataset_hash(cfg.dataset)` (qui vaut toujours `datasets/v1` du dépôt en mission, voir
`config.py:93`). Toute comparaison à la référence de mission renvoie HTTP 409 « le jeu de données a changé »,
même avec `force=true`.
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab import cli_mission
from evalab.api.app import create_app
from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.providers import testing
from evalab.store.db import Store


def test_api_compare_reference_mission_renvoie_409_sur_jeu_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("EVALAB_API_TOKEN", raising=False)
    monkeypatch.delenv("EVALAB_API_READ_AUTH", raising=False)

    projet = tmp_path / "projet"
    (projet / "datasets" / "v1").mkdir(parents=True)
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        '{"id":"v1-1","suite":"factual","question":"Q v1 ?","expected":"answer","metrics":["accuracy"],"reference":"Paris"}\n',
        encoding="utf-8",
    )
    (projet / "prompts").mkdir()
    (projet / "prompts" / "assistant-v2.md").write_text("Réponds.", encoding="utf-8")
    (projet / "evalab.toml").write_text(
        'db = "data/evalab.db"\n'
        'dataset = "datasets/v1"\n'
        'prompts = "prompts"\n'
        'cassettes = "cassettes"\n'
        "[gate]\n"
        'prompt = "assistant-v2"\n'
        "per_suite = 10\n"
        "seed = 0\n"
        'baseline = "gate"\n',
        encoding="utf-8",
    )
    missions_dir = tmp_path / "missions"
    monkeypatch.chdir(projet)
    monkeypatch.setenv("EVALAB_MISSIONS", str(missions_dir))
    monkeypatch.setitem(
        testing.COMPORTEMENTS, "juge_ok_s4", lambda r: '{"raisonnement": "ok", "accuracy": 1}'
    )

    cli = CliRunner()
    try:
        assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
        jeu = missions_dir / "acme" / "jeux" / "support"
        jeu.mkdir(parents=True, exist_ok=True)
        cas = [
            {
                "id": f"client-{i:02d}",
                "suite": "support",
                "question": f"Question {i} ?",
                "expected": "answer",
                "metrics": ["accuracy"],
                "reference": "Paris",
            }
            for i in range(10)
        ]
        (jeu / "cases.jsonl").write_text(
            "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cas), encoding="utf-8"
        )

        res_ref = cli.invoke(
            app,
            [
                "--mission",
                "acme",
                "gate",
                "--target",
                "mock:echo",
                "--judge",
                "mock:juge_ok_s4",
                "--suite",
                "support",
                "--reference",
                "gate",
                "--cache",
                "off",
                "--update-baseline",
                "-c",
                "1",
            ],
        )
        assert res_ref.exit_code == 0, res_ref.output
        assert (missions_dir / "acme" / "baselines" / "gate.json").is_file()

        res_run = cli.invoke(
            app,
            [
                "--mission",
                "acme",
                "run",
                "mock:echo",
                "-d",
                "support",
                "-p",
                "assistant-v2",
                "--judge",
                "mock:juge_ok_s4",
                "--cache",
                "off",
                "-c",
                "1",
            ],
        )
        assert res_run.exit_code == 0, res_run.output

        store = Store(missions_dir / "acme" / "evalab.db")
        try:
            rid = store.resolve_run("last")
        finally:
            store.close()

        cli_mission.activer("acme")
        with TestClient(create_app(load_config(projet)), base_url="http://localhost") as client:
            r_normal = client.get("/api/compare", params={"a": "reference", "b": rid})
            r_force = client.get("/api/compare", params={"a": "reference", "b": rid, "force": "true"})

        assert r_normal.status_code == 409 and "le jeu de données a changé" in r_normal.text
        assert r_force.status_code == 409 and "le jeu de données a changé" in r_force.text
    finally:
        activer_mission(None)
