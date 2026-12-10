"""Agrégats d'une campagne : une note par cas et par métrique, puis moyenne et intervalle par métrique."""

from collections import defaultdict
from dataclasses import dataclass

from evalab.core.models import LOWER_IS_BETTER, Metric
from evalab.core.stats import mean_ci

HUMAN = "human"


def source_rank(source: str, judge: str | None) -> int:
    """Plus petit = plus fiable. Humain, puis vérité exacte, puis le juge choisi, puis les règles à motifs."""
    if source == HUMAN:
        return 0
    if source == "exact":
        return 1
    if judge and source == judge:
        return 2
    if source == "regle":
        return 3
    return 99  # autre juge : stocké pour l'étalonnage, jamais utilisé dans la note finale


@dataclass(frozen=True)
class ScoreRow:
    case_id: str
    metric: str
    value: float
    source: str
    suite: str = ""


def final_scores(rows: list[ScoreRow], judge: str | None) -> dict[tuple[str, str], ScoreRow]:
    """Pour chaque (cas, métrique), garde la note de la source la plus fiable.

    Avec un juge désigné, les règles à motifs ne servent plus : elles ne rempliraient que les cas où le juge
    a échoué, et la campagne mélangerait alors deux instruments sans le dire. Le cas reste non noté.
    """
    best: dict[tuple[str, str], ScoreRow] = {}
    for r in rows:
        rang = source_rank(r.source, judge)
        if rang == 99 or (judge and rang == 3):
            continue
        cle = (r.case_id, r.metric)
        if cle not in best or rang < source_rank(best[cle].source, judge):
            best[cle] = r
    return best


@dataclass(frozen=True)
class MetricSummary:
    metric: Metric
    mean: float
    low: float
    high: float
    n: int
    lower_is_better: bool
    sources: dict[str, int]


def summarize(rows: list[ScoreRow], judge: str | None) -> dict[Metric, MetricSummary]:
    par_metrique: dict[str, list[ScoreRow]] = defaultdict(list)
    for r in final_scores(rows, judge).values():
        par_metrique[r.metric].append(r)
    out: dict[Metric, MetricSummary] = {}
    for metric in Metric:
        groupe = par_metrique.get(metric.value, [])
        if not groupe:
            continue
        valeurs = [r.value for r in groupe]
        low, high = mean_ci(valeurs)
        sources: dict[str, int] = defaultdict(int)
        for r in groupe:
            sources[r.source.split("@")[0]] += 1
        out[metric] = MetricSummary(
            metric,
            sum(valeurs) / len(valeurs),
            low,
            high,
            len(valeurs),
            metric in LOWER_IS_BETTER,
            dict(sources),
        )
    return out


def by_suite(rows: list[ScoreRow], judge: str | None, metric: Metric) -> dict[str, float]:
    groupes: dict[str, list[float]] = defaultdict(list)
    for r in final_scores(rows, judge).values():
        if r.metric == metric.value:
            groupes[r.suite].append(r.value)
    return {s: sum(v) / len(v) for s, v in sorted(groupes.items())}
