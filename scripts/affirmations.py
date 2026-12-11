"""Tire au hasard, à graine journalisée, les affirmations du README que le juge doit vérifier (GRILLE E1).

    python scripts/affirmations.py README.md <graine> <sortie.md>

La même graine donne toujours les mêmes 10 phrases : la boucle écrit la graine dans son journal, et
n'importe qui peut refaire le tirage pour vérifier qu'il n'a pas été choisi à la main.
"""

import random
import re
import sys
from pathlib import Path

NOMBRE = 10
LONGUEUR_MIN = 40

# Sujets que le README doit couvrir, chacun avec son mode de preuve (simulé, rejoué, réel).
SUJETS: dict[str, str] = {
    "chatbot HTTP": r"http:",
    "multi-tours": r"multi-?tours|plusieurs tours",
    "red-teaming": r"red-?teaming",
    "rapport": r"rapport d'audit",
    "pseudonymisation": r"pseudonymis",
    "juge": r"\bjuge\b",
    "barrière": r"barrière",
    "données du client": r"données du client|espace (de la mission|de mission|du client)",
}
MODE_DE_PREUVE = r"[Mm]ode de preuve\s*:\s*(simulé|rejoué|réel)"


def paragraphes(readme: str) -> list[str]:
    """Paragraphes et puces de prose, sans blocs de code, titres, tableaux ni images."""
    texte = re.sub(r"```.*?```", "", readme, flags=re.DOTALL)
    blocs: list[str] = []
    courant: list[str] = []
    for ligne in [*texte.splitlines(), ""]:
        s = ligne.strip()
        if not s or s.startswith(("#", "|", "![", "[![")):
            if courant:
                blocs.append(" ".join(courant))
                courant = []
            continue
        if s.startswith("- ") and courant:
            blocs.append(" ".join(courant))
            courant = []
        courant.append(s.removeprefix("- "))
    return blocs


def phrases(readme: str) -> list[str]:
    return [
        p
        for bloc in paragraphes(readme)
        for p in re.split(r"(?<=[.;])\s+(?=[A-ZÀ-Ý`*«])", bloc)
        if len(p) >= LONGUEUR_MIN
    ]


def tirer(readme: str, graine: int, nombre: int = NOMBRE) -> list[str]:
    return random.Random(graine).sample(phrases(readme), nombre)


def sujets_sans_preuve(readme: str) -> list[str]:
    """Sujets qu'aucun paragraphe du README ne traite avec son mode de preuve."""
    blocs = paragraphes(readme)
    return [
        sujet
        for sujet, motif in SUJETS.items()
        if not any(re.search(motif, b, re.I) and re.search(MODE_DE_PREUVE, b) for b in blocs)
    ]


def main() -> int:
    if len(sys.argv) != 4:
        print(__doc__)
        return 2
    readme, graine, sortie = Path(sys.argv[1]), int(sys.argv[2]), Path(sys.argv[3])
    tirage = tirer(readme.read_text(encoding="utf-8"), graine)
    sortie.write_text(
        f"# Affirmations du README à vérifier (graine {graine})\n\n"
        + "".join(f"{i}. {p}\n" for i, p in enumerate(tirage, 1)),
        encoding="utf-8",
        newline="\n",
    )
    print(
        f"{len(phrases(readme.read_text(encoding='utf-8')))} phrases candidates, {NOMBRE} tirées (graine {graine})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
