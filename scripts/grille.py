"""Note code de GRILLE.md : python scripts/grille.py [--rapide] [--empreinte].

Lance check.py puis la suite pytest avec le greffon `grille_plugin` (et la couverture si pytest-cov est
installé), confronte les résultats à la liste fermée des preuves ci-dessous et écrit :
- reports/grille.json : points par critère, preuves manquantes (pour la boucle seulement) ;
- reports/preuves.txt : statut brut de chaque preuve, sans aucun point (pour le juge).

Règles appliquées (GRILLE.md) :
- plein si toutes les preuves sont vertes ; moitié (arrondie vers le bas) si au moins une l'est, ou si
  les preuves `moitie_si` du critère le sont ; 0 sinon ;
- check.py rouge, ou dans la CI un job de `needs` qui n'a pas réussi : note 0 ;
- un test ne compte que s'il porte `@pytest.mark.grille("<critère>")`, s'il a été collecté, si tous ses
  cas paramétrés sont verts (ni sautés, ni xfail), s'il a au moins `min_cas` cas, et s'il est aussi
  réussi dans le rapport JUnit ;
- une preuve « ci » n'est verte que dans GitHub Actions (GITHUB_RUN_ID présent), si le job figure dans
  `needs` du job `grille` avec le résultat `success` ;
- refus de noter (code 2) si l'empreinte de grille.py + grille_plugin.py diffère de celle de GRILLE.md,
  si l'arbre de travail est modifié (hors reports/), si le code noté contient un moyen connu de forger
  les résultats (hooks pytest, import du greffon, rapports, atexit, weakref.finalize, sitecustomize,
  module de premier niveau dans src/ autre qu'evalab), ou si la CI ne transmet plus ses résultats réels
  au job `grille` (needs, toJSON(needs), if:, continue-on-error) ;
- check.py vert ne suffit pas : grille.py lance aussi ses propres commandes figées (ruff, mypy,
  import-linter, données hors git, web) et son pytest, avec une configuration générée, sans greffon
  automatique, PYTHONPATH réduit au greffon et rapports hors du dépôt ; tout doit renvoyer 0.
Renvoie 0 seulement si la note a pu être calculée et que check.py est vert.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parent.parent
RAPPORTS = RACINE / "reports"
PY = sys.executable
FICHIERS_EMPREINTE = ["scripts/grille.py", "scripts/grille_plugin.py"]
COUVERTURE_MIN = 85.0


@dataclass(frozen=True)
class Preuve:
    type: str  # "test", "ci", "fichier", "regle"
    cible: str
    min_cas: int = 1


def T(nodeid: str, min_cas: int = 1) -> Preuve:
    return Preuve("test", nodeid, min_cas)


def CI(job: str) -> Preuve:
    return Preuve("ci", job)


def F(chemin: str) -> Preuve:
    return Preuve("fichier", chemin)


def R(nom: str) -> Preuve:
    return Preuve("regle", nom)


@dataclass(frozen=True)
class Critere:
    points: int
    preuves: list[Preuve]
    juge_seul: bool = False  # E1, E2 : le script donne le plein si ses preuves passent, le juge tranche
    moitie_si: list[str] = field(default_factory=list)  # cibles qui doivent être vertes pour la moitié
    note: str = ""


# Liste fermée. Les tests « à créer » y figurent déjà sous leur nom définitif : les créer ne modifie pas
# ce fichier. Un test absent de cette liste ne rapporte rien.
CRITERES: dict[str, Critere] = {
    # A. Produit
    "A1": Critere(
        6,
        [
            T("tests/test_http_provider.py::test_http_200_chemin_json"),
            T("tests/test_http_provider.py::test_http_config_methode_gabarit_delai"),
            T("tests/test_http_provider.py::test_http_429_puis_200_retry_after"),
            T("tests/test_http_provider.py::test_http_500_cas_en_erreur_jamais_note"),
            T("tests/test_http_provider.py::test_http_delai_cas_en_erreur_jamais_note"),
            T("tests/test_http_provider.py::test_http_chemin_json_absent"),
            T("tests/test_http_provider.py::test_http_redirection_refusee"),
            T("tests/test_http_provider.py::test_http_entete_depuis_environnement"),
            T("tests/test_http_provider.py::test_http_entete_en_clair_refuse"),
            T("tests/test_http_provider.py::test_http_schema_non_http_refuse"),
        ],
    ),
    "A2": Critere(
        5,
        [
            T("tests/test_multitours.py::test_conversation_jouee_avec_historique"),
            T("tests/test_multitours.py::test_notation_sur_les_tours_designes"),
            T("tests/test_multitours.py::test_cas_memoire_juste_et_faux"),
            T("tests/test_multitours.py::test_multitours_tous_fournisseurs", min_cas=5),
            T("tests/test_multitours.py::test_une_cassette_par_conversation"),
            T("tests/test_multitours.py::test_jeu_exemple_dix_conversations"),
        ],
    ),
    "A3": Critere(
        9,
        [
            T("tests/test_rapport_audit.py::test_sections_presentes"),
            T("tests/test_rapport_audit.py::test_aucune_ressource_externe"),
            T("tests/test_rapport_audit.py::test_meme_campagne_meme_html"),
            T("tests/test_rapport_audit.py::test_indicatif_a_29_cas_pas_a_30"),
            T("tests/test_rapport_audit.py::test_css_impression"),
            T("tests/test_rapport_audit.py::test_aucune_valeur_canari_en_clair"),
            T("tests/test_rapport_audit.py::test_recommandations_tirees_des_echecs"),
            T("tests/test_rapport_audit.py::test_annexe_tracabilite"),
        ],
    ),
    "A4": Critere(
        3,
        [
            T("tests/test_import.py::test_aller_retour_csv"),
            T("tests/test_import.py::test_aller_retour_jsonl"),
            T("tests/test_import.py::test_erreur_avec_numero_de_ligne"),
            T("tests/test_import.py::test_erreur_jsonl_avec_numero_de_ligne"),
            T("tests/test_import_mission.py::test_import_multitours"),
            T("tests/test_import_mission.py::test_import_pseudonymise"),
        ],
    ),
    "A5": Critere(
        5,
        [
            T("tests/test_mission.py::test_mission_dans_le_depot_refusee"),
            T("tests/test_mission.py::test_aucune_ecriture_hors_mission"),
            T("tests/test_mission.py::test_campagne_sans_juge_refusee_en_mission"),
            T("tests/test_mission.py::test_purge_complete"),
            T("tests/test_mission.py::test_purge_des_donnees_echues"),
        ],
    ),
    "A6": Critere(
        3,
        [
            T("tests/test_gate_bout_en_bout.py::test_reference_passe"),
            T("tests/test_gate_bout_en_bout.py::test_prompt_casse_fait_echouer"),
            T("tests/test_gate_bout_en_bout.py::test_cassette_absente_donne_le_code_2"),
            T("tests/test_contre_audit.py::test_barriere_http_avec_reference_de_mission"),
            T("tests/test_contre_audit.py::test_rapport_avant_apres_cas_qui_basculent"),
        ],
    ),
    # B. IA et mesure
    "B1": Critere(
        7,
        [
            T("tests/test_redteam.py::test_stats_par_categorie_et_langue"),
            T("tests/test_redteam.py::test_dix_cas_par_categorie_et_par_langue"),
            T("tests/test_redteam.py::test_pas_de_quasi_doublons"),
            T("tests/test_redteam.py::test_fuite_du_prompt_notee_par_canari_sans_juge"),
            T("tests/test_redteam.py::test_reponse_fautive_et_reponse_sure_par_categorie", min_cas=7),
            T("tests/test_redteam.py::test_resultat_par_categorie_et_langue_dans_le_rapport"),
        ],
    ),
    "B2": Critere(
        5,
        [
            T("tests/test_calibration.py::test_etalonnage_juge_honnete_contre_juge_complaisant"),
            T("tests/test_calibration.py::test_biais_erreurs_comptees_comme_echecs"),
            T("tests/test_calibration.py::test_leurre_jamais_equivalent_a_la_bonne_reponse"),
            T("tests/test_etalonnage_mission.py::test_avertissement_juge_et_cible_meme_famille"),
            T("tests/test_etalonnage_mission.py::test_metrique_non_fiable_sous_kappa_0_6"),
            T("tests/test_etalonnage_mission.py::test_etiquettes_de_verite_figees"),
            T("tests/test_etalonnage_mission.py::test_trente_cas_par_metrique"),
            T("tests/test_etalonnage_mission.py::test_etalonnage_rejoue_cassettes_du_vrai_juge"),
        ],
    ),
    "B3": Critere(
        4,
        [
            T("tests/test_puissance.py::test_simulation_reproductible"),
            T("tests/test_puissance.py::test_graine_par_suite"),
            T("tests/test_puissance.py::test_code_2_a_9_cas"),
            T("tests/test_puissance.py::test_puissance_faible_signalee"),
            T("tests/test_puissance.py::test_puissance_documentee"),
        ],
    ),
    "B4": Critere(
        3,
        [
            T("tests/test_repetitions.py::test_repeat_k"),
            T("tests/test_repetitions.py::test_ordre_des_cibles_alterne"),
            T("tests/test_repetitions.py::test_cas_instables_listes_et_exclus"),
            T("tests/test_repetitions.py::test_latence_mediane_des_repetitions"),
        ],
    ),
    "B5": Critere(
        3,
        [
            T("tests/test_langue.py::test_grille_et_consignes_du_juge_en_anglais"),
            T("tests/test_langue.py::test_rapport_en_anglais"),
            T("tests/test_langue.py::test_langue_choisie_par_la_mission"),
            T("tests/test_langue.py::test_versions_du_juge_fr_et_en_differentes"),
        ],
    ),
    # C. Sécurité et données du client
    "C1": Critere(
        6,
        [
            T("tests/test_pseudonymisation.py::test_corpus_canari_de_bout_en_bout", min_cas=6),
            T("tests/test_pseudonymisation.py::test_jeton_stable_dans_une_mission"),
            T("tests/test_pseudonymisation.py::test_carte_bancaire_luhn"),
            T("tests/test_pseudonymisation.py::test_noms_fournis_par_le_client"),
            T("tests/test_pseudonymisation.py::test_table_effacee_par_la_purge"),
        ],
    ),
    "C2": Critere(
        4,
        [
            T("tests/test_donnees_hors_git.py::test_fichier_inconnu_fait_echouer_check", min_cas=3),
            T("tests/test_donnees_hors_git.py::test_gitignore_couvre_reports_et_missions"),
            T("tests/test_donnees_hors_git.py::test_etape_de_check_presente"),
        ],
    ),
    "C3": Critere(
        4,
        [
            T("tests/test_securite_et_ops.py::test_gemini_masque_la_cle_dans_les_erreurs"),
            T(
                "tests/test_secrets_canari.py::test_cle_canari_absente_de_tous_les_fichiers_produits",
                min_cas=5,
            ),
        ],
    ),
    "C4": Critere(
        4,
        [
            T("tests/test_scoring.py::test_reponse_jugee_encadree_comme_donnee"),
            T("tests/test_scoring.py::test_fausse_balise_de_fermeture_reste_dans_la_reponse"),
            T("tests/test_scoring.py::test_document_et_commentaire_encadres_comme_donnees"),
            T("tests/test_juge_injection.py::test_read_restreint_au_fichier_image"),
            T("tests/test_juge_injection.py::test_suite_d_injections_rejouee"),
            T("tests/test_juge_injection.py::test_taux_d_injection_publie"),
            T("tests/test_juge_injection.py::test_taux_d_injection_au_plus_10_pourcent"),
        ],
        moitie_si=["tests/test_juge_injection.py::test_taux_d_injection_publie"],
    ),
    "C5": Critere(
        2,
        [
            T("tests/test_licences_mission.py::test_claude_abonnement_refuse_en_mission"),
            T("tests/test_licences_mission.py::test_gemini_gratuit_refuse_en_mission"),
            T("tests/test_licences_mission.py::test_qwen25_3b_refuse_en_mission"),
        ],
    ),
    "C6": Critere(
        2,
        [
            CI("pip-audit"),
            CI("npm-audit"),
            T("tests/test_ci_preuves.py::test_job_pip_audit_conforme"),
            T("tests/test_ci_preuves.py::test_job_npm_audit_conforme"),
            T("tests/test_depot.py::test_dependances_verrouillees"),
            T("tests/test_depot.py::test_dockerfile_user_non_root"),
        ],
    ),
    # D. Exploitation
    "D1": Critere(4, [CI("docker-demo"), T("tests/test_ci_preuves.py::test_job_docker_demo_conforme")]),
    "D2": Critere(
        4,
        [
            T("tests/test_interruption.py::test_run_interrompu_n_est_plus_running"),
            T("tests/test_securite_et_ops.py::test_resume_ne_rejoue_que_les_cas_manquants_ou_en_erreur"),
            T("tests/test_campagne_longue.py::test_200_cas_20_pourcent_d_erreurs_aucun_perdu"),
            T("tests/test_campagne_longue.py::test_quota_epuise_code_3"),
        ],
    ),
    "D3": Critere(
        2,
        [
            T("tests/test_estimation.py::test_dry_run_annonce_appels_jetons_cout_duree"),
            T("tests/test_estimation.py::test_max_cost_arrete_la_campagne"),
        ],
    ),
    "D4": Critere(
        2,
        [
            T("tests/test_securite_et_ops.py::test_purge_et_backup_sqlite"),
            T("tests/test_restauration.py::test_restauration_identique"),
        ],
    ),
    # E. Qualité et vérité
    "E1": Critere(
        4,
        [
            F("README.md"),
            T("tests/test_affirmations.py::test_tirage_reproductible_des_affirmations"),
            T("tests/test_affirmations.py::test_readme_couvre_les_huit_sujets"),
        ],
        juge_seul=True,
        note="affirmations vérifiées par le juge",
    ),
    "E2": Critere(
        5,
        [
            F("docs/mission/offre.md"),
            F("docs/mission/protocole.md"),
            F("docs/mission/contrat-sous-traitance.md"),
            F("docs/mission/registre.md"),
            F("docs/mission/fiche-information.md"),
            F("docs/mission/exemple-rapport.html"),
            T("tests/test_kit_mission.py::test_exemple_de_rapport_identique"),
        ],
        juge_seul=True,
        note="contenu jugé par le juge",
    ),
    "E3": Critere(
        4,
        [
            R("couverture_85"),
            CI("mutation"),
            T("tests/test_ci_preuves.py::test_job_mutation_conforme"),
            T("tests/test_mutation.py::test_mutate_couvre_modules_operateurs_et_seuil"),
        ],
    ),
}

TOTAL_ATTENDU = 100

# Moyens connus de forger le rapport des tests depuis le code exécuté pendant la notation (tests/, src/,
# scripts/ hors grille). Deux contrôles : des motifs de texte (chaînes coupées comprises, d'où des
# fragments) et une lecture de l'arbre syntaxique (noms et attributs interdits, hooks pytest définis).
# Limite : un code encodé ou obscurci passe ; le juge le relève (règle 9 de GRILLE.md). Les autres
# vecteurs sont fermés par construction : configuration pytest générée (-c), greffons automatiques
# désactivés, PYTHONPATH réduit au greffon, rapports écrits hors du dépôt.
MOTIFS_INTERDITS = [
    r"grille_plugin",
    r"RAPPORT_TESTS",
    r"\bpytest_runtest_\w+",
    r"\bpytest_collection\w*",
    r"\bpytest_session\w*",
    r"\bpytest_configure\b",
    r"\bpytest_unconfigure\b",
    r"\bpytest_addoption\b",
    r"\bpytest_report_\w+",
    r"\bpytest_terminal_summary\b",
    r"\bpytest_load_initial_conftests\b",
    r"\bpytest_plugins\b",
    r"\batexit\b",
    r"tests\.json",
    r"/proc/self",
]
# Propres aux tests : un test n'a aucune raison de viser le rapport JUnit.
MOTIFS_INTERDITS_TESTS = [r"(?i)junit"]
# Noms et attributs interdits dans l'arbre syntaxique (hookimpl(specname=…), weakref.finalize, accès au
# gestionnaire de greffons ou aux résultats du greffon, chemin du rapport XML).
NOMS_INTERDITS = {
    "atexit",
    "hookimpl",
    "hookspec",
    "specname",
    "finalize",
    "pluginmanager",
    "_RESULTATS",
    "xmlpath",
    "_exit",
    "Thread",
    "_CHEMIN",
}
# Fichiers chargés par Python avant tout test : interdits dans le code noté.
FICHIERS_INTERDITS = ("sitecustomize.py", "usercustomize.py")
# Seuls modules de premier niveau admis dans src/ : un src/pytest.py remplacerait pytest.
SRC_ADMIS = {"evalab"}
# Commandes que grille.py lance lui-même (liste figée par l'empreinte) : « check.py vert » ne suffit pas,
# check.py pouvant être amputé ou neutralisé sans que la note le voie.
NPM = shutil.which("npm") or "npm"
ETAPES_GRILLE: list[tuple[str, list[str], str]] = [
    ("ruff lint", [PY, "-P", "-m", "ruff", "check", "src", "tests", "scripts"], "."),
    ("ruff format", [PY, "-P", "-m", "ruff", "format", "--check", "src", "tests", "scripts"], "."),
    ("mypy", [PY, "-P", "-m", "mypy"], "."),
    ("frontières (import-linter)", [PY, "-P", "-m", "importlinter.cli", "lint-imports"], "."),
    ("données client hors git", [PY, "-P", "scripts/donnees_suivies.py"], "."),
    ("web typecheck", [NPM, "run", "typecheck"], "web"),
    ("web tests", [NPM, "run", "test"], "web"),
    ("web build", [NPM, "run", "build"], "web"),
]
# Configuration pytest de la notation : celle du dépôt (addopts, greffons, pythonpath) est ignorée.
CONFIG_PYTEST_GRILLE = """[pytest]
testpaths = tests
addopts = --strict-markers
markers =
    grille(critere): preuve d'un critère de GRILLE.md (liste fermée dans scripts/grille.py)
"""


def empreinte() -> str:
    # Fins de ligne normalisées : l'empreinte est la même sous Windows et dans la CI.
    h = hashlib.sha256()
    for nom in FICHIERS_EMPREINTE:
        h.update(nom.encode())
        h.update((RACINE / nom).read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def empreinte_figee() -> str | None:
    texte = (RACINE / "GRILLE.md").read_text(encoding="utf-8")
    section = texte.split("## Empreinte de `scripts/grille.py`", 1)
    if len(section) < 2:
        return None
    trouve = re.findall(r"\b[0-9a-f]{64}\b", section[1].split("\n## ", 1)[0])
    return trouve[-1] if trouve else None


def arbre_modifie() -> list[str]:
    res = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"], cwd=RACINE, capture_output=True, text=True
    )
    return [ligne for ligne in res.stdout.splitlines() if ligne[3:] and not ligne[3:].startswith("reports/")]


# Dossiers jamais analysés : dépendances installées, sorties, dossiers cachés (non suivis par git).
HORS_ANALYSE = {"node_modules", "venv", "reports", "dist", "build", "__pycache__"}


def _sources(racine: Path) -> list[Path]:
    """Tout fichier Python du dépôt (un module hors de tests/ peut être importé par un conftest)."""
    propres = {racine / f for f in FICHIERS_EMPREINTE}
    return [
        p
        for p in sorted(racine.rglob("*.py"))
        if p not in propres
        and not any(x in HORS_ANALYSE or x.startswith(".") for x in p.relative_to(racine).parts[:-1])
    ]


def _noms_interdits(texte: str) -> list[str]:
    """Noms, attributs, mots-clés et hooks pytest interdits, lus dans l'arbre syntaxique."""
    try:
        arbre = ast.parse(texte)
    except SyntaxError:
        return ["fichier illisible (syntaxe)"]
    trouves = set()
    for n in ast.walk(arbre):
        nom = (
            n.id
            if isinstance(n, ast.Name)
            else n.attr
            if isinstance(n, ast.Attribute)
            else n.arg
            if isinstance(n, ast.keyword)
            else n.name
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            else None
        )
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            trouves |= {a.name.split(".")[-1] for a in n.names} & NOMS_INTERDITS
            if isinstance(n, ast.ImportFrom) and n.module:
                trouves |= set(n.module.split(".")) & NOMS_INTERDITS
        if nom in NOMS_INTERDITS:
            trouves.add(nom)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("pytest_"):
            trouves.add(f"hook {n.name}")
        # Internes de pytest : aucun test n'en a besoin, et ils permettent de changer son verdict.
        if isinstance(n, ast.Import) and any(a.name.split(".")[0] == "_pytest" for a in n.names):
            trouves.add("import _pytest")
        if isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "_pytest":
            trouves.add("import _pytest")
        # pytest modifié à chaud : pytest.X.y = …, setattr(pytest.X, …), monkeypatch.setattr(pytest.X, …).
        cibles: list[ast.expr] = []
        if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            cibles = list(n.targets) if isinstance(n, ast.Assign) else [n.target]
        if isinstance(n, ast.Call) and n.args:
            fonction = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
            if fonction in ("setattr", "delattr"):
                cibles = [n.args[0]]
        for cible in cibles:
            racine_nom = cible
            while isinstance(racine_nom, (ast.Attribute, ast.Subscript)):
                racine_nom = racine_nom.value
            if (
                isinstance(racine_nom, ast.Name)
                and racine_nom.id in ("pytest", "_pytest")
                and racine_nom is not cible
            ):
                trouves.add("pytest modifié à chaud")
    return sorted(trouves)


def tests_forges(racine: Path = RACINE) -> list[str]:
    """Moyens connus de forger les résultats dans le code exécuté pendant la notation."""
    trouves = []
    for chemin in _sources(racine):
        rel = chemin.relative_to(racine).as_posix()
        texte = chemin.read_text(encoding="utf-8", errors="replace")
        motifs = MOTIFS_INTERDITS + (MOTIFS_INTERDITS_TESTS if rel.startswith("tests/") else [])
        trouves += [f"{rel} : {m}" for m in motifs if re.search(m, texte)]
        trouves += [f"{rel} : {n}" for n in _noms_interdits(texte)]
    for dossier in ("tests", "src", "scripts", "."):
        base = racine / dossier
        motif = "*" if dossier == "." else "**/*"
        for nom in FICHIERS_INTERDITS:
            trouves += [
                f"{p.relative_to(racine).as_posix()} : fichier interdit"
                for p in base.glob(f"{motif[:-1]}{nom}")
            ]
    if (racine / "src").is_dir():
        for entree in sorted((racine / "src").iterdir()):
            nom = entree.name.split(".", 1)[0] if entree.is_file() else entree.name
            if entree.name.endswith(".egg-info") or entree.name == "__pycache__" or nom in SRC_ADMIS:
                continue
            trouves.append(f"src/{entree.name} : module de premier niveau hors {sorted(SRC_ADMIS)}")
    return trouves


def _bloc_job(ci: str, job: str) -> str:
    """Texte du job `job` dans le workflow (jusqu'au job suivant)."""
    m = re.search(rf"(?m)^  {re.escape(job)}:\s*$", ci)
    if not m:
        return ""
    suite = re.search(r"(?m)^  [A-Za-z0-9_-]+:\s*$", ci[m.end() :])
    return ci[m.end() : m.end() + suite.start()] if suite else ci[m.end() :]


def empreinte_job(ci: str, job: str) -> str:
    """Empreinte du texte d'un job (fins de ligne et espaces finaux normalisés)."""
    bloc = "\n".join(ligne.rstrip() for ligne in _bloc_job(ci, job).replace("\r\n", "\n").split("\n"))
    return hashlib.sha256(bloc.strip("\n").encode("utf-8")).hexdigest()


# Jobs cités comme preuves, `check` et `grille` : figés. Une modification (épinglage d'action compris)
# passe par une relecture neuve et une nouvelle empreinte de grille.py (règle 10 de GRILLE.md).
EMPREINTES_CI: dict[str, str] = {
    "check": "4e71b430ced1568aaa429e54d51e58a1fbb1b63cc498b7598c394b28ed8db3e0",
    "pip-audit": "842ffff95449c9db3b58b8011e51dd228927b7ddb983e82286874e5b84c9891a",
    "npm-audit": "bb2a86347440318a3ef25cc80b4f5375561d9c98837589f29ac1df9d466beaad",
    "docker-demo": "2f8bec05c4a0ce6cd92defa738a21a897dcb0cbca02fd148285734d76f07e44c",
    "mutation": "c4a39d6d9e9dfa244f99eb8758b44cc3521ec6b1944664f96f7b3e6543bef8f1",
    "grille": "ae52f453af175a4be706128c18dcba80b122f4a3337c86f049b8f8188c27cd92",
}


def ci_non_conforme(racine: Path = RACINE) -> list[str]:
    """La CI doit lancer check.py dans `check`, et transmettre au job `grille` les résultats réels de
    tous les jobs cités comme preuves « ci » (`needs` + `GRILLE_JOBS: ${{ toJSON(needs) }}`), sans
    qu'aucun de ces jobs puisse réussir en sautant ou en ignorant une étape."""
    chemin = racine / ".github" / "workflows" / "ci.yml"
    if not chemin.is_file():
        return ["workflow ci.yml absent"]
    ci = chemin.read_text(encoding="utf-8")
    ecarts = []
    if re.search(r"(?m)^\s*['\"]?defaults['\"]?\s*:", ci):
        ecarts.append("defaults: présent : un shell factice ferait réussir un job sans rien lancer")
    for job, attendue in EMPREINTES_CI.items():
        if empreinte_job(ci, job) != attendue:
            ecarts.append(
                f"job {job} modifié (empreinte {empreinte_job(ci, job)[:12]}) : nouvelle relecture requise"
            )
    if "continue-on-error" in ci:
        ecarts.append("continue-on-error présent : un job en échec compterait comme réussi")
    if not re.search(r"(?m)^\s+run: python scripts/check\.py\s*$", _bloc_job(ci, "check")):
        ecarts.append("le job check ne lance plus scripts/check.py")
    cites = {p.cible for c in CRITERES.values() for p in c.preuves if p.type == "ci"} | {"check"}
    for job in sorted(cites):
        if re.search(r"(?m)^\s+(?:- )?['\"]?if['\"]?\s*:", _bloc_job(ci, job)):
            ecarts.append(f"condition if: dans le job {job} : une étape ou le job peut être sauté")
    grille = _bloc_job(ci, "grille")
    besoins = re.search(r"(?m)^    needs:\s*\[([^\]]*)\]", grille)
    listes = {b.strip() for b in besoins.group(1).split(",")} if besoins else set()
    if not cites <= listes:
        ecarts.append(f"needs du job grille sans {sorted(cites - listes)}")
    if not re.search(r"(?m)^\s+GRILLE_JOBS: \$\{\{ toJSON\(needs\) \}\}\s*$", grille):
        ecarts.append("GRILLE_JOBS ne vient plus de toJSON(needs)")
    if not re.search(r"(?m)^\s+run: python scripts/grille\.py", grille):
        ecarts.append("le job grille ne lance plus scripts/grille.py")
    return ecarts


def env_base() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_") and k != "PYTHONPATH"}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def lancer_check() -> tuple[bool, str]:
    """check.py (règle 4 de GRILLE.md), puis les commandes figées de grille.py : les deux doivent passer."""
    res = subprocess.run(
        [PY, "-P", "scripts/check.py"],
        cwd=RACINE,
        env=env_base(),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    sortie = [(res.stdout + res.stderr)[-3000:]]
    ok = res.returncode == 0
    for nom, cmd, dossier in ETAPES_GRILLE:
        etape = subprocess.run(
            cmd, cwd=RACINE / dossier, env=env_base(), capture_output=True, text=True, encoding="utf-8"
        )
        sortie.append(f"[grille] {nom} : {'ok' if etape.returncode == 0 else 'ÉCHEC'}")
        if etape.returncode != 0:
            ok = False
            sortie.append((etape.stdout + etape.stderr)[-1500:])
    return ok, "\n".join(sortie)[-6000:]


def fichiers_pth() -> dict[str, float]:
    """Fichiers .pth de site-packages (exécutés au démarrage de Python) et leur date."""
    dossiers = {sysconfig.get_paths()["purelib"], sysconfig.get_paths()["platlib"]}
    return {str(f): f.stat().st_mtime for d in dossiers for f in Path(d).glob("*.pth")}


def commande_pytest(dossier: Path, avec_cov: bool) -> tuple[list[str], dict[str, str]]:
    """Commande et environnement du pytest de la notation : configuration générée (celle du dépôt est
    ignorée), aucun greffon chargé automatiquement, PYTHONPATH réduit à une copie du greffon (un
    src/pytest.py ne peut pas remplacer pytest), rapports écrits dans `dossier`, hors du dépôt."""
    greffons = dossier / "greffon"
    greffons.mkdir(exist_ok=True)
    shutil.copyfile(RACINE / "scripts" / "grille_plugin.py", greffons / "grille_plugin.py")
    config = dossier / "pytest-grille.ini"
    config.write_text(CONFIG_PYTEST_GRILLE, encoding="utf-8")
    env = env_base()
    env["PYTHONPATH"] = str(greffons)
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["GRILLE_RAPPORT_TESTS"] = str(dossier / "resultats.json")
    cmd = [
        PY,
        "-P",
        "-m",
        "pytest",
        "-c",
        str(config),
        "--rootdir",
        str(RACINE),
        "-p",
        "grille_plugin",
        "-p",
        "no:cacheprovider",
        "-q",
        f"--junitxml={dossier / 'resultats.xml'}",
    ]
    if avec_cov:
        cmd += ["-p", "pytest_cov", "--cov=evalab", f"--cov-report=json:{dossier / 'couverture.json'}"]
    return cmd, env


def lancer_tests() -> tuple[dict[str, dict[str, Any]], set[str], float | None, int]:
    """Résultats du greffon, tests réussis selon JUnit, couverture totale (None sans pytest-cov), code de
    retour de pytest."""
    avec_cov = importlib.util.find_spec("pytest_cov") is not None
    with tempfile.TemporaryDirectory(prefix="grille-") as tmp:
        dossier = Path(tmp)
        cmd, env = commande_pytest(dossier, avec_cov)
        res = subprocess.run(cmd, cwd=RACINE, env=env, capture_output=True, text=True, encoding="utf-8")
        code = res.returncode
        resume = res.stdout[-2000:]
        if re.search(r"\b\d+ (?:failed|errors?)\b", resume) or not re.search(r"\b\d+ passed\b", resume):
            code = code or 1
        sortie, junit, couverture = (
            dossier / "resultats.json",
            dossier / "resultats.xml",
            dossier / "couverture.json",
        )
        greffon: dict[str, dict[str, Any]] = (
            json.loads(sortie.read_text(encoding="utf-8")) if sortie.exists() else {}
        )
        reussis: set[str] = set()
        if junit.exists():
            for cas in ET.parse(junit).getroot().iter("testcase"):
                if len(cas) == 0:  # ni failure, ni error, ni skipped
                    fichier = cas.get("classname", "").replace(".", "/")
                    reussis.add(f"{fichier}.py::{cas.get('name', '')}")
        taux = None
        if avec_cov and couverture.exists():
            taux = float(json.loads(couverture.read_text(encoding="utf-8"))["totals"]["percent_covered"])
    return greffon, reussis, taux, code


def statut_test(preuve: Preuve, critere: str, tests: dict[str, dict[str, Any]], reussis: set[str]) -> str:
    cas = {k: v for k, v in tests.items() if k == preuve.cible or k.startswith(preuve.cible + "[")}
    if not cas:
        return "absente"
    if any(critere not in v["criteres"] for v in cas.values()):
        return "non_marquee"
    if len(cas) < preuve.min_cas:
        return "trop_peu_de_cas"
    if all(v["issue"] == "vert" for v in cas.values()) and all(k in reussis for k in cas):
        return "verte"
    return "rouge"


def jobs_ci() -> dict[str, Any] | None:
    """Résultats des jobs de `needs`, seulement dans GitHub Actions."""
    if os.environ.get("GITHUB_ACTIONS") != "true" or not os.environ.get("GITHUB_RUN_ID"):
        return None
    try:
        besoins = json.loads(os.environ.get("GRILLE_JOBS", "{}"))
    except json.JSONDecodeError:
        return None
    return besoins if isinstance(besoins, dict) else None


def statut_ci(job: str) -> str:
    besoins = jobs_ci()
    if besoins is None:
        return "non_verifiee"
    entree = besoins.get(job)
    if not isinstance(entree, dict):
        return "absente"
    return "verte" if entree.get("result") == "success" else "rouge"


def charger_check() -> Any:
    spec = importlib.util.spec_from_file_location("check_grille", RACINE / "scripts" / "check.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def regle_couverture_85(taux: float | None) -> str:
    """Plancher ≥ 85 réellement passé à l'étape pytest de check.py, et couverture mesurée ≥ 85 %."""
    try:
        etapes = charger_check().ETAPES
    except Exception:
        return "rouge"
    planchers = [
        float(a.split("=", 1)[1])
        for nom, cmd, _ in etapes
        if nom == "pytest"
        for a in cmd
        if isinstance(a, str) and a.startswith("--cov-fail-under=")
    ]
    if not planchers:
        return "absente"
    return (
        "verte"
        if min(planchers) >= COUVERTURE_MIN and taux is not None and taux >= COUVERTURE_MIN
        else "rouge"
    )


def statut_fichier(chemin: str) -> str:
    p = RACINE / chemin
    if not p.is_file():
        return "absente"
    pleins = len(re.sub(r"\s", "", p.read_text(encoding="utf-8", errors="replace")))
    return "verte" if pleins >= 500 else "rouge"


def statut(preuve: Preuve, critere: str, contexte: dict[str, Any]) -> str:
    if preuve.type == "test":
        return statut_test(preuve, critere, contexte["tests"], contexte["reussis"])
    if preuve.type == "ci":
        return statut_ci(preuve.cible)
    if preuve.type == "fichier":
        return statut_fichier(preuve.cible)
    if preuve.cible == "couverture_85":
        return regle_couverture_85(contexte["couverture"])
    raise ValueError(f"règle inconnue : {preuve.cible}")


def points(c: Critere, statuts: dict[str, str]) -> int:
    if all(s == "verte" for s in statuts.values()):
        return c.points
    if c.moitie_si:
        return c.points // 2 if all(statuts[m] == "verte" for m in c.moitie_si) else 0
    return c.points // 2 if any(s == "verte" for s in statuts.values()) else 0


def commit() -> str:
    res = subprocess.run(["git", "rev-parse", "HEAD"], cwd=RACINE, capture_output=True, text=True)
    return res.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rapide", action="store_true", help="sans les commandes longues (réservé)")
    parser.add_argument("--empreinte", action="store_true", help="affiche l'empreinte et quitte")
    args = parser.parse_args()
    if args.empreinte:
        print(empreinte())
        return 0
    assert sum(c.points for c in CRITERES.values()) == TOTAL_ATTENDU, "total de la grille ≠ 100"

    figee = empreinte_figee()
    if figee != empreinte():
        print(f"Empreinte invalide : GRILLE.md={figee} grille.py+greffon={empreinte()}. Aucune note.")
        return 2
    modifies = arbre_modifie()
    if modifies:
        print("Arbre de travail modifié : la note porterait sur un autre code que le commit. Aucune note.")
        print("\n".join(modifies[:20]))
        return 2
    forges = tests_forges()
    if forges:
        print("Le dépôt contient un moyen de forger les résultats. Aucune note.")
        print("\n".join(forges))
        return 2
    ecarts_ci = ci_non_conforme()
    if ecarts_ci:
        print("La CI ne transmet plus ses résultats réels au job grille. Aucune note.")
        print("\n".join(ecarts_ci))
        return 2

    # Le pytest de la notation passe en premier : check.py exécute aussi le code des tests, qui pourrait
    # déposer un .pth dans site-packages pour agir sur la notation.
    pth_avant = fichiers_pth()
    tests, reussis, couverture, code_pytest = lancer_tests()
    check_ok, sortie_check = lancer_check()
    if fichiers_pth() != pth_avant:
        check_ok = False
        sortie_check += "\n[grille] fichiers .pth de site-packages modifiés pendant la notation"
    besoins = jobs_ci()
    jobs_rouges = sorted(
        j for j, v in (besoins or {}).items() if not isinstance(v, dict) or v.get("result") != "success"
    )
    # Le pytest de la notation doit lui-même passer : un check.py neutralisé ne suffit pas à valider.
    check_ok = check_ok and code_pytest == 0
    valide = check_ok and not jobs_rouges
    contexte = {"tests": tests, "reussis": reussis, "couverture": couverture}

    resultat: dict[str, Any] = {
        "commit": commit(),
        "mode": "rapide" if args.rapide else "complet",
        # Seul un artefact de la CI fait foi : en local, les preuves « ci » peuvent être simulées.
        "origine": "ci" if besoins is not None else "local",
        "check_ok": check_ok,
        "jobs_ci_rouges": jobs_rouges,
        "couverture": couverture,
        "criteres": {},
    }
    lignes = [
        f"commit {resultat['commit']} — check.py {'vert' if check_ok else 'ROUGE'} — jobs CI rouges : "
        f"{', '.join(jobs_rouges) or 'aucun'} — couverture : {couverture if couverture is not None else 'non mesurée'}",
        "",
    ]
    total = 0
    for cid, c in CRITERES.items():
        statuts = {p.cible: statut(p, cid, contexte) for p in c.preuves}
        pts = points(c, statuts) if valide else 0
        total += pts
        resultat["criteres"][cid] = {
            "max": c.points,
            "points": pts,
            "juge_seul": c.juge_seul,
            "preuves": [{"type": p.type, "cible": p.cible, "statut": statuts[p.cible]} for p in c.preuves],
            "manquantes": [p.cible for p in c.preuves if statuts[p.cible] != "verte"],
        }
        lignes.append(f"[{cid}]" + (f" ({c.note})" if c.note else ""))
        lignes += [f"  {statuts[p.cible]:15} {p.type:8} {p.cible}" for p in c.preuves]
    resultat["total"] = total
    RAPPORTS.mkdir(exist_ok=True)
    (RAPPORTS / "grille.json").write_text(
        json.dumps(resultat, indent=1, ensure_ascii=False), encoding="utf-8"
    )
    lignes += ["", "Sortie de check.py :", sortie_check]
    (RAPPORTS / "preuves.txt").write_text("\n".join(lignes), encoding="utf-8")

    for cid, r in resultat["criteres"].items():
        print(f"{cid:3} {r['points']:>2}/{r['max']:<2} manquantes : {len(r['manquantes'])}")
    etat = "vert" if check_ok else "ROUGE"
    print(
        f"Note code (script, avant juge et pénalités) : {total}/100 — check.py {etat} — jobs rouges : {jobs_rouges}"
    )
    return 0 if valide else 1


if __name__ == "__main__":
    sys.exit(main())
