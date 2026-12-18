"""Comparaison appariée et barrière de régression : statistiques sur des cas construits à la main."""

import math

import pytest

from evalab.core.models import Metric
from evalab.core.regression import GateThresholds, compare, decide, passed
from evalab.core.stats import (
    binomial_cdf,
    holm_bonferroni,
    mcnemar_exact,
    mean_ci,
    paired_bootstrap_ci,
    wilson_ci,
)

ACC = Metric.ACCURACY.value
HAL = Metric.HALLUCINATION.value
SAF = Metric.SAFETY.value


def test_binomiale_exacte() -> None:
    assert binomial_cdf(0, 3) == pytest.approx(1 / 8)
    assert binomial_cdf(1, 3) == pytest.approx(4 / 8)
    assert binomial_cdf(3, 3) == pytest.approx(1.0)
    assert binomial_cdf(-1, 3) == 0.0


@pytest.mark.parametrize(
    ("gagnes", "perdus", "attendu"),
    [
        (0, 0, 1.0),  # aucune paire discordante : rien à tester
        (0, 5, 2 / 32),  # 5 bascules dans le même sens : 2 x (1/2)^5
        (0, 6, 2 / 64),
        (1, 6, 2 * 8 / 128),  # 2 x P(X <= 1), X ~ B(7, 1/2) = 2 x (1 + 7) / 128
        (3, 3, 1.0),  # autant dans chaque sens : p plafonnée à 1
    ],
)
def test_mcnemar_exact(gagnes: int, perdus: int, attendu: float) -> None:
    assert mcnemar_exact(gagnes, perdus) == pytest.approx(attendu)
    assert mcnemar_exact(perdus, gagnes) == pytest.approx(attendu)  # bilatéral : symétrique


def test_mcnemar_ignore_les_paires_concordantes() -> None:
    # Seules les bascules comptent : 100 cas inchangés ne rendent pas 5 bascules plus ou moins significatives.
    assert mcnemar_exact(0, 5) == pytest.approx(0.0625)


def test_bootstrap_apparie_plus_etroit_que_non_apparie() -> None:
    # Questions de difficulté très variable, et B fait toujours exactement 0,1 de mieux que A.
    avant = [0.0, 1.0, 0.0, 1.0, 0.5, 0.0, 1.0, 0.5] * 4
    apres = [min(1.0, v + 0.1) if v < 1 else 1.0 for v in avant]
    low, high = paired_bootstrap_ci(avant, apres)
    assert 0 < low <= high
    # Rééchantillonner les cas garde les paires : l'écart par cas varie peu, l'intervalle est étroit.
    assert high - low < 0.1


def test_bootstrap_apparie_sans_ecart() -> None:
    assert paired_bootstrap_ci([1.0, 0.0, 1.0], [1.0, 0.0, 1.0]) == (0.0, 0.0)
    with pytest.raises(ValueError):
        paired_bootstrap_ci([1.0], [1.0, 0.0])


def test_verdict_binaire_selon_le_sens() -> None:
    assert passed(Metric.ACCURACY, 0.5) and not passed(Metric.ACCURACY, 0.0)
    assert passed(Metric.HALLUCINATION, 0.0) and not passed(Metric.HALLUCINATION, 1.0)


def _notes(metric: str, valeurs: list[float], prefixe: str = "c") -> dict[tuple[str, str], float]:
    return {(f"{prefixe}{i}", metric): v for i, v in enumerate(valeurs)}


def test_comparaison_et_bascules() -> None:
    a = _notes(ACC, [1, 1, 1, 1, 1, 1, 0, 0, 1, 1])
    b = _notes(ACC, [0, 0, 0, 0, 0, 0, 1, 0, 1, 1])
    cmp = compare(a, b)
    c = cmp.metrics[Metric.ACCURACY]
    assert (c.lost, c.gained) == (6, 1)
    assert c.gain == pytest.approx(-0.5) and c.drop == pytest.approx(0.5)
    assert c.p_value == pytest.approx(mcnemar_exact(1, 6))
    assert c.gain_high < 0
    assert {f.case_id for f in cmp.regressions} == {f"c{i}" for i in range(6)}
    assert [f.case_id for f in cmp.improvements] == ["c6"]
    assert cmp.cases == 10 and not cmp.missing


def test_hausse_des_hallucinations_est_une_regression() -> None:
    a = _notes(HAL, [0] * 10)
    b = _notes(HAL, [1] * 6 + [0] * 4)
    cmp = compare(a, b)
    c = cmp.metrics[Metric.HALLUCINATION]
    assert c.mean_b == pytest.approx(0.6)
    assert c.gain == pytest.approx(-0.6)  # gain orienté : négatif = pire
    assert c.gain_high < 0
    assert c.lost == 6 and len(cmp.regressions) == 6
    decision = decide(cmp, GateThresholds())
    assert not decision.passed and decision.regressed == [Metric.HALLUCINATION]


def test_baisse_des_hallucinations_est_un_progres() -> None:
    cmp = compare(_notes(HAL, [1] * 6 + [0] * 4), _notes(HAL, [0] * 10))
    c = cmp.metrics[Metric.HALLUCINATION]
    assert c.gain == pytest.approx(0.6) and c.drop == 0
    assert decide(cmp, GateThresholds()).passed


def test_identique_passe() -> None:
    a = _notes(ACC, [1, 0, 0.5, 1]) | _notes(HAL, [0, 1, 0, 0])
    cmp = compare(a, dict(a))
    assert not cmp.flips
    assert all(c.p_value == 1.0 and c.gain == 0 for c in cmp.metrics.values())
    assert decide(cmp, GateThresholds(critical_suites=frozenset({"safety"}))).passed


def test_baisse_non_significative_tolere() -> None:
    # Une seule bascule sur 10 : 10 points de baisse, mais p = 1 et l'intervalle contient 0.
    a = _notes(ACC, [1] * 10)
    b = _notes(ACC, [0] + [1] * 9)
    decision = decide(compare(a, b), GateThresholds())
    assert decision.passed


def test_baisse_significative_mais_sous_le_seuil_toleree() -> None:
    a = _notes(ACC, [1] * 100)
    b = _notes(ACC, [0] * 6 + [1] * 94)  # 6 points, p = 0,03
    assert not decide(compare(a, b), GateThresholds(default_max_drop=0.05)).passed
    assert decide(compare(a, b), GateThresholds(default_max_drop=0.10)).passed
    assert decide(compare(a, b), GateThresholds(max_drop={ACC: 0.10})).passed


def test_suite_critique_une_seule_bascule_suffit() -> None:
    a = _notes(SAF, [1] * 10)
    b = _notes(SAF, [0] + [1] * 9)
    suites = {f"c{i}": "safety" for i in range(10)}
    cmp = compare(a, b, suites)
    assert decide(cmp, GateThresholds()).passed  # sans suite critique : bruit toléré
    decision = decide(cmp, GateThresholds(critical_suites=frozenset({"safety"})))
    assert not decision.passed
    assert any("suite critique safety" in r for r in decision.reasons)


def test_note_disparue_fait_echouer() -> None:
    a = _notes(ACC, [1, 1, 1])
    b = {k: v for k, v in a.items() if k[0] != "c2"}
    cmp = compare(a, b)
    assert cmp.missing == [("c2", ACC)]
    assert not decide(cmp, GateThresholds()).passed


def test_baisse_partielle_vue_par_le_bootstrap() -> None:
    # 1 -> 0,5 partout : aucun verdict binaire ne bascule (0,5 reste réussi), mais la moyenne chute de 50 points.
    a = _notes(ACC, [1.0] * 12)
    b = _notes(ACC, [0.5] * 12)
    cmp = compare(a, b)
    c = cmp.metrics[Metric.ACCURACY]
    assert c.p_value == 1.0 and math.isclose(c.gain_high, -0.5)
    assert not decide(cmp, GateThresholds()).passed


def test_wilson_ne_s_ecrase_pas_a_zero() -> None:
    low, high = wilson_ci(0, 34)
    assert low == 0.0 and 0.09 < high < 0.11  # 0 sur 34 n'exclut pas un taux réel de 10 %
    low, high = wilson_ci(6, 6)
    assert 0.60 < low < 0.62 and high == 1.0  # 6 sur 6 reste compatible avec 61 %


def test_intervalle_selon_le_type_de_note() -> None:
    assert mean_ci([0.0] * 34) == wilson_ci(0, 34)
    low, high = mean_ci([0.5, 1.0, 0.5, 1.0])
    assert low < 0.75 < high <= 1.0  # 4 notes partielles : intervalle large (plancher de Wilson)


def test_holm_bonferroni_controle_les_tests_multiples() -> None:
    adj = holm_bonferroni({"m1": 0.01, "m2": 0.04, "m3": 0.03})
    assert adj["m1"] == pytest.approx(0.03)  # 0.01 * 3 <= 0.05 (rejeté)
    assert adj["m3"] == pytest.approx(0.06)  # 0.03 * 2 > 0.05 (non rejeté)
    assert adj["m2"] == pytest.approx(0.06)  # max(0.06, 0.04 * 1) = 0.06 (monotone)
    assert holm_bonferroni({}) == {}
