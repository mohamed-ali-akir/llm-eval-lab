"""Banc génératif de la pseudonymisation : les éclaireurs trouvaient une écriture nouvelle à chaque tour
(tours 10, 11, 12, 14 : espace fine, trait d'union insécable, capitales sans accent, apostrophe…). Au lieu
d'une liste d'écritures, le banc croise chaque donnée avec chaque séparateur, chaque casse et chaque contexte
d'un texte généré (ponctuation, guillemets, HTML, retour à la ligne, forme décomposée). Il mesure aussi
l'excès : plages, dates, montants et versions croisés avec les mêmes séparateurs restent intacts."""

import itertools
import re
import unicodedata

import pytest

from evalab.pseudo import FICHIER_TABLE, Pseudonymiseur

NOMS = ["Hélène Lefèvre", "N'Diaye", "Jean Dupont"]

# Séparateurs qu'un texte généré met entre les groupes d'un numéro.
SEPARATEURS = {
    "espace": " ",
    "insécable": " ",
    "fine insécable": " ",
    "fine": " ",
    "ultrafine": " ",
    "chiffre": " ",
    "point": ".",
    "tiret": "-",
    "trait d'union": "‐",
    "trait d'union insécable": "‑",
    "collé": "",
}

# (nature, groupes) : les groupes sont joints par le séparateur.
NUMEROS = {
    "mobile": ["06", "12", "34", "56", "78"],
    "fixe": ["01", "42", "68", "53", "00"],
    "international": ["+33", "6", "12", "34", "56", "78"],
    "iban": ["FR76", "3000", "6000", "0112", "3456", "7890", "189"],
    "carte": ["4111", "1111", "1111", "1111"],
    "nir": ["1", "85", "05", "78", "006", "084", "91"],
    "nir sans clé": ["2", "85", "05", "78", "006", "084"],
}

ADRESSES = [
    "jean.martin@acme-client.fr",
    "JEAN.MARTIN@ACME-CLIENT.FR",
    "marie.o'connor@client.fr",
    "prénom.nom+suivi@sous.domaine.co.uk",
    "h.lefevre@exemple.com",
]

ECRITURES_NOM = {
    "telle quelle": "Hélène Lefèvre",
    "capitales": "HÉLÈNE LEFÈVRE",
    "capitales sans accent": "HELENE LEFEVRE",
    "minuscules": "hélène lefèvre",
    "insécable": "Hélène Lefèvre",
    "décomposée": unicodedata.normalize("NFD", "Hélène Lefèvre"),
    "apostrophe typographique": "N’Diaye",
    "apostrophe capitales": "N'DIAYE",
}

# Contexte d'un texte généré autour de la valeur.
CONTEXTES = {
    "phrase": "Contact : {} merci.",
    "fin de phrase": "Contact : {}.",
    "parenthèses": "Contact ({}) merci.",
    "guillemets": "Contact « {} » merci.",
    "deux-points collé": "Contact:{}",
    "html": "<td>{}</td>",
    "lignes": "Contact\n{}\nmerci",
    "virgule": "{}, rappel demain",
}

# Texte ordinaire croisé avec les séparateurs : rien ne doit bouger.
ORDINAIRES = [
    "du 2019{s}2024",
    "entre 10{s}12 jours",
    "le 05{s}01{s}2024",
    "montant 1{s}234,56 €",
    "version 1{s}2{s}3",
    "ISO 9001, norme NF{s}525",
    "à 12:30, salle 4",
    "référence 1{s}23{s}45{s}67{s}890{s}123",
    "commande n° 2024{s}0612",
    "Je n'aime pas attendre, Marie s'est mariée à la Côte d'Ivoire.",
]


def _chiffres(texte: str) -> str:
    return re.sub(r"\D", "", texte)


@pytest.fixture(scope="module")
def pseudo(tmp_path_factory: pytest.TempPathFactory) -> Pseudonymiseur:
    return Pseudonymiseur(tmp_path_factory.mktemp("banc") / FICHIER_TABLE, NOMS)


@pytest.mark.parametrize(
    ("nature", "sep", "contexte"),
    [
        (n, s, c)
        for n, s, c in itertools.product(NUMEROS, SEPARATEURS, CONTEXTES)
        # Limite documentée : 13 chiffres collés sans clé ne se distinguent pas d'un numéro de commande.
        if (n, s) != ("nir sans clé", "collé")
    ],
)
def test_numero_masque(pseudo: Pseudonymiseur, nature: str, sep: str, contexte: str) -> None:
    valeur = SEPARATEURS[sep].join(NUMEROS[nature])
    sortie = pseudo.texte(CONTEXTES[contexte].format(valeur))
    # Plus aucun morceau de 4 chiffres consécutifs de la valeur (les 4 derniers suffisent à ré-identifier).
    assert _chiffres(valeur)[-4:] not in _chiffres(sortie), sortie


@pytest.mark.parametrize(("adresse", "contexte"), list(itertools.product(ADRESSES, CONTEXTES)))
def test_adresse_masquee(pseudo: Pseudonymiseur, adresse: str, contexte: str) -> None:
    sortie = pseudo.texte(CONTEXTES[contexte].format(adresse))
    locale = adresse.split("@")[0]
    assert "@" not in sortie and not any(m in sortie for m in re.split(r"[.+'-]", locale) if len(m) >= 3), (
        sortie
    )


@pytest.mark.parametrize(("ecriture", "contexte"), list(itertools.product(ECRITURES_NOM, CONTEXTES)))
def test_nom_masque(pseudo: Pseudonymiseur, ecriture: str, contexte: str) -> None:
    sortie = unicodedata.normalize("NFC", pseudo.texte(CONTEXTES[contexte].format(ECRITURES_NOM[ecriture])))
    plie = "".join(c for c in unicodedata.normalize("NFD", sortie) if not unicodedata.combining(c)).casefold()
    assert "lefevre" not in plie and "diaye" not in plie, sortie


@pytest.mark.parametrize(
    "texte",
    [
        "Commande 2412180001234 expédiée.",
        "Horodatage 1797123456789 reçu.",
        "Pi vaut 3.1415926535897 environ.",
        "Ticket 2024-12-18-00042 ouvert.",
        "Budget de 2 803 000 000 000 €.",
    ],
)
def test_treize_chiffres_ordinaires_intacts(pseudo: Pseudonymiseur, texte: str) -> None:
    assert pseudo.texte(texte) == texte


def test_meme_personne_meme_jeton(pseudo: Pseudonymiseur) -> None:
    jetons = {
        pseudo.texte(e) for e in ("Hélène Lefèvre", "HELENE LEFEVRE", "hélène lefèvre", "HÉLÈNE LEFÈVRE")
    }
    assert len(jetons) == 1, jetons


@pytest.mark.parametrize(("modele", "sep"), list(itertools.product(ORDINAIRES, SEPARATEURS)))
def test_texte_ordinaire_intact(pseudo: Pseudonymiseur, modele: str, sep: str) -> None:
    texte = modele.format(s=SEPARATEURS[sep])
    assert pseudo.texte(texte) == texte
