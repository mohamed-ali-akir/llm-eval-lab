"""Jobs de CI cités comme preuves par la grille (C6, D1) : présents, branchés sur `grille` et conformes.

Le fichier est lu en texte (pas de dépendance YAML) : un job est le bloc qui commence par `  <nom>:`
sous `jobs:` et s'arrête au job suivant.
"""

import re
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parent.parent
CI = (RACINE / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def _jobs() -> dict[str, str]:
    corps = CI.split("\njobs:\n", 1)[1]
    blocs = re.split(r"(?m)^  ([a-z][a-z0-9-]*):\n", corps)
    return dict(zip(blocs[1::2], blocs[2::2], strict=True))


def _commandes(job: str) -> str:
    """Lignes exécutées par le job, commentaires retirés."""
    return "\n".join(ligne for ligne in _jobs()[job].splitlines() if not ligne.strip().startswith("#"))


def _branche_sur_grille(job: str) -> bool:
    besoins = re.search(r"needs: \[([^\]]*)\]", _jobs()["grille"])
    return besoins is not None and job in [b.strip() for b in besoins.group(1).split(",")]


@pytest.mark.grille("C6")
def test_job_pip_audit_conforme() -> None:
    cmd = _commandes("pip-audit")
    assert _branche_sur_grille("pip-audit")
    assert re.search(r"pip install pip-audit==\d", cmd), "pip-audit doit être épinglé"
    for lock in ("requirements.lock", "requirements-runtime.lock"):
        assert re.search(rf"pip-audit --strict [^\n]*-r {re.escape(lock)}", cmd), lock
    assert "continue-on-error" not in cmd and "|| true" not in cmd


@pytest.mark.grille("C6")
def test_job_npm_audit_conforme() -> None:
    cmd = _commandes("npm-audit")
    assert _branche_sur_grille("npm-audit")
    assert "npm audit --omit=dev" in cmd and "working-directory: web" in cmd
    # Aucun seuil : une vulnérabilité de n'importe quel niveau fait échouer le job.
    assert "--audit-level" not in cmd
    assert "continue-on-error" not in cmd and "|| true" not in cmd
    assert "npm audit --audit-level" not in _commandes("check"), "l'ancien audit à seuil ne doit plus exister"


@pytest.mark.grille("E3")
def test_job_mutation_conforme() -> None:
    cmd = _commandes("mutation")
    assert _branche_sur_grille("mutation")
    assert "pip install -r requirements.lock" in cmd
    assert re.search(r"run: python scripts/mutate\.py(?: --travailleurs \d+)?\s*$", cmd, re.M), cmd
    # Ni sous-ensemble de modules, ni simple listage : le seuil s'applique à tous les mutants.
    assert "--module" not in cmd and "--lister" not in cmd
    assert "continue-on-error" not in cmd and "|| true" not in cmd


@pytest.mark.grille("D1")
def test_job_docker_demo_conforme() -> None:
    cmd = _commandes("docker-demo")
    assert _branche_sur_grille("docker-demo")
    assert "docker build" in cmd
    assert "docker compose run --rm evalab evalab demo" in cmd
    assert "audit-report last" in cmd and "Résumé exécutif" in cmd
    assert "--network none" in cmd, "la démo doit tourner sans réseau"
    assert "secrets." not in cmd and "API_KEY" not in cmd, "aucune clé dans la démo"
    assert "continue-on-error" not in cmd and "|| true" not in cmd
