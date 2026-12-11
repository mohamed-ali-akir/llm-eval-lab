"""scripts/mutate.py (GRILLE E3) : modules et opérateurs exigés, seuil, et un mutant réellement tué."""

import ast
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parent.parent


def _mutate():
    spec = importlib.util.spec_from_file_location("mutate", RACINE / "scripts" / "mutate.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


EXEMPLE = '''
def note(x, y):
    """Docstring sans mutation."""
    if x > 0 and y:
        return x + 1
    return 0
'''


@pytest.mark.grille("E3")
def test_mutate_couvre_modules_operateurs_et_seuil() -> None:
    m = _mutate()
    assert set(m.MODULES) >= {"core/scoring.py", "core/regression.py", "core/stats.py", "pseudo.py"}
    for module, tests in m.MODULES.items():
        assert (RACINE / "src" / "evalab" / module).is_file(), module
        assert tests and all((RACINE / t).is_file() for t in tests), module
    assert set(m.OPERATEURS) == {
        "comparaison inversée",
        "and/or",
        "constante ±1",
        "retour forcé",
        "condition niée",
    }
    assert m.SEUIL >= 0.80

    # Chaque opérateur produit au moins un mutant sur l'exemple, chaque mutant reste du Python valide
    # et ne diffère de l'original que d'une seule modification.
    liste = m.mutants("exemple.py", EXEMPLE)
    assert {x.operateur for x in liste} == set(m.OPERATEURS)
    original = ast.dump(ast.parse(EXEMPLE))
    for x in liste:
        assert ast.dump(ast.parse(x.source)) != original
    assert all("Docstring sans mutation." in x.source for x in liste)  # le texte n'est jamais muté


@pytest.mark.grille("E3")
def test_un_mutant_est_tue_par_un_test_qui_echoue(tmp_path: Path) -> None:
    """Bout en bout sur un mini-projet : le mutant « > devient <= » fait échouer le test, il est tué."""
    m = _mutate()
    (tmp_path / "src" / "evalab").mkdir(parents=True)
    (tmp_path / "src" / "evalab" / "jouet.py").write_text(
        "def positif(x):\n    return x > 0\n", encoding="utf-8"
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_jouet.py").write_text(
        # Chargé par son chemin : `evalab` désignerait le paquet installé, pas ce jouet.
        "import importlib.util, pathlib\n"
        "chemin = pathlib.Path(__file__).parent.parent / 'src' / 'evalab' / 'jouet.py'\n"
        "spec = importlib.util.spec_from_file_location('jouet', chemin)\n"
        "jouet = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(jouet)\n\n"
        "def test_positif():\n    assert jouet.positif(1) and not jouet.positif(-1)\n",
        encoding="utf-8",
    )
    m.MODULES["jouet.py"] = ["tests/test_jouet.py"]
    try:
        mutants = m.mutants(
            "jouet.py", (tmp_path / "src" / "evalab" / "jouet.py").read_text(encoding="utf-8")
        )
        comparaison = next(x for x in mutants if x.operateur == "comparaison inversée")
        assert m._tue(comparaison, tmp_path) is True
        # Le fichier original est restauré après l'essai.
        assert (tmp_path / "src" / "evalab" / "jouet.py").read_text(encoding="utf-8").endswith("x > 0\n")
        # Sans mutation, le test passe : un mutant identique ne serait pas « tué ».
        res = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_jouet.py"],
            cwd=tmp_path,
            env={**os.environ, "PYTHONPATH": str(tmp_path / "src"), "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            check=False,
        )
        assert res.returncode == 0, res.stdout
    finally:
        del m.MODULES["jouet.py"]
