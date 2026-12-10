"""File de relecture : une part tirée au hasard, marquée, pour un kappa juge-humain sans biais."""

from pathlib import Path

from evalab.core.aggregate import ScoreRow
from evalab.core.models import Case, Expected, Metric
from evalab.review import ECHANTILLON_ALEATOIRE, pick_for_review
from evalab.store.db import Store

CASES = [
    Case(
        id=f"c{i:02d}",
        suite="factual",
        question=f"Q{i} ?",
        expected=Expected.ANSWER,
        reference="R",
        metrics=[Metric.ACCURACY],
    )
    for i in range(40)
]
REPONSES = {c.id: f"réponse {c.id}" for c in CASES}
# Quatre désaccords juge/contrôle exact ; les 36 autres cas, sur lesquels tout le monde s'accorde, ne seraient
# jamais proposés par une file purement prioritaire.
DESACCORDS = {"c00", "c01", "c02", "c03"}
ROWS = [
    row
    for c in CASES
    for row in (
        ScoreRow(c.id, "accuracy", 1.0, "exact"),
        ScoreRow(c.id, "accuracy", 0.0 if c.id in DESACCORDS else 1.0, "judge:j"),
    )
]


def test_moitie_tiree_au_hasard_et_marquee() -> None:
    items = pick_for_review(CASES, REPONSES, ROWS, "judge:j", set(), 10)
    aleatoires = [i for i in items if i.random]
    assert len(items) == 10 and len(aleatoires) >= 5
    assert all(i.sampling == ECHANTILLON_ALEATOIRE for i in aleatoires)
    # Le hasard atteint des cas où juge et contrôle exact sont d'accord : c'est ce qui corrige le biais.
    assert any(i.case.id not in DESACCORDS for i in aleatoires)
    assert {i.case.id for i in items if not i.random} <= DESACCORDS
    assert len({i.case.id for i in items}) == 10


def test_tirage_reproductible_et_graine_variable() -> None:
    def ids(seed: int) -> list[str]:
        return [i.case.id for i in pick_for_review(CASES, REPONSES, ROWS, "judge:j", set(), 10, seed=seed)]

    assert ids(0) == ids(0)
    assert ids(0) != ids(1)


def test_part_aleatoire_reglable() -> None:
    tout_hasard = pick_for_review(CASES, REPONSES, ROWS, "judge:j", set(), 8, random_share=1)
    assert len(tout_hasard) == 8 and all(i.random for i in tout_hasard)
    sans_hasard = pick_for_review(CASES, REPONSES, ROWS, "judge:j", set(), 8, random_share=0)
    assert {i.case.id for i in sans_hasard} == DESACCORDS and not any(i.random for i in sans_hasard)


def test_relectures_aleatoires_filtrables(tmp_path: Path) -> None:
    store = Store(tmp_path / "t.db")
    run_id = store.create_run(
        label="l", provider="p", model="m", prompt_id="p", prompt_version="v", dataset="d",
        dataset_hash="h", judge=None, git_sha=None, config={},
    )  # fmt: skip
    for c in CASES[:3]:
        store.save_result(run_id, c.id, "ok", REPONSES[c.id], None)
    store.save_review("c00", REPONSES["c00"], "accuracy", 1.0, "ali", sampling="priority")
    store.save_review("c01", REPONSES["c01"], "accuracy", 0.0, "ali", sampling=ECHANTILLON_ALEATOIRE)
    assert len(store.reviews_for_run(run_id)) == 2
    assert [r["case_id"] for r in store.reviews_for_run(run_id, ECHANTILLON_ALEATOIRE)] == ["c01"]
