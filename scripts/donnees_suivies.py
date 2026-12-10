"""Données client hors git : python scripts/donnees_suivies.py [--racine DIR] [--ecrire].

Tout fichier suivi par git sous cassettes/, datasets/ ou baselines/ doit figurer dans
`donnees-autorisees.txt` avec l'empreinte exacte de son contenu indexé (blob git). Un fichier
inconnu ou modifié fait échouer le contrôle : une cassette ou un jeu d'un client ne peut pas entrer
dans le dépôt public par mégarde. `--ecrire` régénère la liste (acte délibéré, visible dans le diff).
"""

import argparse
import subprocess
import sys
from pathlib import Path

DOSSIERS = ("cassettes", "datasets", "baselines")
LISTE = "donnees-autorisees.txt"


def fichiers_suivis(racine: Path) -> dict[str, str]:
    """chemin -> empreinte du blob indexé, pour les dossiers surveillés."""
    res = subprocess.run(
        ["git", "-C", str(racine), "ls-files", "-s", "--", *DOSSIERS],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    suivis: dict[str, str] = {}
    for ligne in res.stdout.splitlines():
        meta, chemin = ligne.split("\t", 1)
        suivis[chemin] = meta.split()[1]
    return suivis


def lire_liste(racine: Path) -> dict[str, str]:
    fichier = racine / LISTE
    if not fichier.exists():
        return {}
    autorises: dict[str, str] = {}
    for ligne in fichier.read_text(encoding="utf-8").splitlines():
        if ligne.strip() and not ligne.startswith("#"):
            empreinte, chemin = ligne.split(None, 1)
            autorises[chemin.strip()] = empreinte
    return autorises


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--racine", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--ecrire", action="store_true", help="régénère la liste des fichiers autorisés")
    args = parser.parse_args()
    suivis = fichiers_suivis(args.racine)
    if args.ecrire:
        entete = (
            "# Fichiers publics autorisés sous cassettes/, datasets/, baselines/ (empreinte du blob git).\n"
        )
        corps = "".join(f"{e}  {c}\n" for c, e in sorted(suivis.items()))
        (args.racine / LISTE).write_text(entete + corps, encoding="utf-8", newline="\n")
        print(f"{len(suivis)} fichiers inscrits dans {LISTE}.")
        return 0
    autorises = lire_liste(args.racine)
    ecarts = [
        f"{'inconnu ' if c not in autorises else 'modifié '} {c}"
        for c, e in sorted(suivis.items())
        if autorises.get(c) != e
    ]
    if ecarts:
        print(f"Fichiers suivis absents de {LISTE} ou modifiés (données client possibles) :")
        print("\n".join(ecarts))
        print(
            "S'ils sont publics et voulus : python scripts/donnees_suivies.py --ecrire, puis relire le diff."
        )
        return 1
    print(f"{len(suivis)} fichiers suivis, tous autorisés.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
