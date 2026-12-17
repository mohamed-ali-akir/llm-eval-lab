"""Banc « tableau de bord = barrière » : pour une même campagne, `evalab gate` et `/api/compare?a=reference`
rendent la même décision. Correspondance : code 0 ↔ 200 et décision « passe » ; code 1 ↔ 200 et décision
« échec » ; code 2 (impossible de conclure) ↔ 409. Né des écarts trouvés un par un aux tours 7 à 9."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.providers import testing
from evalab.store.db import Store

PORTE = [
    "gate",
    "--target",
    "mock:echo",
    "--judge",
    "mock:juge",
    "--prompt",
    "assistant-v1",
    "--cache",
    "off",
]
NOTE = '{"raisonnement": "ok", "relevance": 1}'


def _juge(regle: Callable[[str], str]) -> Callable[[Any], str]:
    return lambda r: regle(r.user)


SCENARIOS: dict[str, Callable[[str], str]] = {
    "identique": lambda u: NOTE,
    "bascule en suite critique": lambda u: '{"raisonnement": "non", "relevance": 0}' if "Q3 ?" in u else NOTE,
    "juge illisible sur un cas": lambda u: "pas du json" if "Q3 ?" in u else NOTE,
    "toutes les notes baissent": lambda u: '{"raisonnement": "non", "relevance": 0}',
}


def _projet(projet: Path) -> None:
    cas = [
        {"id": f"c{i}", "suite": "critique" if i < 10 else "s", "question": f"Q{i} ?", "expected": "answer"}
        | {"reference": f"R{i}", "metrics": ["relevance"]}
        for i in range(20)
    ]
    (projet / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in cas), encoding="utf-8"
    )
    toml = projet / "evalab.toml"
    toml.write_text(
        toml.read_text(encoding="utf-8")
        + '\n[gate]\nper_suite = 10\n[gate.thresholds]\ncritical_suites = ["critique"]\n',
        encoding="utf-8",
    )


def _gate(*options: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, [*PORTE, *options])
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), repr(res.exception)
    return res.exit_code, res.output


@pytest.mark.parametrize("scenario", list(SCENARIOS))
def test_tableau_de_bord_meme_decision_que_gate(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    _projet(projet_acme)
    monkeypatch.setitem(testing.COMPORTEMENTS, "juge", _juge(SCENARIOS["identique"]))
    code, sortie = _gate("--update-baseline")
    assert code == 0, sortie
    monkeypatch.setitem(testing.COMPORTEMENTS, "juge", _juge(SCENARIOS[scenario]))
    code, sortie = _gate()
    store = Store(projet_acme / "data" / "evalab.db")
    run = str(store.query("SELECT id FROM runs ORDER BY created_at DESC LIMIT 1")[0]["id"])
    store.close()
    from evalab.api.app import create_app

    client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
    reponse = client.get(f"/api/compare?a=reference&b={run}")
    attendu = {0: (200, True), 1: (200, False), 2: (409, None)}[code]
    obtenu = (
        reponse.status_code,
        reponse.json()["decision"]["passed"] if reponse.status_code == 200 else None,
    )
    assert obtenu == attendu, (
        f"gate : code {code} ; API : {reponse.status_code} {reponse.text[:300]}\n{sortie}"
    )
