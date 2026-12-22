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
    try:
        return brut.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    if brut.startswith(codecs.BOM_UTF8):
        brut = brut[len(codecs.BOM_UTF8) :]
    lignes = []
    for ligne in brut.split(b"\n"):
        try:
            lignes.append(ligne.decode("utf-8"))
        except UnicodeDecodeError:
            try:
                lignes.append(ligne.decode("cp1252"))
            except UnicodeDecodeError:
                return None
    return "\n".join(lignes)


def lire(fichier: Path) -> str | None:
    return decoder(fichier.read_bytes())


def sans_demi_caractere(texte: str) -> str:
    """Texte enregistrable : un émoji coupé en deux par une troncature (« \\ud83d » seul dans un JSON) ne s'écrit
    ni dans un fichier ni en base. La moitié restante devient « \ufffd »."""
    try:
        texte.encode("utf-8")
    except UnicodeEncodeError:
        return texte.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return texte


def pourcent(x: float, espace: str = " ") -> str:
    """Taux en pourcentage entier, jamais « 0 % » ni « 100 % » quand il ne l'est pas : 1 échec sur 200
    s'écrit « < 1 % »."""
    arrondi = f"{x * 100:.0f}"
    if arrondi == "0" and x > 0:
        return f"< 1{espace}%"
    if arrondi == "100" and x < 1:
        return f"> 99{espace}%"
    return f"{arrondi}{espace}%"
