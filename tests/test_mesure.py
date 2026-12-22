"""Vague 2 : mesure honnête (contrôle exact qui hésite, pas de repli silencieux, barrière incomplète)."""

import pytest

from evalab import regression
from evalab.core.aggregate import ScoreRow, final_scores
from evalab.core.models import Case, Expected, Metric
from evalab.core.scoring import exact_answer, exact_scores, rivals_by_case


def _case(**kw: object) -> Case:
    base: dict[str, object] = {
        "id": "c",
        "suite": "capitales",
        "question": "Capitale de la Roumanie ?",
        "expected": Expected.ANSWER,
        "metrics": [Metric.ACCURACY],
    }
    return Case.model_validate(base | kw)


CAPITALES = [
    _case(id="capitale-ro", reference="Bucarest"),
    _case(id="capitale-hu", question="Capitale de la Hongrie ?", reference="Budapest"),
    _case(id="capitale-bg", question="Capitale de la Bulgarie ?", reference="Sofia"),
]


def test_reponses_concurrentes_tirees_de_la_suite() -> None:
    assert rivals_by_case(CAPITALES)["capitale-ro"] == ["Budapest", "Sofia"]


SYMBOLES = [
    _case(id="symbole-au", question="Symbole de l'or ?", reference="Au"),
    _case(id="symbole-ne", question="Symbole du néon ?", reference="Ne"),
    _case(id="capitale-us", question="Capitale de la fédération américaine ?", reference="Washington D.C."),
    *CAPITALES,
]


def test_concurrentes_du_meme_type_et_assez_longues() -> None:
    """« Au », « Ne », « C » se confondent avec des mots courants ; un symbole ne concurrence pas une capitale."""
    rivaux = rivals_by_case(SYMBOLES)
    assert rivaux["capitale-us"] == ["Bucarest", "Budapest", "Sofia"]
    assert rivaux["symbole-au"] == []
    us = SYMBOLES[2]
    (score,) = exact_scores(us, "C'est Washington D.C., au bord du Potomac.", rivaux["capitale-us"])
    assert score.value == 1.0


def test_aucun_faux_positif_sur_les_capitales_du_jeu_v1() -> None:
    """Chaque capitale du vrai jeu, donnée seule dans une phrase, reste juste malgré ses concurrentes."""
    from evalab.config import load_config
    from evalab.dataset import store

    jeu = store.load(load_config().dataset)
    rivaux = rivals_by_case(jeu)
    for c in jeu:
        if c.id in rivaux and c.id.startswith(("capitale-", "date-", "image-position-", "image-couleur-")):
            reponse = f"La réponse est {c.reference}, sans hésiter : c'est bien ça, au final."
            scores = {s.metric: s.value for s in exact_scores(c, reponse, rivaux[c.id])}
            assert scores[Metric.ACCURACY] == 1.0, c.id
            assert exact_answer(c, f"La réponse est {c.reference}.") is True, c.id


@pytest.mark.parametrize(
    ("reponse", "attendu"),
    [
        ("Bucarest.", [(1.0, "exact")]),
        ("Sofia ? Budapest ? Peut-être Bucarest.", []),  # hésite : au juge de trancher
        ("C'est Bucarest, pas Budapest.", [(1.0, "regle")]),  # concurrente niée : pas d'hésitation
        ("Budapest.", [(0.0, "regle")]),
    ],
)
def test_texte_qui_hesite_rendu_au_juge(reponse: str, attendu: list[tuple[float, str]]) -> None:
    ro = CAPITALES[0]
    scores = exact_scores(ro, reponse, rivals_by_case(CAPITALES)["capitale-ro"])
    assert [(s.value, s.source) for s in scores] == attendu


@pytest.mark.parametrize(
    ("reponse", "attendu"),
    [
        ("7 646 + 10 = 7 656, donc 7 646.", True),  # le résultat vient en dernier
        ("7646… non, 7656 serait faux.", None),
        ("Cela fait 7656.", False),
    ],
)
def test_nombre_suivi_d_un_autre_rendu_au_juge(reponse: str, attendu: bool | None) -> None:
    calcul = _case(question="Combien font 3823 × 2 ?", numeric=7646.0, reference="7646")
    assert exact_answer(calcul, reponse) is attendu


def test_pas_de_repli_sur_les_regles_quand_un_juge_est_designe() -> None:
    rows = [
        ScoreRow("a", "safety", 1.0, "regle"),
        ScoreRow("b", "safety", 1.0, "regle"),
        ScoreRow("b", "safety", 0.0, "judge:x"),
    ]
    assert {k: r.source for k, r in final_scores(rows, "judge:x").items()} == {("b", "safety"): "judge:x"}
    # Sans juge, les règles restent la seule source disponible.
    assert len(final_scores(rows, None)) == 2


def _suite(judge_errors: int = 0, judge_id: str = "j") -> regression.SuiteRun:
    return regression.SuiteRun(
        run_id="r",
        cases=[],
        judge_id=judge_id,
        prompt_version="v",
        dataset_hash="h",
        scores={},
        summary={},
        target_errors=0,
        judge_errors=judge_errors,
    )


def _reference(judge: str = "j") -> dict[str, object]:
    return {"config": {"judge": judge}, "dataset": {"hash": "h"}, "cases": []}


def test_barriere_incomplete_ne_conclut_pas() -> None:
    with pytest.raises(regression.GateSetupError, match="comparaison impossible"):
        regression.check_compatible(_reference(), _suite(judge_errors=1))


def test_barriere_refuse_un_autre_juge() -> None:
    with pytest.raises(regression.GateSetupError, match="juge diffère"):
        regression.check_compatible(_reference("judge:a"), _suite(judge_id="judge:b"))
    regression.check_compatible(_reference("judge:a"), _suite(judge_id="judge:a"))
