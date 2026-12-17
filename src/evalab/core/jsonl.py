"""Lecture des fichiers JSON Lines (jeux, cassettes, exports, mesures).

Une ligne se termine par « \\n » seulement : `str.splitlines()` coupe aussi sur U+2028, U+2029 et U+0085, que
`json.dumps(ensure_ascii=False)` laisse tels quels dans une réponse ou une question. Un fichier JSONL ne se lit
jamais avec `splitlines()` (règle vérifiée par tests/test_jsonl.py)."""

import json
from pathlib import Path
from typing import Any


def lignes(texte: str) -> list[str]:
    """Lignes non vides d'un texte JSONL, coupées sur « \\n » seulement (« \\r » final retiré)."""
    return [ligne.removesuffix("\r") for ligne in texte.split("\n") if ligne.strip()]


def lire(chemin: Path, errors: str = "strict") -> list[str]:
    return lignes(chemin.read_text(encoding="utf-8", errors=errors))


def objets_lisibles(chemin: Path) -> tuple[list[dict[str, Any]], int]:
    """Objets JSON du fichier et nombre de lignes illisibles écartées (ligne tronquée par un arrêt brutal)."""
    objets, illisibles = [], 0
    for ligne in lire(chemin, errors="replace"):
        try:
            objet = json.loads(ligne)
        except json.JSONDecodeError:
            illisibles += 1
            continue
        if isinstance(objet, dict):
            objets.append(objet)
        else:
            illisibles += 1
    return objets, illisibles
