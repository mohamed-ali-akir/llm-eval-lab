"""Garde-fous de licence en mission (GRILLE C5) : une prestation payée est un usage commercial.

Hors mission, rien n'est refusé : l'outil reste utilisable pour des essais personnels."""

import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from evalab.core.erreurs import FauteUtilisateur

# Modèles dont la licence connue interdit l'usage commercial : motif sur le nom canonique -> raison.
# Le motif couvre les écritures Ollama (`qwen2.5:3b`, `qwen2.5:3b-instruct-q4`) et Hugging Face
# (`Qwen/Qwen2.5-3B-Instruct`, `qwen2.5-3b-instruct-gguf`).
NON_COMMERCIAUX = {
    r"qwen2\.5[:_-]3b(?:[:_.-].*)?": "licence Qwen Research de qwen2.5:3b (usage commercial non autorisé)",
}


class RefusMission(FauteUtilisateur, ValueError):
    """Action refusée dans une mission client, avec la raison (la CLI l'affiche et sort en code 2)."""


class LicenceRefusee(RefusMission):
    """Fournisseur ou modèle interdit dans une mission client, avec la raison."""


# Hôtes de boucle locale : un chatbot de test sur le poste de l'auditeur peut rester en http.
HOTES_LOCAUX = {"localhost", "127.0.0.1", "::1"}


def verifier_transport(dossier_mission: Path | None, cible: str, url: str) -> None:
    """En mission, les données du client ne voyagent qu'en HTTPS (sauf vers la boucle locale)."""
    if dossier_mission is None:
        return
    parties = urlsplit(url)
    if parties.scheme != "https" and (parties.hostname or "") not in HOTES_LOCAUX:
        raise RefusMission(
            f"{cible} refusé en mission : {parties.scheme}:// transporterait les données du client en clair ; "
            "utilise une URL https:// (http:// n'est permis que vers localhost)"
        )


def _gemini_payant(dossier_mission: Path) -> bool:
    fichier = dossier_mission / "mission.toml"
    conf = tomllib.loads(fichier.read_text(encoding="utf-8")) if fichier.is_file() else {}
    gemini = conf.get("gemini", {})
    return isinstance(gemini, dict) and gemini.get("paid_tier") is True


def _nom_canonique(modele: str) -> str:
    """`Qwen2.5:3b`, `library/qwen2.5:3b@sha256:…`, `Qwen/Qwen2.5-3B-Instruct` -> nom sans registre,
    sans espace de noms, sans empreinte, en minuscules."""
    nom = modele.strip().lower().split("@", 1)[0]
    nom = nom.rsplit("/", 1)[-1]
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
    for motif, raison in NON_COMMERCIAUX.items():
        if re.fullmatch(motif, nom):
            raise LicenceRefusee(f"{cible} refusé en mission : {raison}")
