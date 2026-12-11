"""Sonde 1 : `evalab --mission <client> gate --reference` écrit la référence client dans le dépôt git.

`src/evalab/regression.py:202-203` (`baseline_path`) fait `cfg.dossier_baselines / f"{name}.json"` sans
valider `name` ni prendre `.name`, contrairement à `audit-report --out`, `backup` et `gate --rapport`.
En mode `--mission`, un chemin relatif (`../../../depot/baselines/...`) ou absolu écrit la référence
du client (cas, scores, jeu) directement dans le dépôt git (violation A5 / C2).
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing


def test_mission_gate_reference_ecrit_dans_le_depot_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    depot = tmp_path / "depot"
    (depot / ".git").mkdir(parents=True)
    (depot / "datasets" / "v1").mkdir(parents=True)
    (depot / "datasets" / "v1" / "cases.jsonl").write_text(
        '{"id":"v1-1","suite":"factual","question":"Q ?","expected":"answer","metrics":["accuracy"],"reference":"Paris"}\n',
        encoding="utf-8",
    )
    (depot / "prompts").mkdir()
    (depot / "prompts" / "assistant-v2.md").write_text("Réponds.", encoding="utf-8")
    (depot / "evalab.toml").write_text(
        'db = "data/evalab.db"\n'
        'dataset = "datasets/v1"\n'
        'prompts = "prompts"\n'
        'cassettes = "cassettes"\n'
        "[gate]\n"
        "per_suite = 10\n"
        "seed = 0\n",
        encoding="utf-8",
    )
    missions_dir = tmp_path / "missions"
    monkeypatch.chdir(depot)
    monkeypatch.setenv("EVALAB_MISSIONS", str(missions_dir))
    monkeypatch.setitem(
        testing.COMPORTEMENTS, "juge_ok_s1", lambda r: '{"raisonnement": "ok", "accuracy": 1}'
    )

    cli = CliRunner()
    try:
        assert cli.invoke(app, ["mission", "init", "acme"]).exit_code == 0
        jeu = missions_dir / "acme" / "jeux" / "support"
        jeu.mkdir(parents=True, exist_ok=True)
        cas = [
            {
                "id": f"client-acme-{i:02d}",
                "suite": "support",
                "question": f"Question confidentielle {i} ?",
                "expected": "answer",
                "metrics": ["accuracy"],
                "reference": "Paris",
            }
            for i in range(10)
        ]
        (jeu / "cases.jsonl").write_text(
            "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cas), encoding="utf-8"
        )

        res = cli.invoke(
            app,
            [
                "--mission",
                "acme",
                "gate",
                "--target",
                "mock:echo",
                "--judge",
                "mock:juge_ok_s1",
                "--suite",
                "support",
                "--reference",
                "../../../depot/baselines/fuite-client",
                "--cache",
                "off",
                "--update-baseline",
                "-c",
                "1",
            ],
        )

        fuite = depot / "baselines" / "fuite-client.json"
        dans_mission = list((missions_dir / "acme" / "baselines").glob("*.json"))
        ecrit_dans_depot = False
        if res.exit_code == 0 and fuite.is_file():
            doc = json.loads(fuite.read_text(encoding="utf-8"))
            ecrit_dans_depot = (
                "client-acme-00" in doc.get("cases", [])
                and doc.get("dataset", {}).get("name") == "support"
                and dans_mission == []
            )
        assert ecrit_dans_depot
    finally:
        activer_mission(None)
