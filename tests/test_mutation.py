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


def _jouet(tmp_path: Path, attendu: str) -> None:
    """Mini-projet : un module d'une ligne et un test. Chargé par son chemin, `evalab` désignant le paquet."""
    (tmp_path / "src" / "evalab").mkdir(parents=True)
    (tmp_path / "src" / "evalab" / "jouet.py").write_text(
        "def positif(x):\n    return x > 0\n", encoding="utf-8"
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_jouet.py").write_text(
        "import importlib.util, pathlib\n"
        "chemin = pathlib.Path(__file__).parent.parent / 'src' / 'evalab' / 'jouet.py'\n"
        "spec = importlib.util.spec_from_file_location('jouet', chemin)\n"
        "jouet = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(jouet)\n\n"
        f"def test_positif():\n    assert {attendu}\n",
        encoding="utf-8",
    )


def test_temoin_rouge_aucune_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Tour 20 : un test déjà rouge sur le code intact faisait passer tous les mutants pour tués (100 %)."""
    m = _mutate()
    _jouet(tmp_path, "jouet.positif(-1)")  # faux sur le code intact
    monkeypatch.setattr(m, "RACINE", tmp_path)
    monkeypatch.setitem(m.MODULES, "jouet.py", ["tests/test_jouet.py"])
    monkeypatch.setattr(sys, "argv", ["mutate.py", "--module", "jouet.py", "--travailleurs", "1"])
    assert m.main() == 2
    sortie = capsys.readouterr()
    assert "témoin rouge" in sortie.err and "mutants tués" not in sortie.out


def test_temoin_vert_puis_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    m = _mutate()
    _jouet(tmp_path, "jouet.positif(1) and not jouet.positif(0) and not jouet.positif(-1)")
    monkeypatch.setattr(m, "RACINE", tmp_path)
    monkeypatch.setitem(m.MODULES, "jouet.py", ["tests/test_jouet.py"])
    monkeypatch.setattr(sys, "argv", ["mutate.py", "--module", "jouet.py", "--travailleurs", "2"])
    assert m.main() == 0
    # Comparaison inversée et retour forcé tués ; « > 0 » → « > 1 » aussi (positif(1) devient faux).
    assert "Total : 3 / 3 mutants tués" in capsys.readouterr().out


def test_processus_arrete_n_est_pas_un_mutant_tue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Session coupée en pleine mutation : les pytest arrêtés renvoient 1, comme un test qui échoue."""
    m = _mutate()
    _jouet(tmp_path, "jouet.positif(1)")
    monkeypatch.setitem(m.MODULES, "jouet.py", ["tests/test_jouet.py"])
    mutant = m.mutants("jouet.py", "def positif(x):\n    return x > 0\n")[0]
    arrete = subprocess.CompletedProcess(args=[], returncode=1, stdout=b"", stderr=b"")
    monkeypatch.setattr(m.subprocess, "run", lambda *a, **k: arrete)
    with pytest.raises(m.EssaiImpossible):
        m._tue(mutant, tmp_path)


def test_modules_changes_depuis_une_reference(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    m = _mutate()
    noms = b"src/evalab/core/stats.py\nsrc/evalab/cli.py\n".decode()
    monkeypatch.setattr(
        m.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(args=[], returncode=0, stdout=noms)
    )
    assert m.modules_changes("origin/main") == ["core/stats.py"]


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
