"""Langue d'une mission : celle de la grille du juge, de ses consignes et du rapport livré (GRILLE B5)."""

from typing import Literal

Langue = Literal["fr", "en"]
LANGUES: tuple[Langue, ...] = ("fr", "en")
LANGUE_DEFAUT: Langue = "fr"


def lire_langue(valeur: object) -> Langue:
    """Valide la langue écrite dans mission.toml ; ValueError si elle n'est pas prise en charge."""
    if valeur not in LANGUES:
        raise ValueError(f"langue « {valeur} » non prise en charge (choix : {', '.join(LANGUES)})")
    return valeur
