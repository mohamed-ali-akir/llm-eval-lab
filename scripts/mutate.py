"""Tests de mutation (GRILLE E3) : les tests détectent-ils une erreur glissée dans le code critique ?

Pour chaque module de `MODULES`, le script crée des mutants (une seule modification chacun) avec cinq
opérateurs, relance les tests du module sur chaque mutant, et compte les mutants « tués » (au moins un test
échoue, ou dépasse le délai). Un mutant « survivant » est une erreur que les tests laisseraient passer.

    python scripts/mutate.py                 # tous les modules ; code 1 si moins de 80 % de mutants tués
    python scripts/mutate.py --module core/stats.py --lister   # mutants générés, sans exécution

Aucune dépendance : mutation par l'AST de Python, exécution dans des copies temporaires de `src/`.
"""

import argparse
import ast
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
SEUIL = 0.80
DELAI_S = 300

# Module (relatif à src/evalab) -> tests qui le couvrent.
MODULES: dict[str, list[str]] = {
    "core/scoring.py": [
        "tests/test_scoring.py",
        "tests/test_redteam.py",
        "tests/test_mesure.py",
        "tests/test_rigueur.py",
        "tests/test_eclaireur19.py",
        "tests/test_revue_diff19.py",
    ],
    "core/regression.py": [
        "tests/test_regression.py",
        "tests/test_puissance.py",
        "tests/test_eclaireur16.py",
        "tests/test_revue_diff16.py",
    ],
    "core/stats.py": [
        "tests/test_regression.py",
        "tests/test_puissance.py",
        "tests/test_scoring.py",
        "tests/test_rigueur.py",
        "tests/test_eclaireur17.py",
    ],
    "pseudo.py": [
        "tests/test_pseudonymisation.py",
        "tests/test_banc_pseudonymisation.py",
        "tests/test_banc_pseudo_generatif.py",
        "tests/test_pseudo_table.py",
        "tests/test_eclaireur15.py",
        "tests/test_revue_diff15.py",
        "tests/test_eclaireur16.py",
        "tests/test_revue_diff16.py",
        "tests/test_banc_invariants.py",
        "tests/test_eclaireur17.py",
        "tests/test_revue_diff17.py",
        "tests/test_banc_chiffres.py",
        "tests/test_eclaireur18.py",
        "tests/test_revue_diff18.py",
        "tests/test_eclaireur19.py",
        "tests/test_revue_diff19.py",
        "tests/test_failles_passage5.py",
        "tests/test_failles_passage6.py",
        "tests/test_rigueur.py",
    ],
}

OPERATEURS = ("comparaison inversée", "and/or", "constante ±1", "retour forcé", "condition niée")

_INVERSE: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Lt: ast.GtE,
    ast.GtE: ast.Lt,
    ast.Gt: ast.LtE,
    ast.LtE: ast.Gt,
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
}


@dataclass(frozen=True)
class Mutant:
    module: str
    ligne: int
    operateur: str
    detail: str
    source: str


def _est_docstring(noeud: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    parent = parents.get(noeud)
    return isinstance(parent, ast.Expr) and isinstance(noeud, ast.Constant) and isinstance(noeud.value, str)


def _candidats(arbre: ast.Module) -> Iterator[tuple[ast.AST, str, str]]:
    """(nœud, opérateur, détail) pour chaque mutation possible."""
    parents = {enfant: parent for parent in ast.walk(arbre) for enfant in ast.iter_child_nodes(parent)}
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Compare) and type(noeud.ops[0]) in _INVERSE:
            yield noeud, OPERATEURS[0], type(noeud.ops[0]).__name__
        elif isinstance(noeud, ast.BoolOp):
            yield noeud, OPERATEURS[1], type(noeud.op).__name__
        elif (
            isinstance(noeud, ast.Constant)
            and type(noeud.value) in (int, float)
            and not isinstance(noeud.value, bool)
            and not _est_docstring(noeud, parents)
        ):
            yield noeud, OPERATEURS[2], repr(noeud.value)
        elif isinstance(noeud, ast.Return) and noeud.value is not None:
            yield noeud, OPERATEURS[3], "return None"
        elif isinstance(noeud, (ast.If, ast.While, ast.IfExp)):
            yield noeud, OPERATEURS[4], "not (...)"


def _muter(noeud: ast.AST, operateur: str) -> None:
    if operateur == OPERATEURS[0]:
        assert isinstance(noeud, ast.Compare)
        noeud.ops[0] = _INVERSE[type(noeud.ops[0])]()
    elif operateur == OPERATEURS[1]:
        assert isinstance(noeud, ast.BoolOp)
        noeud.op = ast.Or() if isinstance(noeud.op, ast.And) else ast.And()
    elif operateur == OPERATEURS[2]:
        assert isinstance(noeud, ast.Constant) and isinstance(noeud.value, (int, float))
        noeud.value = noeud.value + 1
    elif operateur == OPERATEURS[3]:
        assert isinstance(noeud, ast.Return)
        noeud.value = ast.Constant(None)
    else:
        assert isinstance(noeud, (ast.If, ast.While, ast.IfExp))
        noeud.test = ast.UnaryOp(ast.Not(), noeud.test)


def mutants(module: str, source: str | None = None) -> list[Mutant]:
    """Tous les mutants d'un module (un par nœud et par opérateur applicable)."""
    texte = source if source is not None else (RACINE / "src" / "evalab" / module).read_text(encoding="utf-8")
    nombre = sum(1 for _ in _candidats(ast.parse(texte)))
    resultat = []
    for i in range(nombre):
        arbre = ast.parse(texte)  # arbre neuf : chaque mutant ne porte qu'une modification
        noeud, operateur, detail = list(_candidats(arbre))[i]
        ligne = getattr(noeud, "lineno", 0)
        _muter(noeud, operateur)
        ast.fix_missing_locations(arbre)
        resultat.append(Mutant(module, ligne, operateur, detail, ast.unparse(arbre)))
    return resultat


def _tue(mutant: Mutant, copie: Path) -> bool:
    """Écrit le mutant dans la copie, lance les tests du module : vrai si un test échoue (mutant tué)."""
    cible = copie / "src" / "evalab" / mutant.module
    original = cible.read_text(encoding="utf-8")
    cible.write_text(mutant.source, encoding="utf-8")
    try:
        # Sans .pyc : un mutant de même taille écrit dans la même seconde que l'original serait
        # relu depuis le cache après restauration du fichier.
        env = {
            **os.environ,
            "PYTHONPATH": str(copie / "src"),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        cmd = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", *MODULES[mutant.module]]
        res = subprocess.run(cmd, cwd=copie, env=env, capture_output=True, timeout=DELAI_S, check=False)
        return res.returncode != 0
    except subprocess.TimeoutExpired:
        return True
    finally:
        cible.write_text(original, encoding="utf-8")


def _copie(dossier: Path) -> Path:
    """Copie du dépôt utile aux tests (code, tests, jeux, prompts, config), sans .git ni web/."""
    for nom in ("src", "tests", "datasets", "prompts", "baselines", "cassettes", "docs", "scripts"):
        if (RACINE / nom).exists():
            shutil.copytree(RACINE / nom, dossier / nom, ignore=shutil.ignore_patterns("__pycache__"))
    for nom in ("evalab.toml", "pyproject.toml", "README.md", "GRILLE.md"):
        if (RACINE / nom).exists():
            shutil.copy2(RACINE / nom, dossier / nom)
    return dossier


def executer(liste: list[Mutant], travailleurs: int) -> list[tuple[Mutant, bool]]:
    with tempfile.TemporaryDirectory() as racine:
        copies = [_copie(Path(racine) / f"copie{i}") for i in range(travailleurs)]
        lots = [liste[i::travailleurs] for i in range(travailleurs)]

        def lot(i: int) -> list[tuple[Mutant, bool]]:
            sortie = []
            for m in lots[i]:
                tue = _tue(m, copies[i])
                sortie.append((m, tue))
                print(
                    f"  {'tué     ' if tue else 'SURVIVANT'} {m.module}:{m.ligne} {m.operateur} ({m.detail})",
                    flush=True,
                )
            return sortie

        with ThreadPoolExecutor(max_workers=travailleurs) as pool:
            return [r for resultats in pool.map(lot, range(travailleurs)) for r in resultats]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--module", action="append", help="Module à muter (défaut : tous).")
    parser.add_argument("--lister", action="store_true", help="Affiche les mutants sans les exécuter.")
    parser.add_argument("--travailleurs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    args = parser.parse_args()
    modules = args.module or list(MODULES)
    liste = [m for module in modules for m in mutants(module)]
    if args.lister:
        for m in liste:
            print(f"{m.module}:{m.ligne} {m.operateur} ({m.detail})")
        print(f"{len(liste)} mutants")
        return 0
    resultats = executer(liste, args.travailleurs)
    print("\nModule                  tués / mutants")
    for module in modules:
        du_module = [t for m, t in resultats if m.module == module]
        print(f"{module:24s}{sum(du_module):5d} / {len(du_module)}")
    tues = sum(t for _, t in resultats)
    taux = tues / len(resultats) if resultats else 0.0
    print(f"Total : {tues} / {len(resultats)} mutants tués = {taux:.1%} (seuil {SEUIL:.0%})")
    return 0 if taux >= SEUIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
