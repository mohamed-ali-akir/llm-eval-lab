"""Hygiène du dépôt : ce qui ne doit jamais être committé."""

import re
import subprocess
import tomllib
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent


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


def _nom(spec: str) -> str:
    return re.split(r"[<>=!~\[ ;]", spec, maxsplit=1)[0].lower().replace("_", "-")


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
    ci = (RACINE / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "pip install -r requirements.lock" in ci


def test_actions_epinglees_par_sha() -> None:
    for flux in (RACINE / ".github" / "workflows").glob("*.yml"):
        for ligne in flux.read_text(encoding="utf-8").splitlines():
            if "uses:" in ligne:
                assert re.search(r"uses: [\w.-]+/[\w.-]+@[0-9a-f]{40} # v\d", ligne), f"{flux.name} : {ligne}"
