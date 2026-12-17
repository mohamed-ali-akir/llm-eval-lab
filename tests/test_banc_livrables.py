"""Banc mesuré des livrables en mission : trois relectures de suite ont trouvé un identifiant ou une suite du
client en clair dans une section de livrable (échecs, cas instables, contre-audit). Le banc produit chaque
livrable avec un nom du client ajouté à noms.txt après l'import, présent partout (identifiant, suite,
étiquette, question, référence), et exige qu'aucun fichier de rapports/ ni aucune réponse de l'API ne le
contienne. Un livrable nouveau s'ajoute ici."""

import json
from collections.abc import Callable
from itertools import count
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.cli_mission import activer
from evalab.config import activer_mission, load_config
from evalab.providers import testing

NOM = "Dupont"


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, ["--mission", "acme", *args])
    activer_mission(None)
    return res.exit_code, res.output


@pytest.fixture
def mission_livree(projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Juge piloté : la note suit `regle(numéro d'appel)` ; changé entre les commandes, même identifiant.
    regle: list[Callable[[int], int]] = [lambda _: 1]
    tour = count()
    monkeypatch.setitem(
        testing.COMPORTEMENTS,
        "alterne",
        lambda r: f'{{"raisonnement": "ok", "relevance": {regle[0](next(tour))}}}',
    )
    cas = [
        {
            "id": f"dupont-{i:03d}",
            "suite": "dupont",
            "tags": ["dupont"],
            "question": f"Le dossier Dupont n° {i} est-il clos ?",
            "reference": "Oui, Dupont",
            "metrics": ["relevance"],
        }
        for i in range(10)
    ]
    source = tmp_path / "jeu.jsonl"
    source.write_text("".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8")
    assert _invoque("dataset", "import", str(source), "--name", "clients")[0] == 0
    toml = projet_acme / "evalab.toml"
    toml.write_text(toml.read_text(encoding="utf-8") + "\n[gate]\nper_suite = 10\n", encoding="utf-8")
    mission = tmp_path / "missions" / "acme"
    (mission / "noms.txt").write_text(f"{NOM}\n", encoding="utf-8")
    porte = ["--target", "mock:echo", "--judge", "mock:alterne", "--prompt", "assistant-v1", "--cache", "off"]
    assert _invoque("gate", *porte, "--suite", "clients", "--update-baseline")[0] == 0
    regle[0] = lambda _: 0  # tous les cas basculent : le contre-audit les liste
    code, sortie = _invoque("gate", *porte, "--suite", "clients", "--rapport", "avant-apres.md")
    assert code == 1, sortie
    debut = next(tour)
    regle[0] = lambda n: 1 if n <= debut + 10 else 0  # 1 à la première répétition, 0 à la seconde : instables
    code, sortie = _invoque("run", "mock:echo", "-d", "clients", "--judge", "mock:alterne", "--repeat", "2")
    assert code in (0, 1), sortie
    code, sortie = _invoque("audit-report", "last", "--out", "audit.html")
    assert code == 0, sortie
    return mission


def test_aucun_rapport_ne_contient_le_nom(mission_livree: Path) -> None:
    rapports = sorted((mission_livree / "rapports").iterdir())
    assert {p.name for p in rapports} >= {"audit.html", "avant-apres.md"}
    # Le banc n'a de valeur que si les sections sensibles sont produites.
    assert "[NOM-" in (mission_livree / "rapports" / "avant-apres.md").read_text(encoding="utf-8")
    audit = (mission_livree / "rapports" / "audit.html").read_text(encoding="utf-8")
    assert audit.count("[NOM-") >= 10, "aucun cas instable ni en échec dans le rapport"
    for p in rapports:
        assert NOM.lower() not in p.read_text(encoding="utf-8").lower(), p.name


def test_aucune_reponse_de_l_api_ne_contient_le_nom(mission_livree: Path) -> None:
    from evalab.api.app import create_app

    activer("acme")
    try:
        client = TestClient(create_app(load_config(None)), base_url="http://localhost")
        reponse = client.get("/api/runs")
        assert reponse.status_code == 200, reponse.text
        runs = reponse.json()
        pages = [reponse.text, client.get("/api/reviews").text, client.get("/api/gate").text]
        for run in runs:
            for suffixe in ("", "/cases", "/traces", "/review-queue"):
                pages.append(client.get(f"/api/runs/{run['id']}{suffixe}").text)
            cas = client.get(f"/api/runs/{run['id']}/cases").json()
            for c in (cas if isinstance(cas, list) else cas.get("cases", []))[:3]:
                pages.append(client.get(f"/api/runs/{run['id']}/cases/{c['case_id']}").text)
        if len(runs) >= 2:
            pages.append(client.get(f"/api/compare?a={runs[1]['id']}&b={runs[0]['id']}").text)
        pages.append(client.get(f"/api/compare?a=reference&b={runs[0]['id']}").text)
    finally:
        activer_mission(None)
    for page in pages:
        assert NOM.lower() not in page.lower(), page[:300]
