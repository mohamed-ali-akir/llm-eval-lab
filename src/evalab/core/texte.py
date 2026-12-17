"""Lecture des fichiers texte déposés par le client (CSV, liste de noms) : UTF-8 avec ou sans BOM, UTF-16 avec
BOM (PowerShell 5, « Unicode » d'Excel), sinon Windows-1252 (« ANSI » du Bloc-notes, CSV d'Excel en
français). Jamais de trace Python qui recopierait les octets du fichier."""

import codecs
from pathlib import Path


def decoder(brut: bytes) -> str | None:
    """Texte du fichier, ou None s'il n'est dans aucun de ces encodages."""
    if brut.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        try:
            return brut.decode("utf-16")
        except UnicodeDecodeError:
            return None
    for encodage in ("utf-8-sig", "cp1252"):
        try:
            return brut.decode(encodage)
        except UnicodeDecodeError:
            pass
    return None


def lire(fichier: Path) -> str | None:
    return decoder(fichier.read_bytes())
