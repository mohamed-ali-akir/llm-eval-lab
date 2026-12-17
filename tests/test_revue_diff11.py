"""Effets de bord du onzième tour, trouvés par la relecture neuve du diff et gelés : un cas ajouté au jeu
n'empêche plus de relire les autres (CLI et tableau de bord) ; un verdict posé sur une réponse qui contient
une balise est rattaché même si un nom a été ajouté à noms.txt après la campagne."""

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import EspaceMission, activer_mission, load_config


def _invoque(*args: str, entree: str | None = None) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args), input=entree)
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), f"trace : {res.exception!r}"
    return res.exit_code, res.output


def _juge(monkeypatch: pytest.MonkeyPatch) -> None:
    from evalab.providers import testing

    monkeypatch.setitem(testing.COMPORTEMENTS, "juge", lambda r: '{"raisonnement": "ok", "relevance": 1}')


def _cas(i: int, question: str | None = None) -> dict[str, object]:
    return {
        "id": f"c{i}",
        "suite": "s",
        "question": question or f"Q{i} ?",
        "expected": "answer",
        "reference": "R",
        "metrics": ["relevance"],
    }


def _jeu_projet(projet: Path, cas: list[dict[str, object]]) -> None:
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cas), encoding="utf-8"
    )


def test_relecture_cli_permise_apres_ajout_d_un_cas(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le client ajoute une question au jeu : les cas déjà joués n'ont pas changé (empreinte par cas), leur
    relecture reste valable. Le diff refuse toute relecture de la campagne (code 2, sans --force)."""
    _jeu_projet(projet_acme, [_cas(0), _cas(1)])
    _juge(monkeypatch)
    assert _invoque("run", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1")[0] == 0
    _jeu_projet(projet_acme, [_cas(0), _cas(1), _cas(2)])  # c0 et c1 inchangés
    code, sortie = _invoque("review", "last", "-n", "1", entree="1\n\n")
    assert code == 0, sortie


def test_file_de_relecture_api_apres_ajout_d_un_cas(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Même cas côté tableau de bord : la file de relecture d'une campagne répond 409 dès qu'un cas est ajouté."""
    from evalab.api.app import create_app

    _jeu_projet(projet_acme, [_cas(0), _cas(1)])
    _juge(monkeypatch)
    assert _invoque("run", "mock:echo", "--judge", "mock:juge", "--prompt", "assistant-v1")[0] == 0
    _jeu_projet(projet_acme, [_cas(0), _cas(1), _cas(2)])
    client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
    reponse = client.get("/api/runs/last/review-queue")
    assert reponse.status_code == 200, reponse.text


def test_relecture_tableau_de_bord_reponse_avec_balise(
    projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Réponse « <a title="Zorglub">… », nom ajouté à noms.txt après la campagne. La file (JSON, filtré
    désormais sans balisage) montre « [NOM-1] » dans la balise ; le POST renvoie ce texte affiché, mais
    add_review le compare à livrable(réponse) avec balisage (nom gardé dans la balise) : 404 au lieu de 201."""
    from aide_mission import importe

    from evalab.api.app import create_app
    from evalab.mission import charger_mission

    importe(tmp_path, "faq", [_cas(0, question='Voir <a title="Zorglub">la fiche</a> ?')])
    _juge(monkeypatch)
    code, sortie = _invoque(
        "--mission",
        "acme",
        "run",
        "mock:echo",
        "-d",
        "faq",
        "--judge",
        "mock:juge",
        "--prompt",
        "assistant-v1",
    )
    assert code == 0, sortie
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Zorglub\n", encoding="utf-8")
    with sqlite3.connect(tmp_path / "missions" / "acme" / "evalab.db") as base:
        rid = str(base.execute("SELECT id FROM runs").fetchone()[0])
    m = charger_mission("acme")
    activer_mission(EspaceMission(m.nom, m.db, m.cassettes, m.jeux, m.baselines, m.exports, m.langue))
    try:
        client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
        file = client.get(f"/api/runs/{rid}/review-queue")
        assert file.status_code == 200, file.text
        item = file.json()[0]
        reponse = client.post(
            "/api/reviews",
            json={
                "case_id": item["case"]["id"],
                "response": item["response"],
                "metric": "relevance",
                "value": 1,
                "reviewer": "x",
                "run": rid,
            },
        )
    finally:
        activer_mission(None)
    assert reponse.status_code == 201, reponse.text
