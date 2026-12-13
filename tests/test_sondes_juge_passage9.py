"""Sondes du juge, passage 9 : chaque sonde passait tant que sa faille existait ; elle doit désormais échouer.

1. `--max-cost` ne voyait aucune dépense sur le chatbot HTTP du client (jetons non rapportés).
2. `evalab resume` après un arrêt sur quota du juge finissait la campagne sans rappeler le juge.
3. La transcription d'une conversation multi-tours était stockée en clair dans `evalab.db`.
4. Le pseudonymiseur gardé en mémoire réécrivait des jetons purgés et ignorait un `noms.txt` ajouté.
5. Un NIR des DOM et une carte suivie de sa date à tirets traversaient la pseudonymisation.
"""

import importlib.util
import inspect
from pathlib import Path

import pytest

DOSSIER = Path(__file__).resolve().parent / "sondes_juge_passage9"


def _sonde(n: int):  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location(f"sonde_juge_passage9_{n}", DOSSIER / f"sonde_{n}.py")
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
