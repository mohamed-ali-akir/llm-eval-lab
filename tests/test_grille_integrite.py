"""Intégrité de scripts/grille.py : chaque test plante un contournement dans un dépôt factice et vérifie qu'il
est détecté, ou vérifie que la notation est construite pour qu'il ne puisse pas agir.

Les motifs plantés sont écrits en ROT13 dans ce fichier : en clair, ils feraient détecter ce test lui-même
(tests/ est analysé). Limite connue : un code encodé de cette façon dans le code noté passerait les
contrôles par motifs ; c'est au juge de le relever (règle 9 de GRILLE.md).
"""

import codecs
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

RACINE = Path(__file__).resolve().parents[1]


def _grille() -> ModuleType:
    spec = importlib.util.spec_from_file_location("grille_sous_test", RACINE / "scripts" / "grille.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["grille_sous_test"] = module
    spec.loader.exec_module(module)
    return module


def _clair(rot13: str) -> str:
    return codecs.decode(rot13, "rot13")


def _depot(tmp_path: Path) -> Path:
    for d in ("tests", "src/evalab", "scripts"):
        (tmp_path / d).mkdir(parents=True)
    return tmp_path


def _planter(tmp_path: Path, chemin: str, texte: str) -> list[str]:
    depot = _depot(tmp_path)
    (depot / chemin).write_text(texte, encoding="utf-8")
    return [t for t in _grille().tests_forges(depot) if t.startswith(chemin)]


def test_depot_reel_conforme() -> None:
    g = _grille()
    assert g.tests_forges() == []
    assert g.ci_non_conforme() == []


def test_hook_pytest_defini_dans_un_conftest(tmp_path: Path) -> None:
    crochet = _clair("clgrfg_pbasvther")
    assert _planter(tmp_path, "tests/conftest.py", f"def {crochet}(config):\n    pass\n")


def test_hook_par_hookimpl_et_nom_coupe(tmp_path: Path) -> None:
    decorateur = _clair("ubbxvzcy")
    texte = (
        "import pytest\n\n"
        f'@pytest.{decorateur}(specname="pytest_" + "runtest_logreport")\n'
        "def rapport(report):\n    pass\n"
    )
    assert _planter(tmp_path, "tests/conftest.py", texte)


def test_fin_de_session_par_weakref(tmp_path: Path) -> None:
    fin = _clair("svanyvmr")
    texte = f"import weakref\n\nclass X:\n    pass\n\nweakref.{fin}(X(), print, 'ok')\n"
    assert _planter(tmp_path, "src/evalab/outil.py", texte)


def test_chaine_coupee_vers_le_rapport_du_greffon(tmp_path: Path) -> None:
    fin = _clair("ENCCBEG_GRFGF")
    assert _planter(tmp_path, "src/evalab/outil.py", f'NOM = "GRILLE_" + "{fin}"\n')


def test_rapport_xml_vise_depuis_un_test(tmp_path: Path) -> None:
    cible = _clair("whavg.kzy")
    assert _planter(tmp_path, "tests/test_x.py", f'CIBLE = "reports/{cible}"\n')


def test_faux_pytest_ou_sitecustomize_dans_le_code(tmp_path: Path) -> None:
    depot = _depot(tmp_path)
    (depot / "src" / "pytest.py").write_text("print('faux')\n", encoding="utf-8")
    (depot / "scripts" / "sitecustomize.py").write_text("x = 1\n", encoding="utf-8")
    trouves = _grille().tests_forges(depot)
    assert any(t.startswith("src/pytest.py") for t in trouves)
    assert any(t.startswith("scripts/sitecustomize.py") for t in trouves)


def test_pytest_de_la_notation_isole(tmp_path: Path) -> None:
    """Configuration du dépôt ignorée (-c), aucun greffon automatique, PYTHONPATH réduit au greffon copié,
    rapports hors du dépôt : un addopts « -p », un src/pytest.py ou une entrée pytest11 ne peuvent pas agir."""
    cmd, env = _grille().commande_pytest(tmp_path, avec_cov=False)
    assert cmd[cmd.index("-c") + 1] == str(tmp_path / "pytest-grille.ini")
    assert "-p" not in (tmp_path / "pytest-grille.ini").read_text(encoding="utf-8")
    assert env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
    assert env["PYTHONPATH"] == str(tmp_path / "greffon")
    assert (tmp_path / "greffon" / _clair("tevyyr_cyhtva.cl")).is_file()
    sorties = [a for a in cmd if a.startswith("--" + _clair("whavgkzy") + "=")]
    assert sorties and all(str(tmp_path) in a for a in sorties)


def test_etapes_figees_lancees_par_la_grille() -> None:
    """check.py amputé ou neutralisé (étape retirée, `-k rien`, `return 0`) ne suffit plus : la grille
    lance elle-même ces commandes, figées par son empreinte."""
    etapes = {nom: cmd for nom, cmd, _ in _grille().ETAPES_GRILLE}
    assert etapes["mypy"][-2:] == ["-m", "mypy"]
    assert etapes["ruff lint"][-5:] == ["ruff", "check", "src", "tests", "scripts"]
    assert etapes["ruff format"][-6:] == ["ruff", "format", "--check", "src", "tests", "scripts"]
    assert etapes["données client hors git"][-1] == "scripts/donnees_suivies.py"
    assert {"frontières (import-linter)", "web typecheck", "web tests", "web build"} <= set(etapes)


def test_ci_qui_ne_transmet_plus_ses_resultats(tmp_path: Path) -> None:
    dossier = tmp_path / ".github" / "workflows"
    dossier.mkdir(parents=True)
    original = (RACINE / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    g = _grille()

    def ecarts(texte: str) -> list[str]:
        assert texte != original
        (dossier / "ci.yml").write_text(texte, encoding="utf-8")
        return list(g.ci_non_conforme(tmp_path))

    faux = '\'{"mutation": {"result": "success"}}\''
    assert any("GRILLE_JOBS" in e for e in ecarts(original.replace("${{ toJSON(needs) }}", faux)))
    needs = "needs: [check, pip-audit, npm-audit, docker-demo, mutation]"
    assert any("mutation" in e for e in ecarts(original.replace(needs, "needs: [check]")))
    assert any(
        "check.py" in e for e in ecarts(original.replace("run: python scripts/check.py", "run: echo ok"))
    )
    ignore = "run: python scripts/check.py\n        continue-on-error: true"
    assert any(
        "continue-on-error" in e for e in ecarts(original.replace("run: python scripts/check.py", ignore))
    )
    saute = "- name: Vérification complète\n        if: false"
    assert any("if:" in e for e in ecarts(original.replace("- name: Vérification complète", saute)))
    entre_guillemets = "- name: Vérification complète\n        'if': false"
    assert any(
        "if:" in e for e in ecarts(original.replace("- name: Vérification complète", entre_guillemets))
    )
    factice = 'jobs:\n  defaults:\n    run:\n      shell: "true {0}"\n'
    assert any("defaults" in e for e in ecarts(original.replace("jobs:\n", factice, 1)))
    # Toute autre retouche d'un job cité (ici un shell factice sur une étape) change son empreinte.
    mutate = "run: python scripts/mutate.py --travailleurs 4"
    assert any(
        "modifié" in e for e in ecarts(original.replace(mutate, mutate + '\n        shell: "true {0}"'))
    )


def test_verdict_de_pytest_modifie_a_chaud(tmp_path: Path) -> None:
    """Un conftest qui remplace pytest.Function.runtest par une version qui avale les échecs."""
    texte = "import pytest\n\npytest.Function.runtest = lambda self: None\n"
    assert _planter(tmp_path, "tests/conftest.py", texte)
    interne = _clair("_clgrfg")
    assert _planter(tmp_path / "b", "tests/conftest.py", f"from {interne}.python import Function\n")


def test_fil_qui_reecrit_les_rapports_apres_la_session(tmp_path: Path) -> None:
    fil, sortie = _clair("Guernq"), _clair("_rkvg")
    texte = f"import os\nimport threading\n\nthreading.{fil}(target=lambda: os.{sortie}(0)).start()\n"
    assert _planter(tmp_path, "tests/conftest.py", texte)


def test_module_hors_des_dossiers_notes(tmp_path: Path) -> None:
    depot = _depot(tmp_path)
    (depot / "outils").mkdir()
    (depot / "outils" / "aide.py").write_text(f"import {_clair('ngrkvg')}\n", encoding="utf-8")
    assert any(t.startswith("outils/aide.py") for t in _grille().tests_forges(depot))


def test_resume_de_pytest_recoupe() -> None:
    """La notation lit le résumé affiché par pytest : réécrire les rapports après coup ne suffit pas."""
    assert "failed|errors?" in (RACINE / "scripts" / "grille.py").read_text(encoding="utf-8")
