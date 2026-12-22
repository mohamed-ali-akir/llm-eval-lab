"""Tests de mutation (GRILLE E3) : les tests détectent-ils une erreur glissée dans le code critique ?

Pour chaque module de `MODULES`, le script crée des mutants (une seule modification chacun) avec cinq
opérateurs, relance les tests du module sur chaque mutant, et compte les mutants « tués » (au moins un test
échoue, ou dépasse le délai). Un mutant « survivant » est une erreur que les tests laisseraient passer.

    python scripts/mutate.py                 # tous les modules ; code 1 si moins de 80 % de mutants tués
    python scripts/mutate.py --modifies origin/main            # seulement les modules changés depuis cette référence
    python scripts/mutate.py --module core/stats.py --lister   # mutants générés, sans exécution

Témoin : les mêmes tests passent d'abord sur le code intact, dans la même copie. S'ils y échouent, chaque
mutant semblerait tué (94 % affichés pour 83 % réels au tour 19) : aucune note, code 2. De même, un pytest
arrêté avant d'avoir conclu (processus tué, aucun test) ne compte ni comme tué ni comme survivant : code 2.

Aucune dépendance : mutation par l'AST de Python, exécution dans des copies temporaires de `src/`.
"""

import argparse
import ast
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
SEUIL = 0.80
# Délai d'un mutant (boucle infinie) : cinq fois la durée du témoin, jamais moins d'une minute.
DELAI_MIN_S = 60.0
DELAI_TEMOINS = 5

# Module (relatif à src/evalab) -> tests qui le couvrent.
MODULES: dict[str, list[str]] = {
    "core/scoring.py": [
        "tests/test_revue_diff20.py",
        "tests/test_scoring.py",
        "tests/test_redteam.py",
        "tests/test_mesure.py",
        "tests/test_rigueur.py",
        "tests/test_eclaireur19.py",
        "tests/test_eclaireur20.py",
        "tests/test_scoring_limites.py",
        "tests/test_revue_diff19.py",
        "tests/test_banc_ecritures.py",
    ],
    "core/lecture.py": [
        "tests/test_tables_lecture.py",
        "tests/test_revue_diff20.py",
        "tests/test_banc_ecritures.py",
        "tests/test_scoring.py",
        "tests/test_scoring_limites.py",
        "tests/test_eclaireur20.py",
        "tests/test_mesure.py",
    ],
    "core/nombres.py": [
        "tests/test_tables_lecture.py",
        "tests/test_revue_diff20.py",
        "tests/test_banc_ecritures.py",
        "tests/test_scoring.py",
        "tests/test_scoring_limites.py",
        "tests/test_eclaireur19.py",
        "tests/test_eclaireur20.py",
        "tests/test_mesure.py",
        "tests/test_rigueur.py",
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
        "tests/test_eclaireur21.py",
        "tests/test_pseudonymisation.py",
        "tests/test_banc_pseudonymisation.py",
        "tests/test_banc_pseudo_generatif.py",
        "tests/test_banc_voisins.py",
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
        "tests/test_eclaireur20.py",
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


# Mutants comptés tués par délai dépassé : une boucle infinie, ou une machine trop chargée. Leur nombre est affiché.
DELAIS: list[Mutant] = []


class EssaiImpossible(RuntimeError):
    """Les tests n'ont pas pu juger : compter l'essai comme « tué » gonflerait la note."""


def _tests_verts(module: str, copie: Path, delai: float | None = None) -> tuple[bool, str]:
    """Lance les tests du module dans la copie : (tout passe, sortie). Le verdict se lit dans le bilan de
    pytest, pas dans le seul code de retour : un processus tué renvoie lui aussi un code non nul."""
    # Sans .pyc : un mutant de même taille écrit dans la même seconde que l'original serait
    # relu depuis le cache après restauration du fichier.
    env = {
        **os.environ,
        "PYTHONPATH": str(copie / "src"),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    options = ["-x", "-q", "-o", "addopts=--strict-markers", "-p", "no:cacheprovider", "--tb=line"]
    res = subprocess.run(
        [sys.executable, "-m", "pytest", *options, *MODULES[module]],
        cwd=copie,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=delai,
        check=False,
    )
    sortie = res.stdout.decode("utf-8", "replace")
    if res.returncode == 0 and re.search(r"\b\d+ passed\b", sortie):
        return True, sortie
    # Le mutant casse un test, la collecte d'un fichier, ou l'import du paquet dès conftest.py.
    if re.search(r"\b\d+ (failed|errors?)\b|while loading conftest", sortie):
        return False, sortie
    raise EssaiImpossible(f"pytest n'a pas conclu sur {module} (code {res.returncode}) :\n{sortie[-1500:]}")


def _temoin(module: str, copie: Path) -> float:
    """Durée des tests du module sur le code intact ; refuse de noter s'ils n'y passent pas."""
    debut = time.monotonic()
    verts, sortie = _tests_verts(module, copie)
    if not verts:
        raise EssaiImpossible(
            f"témoin rouge : les tests de {module} échouent sur le code intact, tous ses mutants paraîtraient "
            f"tués :\n{sortie[-1500:]}"
        )
    return time.monotonic() - debut


def _tue(mutant: Mutant, copie: Path, delai: float | None = None) -> bool:
    """Écrit le mutant dans la copie, lance les tests du module : vrai si un test échoue (mutant tué)."""
    cible = copie / "src" / "evalab" / mutant.module
    original = cible.read_text(encoding="utf-8")
    cible.write_text(mutant.source, encoding="utf-8")
    try:
        return not _tests_verts(mutant.module, copie, delai)[0]
    except subprocess.TimeoutExpired:
        DELAIS.append(mutant)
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
    modules = list(dict.fromkeys(m.module for m in liste))
    with tempfile.TemporaryDirectory() as racine, ThreadPoolExecutor(max_workers=travailleurs) as pool:
        copies = [_copie(Path(racine) / f"copie{i}") for i in range(max(travailleurs, len(modules)))]
        durees = dict(zip(modules, pool.map(_temoin, modules, copies), strict=False))
        print("Témoin vert : " + ", ".join(f"{m} {d:.0f} s" for m, d in durees.items()), flush=True)

        arret = threading.Event()

        def lot(i: int) -> list[tuple[Mutant, bool]]:
            sortie = []
            for m in liste[i::travailleurs]:
                if arret.is_set():  # un autre lot n'a pas pu juger : aucune note, inutile de continuer
                    break
                try:
                    tue = _tue(m, copies[i], max(DELAI_MIN_S, DELAI_TEMOINS * durees[m.module]))
                except EssaiImpossible:
                    arret.set()
                    raise
                sortie.append((m, tue))
                print(
                    f"  {'tué     ' if tue else 'SURVIVANT'} {m.module}:{m.ligne} {m.operateur} ({m.detail})",
                    flush=True,
                )
            return sortie

        return [r for resultats in pool.map(lot, range(travailleurs)) for r in resultats]


def modules_changes(reference: str) -> list[str]:
    """Modules mutés dont le fichier diffère de la référence git (branche, étiquette ou commit)."""
    # Fichiers suivis qui diffèrent, puis modules neufs que git ne suit pas encore.
    commandes = (["diff", "--name-only", reference], ["ls-files", "--others", "--exclude-standard"])
    sortie = ""
    for commande in commandes:
        res = subprocess.run(
            ["git", *commande, "--", "src/evalab"],
            cwd=RACINE,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if res.returncode:
            raise EssaiImpossible(f"référence git illisible ({reference}) : {res.stderr.strip()}")
        sortie += res.stdout
    changes = {ligne.removeprefix("src/evalab/") for ligne in sortie.splitlines()}
    return [m for m in MODULES if m in changes]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--module", action="append", help="Module à muter (défaut : tous).")
    parser.add_argument(
        "--modifies", metavar="REF", help="Seulement les modules changés depuis cette référence git."
    )
    parser.add_argument("--lister", action="store_true", help="Affiche les mutants sans les exécuter.")
    parser.add_argument("--travailleurs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    args = parser.parse_args()
    if args.travailleurs < 1 or (args.module and args.modifies):
        parser.error("--travailleurs vaut au moins 1 ; --module et --modifies ne vont pas ensemble")
    if inconnus := set(args.module or ()) - MODULES.keys():
        parser.error(f"module sans tests déclarés : {', '.join(sorted(inconnus))}")
    try:
        modules = args.module or (modules_changes(args.modifies) if args.modifies else list(MODULES))
    except EssaiImpossible as e:
        print(f"Aucune note : {e}", file=sys.stderr)
        return 2
    if not modules:
        print(f"Aucun module muté n'a changé depuis {args.modifies}.")
        return 0
    liste = [m for module in modules for m in mutants(module)]
    if args.lister:
        for m in liste:
            print(f"{m.module}:{m.ligne} {m.operateur} ({m.detail})")
        print(f"{len(liste)} mutants")
        return 0
    try:
        resultats = executer(liste, args.travailleurs)
    except EssaiImpossible as e:
        print(f"Aucune note : {e}", file=sys.stderr)
        return 2
    print("\nModule                  tués / mutants")
    for module in modules:
        du_module = [t for m, t in resultats if m.module == module]
        print(f"{module:24s}{sum(du_module):5d} / {len(du_module)}")
    tues = sum(t for _, t in resultats)
    taux = tues / len(resultats) if resultats else 0.0
    print(f"Total : {tues} / {len(resultats)} mutants tués = {taux:.1%} (seuil {SEUIL:.0%})")
    if DELAIS:
        print(
            f"  dont {len(DELAIS)} par délai dépassé (boucle infinie, ou machine trop chargée : à vérifier)"
        )
    return 0 if taux >= SEUIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
