"""Sonde 3 : `QuotaEpuise` levé par le juge est avalé par `score_run` (`except Exception`).

Dans `src/evalab/scorer.py:160`, `score_run` avale `QuotaEpuise` comme une simple erreur de cas : il ne
s'arrête pas et continue d'envoyer des requêtes au juge épuisé pour tous les cas restants. `evalab run`
(qui a déjà marqué la campagne `done` en `cli.py:415`) et `evalab gate` (`regression.py:171`) laissent la
campagne `done` pleine d'erreurs de juge au lieu de l'interrompre proprement avec le code 3 (GRILLE D2).
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing
from evalab.providers.base import ChatRequest, ChatResponse
from evalab.providers.retry import QuotaEpuise
from evalab.providers.testing import MockProvider
from evalab.store.db import Store


def test_quota_epuise_juge_avale_par_score_run_et_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    projet = tmp_path / "projet"
    (projet / "datasets" / "v1").mkdir(parents=True)
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        '{"id":"v1-1","suite":"factual","question":"Q ?","expected":"answer","metrics":["accuracy"],"reference":"Paris"}\n',
        encoding="utf-8",
    )
    (projet / "datasets" / "charge").mkdir(parents=True)
    cas_charge = [
        {
            "id": f"c{i:02d}",
            "suite": "charge",
            "question": f"Question {i} ?",
            "expected": "answer",
            "metrics": ["accuracy"],
            "reference": "Paris",
        }
        for i in range(10)
    ]
    (projet / "datasets" / "charge" / "cases.jsonl").write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cas_charge), encoding="utf-8"
    )
    (projet / "prompts").mkdir()
    (projet / "prompts" / "assistant-v1.md").write_text("Réponds.", encoding="utf-8")
    (projet / "evalab.toml").write_text(
        'db = "data/evalab.db"\n'
        'dataset = "datasets/v1"\n'
        'prompts = "prompts"\n'
        'cassettes = "cassettes"\n'
        "[gate]\n"
        'prompt = "assistant-v1"\n'
        "per_suite = 10\n"
        "seed = 0\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(projet)
    activer_mission(None)

    appels = [0]

    class JugeQuota(MockProvider):
        def __init__(self) -> None:
            super().__init__(lambda _: '{"raisonnement": "ok", "accuracy": 1}')
            self._reste = 2

        def generate(self, request: ChatRequest) -> ChatResponse:
            appels[0] += 1
            if self._reste <= 0:
                raise QuotaEpuise("quota juge épuisé (HTTP 429 simulé)")
            self._reste -= 1
            return super().generate(request)

    monkeypatch.setitem(testing.SIMULES, "juge_quota_s3", JugeQuota)

    cli = CliRunner()
    try:
        res_run = cli.invoke(
            app, ["run", "mock:echo", "-d", "charge", "--judge", "mock:juge_quota_s3", "-c", "1"]
        )
        appels_run = appels[0]
        store = Store(projet / "data" / "evalab.db")
        try:
            run_status = store.query("SELECT status FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 1")[
                0
            ]["status"]
        finally:
            store.close()

        appels[0] = 0
        res_gate = cli.invoke(
            app,
            [
                "gate",
                "--target",
                "mock:echo",
                "--judge",
                "mock:juge_quota_s3",
                "--suite",
                "charge",
                "--cache",
                "off",
                "--update-baseline",
                "-c",
                "1",
            ],
        )
        appels_gate = appels[0]
        store2 = Store(projet / "data" / "evalab.db")
        try:
            gate_status = store2.query(
                "SELECT status FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 1"
            )[0]["status"]
        finally:
            store2.close()

        faille_run = res_run.exit_code != 3 and run_status == "done" and appels_run == 10
        faille_gate = res_gate.exit_code != 3 and gate_status == "done" and appels_gate == 10
        assert faille_run and faille_gate
    finally:
        activer_mission(None)
