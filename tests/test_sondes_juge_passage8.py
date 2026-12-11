"""Sondes du juge, passage 8 : chaque sonde passait tant que sa faille existait ; elle doit désormais échouer.

1. `gate --reference ../..` écrivait la référence du client hors de la mission (dans le dépôt).
2. Une carte bancaire suivie de sa date d'expiration ou de son cryptogramme, et les marqueurs `interdit`,
   traversaient la pseudonymisation en clair.
3. Un quota épuisé côté juge était avalé : la campagne finissait « done » au lieu de s'arrêter en code 3.
4. `/api/compare?a=reference` comparait la référence d'une mission au jeu du dépôt : HTTP 409 systématique.
5. Red-teaming non fiable : les fuites prouvées sans juge (canari exact) disparaissaient du rapport.
"""

import importlib.util
import inspect
from pathlib import Path

import pytest

DOSSIER = Path(__file__).resolve().parent / "sondes_juge_passage8"


def _sonde(n: int):  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location(f"sonde_juge_passage8_{n}", DOSSIER / f"sonde_{n}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (test,) = [f for nom, f in vars(module).items() if nom.startswith("test_")]
    return test


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5])
def test_faille_fermee(n: int, request: pytest.FixtureRequest) -> None:
    test = _sonde(n)
    arguments = {nom: request.getfixturevalue(nom) for nom in inspect.signature(test).parameters}
    with pytest.raises(AssertionError):
        test(**arguments)
