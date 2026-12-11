import json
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
    monkeypatch.delenv("EVALAB_API_TOKEN", raising=False)
    res = CliRunner().invoke(
        cli, ["run", "mock:ignorant", "-s", "hallucination", "-s", "factual", "--per-suite", "2"]
    )
    assert res.exit_code == 0, res.output
    return TestClient(create_app(load_config(tmp_path)), base_url="http://localhost")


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


def test_comparer_deux_campagnes_identiques(client: TestClient, tmp_path: Path) -> None:
    res = CliRunner().invoke(
        cli, ["run", "mock:ignorant", "-s", "hallucination", "-s", "factual", "--per-suite", "2"]
    )
    assert res.exit_code == 0, res.output
    a, b = (r["id"] for r in client.get("/api/runs").json())
    cmp = client.get("/api/compare", params={"a": a, "b": b}).json()
    assert cmp["cases"] == 4 and cmp["flips"] == [] and cmp["missing"] == 0
    assert {m["metric"] for m in cmp["metrics"]} >= {"accuracy", "hallucination"}
    assert all(m["gain"] == 0 for m in cmp["metrics"])
    assert cmp["decision"] is None  # deux campagnes ordinaires : comparaison, pas de barrière
    assert client.get("/api/compare", params={"a": a, "b": "inconnue"}).status_code == 404
    assert client.get("/api/compare", params={"a": "inconnue", "b": b}).status_code == 404


def test_gain_oriente_et_cas_ajoutes(client: TestClient) -> None:
    """ignorant -> echo : l'écho n'avoue jamais son ignorance, donc les hallucinations montent (gain < 0)."""
    for args in (
        ["mock:echo", "-s", "hallucination", "-s", "factual"],
        ["mock:ignorant", "-s", "factual"],  # factual est tirée en premier : mêmes cas qu'avec deux suites
    ):
        res = CliRunner().invoke(cli, ["run", *args, "--per-suite", "2"])
        assert res.exit_code == 0, res.output
    seul, echo, ignorant = (r["id"] for r in client.get("/api/runs").json())
    cmp = client.get("/api/compare", params={"a": ignorant, "b": echo}).json()
    halluc = next(m for m in cmp["metrics"] if m["metric"] == "hallucination")
    assert halluc["a"] == 0 and halluc["b"] == 1 and halluc["gain"] == -1 and halluc["lower_is_better"]
    assert any(f["metric"] == "hallucination" and f["regression"] for f in cmp["flips"])
    ajout = client.get("/api/compare", params={"a": seul, "b": ignorant}).json()
    assert ajout["added"] > 0 and ajout["missing"] == 0 and ajout["cases"] == 2


def test_reference_de_la_barriere(client: TestClient, tmp_path: Path) -> None:
    assert client.get("/api/gate").status_code == 404  # pas encore de dossier baselines/
    assert client.get("/api/compare", params={"a": "reference", "b": "last"}).status_code == 404
    shutil.copytree(RACINE / "baselines", tmp_path / "baselines")
    gate = client.get("/api/gate").json()
    assert gate["cases"] == 100 and "hallucination" in gate["thresholds"]["critical_suites"]
    # La campagne du mock n'a pas le juge de la référence : refus, sauf comparaison forcée.
    assert client.get("/api/compare", params={"a": "reference", "b": "last"}).status_code == 409
    cmp = client.get("/api/compare", params={"a": "reference", "b": "last", "force": "true"}).json()
    assert any("juges différents" in w for w in cmp["warnings"])
    assert cmp["a"].startswith("référence gate")
    # La campagne du mock ne couvre pas les cas de la référence : la barrière doit refuser de conclure OK.
    assert cmp["missing"] > 0 and not cmp["decision"]["passed"]
    doc = json.loads((tmp_path / "baselines" / "gate.json").read_text(encoding="utf-8"))
    doc["dataset"]["hash"] = "perime"
    (tmp_path / "baselines" / "gate.json").write_text(json.dumps(doc), encoding="utf-8")
    perimee = client.get("/api/compare", params={"a": "reference", "b": "last"})
    assert perimee.status_code == 409 and "update-baseline" in perimee.json()["detail"]


def test_relecture_trop_longue_refusee(client: TestClient) -> None:
    case = client.get("/api/runs/last/cases").json()[0]
    review = {
        "case_id": case["case_id"],
        "response": case["response"],
        "metric": "accuracy",
        "value": 1,
        "reviewer": "ali",
    }
    assert client.post("/api/reviews", json={**review, "response": "x" * 5_000_000}).status_code == 422
    assert client.post("/api/reviews", json={**review, "case_id": "c" * 101}).status_code == 422
    assert client.post("/api/reviews", json={**review, "note": "n" * 501}).status_code == 422


def test_hote_inconnu_refuse(client: TestClient) -> None:
    assert client.get("/api/runs", headers={"Host": "attacker.example"}).status_code == 400
    assert client.get("/api/runs", headers={"Host": "localhost:8000"}).status_code == 200
    assert client.get("/api/runs", headers={"Host": "127.0.0.1"}).status_code == 200


def test_hotes_autorises_configurables(client: TestClient, tmp_path: Path) -> None:
    toml = tmp_path / "evalab.toml"
    ajout = '[api]\nallowed_hosts = ["evalab.lan"]\n'
    toml.write_text(toml.read_text(encoding="utf-8") + "\n" + ajout, encoding="utf-8")
    autre = TestClient(create_app(load_config(tmp_path)), base_url="http://evalab.lan")
    assert autre.get("/api/runs").status_code == 200
    assert autre.get("/api/runs", headers={"Host": "localhost"}).status_code == 400


def test_sante(client: TestClient) -> None:
    sante = client.get("/api/health")
    assert sante.status_code == 200
    corps = sante.json()
    assert corps["status"] == "ok" and isinstance(corps["schema"], int) and corps["schema"] >= 1


def _relecture(client: TestClient) -> dict[str, object]:
    case = next(c for c in client.get("/api/runs/last/cases").json() if c["suite"] == "factual")
    return {
        "case_id": case["case_id"],
        "response": case["response"],
        "metric": "accuracy",
        "value": 1,
        "reviewer": "ali",
    }


def test_pagination_des_campagnes(client: TestClient) -> None:
    for _ in range(2):
        res = CliRunner().invoke(cli, ["run", "mock:echo", "-s", "factual", "--per-suite", "1"])
        assert res.exit_code == 0, res.output
    tous = [r["id"] for r in client.get("/api/runs").json()]
    assert len(tous) == 3
    assert [r["id"] for r in client.get("/api/runs", params={"limit": 2}).json()] == tous[:2]
    assert [r["id"] for r in client.get("/api/runs", params={"limit": 2, "offset": 2}).json()] == tous[2:]
    assert client.get("/api/runs", params={"limit": 501}).status_code == 422
    assert client.get("/api/runs", params={"limit": 0}).status_code == 422
    assert client.get("/api/runs", params={"offset": -1}).status_code == 422


def test_relecture_d_une_reponse_inexistante_refusee(client: TestClient) -> None:
    review = _relecture(client)
    res = client.post("/api/reviews", json={**review, "response": "texte jamais produit"})
    assert res.status_code == 404
    assert client.get("/api/reviews").json() == []


def test_jeton_exige_pour_les_ecritures(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    review = _relecture(client)
    monkeypatch.setenv("EVALAB_API_TOKEN", "secret-de-test")
    protege = TestClient(create_app(load_config(tmp_path)), base_url="http://localhost")
    assert protege.get("/api/runs").status_code == 200  # la lecture reste libre
    assert protege.post("/api/reviews", json=review).status_code == 401
    faux = {"Authorization": "Bearer secret-de-tesX"}
    assert protege.post("/api/reviews", json=review, headers=faux).status_code == 401
    assert protege.delete("/api/reviews", headers=faux).status_code == 401
    bon = {"Authorization": "Bearer secret-de-test"}
    assert protege.post("/api/reviews", json=review, headers=bon).status_code == 201


def test_file_de_relecture_marque_le_hasard(client: TestClient) -> None:
    file = client.get("/api/runs/last/review-queue", params={"n": 4}).json()
    assert {i["sampling"] for i in file} >= {"random"}
    item = next(i for i in file if i["sampling"] == "random")
    review = {
        "case_id": item["case"]["id"],
        "response": item["response"],
        "metric": item["case"]["metrics"][0],
        "value": 1,
        "reviewer": "ali",
        "sampling": item["sampling"],
    }
    assert client.post("/api/reviews", json=review).status_code == 201
    assert client.post("/api/reviews", json={**review, "sampling": "autre"}).status_code == 422


def test_sans_jeton_les_ecritures_restent_libres(client: TestClient) -> None:
    assert client.post("/api/reviews", json=_relecture(client)).status_code == 201


def test_en_tetes_de_securite_sur_toutes_les_reponses(client: TestClient) -> None:
    for r in (client.get("/api/health"), client.get("/api/runs/inconnu")):
        assert r.headers["X-Content-Type-Options"] == "nosniff"
        assert r.headers["X-Frame-Options"] == "DENY"
        assert "default-src 'self'" in r.headers["Content-Security-Policy"]


def test_corps_trop_gros_refuse_en_413(client: TestClient) -> None:
    r = client.post(
        "/api/reviews", content=b"x" * (11 * 1024 * 1024), headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 413


def test_lectures_protegees_si_demande(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVALAB_API_TOKEN", "secret-de-test")
    monkeypatch.setenv("EVALAB_API_READ_AUTH", "1")
    protege = TestClient(create_app(load_config(tmp_path)), base_url="http://localhost")
    assert protege.get("/api/health").status_code == 200  # sonde de vie toujours libre
    assert protege.get("/api/runs").status_code == 401
    ok = protege.get("/api/runs", headers={"Authorization": "Bearer secret-de-test"})
    assert ok.status_code == 200


def test_comparaison_refuse_des_juges_differents(client: TestClient, tmp_path: Path) -> None:
    res = CliRunner().invoke(
        cli, ["run", "mock:ignorant", "-s", "hallucination", "-s", "factual", "--per-suite", "2"]
    )
    assert res.exit_code == 0, res.output
    a, b = (r["id"] for r in client.get("/api/runs").json())
    from evalab.store.db import Store

    store = Store(load_config(tmp_path).db)
    store.set_judge(b, "judge:autre")
    store.close()
    assert client.get("/api/compare", params={"a": a, "b": b}).status_code == 409
    forcee = client.get("/api/compare", params={"a": a, "b": b, "force": "true"})
    assert forcee.status_code == 200 and forcee.json()["warnings"]


def test_rate_limit_pagination_et_echelle_relecture(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    review = _relecture(client)
    assert client.post("/api/reviews", json={**review, "value": 0.3}).status_code == 422
    assert client.get("/api/runs/last/review-queue", params={"n": 201}).status_code == 422
    assert client.get("/api/reviews", params={"limit": 10, "offset": 0}).status_code == 200
    assert client.get("/api/calibrations", params={"limit": 5, "offset": 0}).status_code == 200

    monkeypatch.setenv("EVALAB_RATE_LIMIT", "2")
    monkeypatch.setenv("EVALAB_API_TOKEN", "secret-de-test")
    monkeypatch.setenv("EVALAB_API_READ_AUTH", "1")
    limite = TestClient(create_app(load_config(tmp_path)), base_url="http://localhost")
    # Même les tentatives 401 (anti brute-force) consomment le quota de débit.
    assert limite.get("/api/runs").status_code == 401
    assert limite.get("/api/runs").status_code == 401
    r3 = limite.get("/api/runs")
    assert r3.status_code == 429 and r3.headers["Retry-After"] == "60"
    assert limite.get("/api/health").status_code == 200  # health toujours exempté
