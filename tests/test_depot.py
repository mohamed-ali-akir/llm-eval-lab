"""Hygiène du dépôt : ce qui ne doit jamais être committé."""

import subprocess
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent


def test_journaux_de_campagne_ignores() -> None:
    res = subprocess.run(
        ["git", "check-ignore", "-q", "data/campagne.log"], cwd=RACINE, capture_output=True, check=False
    )
    assert res.returncode == 0
