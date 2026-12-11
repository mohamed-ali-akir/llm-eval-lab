"""Sonde 4 : l'avertissement « juge et cible de la même famille » ne voit pas deux modèles Claude.

GRILLE B2 exige un avertissement si le juge et la cible sont de la même famille. etalonnage.famille lit la
famille sur le nom du modèle seulement ; le fournisseur `claude:` (Claude CLI) prend des alias « sonnet »,
« haiku », « opus » : juge claude:sonnet et cible claude:haiku (ou openai:anthropic/claude-…) ne sont jamais
reconnus comme une même famille.
"""

from pathlib import Path

from evalab import etalonnage
from evalab.audit_report import rapport_audit
from evalab.core.judge import judge_id
from evalab.core.models import Case, Expected, Metric
from evalab.store.db import Store


def test_famille_claude_non_detectee(tmp_path: Path) -> None:
    juge = judge_id("claude:sonnet", [])
    assert etalonnage.meme_famille("claude:haiku", juge) is None
    assert etalonnage.meme_famille("openai:anthropic/claude-3.5-sonnet", juge) is None
    cas = [Case(id="c0", suite="s", question="q", expected=Expected.ANSWER, metrics=[Metric.ACCURACY])]
    store = Store(tmp_path / "r.db")
    try:
        rid = store.create_run(
            label="a",
            provider="claude",
            model="haiku",
            prompt_id="p",
            prompt_version="v",
            dataset="d",
            dataset_hash="h",
            judge=juge,
            git_sha=None,
            config={},
        )
        store.save_result(rid, "c0", "ok", "r", None)
        store.save_score(rid, "c0", "accuracy", 1.0, juge, "")
        store.finish_run(rid)
        html = rapport_audit(store, rid, cas, genere_le="2026-12-11")
    finally:
        store.close()
    assert "même famille" not in html  # FAILLE : aucun avertissement, Claude note Claude
