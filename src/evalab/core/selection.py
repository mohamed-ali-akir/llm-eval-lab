"""Sélection reproductible d'un sous-ensemble de cas."""

import random
from collections import defaultdict

from evalab.core.models import Case


def select_cases(
    cases: list[Case],
    suites: list[str] | None = None,
    per_suite: int | None = None,
    ids: list[str] | None = None,
    seed: int = 0,
) -> list[Case]:
    """Filtre par suite ou par identifiant, puis tire au plus `per_suite` cas par suite (stratifié)."""
    choisis = [c for c in cases if (not suites or c.suite in suites) and (not ids or c.id in ids)]
    if per_suite is None:
        return choisis
    par_suite: dict[str, list[Case]] = defaultdict(list)
    for c in choisis:
        par_suite[c.suite].append(c)
    # Une graine par suite : ajouter ou retirer une suite ne change pas les cas tirés dans les autres.
    garde = {
        c.id
        for suite, groupe in par_suite.items()
        for c in random.Random(f"{seed}:{suite}").sample(groupe, min(per_suite, len(groupe)))
    }
    return [c for c in choisis if c.id in garde]
