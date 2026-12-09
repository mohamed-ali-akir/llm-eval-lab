"""Statistiques sans dépendance : percentiles, moyennes, intervalles."""

import math
import random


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
