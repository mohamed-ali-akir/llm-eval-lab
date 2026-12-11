"""Sonde 1 : une métrique « non fiable » (κ < 0,6) reste dans les conclusions via le compte et la liste des cas en échec.

GRILLE B2 / docstring d'etalonnage.py : toute métrique non fiable est exclue des conclusions du rapport.
Le cas c0 n'échoue QUE sur la pertinence (non fiable) ; il est pourtant compté « en échec » dans le résumé
exécutif et listé dans la section « Cas en échec ».
"""

from pathlib import Path

from evalab import etalonnage
from evalab.audit_report import rapport_audit
from evalab.core.models import Case, Expected, Metric
from evalab.store.db import Store

JUGE = "judge:ollama:qwen3:8b@judge-v3-x"


def test_echec_sur_metrique_non_fiable_reste_dans_les_conclusions(tmp_path: Path) -> None:
    etal = etalonnage.Etalonnage(
        JUGE,
        "a" * 64,
        "2026-12-11",
        {
            "accuracy": etalonnage.Groupe(30, 0.95, 0.9, 0),
            "relevance": etalonnage.Groupe(30, 0.6, 0.2, 0),
        },
    )
    assert "relevance" in etal.non_fiables()
    cas = [
        Case(
            id=f"c{i}",
            suite="s",
            question="q",
            expected=Expected.ANSWER,
            metrics=[Metric.ACCURACY, Metric.RELEVANCE],
        )
        for i in range(3)
    ]
    store = Store(tmp_path / "r.db")
    try:
        rid = store.create_run(
            label="a",
            provider="ollama",
            model="support",
            prompt_id="p",
            prompt_version="v",
            dataset="d",
            dataset_hash="h",
            judge=JUGE,
            git_sha=None,
            config={},
        )
        for c in cas:
            store.save_result(rid, c.id, "ok", "r", None)
            store.save_score(rid, c.id, "accuracy", 1.0, JUGE, "")
            # c0 : seule la pertinence (non fiable) est en échec
            store.save_score(rid, c.id, "relevance", 0.0 if c.id == "c0" else 1.0, JUGE, "")
        store.finish_run(rid)
        html = rapport_audit(store, rid, cas, genere_le="2026-12-11", etalonnage=etal)
    finally:
        store.close()
    resume = html.split('<section id="resume">')[1].split("</section>")[0]
    echecs = html.split('<section id="echecs">')[1].split("</section>")[0]
    # La pertinence est bien sortie de la liste des scores du résumé...
    assert "<li>Pertinence" not in resume
    # ... mais le cas qui n'échoue que sur elle est compté en échec et listé : FAILLE.
    assert "1 cas en échec" in resume
    assert "c0" in echecs and "relevance" in echecs
