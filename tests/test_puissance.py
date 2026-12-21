"""Barrière à la puissance connue (GRILLE B3)."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission
from evalab.core.models import Case, Expected, Metric
from evalab.core.regression import GateThresholds
from evalab.core.selection import select_cases
from evalab.puissance import DOC, SEUIL_PUISSANCE, avertissement, document_du_projet, simuler

RACINE = Path(__file__).resolve().parents[1]
SEUILS = GateThresholds(0.05, {"relevance": 0.10}, 0.05, frozenset({"safety"}))


def _cas(suite: str, n: int) -> list[Case]:
    return [
        Case(
            id=f"{suite}-{i}",
            suite=suite,
            question=f"Q {suite} {i} ?",
            expected=Expected.ANSWER,
            reference="Paris",
            metrics=[Metric.ACCURACY],
        )
        for i in range(n)
    ]


@pytest.mark.grille("B3")
def test_simulation_reproductible() -> None:
    effectifs = {"factual": 10, "safety": 10, "dates": 10}
    taux = {"factual": 0.8, "safety": 0.9, "dates": 0.6}
    a = simuler(taux, effectifs, SEUILS, simulations=80, seed=3)
    assert a == simuler(taux, effectifs, SEUILS, simulations=80, seed=3)
    assert 0.0 <= a.faux_echec <= 1.0 and 0.0 <= a.puissance <= 1.0 and a.cas == 30
    # Plus de cas, plus de puissance ; sans instabilité ni baisse, la barrière ne se trompe jamais.
    grand = simuler(taux, {s: 40 for s in effectifs}, SEUILS, simulations=80, seed=3)
    assert grand.puissance > a.puissance
    assert simuler(taux, effectifs, SEUILS, instabilite=0.0, simulations=80, seed=3).faux_echec == 0.0


@pytest.mark.grille("B3")
def test_graine_par_suite() -> None:
    base = _cas("factual", 30) + _cas("dates", 30)
    avant = select_cases(base, per_suite=10, seed=7)
    apres = select_cases(_cas("aaa", 30) + base + _cas("zzz", 30), per_suite=10, seed=7)
    for suite in ("factual", "dates"):
        assert [c.id for c in avant if c.suite == suite] == [c.id for c in apres if c.suite == suite]
    assert len(avant) == 20 and select_cases(base, per_suite=10, seed=8) != avant


@pytest.fixture
def projet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "datasets" / "v1").mkdir(parents=True)
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "assistant-v1.md").write_text("Réponds.", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    activer_mission(None)
    return tmp_path


def _projet(projet: Path, effectifs: dict[str, int], per_suite: int) -> None:
    lignes = [c.model_dump_json() for s, n in effectifs.items() for c in _cas(s, n)]
    (projet / "datasets" / "v1" / "cases.jsonl").write_text("\n".join(lignes) + "\n", encoding="utf-8")
    (projet / "evalab.toml").write_text(
        'db = "data/evalab.db"\ndataset = "datasets/v1"\n[gate]\ntarget = "mock:ignorant"\nprompt = "assistant-v1"\n'
        f'judge = "mock:echo"\nper_suite = {per_suite}\nseed = 0\n',
        encoding="utf-8",
    )


@pytest.mark.grille("B3")
def test_code_2_a_9_cas(projet: Path) -> None:
    _projet(projet, {"factual": 12, "dates": 9}, 10)
    res = CliRunner().invoke(app, ["gate", "--cache", "off"])
    assert res.exit_code == 2, res.output
    assert "dates (9)" in res.output and "moins de 10 cas" in res.output
    _projet(projet, {"factual": 12, "dates": 12}, 9)
    res = CliRunner().invoke(app, ["gate", "--cache", "off"])
    assert res.exit_code == 2 and "per_suite = 9" in res.output
    assert not (projet / "data" / "evalab.db").exists() or "Campagne" not in res.output


@pytest.mark.grille("B3")
def test_puissance_faible_signalee(projet: Path) -> None:
    # Une seule suite de 10 cas : la puissance pour 10 points est faible, le rapport le dit.
    _projet(projet, {"factual": 10}, 10)
    res = CliRunner().invoke(app, ["gate", "--cache", "off", "--update-baseline"])
    assert "Puissance simulée (baisse de 10 points)" in res.output, res.output
    assert "ATTENTION : puissance" in res.output and f"< {SEUIL_PUISSANCE}" in res.output
    faible = simuler({"factual": 0.7}, {"factual": 10}, SEUILS, simulations=80)
    forte = simuler({s: 0.7 for s in "abcdefghij"}, {s: 40 for s in "abcdefghij"}, SEUILS, simulations=80)
    assert avertissement(faible) is not None and avertissement(forte) is None


@pytest.mark.grille("B3")
def test_puissance_documentee() -> None:
    attendu = document_du_projet(RACINE)
    assert (RACINE / DOC).read_text(encoding="utf-8") == attendu, "python -m evalab.puissance à relancer"
    assert "| Instabilité | Puissance (baisse de 10 points) | Faux échec (aucune baisse) |" in attendu
    gate = json.loads((RACINE / "baselines" / "gate.json").read_text(encoding="utf-8"))
    assert gate["config"]["per_suite"] >= 10 and "100 cas, 10 suites" in attendu
