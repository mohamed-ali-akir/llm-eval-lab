"""Garde-fous de licence en mission (GRILLE C5) : une prestation payée est un usage commercial.

Hors mission, rien n'est refusé : l'outil reste utilisable pour des essais personnels."""

import tomllib
from pathlib import Path

# Modèles dont la licence connue interdit l'usage commercial (préfixe du nom Ollama -> raison).
NON_COMMERCIAUX = {
    "qwen2.5:3b": "licence Qwen Research de qwen2.5:3b (usage commercial non autorisé)",
}


class LicenceRefusee(ValueError):
    """Fournisseur ou modèle interdit dans une mission client, avec la raison."""


def _gemini_payant(dossier_mission: Path) -> bool:
    fichier = dossier_mission / "mission.toml"
    conf = tomllib.loads(fichier.read_text(encoding="utf-8")) if fichier.is_file() else {}
    gemini = conf.get("gemini", {})
    return isinstance(gemini, dict) and gemini.get("paid_tier") is True


def _nom_canonique(modele: str) -> str:
    """`Qwen2.5:3b`, `library/qwen2.5:3b`, `registry.ollama.ai/library/qwen2.5:3b` -> `qwen2.5:3b`."""
    nom = modele.strip().lower()
    for prefixe in ("registry.ollama.ai/", "library/"):
        nom = nom.removeprefix(prefixe)
    return nom.removesuffix(":latest")


def verifier_licence(dossier_mission: Path | None, fournisseur: str, modele: str) -> None:
    """Lève LicenceRefusee si `fournisseur:modele` n'est pas utilisable pour une mission client."""
    if dossier_mission is None:
        return
    cible = f"{fournisseur}:{modele}"
    if fournisseur == "claude":
        raise LicenceRefusee(
            f"{cible} refusé en mission : claude: passe par un abonnement Claude, dont les conditions "
            "interdisent l'usage commercial ; utilise une API sous contrat commercial"
        )
    if fournisseur == "gemini" and not _gemini_payant(dossier_mission):
        raise LicenceRefusee(
            f"{cible} refusé en mission : l'offre gratuite de Gemini autorise Google à réutiliser les données "
            "envoyées ; si la clé relève de l'offre payante, ajoute « [gemini] » puis « paid_tier = true » "
            "dans mission.toml"
        )
    nom = _nom_canonique(modele)
    for prefixe, raison in NON_COMMERCIAUX.items():
        if nom == prefixe or nom.startswith(f"{prefixe}-"):
            raise LicenceRefusee(f"{cible} refusé en mission : {raison}")
