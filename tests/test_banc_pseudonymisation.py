"""Banc mesuré de la pseudonymisation : chaque relecture trouvait une nouvelle écriture qui passait en clair
(« (+33) … », « hélène@… », « N’Diaye », espace insécable). Le banc fige les écritures courantes d'un texte
français généré ; une écriture nouvelle s'ajoute ici, pas dans un test isolé. Il mesure aussi l'excès : chaque
correctif des frontières de motifs (tour 10) abîmait des identifiants techniques ; la liste INTACTS les fige."""

from pathlib import Path

import pytest

from evalab.pseudo import FICHIER_TABLE, Pseudonymiseur

# « Ed », « Ada » : prénoms faits de lettres hexadécimales, le piège des identifiants techniques.
NOMS = ["N'Diaye", "Jean Dupont", "Dupont", "Lefèvre", "Saint-Exupéry", "Ed", "Ada"]

# (écriture, valeur qui ne doit plus apparaître)
ECRITURES = [
    # noms : apostrophes, espaces, casse
    ("Mme N'Diaye vous rappelle", "Diaye"),
    ("Mme N’Diaye vous rappelle", "Diaye"),
    ("Mme NʼDiaye vous rappelle", "Diaye"),
    ("Mme n'diaye vous rappelle", "diaye"),
    ("Contact : Jean Dupont.", "Dupont"),
    ("Contact : Jean Dupont.", "Dupont"),
    ("Contact : Jean Dupont.", "Dupont"),
    ("Contact : Jean  Dupont.", "Dupont"),
    ("Contact : JEAN DUPONT.", "DUPONT"),
    ("Dossier de M. Lefèvre", "Lefèvre"),
    ("Dossier de M. LEFÈVRE", "LEFÈVRE"),
    ("Dossier de M. Lefèvre", "vre"),
    ("Avis de Saint-Exupéry", "Exupéry"),
    # téléphones
    ("Tél. 06 12 34 56 78", "56 78"),
    ("Tél. 06.12.34.56.78", "56.78"),
    ("Tél. 06-12-34-56-78", "56-78"),
    ("Tél. 0612345678", "45678"),
    ("Tél. +33 6 12 34 56 78", "56 78"),
    ("Tél. +33 (0)6 12 34 56 78", "56 78"),
    ("Tél. (+33) 6 12 34 56 78", "56 78"),
    ("Tél. 0033 6 12 34 56 78", "56 78"),
    ("Tél. 06 12 34 56 78", "56 78"),
    ("Tél. +44 20 7946 0958", "0958"),
    ("Tél. +1 (415) 555-0134", "0134"),
    # adresses
    ("Écrire à jean.martin@acme-client.fr", "jean.martin"),
    ("Écrire à JEAN.MARTIN@ACME-CLIENT.FR", "JEAN.MARTIN"),
    ("Écrire à hélène@exemple.fr", "hélène"),
    ("Écrire à prénom.nom+suivi@sous.domaine.co.uk", "prénom"),
    # IBAN, carte
    ("IBAN FR76 3000 6000 0112 3456 7890 189", "7890"),
    ("IBAN FR7630006000011234567890189", "7890189"),
    ("Carte 4111 1111 1111 1111", "1111 1111"),
    # collés à un tiret bas ou à une lettre (identifiants de cas, noms de jeu, suites)
    ("Cas dupont_001", "dupont"),
    ("Jeu faq_dupont", "dupont"),
    ("Suite dupont_2024", "dupont"),
    ("Cas rappel_0612345678", "0612345678"),
    ("Réf x0612345678", "0612345678"),
    ("Prénom : Ed.", "Ed."),
    ("Prénom : Ada, rappel demain", "Ada,"),
]

# Identifiants techniques et texte courant : ni texte() ni livrable() ne doivent les toucher.
INTACTS = [
    "Campagne 20261217-193051-ed41f0",
    "Campagne 20261217-193051-ada0e2 du jeu",
    "Empreinte du jeu 3ed4a1b2c3d4e5f6",
    "Commit adaed12 de l'outil",
    "UUID 0c4e1d2a-ada0-4e2b-9f3c-ed0000000001",
    "<<<REPONSE-ed41f0a1b2c3d4e5>>>",
    "Jetons déjà posés : [NOM-1], [EMAIL-2], [TEL-10], [ID-3f9a1c0b2e]",
    "Le 2026-12-17 à 12:34, montant 1 234,56 € ; commande n° 2024-0612 ; pages 06-12",
    "Accédez au tableau de bord : la reprise (resume) relit la cassette.",
    "Code postal 75012, SIRET 732 829 320 00074",
]


@pytest.fixture
def pseudo(tmp_path: Path) -> Pseudonymiseur:
    return Pseudonymiseur(tmp_path / FICHIER_TABLE, NOMS)


@pytest.mark.parametrize(("texte", "fuite"), ECRITURES)
def test_ecriture_courante_masquee(pseudo: Pseudonymiseur, texte: str, fuite: str) -> None:
    sortie = pseudo.texte(texte)
    assert fuite not in sortie, sortie


@pytest.mark.parametrize("texte", INTACTS)
def test_identifiant_technique_intact(pseudo: Pseudonymiseur, texte: str) -> None:
    assert pseudo.texte(texte) == texte
    assert pseudo.livrable(texte) == texte


def test_texte_ordinaire_intact(pseudo: Pseudonymiseur) -> None:
    """Le banc mesure aussi l'excès : le texte sans donnée personnelle ne bouge pas."""
    texte = "Le remboursement prend 2 à 3 jours ouvrés ; appelez le service client du lundi au vendredi."
    assert pseudo.texte(texte) == texte
