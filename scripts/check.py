"""Vérification complète : python scripts/check.py. Renvoie 0 si tout passe."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
PY = sys.executable
NPM = shutil.which("npm") or "npm"
# Plancher de couverture des tests sur src/evalab (GRILLE E3) : pytest échoue en dessous.
COVERAGE_FLOOR = 85

ETAPES: list[tuple[str, list[str], Path]] = [
    ("ruff lint", [PY, "-m", "ruff", "check", "src", "tests", "scripts"], RACINE),
    ("ruff format", [PY, "-m", "ruff", "format", "--check", "src", "tests", "scripts"], RACINE),
    ("mypy", [PY, "-m", "mypy"], RACINE),
    ("frontières (import-linter)", [PY, "-m", "importlinter.cli", "lint-imports"], RACINE),
    (
        "pytest",
        [
            PY,
            "-m",
            "pytest",
            "--cov=evalab",
            "--cov-report=term:skip-covered",
            f"--cov-fail-under={COVERAGE_FLOOR}",
        ],
        RACINE,
    ),
    ("données client hors git", [PY, "scripts/donnees_suivies.py"], RACINE),
    ("web typecheck", [NPM, "run", "typecheck"], RACINE / "web"),
    ("web tests", [NPM, "run", "test"], RACINE / "web"),
    ("web build", [NPM, "run", "build"], RACINE / "web"),
]


def main() -> int:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(RACINE / "src")}
    echecs: list[str] = []
    for nom, cmd, cwd in ETAPES:
        res = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8")
        ok = res.returncode == 0
        print(f"[{'ok' if ok else 'ÉCHEC'}] {nom}")
        if not ok:
            echecs.append(nom)
            print((res.stdout + res.stderr)[-3000:])
    print("Tout passe." if not echecs else f"Échecs : {', '.join(echecs)}")
    return 1 if echecs else 0


if __name__ == "__main__":
    sys.exit(main())
