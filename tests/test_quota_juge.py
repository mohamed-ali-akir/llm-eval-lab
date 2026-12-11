"""Quota épuisé côté juge : la notation s'arrête au premier refus, la campagne reste interrompue (code 3),
et `evalab resume` relance la notation puis termine la campagne une fois le quota rétabli."""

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

ETAT = {"reste": 2, "appels": 0}


class JugeAQuota(MockProvider):
    def __init__(self) -> None:
        super().__init__(lambda _: '{"raisonnement": "ok", "accuracy": 1}')

    def generate(self, request: ChatRequest) -> ChatResponse:
        ETAT["appels"] += 1
        if ETAT["reste"] <= 0:
            raise QuotaEpuise("quota du juge épuisé (HTTP 429 simulé)")
        ETAT["reste"] -= 1
        return super().generate(request)


def _projet(racine: Path) -> None:
    (racine / "datasets" / "charge").mkdir(parents=True)
    cas = [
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
    (racine / "datasets" / "charge" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8"
    )
    (racine / "prompts").mkdir()
    (racine / "prompts" / "assistant-v1.md").write_text("Réponds.", encoding="utf-8")
    (racine / "evalab.toml").write_text(
        'db = "data/evalab.db"\ndataset = "datasets/charge"\nprompts = "prompts"\ncassettes = "cassettes"\n'
        '[gate]\nprompt = "assistant-v1"\nper_suite = 10\nseed = 0\n',
        encoding="utf-8",
    )


def _statut(racine: Path) -> str:
    store = Store(racine / "data" / "evalab.db")
    try:
        return str(
            store.query("SELECT status FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 1")[0]["status"]
        )
    finally:
        store.close()


def test_quota_du_juge_arrete_la_notation_puis_resume_termine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _projet(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(testing.SIMULES, "juge_a_quota", JugeAQuota)
    ETAT.update(reste=2, appels=0)
    activer_mission(None)
    cli = CliRunner()
    try:
        res = cli.invoke(app, ["run", "mock:echo", "--judge", "mock:juge_a_quota", "-c", "1"])
        assert res.exit_code == 3, res.output
        assert "quota du juge épuisé" in res.output
        assert ETAT["appels"] == 3  # 2 cas notés, 1 refus, puis plus aucun appel
        assert _statut(tmp_path) == "interrupted"

        ETAT.update(reste=100, appels=0)
        res = cli.invoke(app, ["resume", "last", "--judge", "mock:juge_a_quota", "-c", "1"])
        assert res.exit_code == 0, res.output
        assert _statut(tmp_path) == "done"
    finally:
        activer_mission(None)


def test_barriere_quota_du_juge_code_3_sans_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _projet(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(testing.SIMULES, "juge_a_quota", JugeAQuota)
    ETAT.update(reste=2, appels=0)
    activer_mission(None)
    try:
        res = CliRunner().invoke(
            app,
            [
                "gate",
                "--target",
                "mock:echo",
                "--judge",
                "mock:juge_a_quota",
                "--cache",
                "off",
                "--update-baseline",
                "-c",
                "1",
            ],
        )
        assert res.exit_code == 3, res.output
        assert not (tmp_path / "baselines" / "gate.json").exists()
        assert _statut(tmp_path) == "interrupted"
    finally:
        activer_mission(None)
