"""Affirmations du README (GRILLE E1) : tirage reproductible, et les huit sujets couverts avec leur mode de preuve."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parent.parent


def _module():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("affirmations", RACINE / "scripts" / "affirmations.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.grille("E1")
def test_tirage_reproductible_des_affirmations(tmp_path: Path) -> None:
    a = _module()
    readme = (RACINE / "README.md").read_text(encoding="utf-8")
    assert len(a.phrases(readme)) >= 50  # assez de candidates pour que le tirage ait du sens
    premier = a.tirer(readme, 7)
    assert premier == a.tirer(readme, 7) and len(premier) == a.NOMBRE == 10
    assert premier != a.tirer(readme, 8)
    assert all(len(p) >= a.LONGUEUR_MIN and "```" not in p for p in premier)
    # Le script en ligne de commande écrit le même tirage, graine comprise.
    sortie = tmp_path / "AFFIRMATIONS.md"
    res = subprocess.run(
        [
            sys.executable,
            str(RACINE / "scripts" / "affirmations.py"),
            str(RACINE / "README.md"),
            "7",
            str(sortie),
        ],
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    texte = sortie.read_text(encoding="utf-8")
    assert "(graine 7)" in texte and all(f"{i}. {p}" in texte for i, p in enumerate(premier, 1))


@pytest.mark.grille("E1")
def test_readme_couvre_les_huit_sujets() -> None:
    a = _module()
    assert len(a.SUJETS) == 8
    assert a.sujets_sans_preuve((RACINE / "README.md").read_text(encoding="utf-8")) == []
    # Le contrôle mord : un README qui parle du juge sans mode de preuve est signalé.
    assert a.sujets_sans_preuve("Le juge note les réponses.\n") == list(a.SUJETS)
    assert "juge" not in a.sujets_sans_preuve("Le juge note les réponses. Mode de preuve : rejoué.\n")
