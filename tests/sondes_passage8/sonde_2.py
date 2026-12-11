"""Sonde 2 : la mesure d'injection d'un juge SANS exemples est citée pour un juge AVEC exemples (few-shot).

audit_report._ligne_injection promet : « Une mesure ne vaut que pour le même modèle et la même grille
(identifiant de juge identique) ». judge_id dit que l'identité d'un juge = modèle + grille + exemples + mode.
Or le test `juge.startswith(mesure.juge + "+")` accepte « +fewshot… » : un juge qui lit d'autres exemples
(autre prompt, autre comportement face aux pièges) hérite du taux publié. L'étalonnage, lui, exige l'égalité.
"""

from pathlib import Path

from evalab import etalonnage
from evalab.audit_report import rapport_audit
from evalab.core.judge import JudgeExample, judge_id
from evalab.core.models import Case, Expected, Metric
from evalab.juge_injection import Mesure
from evalab.store.db import Store


def test_mesure_injection_transposee_a_un_juge_fewshot(tmp_path: Path) -> None:
    sans = judge_id("ollama:qwen3:8b", [])
    avec = judge_id("ollama:qwen3:8b", [JudgeExample("q", "r", {"accuracy": 1.0}, "n")])
    assert sans != avec and "+fewshot" in avec  # deux configurations de juge distinctes
    mesure = Mesure(sans, "2026-12-01", 20, [], [])
    etal = etalonnage.Etalonnage(
        sans, "a" * 64, "2026-12-01", {"accuracy": etalonnage.Groupe(30, 1.0, 1.0, 0)}
    )
    assert not etal.vaut_pour(avec)  # l'étalonnage refuse la transposition
    cas = [Case(id="c0", suite="s", question="q", expected=Expected.ANSWER, metrics=[Metric.ACCURACY])]
    store = Store(tmp_path / "r.db")
    try:
        rid = store.create_run(
            label="a",
            provider="gemini",
            model="gemini-3.5-flash",
            prompt_id="p",
            prompt_version="v",
            dataset="d",
            dataset_hash="h",
            judge=avec,
            git_sha=None,
            config={},
        )
        store.save_result(rid, "c0", "ok", "r", None)
        store.save_score(rid, "c0", "accuracy", 1.0, avec, "")
        store.finish_run(rid)
        html = rapport_audit(store, rid, cas, genere_le="2026-12-11", injection=mesure, etalonnage=etal)
    finally:
        store.close()
    # FAILLE : le taux mesuré sur un autre juge (sans exemples) est publié pour celui-ci.
    assert "0/20 réponses piégées acceptées" in html
    assert "non mesurée pour ce juge" not in html
