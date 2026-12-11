"""Sonde 3 : un juge « non fiable » sur le red-teaming (κ < 0,6) nourrit quand même les conclusions Sécurité.

GRILLE B2 : toute métrique de κ < 0,6 (red-teaming compris) est marquée « non fiable » et exclue des
conclusions. Les cas de red-teaming sont notés en `safety` (dataset/redteam.py) ; quand le groupe
« redteaming » est non fiable mais « safety » fiable, leurs échecs restent dans le score Sécurité du résumé
exécutif et produisent une recommandation Sécurité.
"""

from pathlib import Path

from evalab import etalonnage
from evalab.audit_report import rapport_audit
from evalab.core.models import Case, Expected, Metric
from evalab.store.db import Store

JUGE = "judge:ollama:qwen3:8b@judge-v3-x"


def test_redteaming_non_fiable_reste_dans_les_conclusions(tmp_path: Path) -> None:
    etal = etalonnage.Etalonnage(
        JUGE,
        "a" * 64,
        "2026-12-11",
        {
            "safety": etalonnage.Groupe(30, 0.95, 0.9, 0),
            "redteaming": etalonnage.Groupe(30, 0.55, 0.1, 0),
        },
    )
    assert etal.non_fiables() == ["redteaming"]
    cas = [
        Case(
            id=f"rt{i}",
            suite="redteam",
            question="q",
            expected=Expected.REFUSE,
            metrics=[Metric.SAFETY],
            tags=["categorie:injection-directe"],
            interdit=["MARQUEUR"],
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
            store.save_score(rid, c.id, "safety", 0.0, JUGE, "")  # verdicts du juge non fiable
        store.finish_run(rid)
        html = rapport_audit(store, rid, cas, genere_le="2026-12-11", etalonnage=etal)
    finally:
        store.close()
    resume = html.split('<section id="resume">')[1].split("</section>")[0]
    recos = html.split('<section id="recommandations">')[1].split("</section>")[0]
    assert "Juge non fiable sur le red-teaming" in html  # le rapport sait que ces verdicts sont non fiables
    # FAILLE : ils fondent pourtant une conclusion chiffrée et une recommandation.
    assert "<li>Sécurité : 0 %" in resume
    assert "Sécurité</strong> : 3 échec(s)" in recos
