"""Données client hors git (GRILLE C2) : tout fichier suivi sous cassettes/, datasets/ ou baselines/
doit figurer, avec son contenu exact, dans la liste committée `donnees-autorisees.txt`."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parent.parent
SCRIPT = RACINE / "scripts" / "donnees_suivies.py"


def _git(depot: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(depot), *args], check=True, capture_output=True)


def _controle(depot: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--racine", str(depot), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


@pytest.fixture
def depot(tmp_path: Path) -> Path:
    depot = tmp_path / "depot"
    depot.mkdir()
    _git(depot, "init", "-q")
    _git(depot, "config", "user.email", "test@example.invalid")
    _git(depot, "config", "user.name", "test")
    for dossier in ("cassettes", "datasets/v1", "baselines"):
        (depot / dossier).mkdir(parents=True)
        (depot / dossier / "public.jsonl").write_text('{"public": true}\n', encoding="utf-8")
    _git(depot, "add", ".")
    assert _controle(depot, "--ecrire").returncode == 0
    _git(depot, "add", ".")
    _git(depot, "commit", "-q", "-m", "init")
    return depot


@pytest.mark.grille("C2")
@pytest.mark.parametrize("dossier", ["cassettes", "datasets/v1", "baselines"])
def test_fichier_inconnu_fait_echouer_check(depot: Path, dossier: str) -> None:
    assert _controle(depot).returncode == 0
    (depot / dossier / "client-acme.jsonl").write_text('{"nom": "Mme Dupont"}\n', encoding="utf-8")
    _git(depot, "add", ".")
    res = _controle(depot)
    assert res.returncode == 1
    assert f"{dossier}/client-acme.jsonl" in res.stdout
    # Un fichier autorisé dont le contenu change échoue aussi.
    _git(depot, "rm", "-q", "--cached", f"{dossier}/client-acme.jsonl")
    (depot / dossier / "public.jsonl").write_text('{"public": false}\n', encoding="utf-8")
    _git(depot, "add", ".")
    res = _controle(depot)
    assert res.returncode == 1
    assert f"{dossier}/public.jsonl" in res.stdout


@pytest.mark.grille("C2")
def test_gitignore_couvre_reports_et_missions() -> None:
    for chemin in (
        "reports/grille.json",
        "missions/acme/evalab.db",
        "evalab-missions/acme/cassettes/x.jsonl",
    ):
        res = subprocess.run(
            ["git", "check-ignore", "-q", chemin], cwd=RACINE, capture_output=True, check=False
        )
        assert res.returncode == 0, chemin


def test_le_depot_reel_respecte_la_liste() -> None:
    res = _controle(RACINE)
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.grille("C2")
def test_etape_de_check_presente() -> None:
    spec = __import__("importlib.util").util.spec_from_file_location("check", RACINE / "scripts" / "check.py")
    assert spec and spec.loader
    module = __import__("importlib.util").util.module_from_spec(spec)
    spec.loader.exec_module(module)
    etapes = {nom: cmd for nom, cmd, _ in module.ETAPES}
    assert "données client hors git" in etapes
    assert etapes["données client hors git"] == [module.PY, "scripts/donnees_suivies.py"]
    assert shutil.which("git")
