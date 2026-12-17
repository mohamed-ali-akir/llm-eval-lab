"""Effets de bord du septième tour, trouvés par la relecture neuve du diff et gelés : relecture depuis le
tableau de bord après l'ajout d'un nom, jeton de téléphone d'une mission existante, cassette tronquée (ouverture
et ajout), mission créée avec une longue conservation."""

import json
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.cli_mission import activer
from evalab.config import activer_mission, load_config
from evalab.providers.base import ChatRequest
from evalab.providers.cache import CachedProvider, CacheMode, _lignes
from evalab.providers.testing import COMPORTEMENTS, MockProvider
from evalab.pseudo import Pseudonymiseur


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, ["--mission", "acme", *args])
    activer_mission(None)
    return res.exit_code, res.output


def _client(tmp_path: Path, projet_acme: Path) -> TestClient:
    cas = [
        {
            "id": f"dupont-{i:03d}",
            "suite": "s",
            "question": f"Le dossier Dupont {i} ?",
            "reference": "Oui",
            "metrics": ["relevance"],
        }
        for i in range(3)
    ]
    src = tmp_path / "j.jsonl"
    src.write_text("".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8")
    assert _invoque("dataset", "import", str(src), "--name", "clients")[0] == 0
    code, out = _invoque("run", "mock:echo", "-d", "clients", "--judge", "mock:juge")
    assert code in (0, 1), out
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    from evalab.api.app import create_app

    activer("acme")
    return TestClient(create_app(load_config(None)), base_url="http://localhost")


def _post(client: TestClient, avec_run: bool) -> tuple[int, str, dict]:
    run = client.get("/api/runs").json()[0]["id"]
    item = client.get(f"/api/runs/{run}/review-queue").json()[0]
    corps = {
        "case_id": item["case"]["id"],
        "response": item["response"],
        "metric": "relevance",
        "value": 1,
        "reviewer": "moi",
        "note": "",
        "sampling": item["sampling"],
    }
    if avec_run:
        corps["run"] = run
    r = client.post("/api/reviews", json=corps)
    return r.status_code, r.text, corps


def test_relecture_comme_le_tableau_de_bord(projet_acme: Path, tmp_path: Path) -> None:
    try:
        client = _client(tmp_path, projet_acme)
        code, texte, corps = _post(client, avec_run=False)
    finally:
        activer_mission(None)
    assert code == 201, (code, texte, corps)


def test_relecture_avec_run(projet_acme: Path, tmp_path: Path) -> None:
    try:
        client = _client(tmp_path, projet_acme)
        code, texte, corps = _post(client, avec_run=True)
    finally:
        activer_mission(None)
    assert code == 201, (code, texte, corps)


def test_jeton_tel_stable_pour_mission_existante(tmp_path: Path) -> None:
    table = tmp_path / "pseudonymes.json"
    # Clé produite avant le diff pour « +44 (0)20 7946 0958 » : "+" + chiffres = +4402079460958
    table.write_text(json.dumps({"TEL:+4402079460958": "[TEL-1]"}), encoding="utf-8")
    p = Pseudonymiseur(table)
    sortie = p.texte("Appelez le +44 (0)20 7946 0958.")
    assert "[TEL-1]" in sortie, sortie


def _cp(cassette: Path) -> CachedProvider:
    return CachedProvider(MockProvider(COMPORTEMENTS["echo"]), cassette, CacheMode.AUTO, "mock:echo")


def _tronquee(tmp_path: Path) -> Path:
    cassette = tmp_path / "c.jsonl"
    _cp(cassette).generate(ChatRequest(model="m", system="s", user="Q1"))
    with cassette.open("a", encoding="utf-8") as f:
        f.write('{"key": "tronq')
    return cassette


def test_ouverture_cassette_tronquee(tmp_path: Path) -> None:
    _cp(_tronquee(tmp_path))  # JSONDecodeError ?


def test_ajout_apres_ligne_tronquee_perdu(tmp_path: Path) -> None:
    cassette = _tronquee(tmp_path)
    p = _cp(tmp_path / "vide.jsonl")  # contourne la lecture stricte de __init__
    p._cassette = cassette
    p.generate(ChatRequest(model="m", system="s", user="Q2"))
    assert len(_lignes(cassette)) == 2, cassette.read_text(encoding="utf-8")


def test_mission_creee_avec_4000_jours_reste_utilisable(projet_acme: Path) -> None:
    res = CliRunner().invoke(app, ["mission", "init", "longue", "--conservation-jours", "4000"])
    assert res.exit_code == 0, res.output
    res = CliRunner().invoke(app, ["--mission", "longue", "dataset", "stats"])
    activer_mission(None)
    assert res.exit_code == 0, (res.exit_code, res.output)
