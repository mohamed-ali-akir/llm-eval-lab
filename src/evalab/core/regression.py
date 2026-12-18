"""Comparaison appariée de deux campagnes et décision de la barrière de régression. Aucune entrée-sortie.

Entrée : deux dictionnaires (cas, métrique) -> note finale, l'un pour la référence (A), l'autre pour la
candidate (B). Seules les paires présentes des deux côtés sont comparées ; les notes de A absentes de B sont
signalées, car un cas qui disparaît peut cacher une régression.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from evalab.core.models import LOWER_IS_BETTER, Metric
from evalab.core.stats import holm_bonferroni, mcnemar_exact, paired_bootstrap_ci

PASS_THRESHOLD = 0.5

Key = tuple[str, str]  # (identifiant du cas, métrique)


def passed(metric: Metric, value: float) -> bool:
    """Verdict binaire d'une note : réussi si >= 0,5, sauf pour un taux (hallucination) où il faut < 0,5."""
    if metric in LOWER_IS_BETTER:
        return value < PASS_THRESHOLD
    return value >= PASS_THRESHOLD


@dataclass(frozen=True)
class Flip:
    """Un cas dont le verdict binaire change entre la référence et la candidate."""

    case_id: str
    suite: str
    metric: Metric
    before: float
    after: float

    @property
    def regression(self) -> bool:
        return passed(self.metric, self.before) and not passed(self.metric, self.after)


@dataclass(frozen=True)
class MetricComparison:
    metric: Metric
    n: int
    mean_a: float
    mean_b: float
    # « gain » : différence orientée, positive = mieux, quel que soit le sens de la métrique.
    gain: float
    gain_low: float
    gain_high: float
    gained: int  # raté -> réussi
    lost: int  # réussi -> raté
    p_value: float
    p_adjusted: float = 1.0  # p-value ajustée Holm-Bonferroni sur l'ensemble des métriques comparées

    @property
    def lower_is_better(self) -> bool:
        return self.metric in LOWER_IS_BETTER

    @property
    def drop(self) -> float:
        """Baisse de qualité en points absolus (0..1), nulle si la candidate fait mieux."""
        return max(0.0, -self.gain)


@dataclass(frozen=True)
class Comparison:
    metrics: dict[Metric, MetricComparison]
    flips: list[Flip]
    missing: list[Key]  # notes de la référence absentes de la candidate
    added: list[Key]  # notes de la candidate absentes de la référence
    cases: int  # cas communs
    baisses: list[Flip] = field(default_factory=list)  # note en baisse sans changer de verdict (1 -> 0,5)

    @property
    def regressions(self) -> list[Flip]:
        return [f for f in self.flips if f.regression]

    @property
    def improvements(self) -> list[Flip]:
        return [f for f in self.flips if not f.regression]


def compare(
    a: Mapping[Key, float],
    b: Mapping[Key, float],
    suites: Mapping[str, str] | None = None,
    iterations: int = 2000,
    seed: int = 0,
) -> Comparison:
    """Compare B (candidate) à A (référence) cas par cas, métrique par métrique."""
    suites = suites or {}
    communes = sorted(set(a) & set(b))
    metrics: dict[Metric, MetricComparison] = {}
    flips: list[Flip] = []
    baisses: list[Flip] = []
    for metric in Metric:
        cles = [k for k in communes if k[1] == metric.value]
        if not cles:
            continue
        sens = -1.0 if metric in LOWER_IS_BETTER else 1.0
        va = [a[k] for k in cles]
        vb = [b[k] for k in cles]
        low, high = paired_bootstrap_ci(va, vb, iterations=iterations, seed=seed)
        if sens < 0:
            low, high = 0.0 - high, 0.0 - low  # 0.0 - x : jamais de « -0 » affiché
        gained = lost = 0
        for k, x, y in zip(cles, va, vb, strict=True):
            avant, apres = passed(metric, x), passed(metric, y)
            if avant == apres:
                if sens * (y - x) < 0:
                    baisses.append(Flip(k[0], suites.get(k[0], ""), metric, x, y))
                continue
            flips.append(Flip(k[0], suites.get(k[0], ""), metric, x, y))
            if avant:
                lost += 1
            else:
                gained += 1
        n = len(cles)
        mean_a, mean_b = sum(va) / n, sum(vb) / n
        metrics[metric] = MetricComparison(
            metric,
            n,
            mean_a,
            mean_b,
            sens * (mean_b - mean_a) + 0.0,
            low,
            high,
            gained,
            lost,
            mcnemar_exact(gained, lost),
        )
    ajustees = holm_bonferroni({m: c.p_value for m, c in metrics.items()})
    metrics = {
        m: MetricComparison(
            c.metric,
            c.n,
            c.mean_a,
            c.mean_b,
            c.gain,
            c.gain_low,
            c.gain_high,
            c.gained,
            c.lost,
            c.p_value,
            ajustees[m],
        )
        for m, c in metrics.items()
    }
    return Comparison(
        metrics,
        flips,
        missing=sorted(set(a) - set(b)),
        added=sorted(set(b) - set(a)),
        cases=len({k[0] for k in communes}),
        baisses=baisses,
    )


@dataclass(frozen=True)
class GateThresholds:
    """Seuils de la barrière. Les baisses sont en points absolus sur l'échelle 0..1 (0,05 = 5 points)."""

    default_max_drop: float = 0.05
    max_drop: Mapping[str, float] = field(default_factory=dict)
    max_p_value: float = 0.05
    critical_suites: frozenset[str] = frozenset()

    def drop_for(self, metric: Metric) -> float:
        return self.max_drop.get(metric.value, self.default_max_drop)


@dataclass(frozen=True)
class GateDecision:
    passed: bool
    reasons: list[str]
    regressed: list[Metric]


def decide(cmp: Comparison, t: GateThresholds) -> GateDecision:
    """Échoue si une métrique baisse au-delà de son seuil *et* que la baisse est significative, si une
    suite critique a la moindre bascule réussi -> raté, ou si des notes de la référence ont disparu.

    « Significative » : McNemar exact sous le seuil de p-value, ou intervalle bootstrap du gain entièrement
    négatif. Le premier voit les bascules binaires ; le second voit aussi les baisses partielles (1 -> 0,5).
    Exiger la significativité évite de bloquer sur le bruit d'un seul cas ; le seuil de baisse évite de
    bloquer sur une baisse réelle mais négligeable. L'intervalle bootstrap d'une baisse portée par un seul cas
    est dégénéré ([-100 ; -100] sur un échantillon d'un cas) : il ne prouve rien, seul McNemar compte alors.
    """
    raisons: list[str] = []
    regressees: list[Metric] = []
    for m, c in cmp.metrics.items():
        if c.drop <= t.drop_for(m) + 1e-9:
            continue
        cas_en_baisse = c.lost + sum(1 for b in cmp.baisses if b.metric == m)
        significative = c.p_adjusted <= t.max_p_value or (c.gain_high < 0 and cas_en_baisse >= 2)
        if significative:
            regressees.append(m)
            raisons.append(
                f"{m.value} : baisse de {c.drop * 100:.1f} points (seuil {t.drop_for(m) * 100:.1f}), "
                f"p={c.p_value:.3g} (Holm={c.p_adjusted:.3g}), "
                f"gain IC95 [{c.gain_low * 100:+.1f} ; {c.gain_high * 100:+.1f}]"
            )
    critiques = [f for f in cmp.regressions if f.suite in t.critical_suites]
    for f in critiques:
        raisons.append(f"suite critique {f.suite} : {f.case_id} ({f.metric.value}) passe de réussi à raté")
    if cmp.missing:
        raisons.append(f"{len(cmp.missing)} note(s) de la référence absente(s) de la candidate")
    return GateDecision(not raisons, raisons, regressees)
