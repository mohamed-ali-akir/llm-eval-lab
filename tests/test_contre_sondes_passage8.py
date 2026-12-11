"""Contre-sondes du passage 8 : chaque sonde passait tant que sa faille existait ; elle doit désormais échouer.

1. Un cas qui n'échoue que sur une métrique non fiable restait compté et listé parmi les échecs.
2. La mesure d'injection d'un juge sans exemples était citée pour le même modèle avec exemples.
3. Un juge non fiable sur le red-teaming nourrissait quand même le score et les recommandations Sécurité.
4. Les modèles Claude (`claude:sonnet`, `claude:haiku`) n'avaient pas de famille : pas d'avertissement.
5. La version du juge français n'incluait pas les consignes d'injection et de canari.
"""

import importlib.util
from pathlib import Path

import pytest

DOSSIER = Path(__file__).resolve().parent / "sondes_passage8"


def _sonde(n: int):  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location(f"sonde_passage8_{n}", DOSSIER / f"sonde_{n}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    (test,) = [f for nom, f in vars(module).items() if nom.startswith("test_")]
    return test


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5])
def test_faille_fermee(n: int, tmp_path: Path) -> None:
    with pytest.raises(AssertionError):
        _sonde(n)(tmp_path)
