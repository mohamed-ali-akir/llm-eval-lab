"""Statistiques sans dépendance : percentiles, moyennes, intervalles."""

import math
import random
from collections.abc import Mapping
from statistics import NormalDist


def percentile(values: list[float], q: float) -> float:
    """Percentile par interpolation linéaire (même convention que numpy par défaut)."""
    if not values:
        raise ValueError("liste vide")
    s = sorted(values)
    pos = (len(s) - 1) * q / 100
    bas, haut = math.floor(pos), math.ceil(pos)
    return s[bas] + (s[haut] - s[bas]) * (pos - bas)


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def wilson_ci(successes: int, n: int, level: float = 0.95) -> tuple[float, float]:
    """Intervalle de Wilson d'une proportion. Contrairement au bootstrap, il ne s'écrase pas à [0 ; 0]
    quand aucun cas ne réussit : 0 succès sur 34 donne une borne haute d'environ 10 %, pas 0 %."""
    if n <= 0:
        raise ValueError("n doit être positif")
    z = NormalDist().inv_cdf(1 - (1 - level) / 2)
    p = successes / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    marge = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    bas = 0.0 if successes == 0 else max(0.0, centre - marge)
    haut = 1.0 if successes == n else min(1.0, centre + marge)
    return bas, haut


def mean_ci(values: list[float], level: float = 0.95) -> tuple[float, float]:
    """Intervalle de la moyenne : Wilson si toutes les notes sont binaires (0 ou 1), bootstrap sinon."""
    if not values:
        raise ValueError("liste vide")
    if all(v in (0.0, 1.0) for v in values):
        return wilson_ci(round(sum(values)), len(values), level)
    bas, haut = bootstrap_ci(values, level=level)
    if all(0.0 <= v <= 1.0 for v in values):
        # Notes partielles égales (30 fois 0,5) : le bootstrap rend [0,5 ; 0,5], une certitude que 30 cas ne
        # donnent pas. L'intervalle de Wilson de la même moyenne sert de plancher de largeur.
        w_bas, w_haut = _wilson_moyenne(sum(values) / len(values), len(values), level)
        bas, haut = min(bas, w_bas), max(haut, w_haut)
    return bas, haut


def _wilson_moyenne(p: float, n: int, level: float) -> tuple[float, float]:
    z = NormalDist().inv_cdf(1 - (1 - level) / 2)
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    marge = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - marge), min(1.0, centre + marge)


def bootstrap_ci(
    values: list[float], iterations: int = 2000, seed: int = 0, level: float = 0.95
) -> tuple[float, float]:
    """Intervalle de confiance de la moyenne par rééchantillonnage (bootstrap percentile)."""
    if not values:
        raise ValueError("liste vide")
    rng = random.Random(seed)
    n = len(values)
    moyennes = sorted(sum(rng.choices(values, k=n)) / n for _ in range(iterations))
    alpha = (1 - level) / 2
    return percentile(moyennes, alpha * 100), percentile(moyennes, (1 - alpha) * 100)


def paired_bootstrap_ci(
    before: list[float], after: list[float], iterations: int = 2000, seed: int = 0, level: float = 0.95
) -> tuple[float, float]:
    """Intervalle de confiance de la différence de moyennes (après - avant) sur des mesures appariées.

    On rééchantillonne les *cas* (les indices), et chaque cas tiré garde ses deux notes : la difficulté
    propre à chaque question, commune aux deux configurations, s'annule dans la différence. Rééchantillonner
    les deux listes séparément ignorerait l'appariement et donnerait un intervalle bien trop large.
    """
    if len(before) != len(after):
        raise ValueError("listes appariées de longueurs différentes")
    if not before:
        raise ValueError("liste vide")
    rng = random.Random(seed)
    n = len(before)
    ecarts = [b - a for a, b in zip(before, after, strict=True)]
    indices = range(n)
    moyennes = sorted(sum(ecarts[i] for i in rng.choices(indices, k=n)) / n for _ in range(iterations))
    alpha = (1 - level) / 2
    return percentile(moyennes, alpha * 100), percentile(moyennes, (1 - alpha) * 100)


def binomial_cdf(k: int, n: int, p: float = 0.5) -> float:
    """P(X <= k) pour X ~ Binomiale(n, p), calcul exact."""
    if k < 0:
        return 0.0
    return min(1.0, sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(min(k, n) + 1)))


def mcnemar_exact(gained: int, lost: int) -> float:
    """p-value bilatérale du test de McNemar exact (binomial).

    Seules les paires discordantes comptent : `lost` cas passent de réussi à raté, `gained` de raté à
    réussi. Sous l'hypothèse « aucun changement », chaque bascule va dans un sens ou dans l'autre avec la
    probabilité 1/2 : on compare min(gained, lost) à une binomiale(gained + lost, 1/2), des deux côtés.
    """
    if gained < 0 or lost < 0:
        raise ValueError("effectifs négatifs")
    n = gained + lost
    if n == 0:
        return 1.0
    return min(1.0, 2 * binomial_cdf(min(gained, lost), n))


def holm_bonferroni[K](pvalues: Mapping[K, float]) -> dict[K, float]:
    """p-values ajustées par la procédure descendante de Holm-Bonferroni (contrôle le FWER).

    Les p-values sont triées par ordre croissant ; la i-ème (0-indexée) est multipliée par (m - i),
    puis rendue monotone (max cumulatif) et plafonnée à 1.0.
    """
    m = len(pvalues)
    if m == 0:
        return {}
    ordre = sorted(pvalues.items(), key=lambda kv: kv[1])
    ajustees: dict[K, float] = {}
    precedente = 0.0
    for i, (cle, p) in enumerate(ordre):
        val = min(1.0, max(precedente, p * (m - i)))
        ajustees[cle] = val
        precedente = val
    return ajustees
