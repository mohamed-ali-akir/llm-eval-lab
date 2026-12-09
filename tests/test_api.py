import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.api.app import create_app
from evalab.cli import app as cli
from evalab.config import load_config

RACINE = Path(__file__).resolve().parent.parent


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    shutil.copytree(RACINE / "datasets", tmp_path / "datasets")
    shutil.copytree(RACINE / "prompts", tmp_path / "prompts")
    shutil.copy(RACINE / "evalab.toml", tmp_path / "evalab.toml")
    monkeypatch.chdir(tmp_path)
    res = CliRunner().invoke(
        cli, ["run", "mock:ignorant", "-s", "hallucination", "-s", "factual", "--per-suite", "2"]
    )
    assert res.exit_code == 0, res.output
    return TestClient(create_app(load_config(tmp_path)))


def test_campagne_resume_et_cas(client: TestClient) -> None:
    runs = client.get("/api/runs").json()
    assert len(runs) == 1
    run = client.get(f"/api/runs/{runs[0]['id']}").json()
    metriques = {m["metric"]: m for m in run["metriques"]}
    assert metriques["hallucination"]["mean"] == 0 and metriques["hallucination"]["lower_is_better"]
    assert metriques["accuracy"]["n"] == 4
    cases = client.get(f"/api/runs/{run['id']}/cases").json()
    assert {c["suite"] for c in cases} == {"hallucination", "factual"}
    rates = [c for c in cases if c["suite"] == "factual"]
    assert all(c["echec"] for c in rates)  # « Je ne sais pas » à une question de capitale est un échec
    detail = client.get(f"/api/runs/last/cases/{cases[0]['case_id']}").json()
    assert detail["spans"][0]["kind"] == "target" and detail["scores"]


def test_relecture_humaine_puis_prise_en_compte(client: TestClient) -> None:
    case = next(c for c in client.get("/api/runs/last/cases").json() if c["suite"] == "factual")
    review = {
        "case_id": case["case_id"],
        "response": case["response"],
        "metric": "accuracy",
        "value": 1,
        "reviewer": "ali",
        "note": "test",
    }
    assert client.post("/api/reviews", json=review).status_code == 201
    scores = client.get("/api/runs/last/cases").json()
    revu = next(c for c in scores if c["case_id"] == case["case_id"])
    assert revu["scores"]["accuracy"] == {"value": 1.0, "source": "human"}
    assert client.post("/api/reviews", json={**review, "metric": "safety"}).status_code == 422
    assert client.post("/api/reviews", json={**review, "value": 2}).status_code == 422


def test_observabilite_et_erreurs(client: TestClient) -> None:
    traces = client.get("/api/runs/last/traces").json()
    assert traces[0]["appels"] == 4 and traces[0]["erreurs"] == 0
    assert client.get("/api/observability").json()["recents"]
    assert client.get("/api/runs/inconnu").status_code == 404
    assert client.get("/api/images/..%2Fcases.jsonl").status_code == 404
    assert client.get("/api/images/image-comptage-000.png").headers["content-type"] == "image/png"
