"""Greffon pytest de scripts/grille.py : note, pour chaque test lancé, son marqueur et son résultat.

Chargé par `pytest -p grille_plugin` avec `scripts/` dans PYTHONPATH. Le chemin du rapport vient de
la variable GRILLE_RAPPORT_TESTS. Couvert par l'empreinte de GRILLE.md, avec grille.py.
"""

import json
import os
from pathlib import Path
from typing import Any

import pytest

_RESULTATS: dict[str, dict[str, Any]] = {}
# Chemin du rapport retiré de l'environnement au chargement : simple hygiène, pas une protection (le
# chemin reste dans sys.argv). La notation ne se fie pas à ce fichier seul : grille.py recoupe avec le
# rapport JUnit et avec le résumé affiché par pytest.
_CHEMIN = os.environ.pop("GRILLE_RAPPORT_TESTS", "")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        criteres = sorted({str(a) for m in item.iter_markers("grille") for a in m.args})
        _RESULTATS[item.nodeid] = {"criteres": criteres, "issue": "non_lance"}


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    entree = _RESULTATS.setdefault(report.nodeid, {"criteres": [], "issue": "non_lance"})
    if entree["issue"] in ("echec", "saute"):
        return
    if report.failed:
        entree["issue"] = "echec"
    elif report.skipped or getattr(report, "wasxfail", None) is not None:
        # Un test sauté ou attendu en échec (xfail, xpass) ne prouve rien.
        entree["issue"] = "saute"
    elif report.when == "call" and report.passed:
        entree["issue"] = "vert"


def pytest_sessionfinish(session: pytest.Session) -> None:
    if _CHEMIN:
        Path(_CHEMIN).write_text(json.dumps(_RESULTATS, indent=1, ensure_ascii=False), encoding="utf-8")
