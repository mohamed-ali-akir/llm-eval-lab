"""Contre-sondes du passage 9 : chaque sonde passait tant que sa faille existait ; elles doivent toutes échouer.

1. La purge des données échues laissait les réponses lisibles dans le fichier SQLite (DELETE sans effacement).
2. Un `noms.txt` écrit avec BOM laissait le premier nom en clair.
3. La table de correspondance, réécrite à chaque jeton, gardait pour toujours les valeurs échues.
4. `--max-cost` comptait 0 $ pour un tarif inconnu : le plafond ne protégeait de rien.
5. En mission, un jeu situé hors de la mission partait en clair vers la cible et le juge.

Les sondes ont leurs propres fixtures : elles tournent dans un pytest séparé, qui doit rapporter 5 échecs.
"""

import os
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
DOSSIER = Path(__file__).resolve().parent / "sondes_contre_passage9"


def test_les_cinq_failles_sont_fermees(tmp_path: Path) -> None:
    fichiers = sorted(DOSSIER.glob("sonde_*.py"))
    assert len(fichiers) == 5
    env = {**os.environ, "PYTHONPATH": str(RACINE / "src"), "PYTHONIOENCODING": "utf-8"}
    sortie = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--rootdir",
            str(tmp_path),
            *map(str, fichiers),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    assert sortie.returncode == 1, sortie.stdout[-3000:]
    echecs = [ligne for ligne in sortie.stdout.splitlines() if ligne.startswith("FAILED ")]
    assert len(echecs) == 5 and "ERROR " not in sortie.stdout, sortie.stdout[-3000:]
    # Échecs d'assertion (faille absente), pas des erreurs d'import ou de fixture.
    assert sortie.stdout.count("AssertionError") + sortie.stdout.count("\nE       assert") >= 5, (
        sortie.stdout[-3000:]
    )
