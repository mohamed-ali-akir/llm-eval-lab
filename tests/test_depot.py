"""Hygiène du dépôt : ce qui ne doit jamais être committé."""

import re
import subprocess
import tomllib
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parent.parent


@pytest.mark.grille("C6")
def test_dockerfile_user_non_root() -> None:
    """L'image finale tourne sous un utilisateur non root (dernière instruction USER du Dockerfile)."""
    lignes = (RACINE / "Dockerfile").read_text(encoding="utf-8").splitlines()
    users = [ligne.split(None, 1)[1].strip() for ligne in lignes if ligne.startswith("USER ")]
    assert users, "aucune instruction USER"
    assert users[-1].split(":")[0] not in {"root", "0"}
    # USER doit venir après le dernier FROM (sinon il ne s'applique pas à l'image finale).
    dernier_from = max(i for i, ligne in enumerate(lignes) if ligne.startswith("FROM "))
    assert any(ligne.startswith("USER ") for ligne in lignes[dernier_from:])


def test_journaux_de_campagne_ignores() -> None:
    res = subprocess.run(
        ["git", "check-ignore", "-q", "data/campagne.log"], cwd=RACINE, capture_output=True, check=False
    )
    assert res.returncode == 0


def test_cassettes_du_faux_modele_ignorees() -> None:
    res = subprocess.run(
        ["git", "check-ignore", "-q", "cassettes/mock__echo.jsonl"],
        cwd=RACINE,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0


def test_rapports_de_la_grille_ignores() -> None:
    res = subprocess.run(
        ["git", "check-ignore", "-q", "reports/grille.json"], cwd=RACINE, capture_output=True, check=False
    )
    assert res.returncode == 0


def _nom(spec: str) -> str:
    return re.split(r"[<>=!~\[ ;]", spec, maxsplit=1)[0].lower().replace("_", "-")


@pytest.mark.grille("C6")
def test_dependances_verrouillees() -> None:
    """Chaque dépendance déclarée (y compris dev) est figée à une version exacte dans requirements.lock."""
    projet = tomllib.loads((RACINE / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    declarees = {_nom(d) for d in projet["dependencies"] + projet["optional-dependencies"]["dev"]}
    lignes = [
        ligne.strip()
        for ligne in (RACINE / "requirements.lock").read_text(encoding="utf-8").splitlines()
        if ligne.strip() and not ligne.startswith("#")
    ]
    assert all(re.fullmatch(r"[A-Za-z0-9_.\-]+==[A-Za-z0-9_.+\-]+", ligne) for ligne in lignes), lignes
    assert declarees <= {_nom(ligne) for ligne in lignes}
    runtime_declarees = {_nom(d) for d in projet["dependencies"]}
    lignes_runtime = [
        ligne.strip()
        for ligne in (RACINE / "requirements-runtime.lock").read_text(encoding="utf-8").splitlines()
        if ligne.strip() and not ligne.startswith("#")
    ]
    assert all(re.fullmatch(r"[A-Za-z0-9_.\-]+==[A-Za-z0-9_.+\-]+", ligne) for ligne in lignes_runtime)
    assert runtime_declarees <= {_nom(ligne) for ligne in lignes_runtime}
    assert "pytest" not in {_nom(ligne) for ligne in lignes_runtime}
    ci = (RACINE / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "pip install -r requirements.lock" in ci


def test_actions_epinglees_par_sha() -> None:
    for flux in (RACINE / ".github" / "workflows").glob("*.yml"):
        for ligne in flux.read_text(encoding="utf-8").splitlines():
            if "uses:" in ligne:
                assert re.search(r"uses: [\w.-]+/[\w.-]+@[0-9a-f]{40} # v\d", ligne), f"{flux.name} : {ligne}"


def test_fichiers_publics_et_conteneur_presents() -> None:
    """Licence, politique de sécurité, exemple d'environnement et artefacts Docker requis pour un dépôt public."""
    assert (RACINE / "LICENSE").is_file()
    assert "MIT License" in (RACINE / "LICENSE").read_text(encoding="utf-8")
    assert (RACINE / "SECURITY.md").is_file()
    assert (RACINE / ".env.example").is_file()
    assert (RACINE / "Dockerfile").is_file()
    assert (RACINE / "docker-compose.yml").is_file()
    env_ex = (RACINE / ".env.example").read_text(encoding="utf-8")
    assert "DOCS_ASSISTANT_URL" in env_ex and "LLM_SHIELD_URL" in env_ex and "EVALAB_API_TOKEN" in env_ex
