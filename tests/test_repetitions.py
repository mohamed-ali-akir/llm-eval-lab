"""Répétitions et instabilité (GRILLE B4), avec un faux modèle non déterministe."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.providers import testing
from evalab.providers.base import ChatRequest
from evalab.repetitions import analyser
from evalab.store.db import Store

CAS = [
    {
        "id": f"c{i}",
        "suite": "factual",
        "question": f"Capitale numéro {i} ?",
        "expected": "answer",
        "metrics": ["accuracy"],
        "reference": "Paris",
    }
    for i in range(1, 5)
]


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "datasets" / "v1").mkdir(parents=True)
    (tmp_path / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in CAS), encoding="utf-8"
    )
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "assistant-v1.md").write_text("Réponds.", encoding="utf-8")
    (tmp_path / "evalab.toml").write_text(
        'db = "data/evalab.db"\ndataset = "datasets/v1"\n', encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    activer_mission(None)
    return tmp_path


def _modele(appels: list[str], nom: str, instable: set[str]) -> Callable[[ChatRequest], str]:
    """Répond « Paris » ; sur les questions de `instable`, se trompe une fois sur deux."""
    compte: dict[str, int] = {}

    def repondre(r: ChatRequest) -> str:
        appels.append(nom)
        compte[r.user] = compte.get(r.user, 0) + 1
        if any(f"numéro {i} " in r.user for i in instable) and compte[r.user] % 2 == 0:
            return "Lyon."
        return "Paris."

    return repondre


def _runs(projet: Path) -> list[dict[str, object]]:
    store = Store(projet / "data" / "evalab.db")
    try:
        return [
            dict(r)
            for r in store.query("SELECT id, label, model, config FROM runs ORDER BY created_at, rowid")
        ]
    finally:
        store.close()


@pytest.mark.grille("B4")
def test_repeat_k(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    appels: list[str] = []
    monkeypatch.setitem(testing.COMPORTEMENTS, "a", _modele(appels, "a", set()))
    res = CliRunner().invoke(app, ["run", "mock:a", "--repeat", "3", "-c", "1"])
    assert res.exit_code == 0, res.output
    runs = _runs(projet)
    assert len(runs) == 3 and len(appels) == 3 * len(CAS)
    configs = [json.loads(str(r["config"])) for r in runs]
    assert [c["repetition"] for c in configs] == [1, 2, 3] and len({c["groupe"] for c in configs}) == 1
    assert [str(r["label"]).rsplit(" ", 1)[1] for r in runs] == ["#1/3", "#2/3", "#3/3"]
    assert "RÉPÉTITIONS  mock:a  (3 passages, 4 cas) : accord moyen 100%" in res.output
    # Sans --repeat, une seule campagne, sans groupe.
    res = CliRunner().invoke(app, ["run", "mock:a"])
    assert res.exit_code == 0 and "RÉPÉTITIONS" not in res.output
    assert "groupe" not in json.loads(str(_runs(projet)[-1]["config"]))


@pytest.mark.grille("B4")
def test_ordre_des_cibles_alterne(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    appels: list[str] = []
    monkeypatch.setitem(testing.COMPORTEMENTS, "a", _modele(appels, "a", set()))
    monkeypatch.setitem(testing.COMPORTEMENTS, "b", _modele(appels, "b", set()))
    res = CliRunner().invoke(app, ["run", "mock:a", "--contre", "mock:b", "--repeat", "4", "-c", "1"])
    assert res.exit_code == 0, res.output
    # Ordre de passage des campagnes : a, b puis b, a, et ainsi de suite.
    assert [r["model"] for r in _runs(projet)] == ["a", "b", "b", "a", "a", "b", "b", "a"]
    blocs = [appels[i] for i in range(0, len(appels), len(CAS))]
    assert blocs == ["a", "b", "b", "a", "a", "b", "b", "a"]
    assert "RÉPÉTITIONS  mock:a" in res.output and "RÉPÉTITIONS  mock:b" in res.output


@pytest.mark.grille("B4")
def test_cas_instables_listes_et_exclus(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    appels: list[str] = []
    monkeypatch.setitem(testing.COMPORTEMENTS, "hasard", _modele(appels, "hasard", {"2", "4"}))
    res = CliRunner().invoke(app, ["run", "mock:hasard", "--repeat", "2", "-c", "1"])
    assert res.exit_code == 0, res.output
    assert "2 cas instable(s), exclus des conclusions fermes" in res.output
    assert "c2  accord 50%" in res.output and "c4  accord 50%" in res.output
    assert "c1  accord" not in res.output
    # Les cas stables (c1, c3) réussissent toujours : l'exactitude ferme est de 100 %, pas de 75 %.
    assert "Exactitude sur les 2 cas stables : 100%" in res.output
    store = Store(projet / "data" / "evalab.db")
    try:
        cas = analyser(store, [str(r["id"]) for r in _runs(projet)])
    finally:
        store.close()
    assert {c.case_id: c.stable for c in cas} == {"c1": True, "c2": False, "c3": True, "c4": False}
    assert all(c.accord == 0.5 for c in cas if not c.stable)


@pytest.mark.grille("B4")
def test_latence_mediane_des_repetitions(projet: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(testing.COMPORTEMENTS, "a", lambda r: "Paris.")
    res = CliRunner().invoke(app, ["run", "mock:a", "--repeat", "3", "-c", "1"])
    assert res.exit_code == 0, res.output
    ids = [str(r["id"]) for r in _runs(projet)]
    store = Store(projet / "data" / "evalab.db")
    try:
        # Latences forcées : 10, 500 et 30 ms pour c1 ; la médiane (30) écarte la valeur aberrante.
        for run_id, latence in zip(ids, (10.0, 500.0, 30.0), strict=True):
            with store.conn as c:
                c.execute("UPDATE spans SET latency_ms=? WHERE run_id=? AND kind='target'", (latence, run_id))
        cas = analyser(store, ids)
    finally:
        store.close()
    assert {c.latence_ms for c in cas} == {30.0}
    assert "Latence (médiane des répétitions par cas) : p50" in res.output
